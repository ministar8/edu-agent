"""Candidate Pool Recall：preferred 层 top-up（修复 A1：目标层进不了池）。

问题：融合后 legacy（无 kb_depth 旧讲义/真题）挤满 top-k，
L1/L2/L3 单独 `where kb_depth=…` 能命中，但进不了最终候选池。

策略（非权重）：
对 preferred_layers 各做一次定向召回，合并进 FusedEvidence，
保证目标层**至少进入候选池**，再由 layer ranking / Evidence Policy 决策。
"""

from __future__ import annotations

import logging
from collections.abc import Sequence

from langchain_core.documents import Document

from rag.retrieval.collections import EXAMS_COLLECTION, SUBJECT_COLLECTIONS
from rag.retrieval.evidence import FusedEvidence, TextEvidence
from rag.retrieval.topic_relevance import is_topic_relevant, topic_relevance_score

logger = logging.getLogger(__name__)


def _doc_to_evidence(doc: Document, score: float, collection: str) -> TextEvidence:
    meta = dict(getattr(doc, "metadata", None) or {})
    meta.setdefault("kb_depth", meta.get("kb_depth") or "")
    chunk_id = str(meta.get("chunk_id") or meta.get("section.chunk_id") or "")
    content = getattr(doc, "page_content", "") or ""
    return TextEvidence(
        evidence_id=f"topup_{collection}_{chunk_id or hash(content) % 10**8}",
        content=content,
        source=str(meta.get("source") or meta.get("source_file") or collection),
        score=float(score),
        collection=collection,
        origin="topup",
        chunk_id=chunk_id,
        section_path=str(meta.get("section_path") or meta.get("heading") or ""),
        knowledge_points=[],
        metadata=meta,
    )


def _evidence_key(ev: TextEvidence) -> str:
    """证据去重键：优先 `chunk_id`，缺失退回 `evidence_id`。"""
    return str((ev.metadata or {}).get("chunk_id") or ev.evidence_id)


def _existing_layer_pool(fused: FusedEvidence) -> set[str]:
    """候选池里已有的语义层（空串 = legacy 资产，不计入层）。"""
    return {
        str((e.metadata or {}).get("kb_depth") or "")
        for e in (fused.text_evidences or [])
        if str((e.metadata or {}).get("kb_depth") or "") in ("basic", "advanced", "exams")
    }


def _passes_topup_gate(
    query: str,
    ev: TextEvidence,
    score: float,
    rel: float,
    *,
    relax: bool,
) -> bool:
    """top-up 主题门：默认要求 topic_relevance ≥ 0.25。

    ``relax``（verify/explain 的 L3 层）额外接受「向量分高 + 主题分中等」的真题：
    这类查询是概括性的（如「进程状态与转换考过哪些真题」），题干词汇重叠天然低，
    但向量相似度仍高。只放宽单侧仍会拒绝双低项（错域），保留原门的作用。
    """
    if is_topic_relevant(query, ev.content, ev.metadata, min_score=0.25):
        return True
    return relax and rel >= 0.15 and score >= 0.5


async def _collect_topup_candidates(
    query: str,
    missing: list[str],
    existing_ids: set[str],
    *,
    per_layer: int,
    eligibility_where: dict | None,
    relax_layers: set[str] | None = None,
) -> list[TextEvidence]:
    """对每个缺口层逐集合定向召回，滤掉已存在/错域项，返回带 `topic_relevance` 的候选。"""
    relax = set(relax_layers or ())
    from infra.vectorstore import get_vector_store_manager
    from rag.retrieval.policy_filter import merge_where_filters

    mgr = get_vector_store_manager()
    candidates: list[TextEvidence] = []
    for layer in missing:
        # 层约束 + 资格约束（policy 真源）；layer_recall 不实现资格规则
        filt = merge_where_filters({"kb_depth": layer}, eligibility_where)
        # 集合身份来自唯一登记处；`exams` 集合补进循环以保持旧 5 元组的 L3 等价行为
        # （真题 chunk 只在 `exams` 集合里，L3 top-up 少了它就定向不可达）。
        for coll in (*SUBJECT_COLLECTIONS, EXAMS_COLLECTION):
            try:
                hits = await mgr.asimilarity_search_with_score(coll, query, per_layer, filter=filt)
            except Exception:
                logger.debug("layer topup %s/%s failed", layer, coll, exc_info=True)
                continue
            for doc, score in hits:
                ev = _doc_to_evidence(doc, score, coll)
                key = _evidence_key(ev)
                if key in existing_ids:
                    continue
                # ★ 主题门：错域 top-up 直接丢弃（哈夫曼≠CSMA）
                rel = topic_relevance_score(query, ev.content, ev.metadata)
                if not _passes_topup_gate(
                    query, ev, float(ev.score or 0.0), rel, relax=layer in relax
                ):
                    logger.debug(
                        "topup reject off-topic %s rel=%.2f %s",
                        key,
                        rel,
                        (ev.metadata or {}).get("section_id"),
                    )
                    continue
                existing_ids.add(key)
                ev.metadata = {
                    **(ev.metadata or {}),
                    "topic_relevance": round(rel, 3),
                }
                candidates.append(ev)
    return candidates


def _merge_topup_into_fused(
    fused: FusedEvidence,
    candidates: list[TextEvidence],
    missing: list[str],
    max_add: int,
) -> FusedEvidence:
    """按 (topic_relevance, score) 排序取前 max_add，追加进融合证据包。"""
    candidates.sort(
        key=lambda e: (float((e.metadata or {}).get("topic_relevance") or 0.0), e.score),
        reverse=True,
    )
    added = candidates[:max_add]

    out = fused.model_copy(deep=True)
    out.text_evidences = list(fused.text_evidences or []) + added
    return out


async def topup_preferred_layers(
    query: str,
    preferred_layers: Sequence[str],
    fused: FusedEvidence,
    *,
    per_layer: int = 2,
    max_add: int = 4,
    eligibility_where: dict | None = None,
    relax_layers: set[str] | None = None,
) -> FusedEvidence:
    """preferred 层缺口补齐（不是无条件灌池）。

    - 仅当候选池**缺少**某 preferred 层时 top-up 该层
    - 每层每集合最多 per_layer，总新增 ≤ max_add
    - 按 score 截断，避免无关 advanced 灌满 pack

    ★ **资格边界**：本函数只决定「从哪些层补」，**不重写 eligibility**。
      调用方必须把 `policy_filter.eligibility_where(policy)` 的结果传入
      `eligibility_where`（与主检索同一条 where），避免 top-up 绕过 doc_role 约束
      —— 例如 verify 禁 `exam_answer`，但 top-up 只按 `kb_depth=exams`
      会把 answer.md 拉进池，随后被 Evidence Policy 裁掉，形成空 L3。
    """
    preferred = list(preferred_layers or [])
    if not preferred:
        return fused

    missing = [ly for ly in preferred if ly not in _existing_layer_pool(fused)]
    if not missing:
        return fused

    existing_ids = {_evidence_key(e) for e in (fused.text_evidences or [])}
    candidates = await _collect_topup_candidates(
        query,
        missing,
        existing_ids,
        per_layer=per_layer,
        eligibility_where=eligibility_where,
        relax_layers=relax_layers,
    )
    if not candidates:
        return fused
    return _merge_topup_into_fused(fused, candidates, missing, max_add)
