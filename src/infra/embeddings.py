"""TEI / OpenAI 兼容协议的 Embedding 客户端。

三件事都在这个模块里：

1. **分批与截断**：``EMBEDDING_BATCH_SIZE`` 控制单批条数（本地 TEI 与远程 API 上限不同），
   超长文本先截断再送，避免 413 / 400。
2. **query 缓存**：同一条用户查询会被多条检索路由各 embed 一次，按
   ``(base, model, text)`` 缓存；**只缓存 query 不缓存 document** —— 后者基本唯一，
   缓存无收益且占内存。
3. **距离→相似度换算**：``similarity_from_distance`` 是唯一换算点，未登记的 space
   直接抛错 —— 猜错方向会得到「数值合法但方向反了」的分数。

``USE_FAKE_EMBEDDING=true`` 时返回本地确定性哈希实现：只保留词汇重叠信号、
没有语义泛化能力，**仅用于测试与 CI，严禁用于生产**。
"""

from __future__ import annotations

import asyncio
import hashlib
import logging
import math
import threading
import time
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor, as_completed

import httpx
from langchain_core.embeddings import Embeddings
from pydantic import BaseModel

from core.settings import settings
from infra.errors import RagInternalError, RetrievalUnavailable
from infra.metrics import metrics

logger = logging.getLogger(__name__)

__all__ = [
    "OpenAICompatibleEmbeddings",
    "HashingEmbeddings",
    "get_embeddings",
    "query_cache_stats",
    "clear_query_cache",
    "similarity_from_distance",
]

# 单批请求数量：由 settings.EMBEDDING_BATCH_SIZE 决定（本地 TEI / 远程 API 上限不同）
# 64 在部分 TEI 部署上会触发 413 Payload Too Large，默认 16 提高兼容性；
# 阿里云 text-embedding-v4 硬上限 10（超限 400），部署时按服务商调低。
# 单条文本最大字符数（bge-m3 8192 tokens，中文约 1-2 token/字，保守取 3000）
MAX_TEXT_LENGTH = 3000


def _batch_size() -> int:
    """单批条数。取不到/非法时回落到 16，保证分批逻辑不会因配置为空而卡死。"""
    try:
        return max(1, int(settings.EMBEDDING_BATCH_SIZE))
    except (TypeError, ValueError):
        return 16


# ★ §1.5 R4：距离→相似度的**唯一**换算点。未列出的 space 一律抛错，不静默回退成 cosine。
SUPPORTED_SPACES: frozenset[str] = frozenset({"cosine", "l2", "ip"})

# ── query embedding 缓存 ────────────────────────────────────────────────
# 同一条用户查询会被多条向量路由各 embed 一次（subject 集合共享同一 route query），
# 2026-11-04 的 156 条消融里这是 TEI 压力的主要来源，也是偶发超时的诱因。
# 只缓存 **query**（不缓存 documents）：documents 基本唯一，缓存无收益且占内存。
_QUERY_CACHE_MAX = 1024
_query_cache: OrderedDict[tuple[str, str, str], list[float]] = OrderedDict()
_query_cache_lock = threading.Lock()


def _query_cache_get(key: tuple[str, str, str]) -> list[float] | None:
    with _query_cache_lock:
        vec = _query_cache.get(key)
        if vec is not None:
            _query_cache.move_to_end(key)
        return vec


def _query_cache_put(key: tuple[str, str, str], vec: list[float]) -> None:
    with _query_cache_lock:
        _query_cache[key] = vec
        _query_cache.move_to_end(key)
        while len(_query_cache) > _QUERY_CACHE_MAX:
            _query_cache.popitem(last=False)


def query_cache_stats() -> dict[str, int]:
    """当前 query embedding 缓存条目数（观测/测试用）。"""
    with _query_cache_lock:
        return {"size": len(_query_cache), "max": _QUERY_CACHE_MAX}


def clear_query_cache() -> None:
    """清空缓存（测试与实验切换模型时用）。"""
    with _query_cache_lock:
        _query_cache.clear()


def similarity_from_distance(distance: float, space: str) -> float:
    """Chroma 距离 → 相似度（越高越好）。**全仓只允许这一处做尺度换算**（§1.5 R4）。

    ★ 未列出的 space 直接抛错，不返回原值。旧稿那句 `return float(distance)  # ip 本身即相似度方向`
      本身就违反「先测 space，不猜」：Chroma 对 ip 返回内积还是 1−内积，取决于版本与是否归一化，
      猜错的后果是**数值合法但方向反了**的 `EvidenceDoc.score` —— 正是 B1 要消灭的那类错误。
    """
    if space not in SUPPORTED_SPACES:
        raise ValueError(f"未支持的 hnsw:space={space}；先核实方向，再显式登记进 SUPPORTED_SPACES")
    d = float(distance)
    if space == "cosine":
        return max(0.0, 1.0 - d)
    if space == "l2":
        return 1.0 / (1.0 + math.sqrt(max(0.0, d)))
    return d  # ip：仅在 Step 3.5 的方向实测通过后才算被验过


def _embedding_timeout() -> httpx.Timeout:
    total = float(settings.EMBEDDING_TIMEOUT or 60)
    return httpx.Timeout(
        total, connect=min(5.0, total), read=total, write=total, pool=min(5.0, total)
    )


def _embedding_limits() -> httpx.Limits:
    return httpx.Limits(max_connections=50, max_keepalive_connections=10)


def _embedding_api_key() -> str:
    """取出 Embedding 密钥明文（未配置时返回空串）。"""
    return settings.EMBEDDING_API_KEY.get_secret_value() if settings.EMBEDDING_API_KEY else ""


def _truncate_texts(texts: list[str]) -> tuple[list[str], int, list[int]]:
    """截断超长文本 + 空文本占位；返回 (截断后文本, 超长条数, 原始长度)。

    同步 `_embed_batch` 与异步 `_aembed_batch` 共用（此前是两段逐字重复）。
    """
    truncated: list[str] = []
    truncated_count = 0
    original_lengths: list[int] = []
    for t in texts:
        s = str(t).strip()
        if not s:
            s = " "  # 空文本用空格占位，避免 API 拒绝
        original_lengths.append(len(s))
        if len(s) > MAX_TEXT_LENGTH:
            truncated_count += 1
        truncated.append(s[:MAX_TEXT_LENGTH])
    return truncated, truncated_count, original_lengths


def _update_batch_metrics(
    mt, texts: list[str], original_lengths: list[int], truncated_count: int
) -> None:
    """写入批次规模 / 平均长度 / 最大长度 / 截断数（同步与异步共用）。"""
    mt.update(
        {
            "batch_size": len(texts),
            "avg_text_chars": round(sum(original_lengths) / len(original_lengths), 3)
            if original_lengths
            else 0.0,
            "max_text_chars": max(original_lengths) if original_lengths else 0,
            "truncated_count": truncated_count,
        }
    )


class OpenAICompatibleEmbeddings(BaseModel, Embeddings):
    """OpenAI 兼容 Embedding（支持 TEI / DashScope / 任何 OpenAI 格式 API，自动分批）"""

    api_key: str = ""
    base_url: str = "http://localhost:11435"
    # 必须与 TEI 的 `--model-id` 一致（容器内路径）。写 HF 仓库名会让 TEI 每个请求
    # 报 WARN「model has not been found」，功能可 fallback，但多一次比对与日志开销。
    model: str = "/data/bge-m3"

    model_config = {"arbitrary_types_allowed": True}

    def _build_headers(self) -> dict[str, str]:
        """构建请求头：本地服务（TEI）无需 Authorization"""
        headers: dict[str, str] = {"Content-Type": "application/json"}
        if self.api_key and self.api_key not in ("ollama", ""):
            headers["Authorization"] = f"Bearer {self.api_key}"
        return headers

    @staticmethod
    def _has_nan(vec: list[float]) -> bool:
        """检测向量中是否包含 NaN"""
        return any(math.isnan(v) for v in vec)

    def _embed_single(self, text: str) -> list[float]:
        """单条文本 embedding（用于批量失败时的逐条回退）"""
        s = str(text).strip() or " "
        resp = httpx.post(
            f"{self.base_url}/embeddings",
            headers=self._build_headers(),
            json={"model": self.model, "input": [s[:MAX_TEXT_LENGTH]]},
            timeout=_embedding_timeout(),
        )
        if resp.status_code != 200:
            raise RetrievalUnavailable(f"单条 embedding 失败：HTTP {resp.status_code}")
        data = resp.json()
        vec = data["data"][0]["embedding"]
        if self._has_nan(vec):
            raise RagInternalError(f"单条 embedding 返回 NaN：{s[:80]}")
        return vec

    def _embed_batch(self, texts: list[str]) -> list[list[float]]:
        """单批次调用 Embedding API（同步，OpenAI /v1/embeddings 格式）

        当批量请求失败或返回 NaN 时，自动逐条回退重试。
        """
        # 截断超长文本 + 过滤空文本，防止 400 错误
        truncated, truncated_count, original_lengths = _truncate_texts(texts)

        results: list[list[float]] = []
        with metrics.timer(
            "embedding_batch", stage="embeddings", tags={"model": self.model, "mode": "sync"}
        ) as mt:
            _update_batch_metrics(mt, texts, original_lengths, truncated_count)
            try:
                resp = httpx.post(
                    f"{self.base_url}/embeddings",
                    headers=self._build_headers(),
                    json={"model": self.model, "input": truncated},
                    timeout=_embedding_timeout(),
                )
                resp.raise_for_status()
                data = resp.json()
                sorted_data = sorted(data["data"], key=lambda x: x["index"])
                mt.set("embeddings_count", len(sorted_data))
                results = [item["embedding"] for item in sorted_data]

                # 检查 NaN，逐条回退
                nan_indices = [i for i, v in enumerate(results) if self._has_nan(v)]
                if nan_indices:
                    logger.warning(
                        "NaN detected in %d/%d embeddings, retrying individually",
                        len(nan_indices),
                        len(results),
                    )
                    for i in nan_indices:
                        results[i] = self._embed_single(truncated[i])
            except Exception as e:
                logger.warning("Batch embedding failed: %s, falling back to single", e)
                results = [self._embed_single(t) for t in truncated]
                mt.set("embeddings_count", len(results))

        return results

    async def _aembed_single(
        self, text: str, client: httpx.AsyncClient | None = None
    ) -> list[float]:
        """单条文本 embedding（异步，用于批量失败时的逐条回退）"""
        if client is None:
            async with httpx.AsyncClient(
                timeout=_embedding_timeout(), limits=_embedding_limits()
            ) as scoped_client:
                return await self._aembed_single(text, client=scoped_client)
        s = str(text).strip() or " "
        resp = await client.post(
            f"{self.base_url}/embeddings",
            headers=self._build_headers(),
            json={"model": self.model, "input": [s[:MAX_TEXT_LENGTH]]},
        )
        if resp.status_code != 200:
            raise RetrievalUnavailable(f"异步单条 embedding 失败：HTTP {resp.status_code}")
        data = resp.json()
        vec = data["data"][0]["embedding"]
        if self._has_nan(vec):
            raise RagInternalError(f"异步单条 embedding 返回 NaN：{s[:80]}")
        return vec

    async def _aembed_batch(
        self, texts: list[str], client: httpx.AsyncClient | None = None
    ) -> list[list[float]]:
        """单批次调用 Embedding API（异步，OpenAI /v1/embeddings 格式）

        当批量请求失败或返回 NaN 时，自动逐条回退重试。
        """
        if client is None:
            async with httpx.AsyncClient(
                timeout=_embedding_timeout(), limits=_embedding_limits()
            ) as scoped_client:
                return await self._aembed_batch(texts, client=scoped_client)
        truncated, truncated_count, original_lengths = _truncate_texts(texts)

        results: list[list[float]] = []
        with metrics.timer(
            "embedding_batch", stage="embeddings", tags={"model": self.model, "mode": "async"}
        ) as mt:
            _update_batch_metrics(mt, texts, original_lengths, truncated_count)
            try:
                resp = await client.post(
                    f"{self.base_url}/embeddings",
                    headers=self._build_headers(),
                    json={"model": self.model, "input": truncated},
                )
                resp.raise_for_status()
                data = resp.json()
                sorted_data = sorted(data["data"], key=lambda x: x["index"])
                mt.set("embeddings_count", len(sorted_data))
                results = [item["embedding"] for item in sorted_data]

                # 检查 NaN，逐条回退
                nan_indices = [i for i, v in enumerate(results) if self._has_nan(v)]
                if nan_indices:
                    logger.warning(
                        "NaN detected in %d/%d async embeddings, retrying individually",
                        len(nan_indices),
                        len(results),
                    )
                    for i in nan_indices:
                        results[i] = await self._aembed_single(truncated[i], client=client)
            except Exception as e:
                logger.warning("Async batch embedding failed: %s, falling back to single", e)
                results = []
                for t in truncated:
                    results.append(await self._aembed_single(t, client=client))
                mt.set("embeddings_count", len(results))

        return results

    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        """分批 Embedding，每批 settings.EMBEDDING_BATCH_SIZE 条（同步，并发请求）"""
        if not texts:
            return []

        start = time.perf_counter()
        size = _batch_size()
        batches = [texts[i : i + size] for i in range(0, len(texts), size)]

        if len(batches) <= 1:
            all_embeddings = self._embed_batch(texts)
        else:
            results: dict[int, list] = {}
            with ThreadPoolExecutor(max_workers=min(len(batches), 4)) as pool:
                futures = {
                    pool.submit(self._embed_batch, batch): idx for idx, batch in enumerate(batches)
                }
                for future in as_completed(futures):
                    idx = futures[future]
                    results[idx] = future.result()
            all_embeddings = []
            for i in range(len(batches)):
                all_embeddings.extend(results.get(i, []))

        metrics.emit(
            event="embed_documents",
            stage="embeddings",
            duration_ms=round((time.perf_counter() - start) * 1000, 3),
            tags={"model": self.model, "mode": "sync"},
            values={
                "total_texts": len(texts),
                "total_batches": len(batches),
                "embedding_count": len(all_embeddings),
            },
        )

        return all_embeddings

    async def aembed_documents(self, texts: list[str]) -> list[list[float]]:
        """分批 Embedding，每批 settings.EMBEDDING_BATCH_SIZE 条（异步，并发请求）"""
        if not texts:
            return []

        start = time.perf_counter()
        size = _batch_size()
        batches = [texts[i : i + size] for i in range(0, len(texts), size)]

        async with httpx.AsyncClient(
            timeout=_embedding_timeout(), limits=_embedding_limits()
        ) as client:
            if len(batches) <= 1:
                all_embeddings = await self._aembed_batch(texts, client=client)
            else:
                tasks = [self._aembed_batch(batch, client=client) for batch in batches]
                batch_results = await asyncio.gather(*tasks)
                all_embeddings = []
                for result in batch_results:
                    all_embeddings.extend(result)

        metrics.emit(
            event="embed_documents",
            stage="embeddings",
            duration_ms=round((time.perf_counter() - start) * 1000, 3),
            tags={"model": self.model, "mode": "async"},
            values={
                "total_texts": len(texts),
                "total_batches": len(batches),
                "embedding_count": len(all_embeddings),
            },
        )

        return all_embeddings

    def _query_cache_key(self, text: str) -> tuple[str, str, str]:
        """模型/端点变化时缓存自然失效（key 含 base_url + model）。"""
        return (self.base_url, self.model, str(text))

    def embed_query(self, text: str) -> list[float]:
        key = self._query_cache_key(text)
        cached = _query_cache_get(key)
        if cached is not None:
            return list(cached)
        result = self.embed_documents([str(text)])[0]
        _query_cache_put(key, result)
        return list(result)

    async def aembed_query(self, text: str) -> list[float]:
        key = self._query_cache_key(text)
        cached = _query_cache_get(key)
        if cached is not None:
            return list(cached)
        result = (await self.aembed_documents([str(text)]))[0]
        _query_cache_put(key, result)
        return list(result)


class HashingEmbeddings(Embeddings):
    """确定性哈希 Embedding：无需 TEI 即可跑通整条检索链（测试专用）。

    **为什么需要它**：`vectorstore` / `semantic_cache` / `recall` 长期 0% 覆盖，
    根因是它们都依赖本地 TEI 服务（localhost:11435），CI 里起不来。本实现把
    embedding 变成纯本地计算，使这些模块第一次可被集成测试覆盖。

    **实现**：字符 bigram 哈希到固定维度 + L2 归一化。保留**词汇重叠**信号
    （共享 bigram 越多，余弦相似度越高），因此足以验证召回排序与缓存命中/未命中。

    **能力边界（重要）**：它没有真正的语义泛化能力 —— 同义不同词不会相似
    （"进程" 与 "process" 完全无关）。故**只用于测试，不得用于生产**。
    与 `core.llm.FakeToolModel` 同一模式，由 `settings.USE_FAKE_EMBEDDING` 启用。

    **确定性来自 hashlib 而非内置 `hash()`**：后者受 PYTHONHASHSEED 影响，
    同一文本在不同进程会得到不同向量 —— 写进 Chroma 的向量与下次查出来的对不上，
    表现为「刚写入就查不到」这种极难定位的假故障。
    """

    def __init__(self, dim: int = 1024) -> None:
        self.dim = dim

    @staticmethod
    def _bucket(token: str, dim: int) -> int:
        digest = hashlib.sha1(token.encode("utf-8")).digest()
        return int.from_bytes(digest[:4], "big") % dim

    def _vector(self, text: str) -> list[float]:
        # 去掉全部空白后做 bigram，避免空白差异影响相似度
        normalized = "".join(str(text).lower().split())
        if not normalized:
            # 空文本也必须给出**非零**向量：Chroma 的 cosine 距离对零向量无定义
            vec = [0.0] * self.dim
            vec[0] = 1.0
            return vec

        tokens = [normalized[i : i + 2] for i in range(len(normalized) - 1)]
        tokens.append(normalized)  # 整串参与，保证极短查询也有区分度

        vec = [0.0] * self.dim
        for token in tokens:
            vec[self._bucket(token, self.dim)] += 1.0

        norm = math.sqrt(sum(v * v for v in vec))
        return [v / norm for v in vec]

    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        return [self._vector(t) for t in texts]

    def embed_query(self, text: str) -> list[float]:
        return self._vector(text)

    async def aembed_documents(self, texts: list[str]) -> list[list[float]]:
        return self.embed_documents(texts)

    async def aembed_query(self, text: str) -> list[float]:
        return self._vector(text)


def get_embeddings() -> Embeddings:
    """返回 Embedding 模型（通过 OpenAI 兼容接口，支持本地 TEI / 远程 API）。

    `settings.USE_FAKE_EMBEDDING=true` 时返回本地确定性哈希实现，
    使检索链在无 TEI 环境下（CI / 单测）仍可运行。
    """
    if settings.USE_FAKE_EMBEDDING:
        return HashingEmbeddings(dim=settings.EMBEDDING_DIM)
    return OpenAICompatibleEmbeddings(
        api_key=_embedding_api_key(),
        base_url=settings.EMBEDDING_API_BASE,
        model=settings.EMBEDDING_MODEL,
    )
