"""候选追踪引擎：定位「正确 chunk 在哪一层从候选池中消失」。

为什么需要它
------------
`stage_trace` 记录的是**阶段之间的接口**（入参/返回值是否与基线一致），
`retrieval_gate` 记录的是**学科级聚合指标**。两者都回答不了这个问题：
**某个具体的正确 chunk，是在哪一层被筛掉的？**

本模块把它变成**枚举**（`dropped_by`），而不是靠推断。之所以必须枚举：
`_stage_rerank` 内部有两道独立的漏斗（`rerank()` 的 `top_n` 截断、
`_apply_rerank_threshold` 的相对阈值），只看最终结果**无法区分**是哪一个，
而两者的修法完全不同 —— 放宽阈值救不回被 `top_n` 截掉的文档。

链路（每一层都可能吃掉候选）
--------------------------
```
召回池 ──dedup_same_section──► 同section去重
       ──score >= 有效阈值───► RRF 阈值过滤
       ──rerank() 只返回 top_n─► 重排截断     ★ 明细看不到这一层
       ──_apply_rerank_threshold(min_keep)─► 相对阈值
       ──sentence_window_expand / merge_window_into_anchors─► 最终证据
```

实现方式：在 `rag.retrieval.retriever` 上**临时替换**这几个阶段名来记录快照
（与 `stage_trace` 同一手法），不改一行源码。

★ 本模块只含**引擎**（快照抓取 + 归因），两个消费方：
- 诊断工具 ``evaluation.diagnostics.candidate_trace``（CLI + 报告）；
- 门禁 ``evaluation.gates.probe_gate``（把它变成带基线的可判定回归门禁）。
把引擎抽到中立位置，是为**断开 ``gates ↔ diagnostics`` 的循环依赖** —— 两个消费方
都从此处 import，彼此不再互相依赖。
"""

from __future__ import annotations

import inspect
import json
import logging
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from langchain_core.documents import Document

logger = logging.getLogger(__name__)


DEFAULT_PROBE_PATH = "evals/datasets/golden/retrieval_probes.jsonl"

# 正确 chunk 的「消失点」枚举。**必须封闭** —— 自由文本会让归因退化成猜。
DROP_REASONS: tuple[str, ...] = (
    "not_recalled",  # 从未进入召回池
    "section_dedup",  # 被同 section 去重（max_per_section）挤掉
    "rrf_threshold",  # RRF 融合分低于有效阈值
    "rerank_topn",  # 被 rerank() 的 top_n 截断（★ 明细观测不到的一层）
    "rel_threshold",  # 被 _apply_rerank_threshold 的相对阈值筛掉
    "window_expand",  # 在窗口展开 / 合并阶段消失
    "survived",  # 活到最终证据
)

# (快照键, 中文名, rag.retrieval.retriever 上的属性名)
_STAGES: tuple[tuple[str, str, str], ...] = (
    ("recall", "召回池", "_stage_recall_and_merge"),
    ("section_dedup", "同section去重后", "dedup_same_section"),
    ("rrf_threshold", "RRF阈值过滤后", "_stage_dedup_and_threshold"),
    ("rerank_topn", "重排top_n截断后", "rerank"),
    ("rel_threshold", "相对阈值过滤后", "_apply_rerank_threshold"),
    ("final", "最终证据", "_stage_expand_windows"),
)

# 消失点 → 归因：键是「最后一个还能看到它的阶段」
_LOSS_BY_LAST_SEEN: dict[str, str] = {
    "recall": "section_dedup",
    "section_dedup": "rrf_threshold",
    "rrf_threshold": "rerank_topn",
    "rerank_topn": "rel_threshold",
    "rel_threshold": "window_expand",
}


# ── 数据模型 ──────────────────────────────────────────


@dataclass(frozen=True)
class Probe:
    """一条探针：查询 + 正确 chunk 的定位方式。"""

    id: int
    query: str
    expect_source: str
    expect_section: str
    note: str = ""

    def matches(self, doc: Document) -> bool:
        meta = doc.metadata or {}
        source = str(meta.get("source_file") or meta.get("source") or "")
        section = str(meta.get("section.path") or meta.get("heading_path") or "")
        return self.expect_source in source and self.expect_section in section

    @property
    def target(self) -> str:
        return f"{self.expect_source} :: {self.expect_section}"


@dataclass
class StageSnapshot:
    key: str
    label: str
    count: int
    rank: int | None  # 目标在快照中的 1-based 排名；None = 不在
    top: list[str] = field(default_factory=list)
    # ★ 细粒度快照（2026-11-09）：top-10 的 chunk 级明细（含分数）。
    #   只有 `top` 字符串时，目标被挤掉后无法回答「被谁挤掉、差多少分」。
    top_detail: list[dict[str, Any]] = field(default_factory=list)
    # 目标在该阶段的原始分数（None = 不在该阶段，或该阶段没有分数）
    target_score: float | None = None


@dataclass
class TraceResult:
    probe: Probe
    stages: list[StageSnapshot]
    dropped_by: str
    plan: dict[str, Any] = field(default_factory=dict)
    rerank_note: str = ""
    # ★ 重排是否**真的打了分**（rerank_score 写入证据）。False = 重排阶段被调用
    #   但没打分（TEI 不可达 / 结果为空 / RERANK_ENABLED 被绕开）—— 此时 `dropped_by`
    #   仍可能和基线一致（截断照样发生，只是按 RRF 原序），是门禁最危险的假绿来源。
    rerank_scored: bool = True

    def as_dict(self) -> dict[str, Any]:
        return {
            "id": self.probe.id,
            "query": self.probe.query,
            "target": self.probe.target,
            "dropped_by": self.dropped_by,
            "plan": self.plan,
            "rerank_note": self.rerank_note,
            "stages": [
                {
                    "key": s.key,
                    "label": s.label,
                    "count": s.count,
                    "rank": s.rank,
                    "target_score": s.target_score,
                    "top": s.top,
                    "top_detail": s.top_detail,
                }
                for s in self.stages
            ],
        }


def load_probes(path: str | Path = DEFAULT_PROBE_PATH, limit: int | None = None) -> list[Probe]:
    """读 probe 表（jsonl，`#` 开头为注释）。"""
    filepath = Path(path)
    if not filepath.exists():
        raise FileNotFoundError(f"probe 表不存在: {filepath}")
    probes: list[Probe] = []
    for line_no, line in enumerate(filepath.read_text(encoding="utf-8").splitlines(), 1):
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        try:
            raw = json.loads(line)
        except json.JSONDecodeError:
            logger.warning("probe 表第 %d 行解析失败，跳过", line_no)
            continue
        probes.append(
            Probe(
                id=int(raw["id"]),
                query=str(raw["query"]),
                expect_source=str(raw["expect_source"]),
                expect_section=str(raw["expect_section"]),
                note=str(raw.get("note") or ""),
            )
        )
        if limit and len(probes) >= limit:
            break
    return probes


# ── 快照抓取 ──────────────────────────────────────────


def _doc_score(doc: Document) -> float | None:
    """从 metadata 取该阶段可用的分数（rerank 优先，其次通用 score）。"""
    meta = doc.metadata or {}
    for key in ("rerank_score", "score", "rrf_score", "similarity"):
        value = meta.get(key)
        if value is None:
            continue
        try:
            return float(value)
        except (TypeError, ValueError):
            continue
    return None


def _extract(key: str, out: Any) -> list[tuple[Document, float | None]]:
    """把各阶段的返回值统一成 ``list[(Document, score)]``。

    ★ 保留 score（2026-11-09）：此前只取 Document，快照无法比较
    「目标与竞争者的分差」，也判断不了阈值边界。
    """
    if key in ("recall", "section_dedup"):
        # list[tuple[Document, float]]
        return [(doc, float(score)) for doc, score in out]
    if key == "rrf_threshold":
        # (filtered, len(deduped), len(filtered))
        return [(doc, _doc_score(doc)) for doc in out[0]]
    if key == "final":
        # _WindowOutcome(docs=..., elapsed_ms=...)
        return [(doc, _doc_score(doc)) for doc in out.docs]
    return [(doc, _doc_score(doc)) for doc in out]


class _StagePatcher:
    """在 `rag.retrieval.pipeline._stages` 上临时替换阶段名，把每次调用的输出记进 `events`。

    ★ **必须按「所属阶段」限定抓取范围**，不能全局抓：
    `dedup_same_section` 在**分解路径的每个子查询分支**里都会被调用一次
    （`_stage_recall_and_merge._branch_search`），`rerank` 在 **HyDE 兜底**里也会被调用。
    若不加限定，快照会取到分支级的那次调用 —— 实测表现为
    「召回池 19 条 → 同section去重后 63 条」这种**条数反而变多**的反常。
    故用两个开关把内部漏斗限定在各自的外层阶段内。
    """

    def __init__(self, module: Any) -> None:
        self._R = module
        self.events: list[tuple[str, Any]] = []
        self.plan_box: dict[str, Any] = {}
        self._originals: dict[str, Any] = {}
        self._flags = {"in_dedup_stage": False, "in_rerank_stage": False}

    def wrap_stage(
        self,
        attr: str,
        on_enter: Callable[[], None],
        on_exit: Callable[[], None],
        record_key: str | None,
    ) -> None:
        """包裹一个阶段函数：进出时调 on_enter/on_exit，可选记录其返回值。"""
        original = getattr(self._R, attr, None)
        if original is None:
            logger.warning("阶段函数不存在，跳过追踪: rag.retrieval.retriever.%s", attr)
            return
        self._originals[attr] = original
        events = self.events

        async def wrapper(*args, **kwargs) -> Any:
            on_enter()
            try:
                out = await original(*args, **kwargs)
            finally:
                on_exit()
            if record_key is not None:
                events.append((record_key, _extract(record_key, out)))
            return out

        setattr(self._R, attr, wrapper)

    def wrap_inner(self, attr: str, flag: str, record_key: str) -> None:
        """包裹一个「内层漏斗」函数：仅当所属外层阶段正在进行时记录其返回值。"""
        original = getattr(self._R, attr, None)
        if original is None:
            return
        self._originals[attr] = original
        events, flags = self.events, self._flags

        if inspect.iscoroutinefunction(original):

            async def wrapper(*args, **kwargs) -> Any:
                out = await original(*args, **kwargs)
                if flags[flag]:
                    events.append((record_key, _extract(record_key, out)))
                return out

        else:

            def wrapper(*args, **kwargs) -> Any:
                out = original(*args, **kwargs)
                if flags[flag]:
                    events.append((record_key, _extract(record_key, out)))
                return out

        setattr(self._R, attr, wrapper)

    def wrap_plan(self) -> None:
        """包裹计划阶段：只为拿到 effective_threshold / k / use_rerank 供报告解释。"""
        plan_attr = "_stage_resolve_plan"
        orig_plan = getattr(self._R, plan_attr, None)
        if orig_plan is None:
            return
        self._originals[plan_attr] = orig_plan
        plan_box = self.plan_box

        def plan_wrapper(*args, **kwargs) -> Any:
            out = orig_plan(*args, **kwargs)
            plan_box.update(
                {
                    "effective_threshold": round(float(out.effective_threshold), 4),
                    "k": int(out.k),
                    "coarse_k": int(out.coarse_k),
                    "use_rerank": bool(out.use_rerank),
                    "depth": str(out.depth.depth),
                    "retrieval_layer": str(out.retrieval_layer),
                }
            )
            return out

        setattr(self._R, plan_attr, plan_wrapper)

    def apply_default_wraps(self) -> None:
        """按固定顺序安装全部包裹（顺序是行为的一部分）。"""
        flags = self._flags
        self.wrap_plan()
        self.wrap_stage("_stage_recall_and_merge", lambda: None, lambda: None, "recall")
        self.wrap_stage(
            "_stage_dedup_and_threshold",
            lambda: flags.__setitem__("in_dedup_stage", True),
            lambda: flags.__setitem__("in_dedup_stage", False),
            "rrf_threshold",
        )
        self.wrap_stage(
            "_stage_rerank",
            lambda: flags.__setitem__("in_rerank_stage", True),
            lambda: flags.__setitem__("in_rerank_stage", False),
            None,
        )
        self.wrap_stage("_stage_expand_windows", lambda: None, lambda: None, "final")
        self.wrap_inner("dedup_same_section", "in_dedup_stage", "section_dedup")
        self.wrap_inner("rerank", "in_rerank_stage", "rerank_topn")
        self.wrap_inner("_apply_rerank_threshold", "in_rerank_stage", "rel_threshold")

    def restore(self) -> None:
        """还原全部被替换的属性。"""
        for attr, original in self._originals.items():
            setattr(self._R, attr, original)


@contextmanager
def _capture() -> Iterator[tuple[list[tuple[str, Any]], dict[str, Any]]]:
    """在上下文内替换阶段函数，把每次调用的输出记进列表；yield `(events, plan_box)`。

    补丁打在 `rag.retrieval.pipeline._stages` 上（编排层经该模块命名空间调用阶段函数；
    打在 pipeline 包顶层是静默无效的）。实现见 `_StagePatcher`。
    """
    import rag.retrieval.pipeline._stages as R

    patcher = _StagePatcher(R)
    patcher.apply_default_wraps()
    try:
        yield patcher.events, patcher.plan_box
    finally:
        patcher.restore()


def _rank(pairs: list[tuple[Document, float | None]], probe: Probe) -> int | None:
    for index, (doc, _score) in enumerate(pairs, 1):
        if probe.matches(doc):
            return index
    return None


def _target_score(pairs: list[tuple[Document, float | None]], probe: Probe) -> float | None:
    """目标在该阶段的原始分数；不在该阶段或无分数时返回 None。"""
    for doc, score in pairs:
        if probe.matches(doc):
            return None if score is None else round(float(score), 4)
    return None


def _section_of(doc: Document, width: int = 46) -> str:
    meta = doc.metadata or {}
    section = str(meta.get("section.path") or "")
    section = section.rsplit(">", 1)[-1].strip() if ">" in section else section
    return section[:width]


def _summarize(doc: Document, score: float | None = None, width: int = 46) -> str:
    meta = doc.metadata or {}
    source = str(meta.get("source_file") or meta.get("source") or "?")
    value = score if score is not None else _doc_score(doc)
    prefix = f"{float(value):.4f}  " if value is not None else "        "
    return f"{prefix}{source} :: {_section_of(doc, width)}"


def _detail(rank: int, doc: Document, score: float | None) -> dict[str, Any]:
    """单条候选的细粒度明细（供「谁挤掉了目标」分析）。"""
    meta = doc.metadata or {}
    return {
        "rank": rank,
        "chunk_id": str(meta.get("chunk_id") or ""),
        "source": str(meta.get("source_file") or meta.get("source") or ""),
        "section": _section_of(doc),
        "score": None if score is None else round(float(score), 4),
    }


def _resolve_drop_reason(stages: list[StageSnapshot]) -> str:
    last_seen: str | None = None
    for snap in stages:
        if snap.rank is not None:
            last_seen = snap.key
        elif last_seen is not None:
            return _LOSS_BY_LAST_SEEN.get(last_seen, "window_expand")
    if last_seen is None:
        return "not_recalled"
    return "survived" if stages and stages[-1].key == last_seen else "window_expand"


async def trace_probe(probe: Probe, *, k: int = 5, use_rerank: bool = True) -> TraceResult:
    """跑一条 probe，返回逐层快照与归因。"""
    import rag.retrieval.retriever as R

    with _capture() as (events, plan_box):
        await R.aretrieve_documents(probe.query, k=k, use_rerank=use_rerank)

    # 同一阶段可能被调用多次（HyDE 会再走一遍召回与重排）——取**首次**，
    # 因为主链路的顺序就是首次出现的那一轮。
    first: dict[str, list[tuple[Document, float | None]]] = {}
    for key, pairs in events:
        first.setdefault(key, pairs)

    stages: list[StageSnapshot] = []
    for key, label, _attr in _STAGES:
        pairs = first.get(key)
        if pairs is None:
            continue
        stages.append(
            StageSnapshot(
                key=key,
                label=label,
                count=len(pairs),
                rank=_rank(pairs, probe),
                top=[_summarize(d, s) for d, s in pairs[:3]],
                # top-10 明细：目标被挤掉时，前 10 条就是「谁挤掉了它」
                top_detail=[_detail(i, d, s) for i, (d, s) in enumerate(pairs[:10], 1)],
                target_score=_target_score(pairs, probe),
            )
        )

    rerank_scored = True
    note = ""
    if sum(1 for key, _ in events if key == "recall") > 1:
        note = "召回被调用多次（HyDE 触发），快照取首轮；结论可能不完整"
    elif first.get("rerank_topn") and not any(
        (d.metadata or {}).get("rerank_score") for d, _s in first["rerank_topn"]
    ):
        rerank_scored = False
        note = (
            "重排阶段被调用但**没有真正打分**（RERANK_ENABLED=false 时 rerank() 提前返回）"
            " —— 用 --rerank 重跑才能看到重排漏斗"
        )

    return TraceResult(
        probe=probe,
        stages=stages,
        dropped_by=_resolve_drop_reason(stages),
        plan=plan_box,
        rerank_note=note,
        rerank_scored=rerank_scored,
    )
