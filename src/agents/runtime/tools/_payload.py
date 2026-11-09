"""检索结果的对外载荷：证据映射、降级注记、错误分级。

从 ``tools.py`` 拆出。本模块只做「检索链内部结构 → 对外契约」的纯映射，
不触碰 SSE、不发起检索，因此可以脱离图上下文单独测试。
"""

from __future__ import annotations

import logging
from typing import Any

from infra.errors import RetrievalUnavailable, classify_retrieval_error
from rag.retrieval.evidence import FusedEvidence
from rag.retrieval.verifier import VerificationResult
from schema.evidence import EvidenceDoc, RetrievalResult, excerpt

logger = logging.getLogger(__name__)

# 工具失败文案统一用「动作失败：原因」全角冒号，便于模型与日志对齐
_ERR_RETRIEVE = "检索失败"


def _evidence_docs(fused: FusedEvidence) -> list[EvidenceDoc]:
    """把 FusedEvidence 的文本证据映射成对外 `EvidenceDoc` 列表。"""
    return [
        EvidenceDoc(
            evidence_id=ev.evidence_id,
            source=ev.source,
            section_path=ev.section_path,
            # 学科中文名由 EvidenceDoc 的 validator 按 subject 自动补
            subject=str(ev.metadata.get("subject") or ""),
            chunk_id=ev.chunk_id,
            origin=ev.origin,
            score=ev.score,
            rerank_score=ev.rerank_score,
            knowledge_points=list(ev.knowledge_points),
            excerpt=excerpt(ev.content),
        )
        for ev in fused.text_evidences
    ]


def _degraded_note(layer_pack: dict) -> str:
    """legacy 池策略结果显式告知，避免模型误判「库里没有」或不知 fallback 来源。"""
    if not layer_pack:
        return ""

    def safe_int(key: str) -> int:
        # `or 0` 守卫 None / 缺失键，保持与原默认值一致
        return int(layer_pack.get(key) or 0)

    dropped = safe_int("dropped_legacy")
    used_fb = safe_int("used_fallback")
    n_pack = safe_int("n_pack")
    keep_n = safe_int("keep")
    if layer_pack.get("degraded"):
        if dropped:
            return (
                f"证据包降级：已按策略剔除 legacy {dropped} 条，"
                f"主池候选不足（保留 {n_pack}/{keep_n}）"
            )
        return f"证据包降级：候选不足（保留 {n_pack}/{keep_n}）"
    if used_fb:
        return f"主池候选不足，已从 fallback 池补入 legacy {used_fb} 条（保留 {n_pack}/{keep_n}）"
    return ""


def build_retrieval_result(
    *,
    query: str,
    fused: FusedEvidence,
    verification: VerificationResult | None,
) -> RetrievalResult:
    """把检索链内部的 FusedEvidence 映射为对外契约。"""
    docs = _evidence_docs(fused)
    sources = [str(s) for s in (fused.sources or [])]
    verdict = str(verification.verdict.value) if verification else ""
    reasons = [str(r) for r in (verification.reasons if verification else [])]

    # legacy 池策略结果显式告知，避免模型误判「库里没有」或不知 fallback 来源
    degraded_note = _degraded_note((fused.metadata or {}).get("layer_pack") or {})

    if not fused.final_context.strip():
        context = "知识库中未找到相关内容。"
        if degraded_note:
            context += f"\n\n{degraded_note}"
        return RetrievalResult(
            status="empty",
            query=query,
            context=context,
            sources=sources,
            docs=docs,
            verification=verdict,
            verification_reasons=reasons,
        )

    context = fused.final_context
    if sources:
        context += f"\n\n来源: {', '.join(sources[:5])}"
    if verification and verification.verdict.value != "pass" and reasons:
        context += f"\n\n证据质量: {verdict}; {'; '.join(reasons[:2])}"
    if degraded_note:
        context += f"\n\n{degraded_note}"

    return RetrievalResult(
        status="ok",
        query=query,
        context=context,
        sources=sources,
        docs=docs,
        verification=verdict,
        verification_reasons=reasons,
    )


def retrieval_error_payload(query: str, exc: BaseException) -> dict[str, Any]:
    """把检索异常映射为对外载荷，**按类别**决定日志级别与文案。

    这是「三类失败被抹平成同一类」的修复点：
    在此之前一律 `logger.error` + `检索失败：{e}`，于是日志里的 ERROR
    既可能是 TEI 抖了一下，也可能是真代码缺陷，值班的人无从判断。

    - `RetrievalUnavailable` → WARNING（**不触发告警**）+ 可重试文案
    - 其余 → ERROR + 完整堆栈（**必须有人看**）

    两种情况的 `status` 仍是 `"error"`（对外契约不变），但 `error_kind`
    让程序可以区分 —— 空结果则走 `status="empty"` 的正常路径，不经此处。
    """
    err = classify_retrieval_error(exc)
    if isinstance(err, RetrievalUnavailable):
        logger.warning("检索依赖不可用（可重试）：%s", err, exc_info=True)
        kind = "unavailable"
        context = f"{_ERR_RETRIEVE}：知识库服务暂时不可用，请稍后重试"
    else:
        logger.exception("检索内部错误（需排查）：%s", err)
        kind = "internal"
        context = f"{_ERR_RETRIEVE}：{err}"

    return RetrievalResult(
        status="error",
        query=query,
        context=context,
        error=str(err),
        error_kind=kind,
    ).as_tool_payload()
