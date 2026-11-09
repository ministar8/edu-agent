"""依赖健康探针：反映各外部依赖（Embedding / Reranker / ChromaDB / SQLite / LangSmith）的可用性。

设计要点（对齐参考项目）：
- **永远返回 200**，各依赖状态放在 body 中。该端点同时被 Docker healthcheck 使用，
  依赖不可用不应让容器被判定为不健康。
- 各探测**并发执行**并带短超时，避免拖慢健康检查。
- 判活口径偏保守：仅"网络不可达"或"服务端 5xx"记 down。若用户把 X 换成非 TEI 的
  OpenAI 兼容端点，`/health` 可能返回 404 —— 那说明服务可达，不应误报为故障。
"""

import asyncio
import logging
import socket
import sqlite3
import time
from pathlib import Path
from typing import Any

import httpx

from core.settings import settings

logger = logging.getLogger(__name__)

PROBE_TIMEOUT = 2.0
CHROMA_TCP_TIMEOUT = 0.25
SQLITE_PROBE_TIMEOUT = 0.5


def _elapsed_ms(started: float) -> float:
    return round((time.perf_counter() - started) * 1000, 1)


async def _probe_http(client: httpx.AsyncClient, url: str) -> dict[str, Any]:
    """GET 一个 URL 判活：网络错误或 5xx 记 down，其余（含 404/401）记 up。"""
    started = time.perf_counter()
    try:
        response = await client.get(url)
    except Exception as exc:
        return {"status": "down", "latency_ms": _elapsed_ms(started), "error": type(exc).__name__}
    if response.status_code >= 500:
        return {
            "status": "down",
            "latency_ms": _elapsed_ms(started),
            "error": f"HTTP {response.status_code}",
        }
    return {"status": "up", "latency_ms": _elapsed_ms(started)}


def _is_tcp_reachable(host: str, port: int) -> bool:
    try:
        with socket.create_connection((host, port), timeout=CHROMA_TCP_TIMEOUT):
            return True
    except OSError:
        return False


async def _probe_embedding(client: httpx.AsyncClient) -> dict[str, Any]:
    return await _probe_http(client, f"{settings.EMBEDDING_API_BASE}/health")


async def _probe_reranker(client: httpx.AsyncClient) -> dict[str, Any]:
    if not settings.RERANK_ENABLED:
        return {"status": "disabled"}
    return await _probe_http(client, f"{settings.RERANK_LOCAL_URL}/health")


async def _probe_chromadb() -> dict[str, Any]:
    """先探 Chroma server，不可达时退化为本地持久化目录检查。

    与 rag.common.vectorstore 选择客户端的方式保持一致（server 优先，否则用本地目录）。
    """
    started = time.perf_counter()
    target = f"{settings.CHROMA_HOST}:{settings.CHROMA_PORT}"
    if _is_tcp_reachable(settings.CHROMA_HOST, settings.CHROMA_PORT):
        return {
            "status": "up",
            "latency_ms": _elapsed_ms(started),
            "mode": "http",
            "target": target,
        }

    persist_dir = Path(settings.CHROMA_PERSIST_DIR)
    if persist_dir.exists():
        return {
            "status": "up",
            "latency_ms": _elapsed_ms(started),
            "mode": "persistent",
            "target": str(persist_dir),
        }
    return {
        "status": "down",
        "latency_ms": _elapsed_ms(started),
        "mode": "persistent",
        "target": str(persist_dir),
        "error": "持久化目录不存在",
    }


def _sqlite_targets() -> dict[str, Path]:
    """三个库各管一摊：账号 / 会话 / 长期记忆。"""
    # 惰性导入：health 模块本身不该在 import 期拉起 SQLAlchemy engine
    from db.session import DB_PATH

    return {
        "users": DB_PATH,
        "checkpoints": Path(settings.SQLITE_DB_PATH),
        "store": Path(settings.SQLITE_STORE_PATH),
    }


def _check_sqlite_file(path: Path) -> dict[str, Any]:
    """只读探测单个库：能打开且能读到 schema 即 up。

    刻意不写库（``mode=ro``）：探针可能被 healthcheck 高频调用，写操作会加写锁、
    在 WAL 下还产生 checkpoint 开销。代价是检测不到「磁盘满」——那类故障
    由写入路径的异常日志兜底。
    """
    started = time.perf_counter()
    if not path.exists():
        return {"status": "down", "latency_ms": _elapsed_ms(started), "error": "文件不存在"}
    try:
        conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=SQLITE_PROBE_TIMEOUT)
        try:
            conn.execute("SELECT count(*) FROM sqlite_master").fetchone()
        finally:
            conn.close()
    except sqlite3.Error as exc:
        return {
            "status": "down",
            "latency_ms": _elapsed_ms(started),
            "error": f"{type(exc).__name__}: {exc}",
        }
    return {"status": "up", "latency_ms": _elapsed_ms(started)}


async def _probe_sqlite() -> dict[str, Any]:
    """并发探测三个库；任一 down 则整体 down，明细放 databases 便于定位。"""
    started = time.perf_counter()
    targets = _sqlite_targets()
    names = list(targets)
    results = await asyncio.gather(
        *(asyncio.to_thread(_check_sqlite_file, targets[name]) for name in names)
    )
    databases = dict(zip(names, results, strict=True))
    degraded = [name for name, info in databases.items() if info["status"] == "down"]
    return {
        "status": "down" if degraded else "up",
        "latency_ms": _elapsed_ms(started),
        "databases": databases,
    }


def _query_failure_snapshot() -> dict[str, Any]:
    """进程内检索查询失败的累计快照（只读，不构造向量库客户端）。

    ★ 只报告、不参与 `status` 判定：一次瞬时故障会让计数长期 >0，
    但 `/health` 的 status 语义仍是「依赖当前是否可用」。
    """
    try:
        from infra import vectorstore as vs

        manager = vs._vector_store_manager
        if manager is None:
            return {"total": 0, "recent": []}
        failures = manager.query_failures
        return {"total": len(failures), "recent": failures[-5:]}
    except Exception as exc:  # 健康检查不允许抛
        return {"total": None, "recent": [], "error": type(exc).__name__}


def _probe_langsmith() -> dict[str, Any]:
    """只报告配置状态，不发网络请求（避免为健康检查产生额外配额与延迟）。"""
    if not settings.LANGCHAIN_TRACING_V2:
        return {"status": "disabled"}
    if not settings.LANGCHAIN_API_KEY:
        return {"status": "misconfigured", "error": "缺少 LANGCHAIN_API_KEY"}
    return {"status": "enabled", "project": settings.LANGCHAIN_PROJECT}


async def collect_health() -> dict[str, Any]:
    """并发探测所有依赖，返回整体状态与逐项明细。"""
    async with httpx.AsyncClient(timeout=PROBE_TIMEOUT) as client:
        embedding, reranker, chromadb, sqlite = await asyncio.gather(
            _probe_embedding(client),
            _probe_reranker(client),
            _probe_chromadb(),
            _probe_sqlite(),
        )

    dependencies: dict[str, dict[str, Any]] = {
        "embedding": embedding,
        "reranker": reranker,
        "chromadb": chromadb,
        "sqlite": sqlite,
        "langsmith": _probe_langsmith(),
    }

    degraded = [name for name, info in dependencies.items() if info["status"] == "down"]
    if degraded:
        logger.warning("健康检查降级，依赖不可用: %s", ", ".join(degraded))

    return {
        "status": "degraded" if degraded else "ok",
        "degraded": degraded,
        "dependencies": dependencies,
        "query_failures": _query_failure_snapshot(),
    }
