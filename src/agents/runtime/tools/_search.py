"""检索编排与检索类工具工厂。

统一封装「检索 → Evidence Policy → 对外载荷」，并把 SSE 回调注入进去。
策略解析与安全裁剪在 `rag.retrieval.api.retrieve_for_task`；本模块只负责
异常分级、回调注入与载荷映射。
"""

from __future__ import annotations

import logging
import time
from typing import Any

from langchain_core.tools import tool

from agents.runtime.tools._payload import build_retrieval_result, retrieval_error_payload
from agents.runtime.tools._sinks import docs_sink, stage_sink
from rag.retrieval.api import retrieve_for_task
from rag.retrieval.query_classifier import TEXT_ONLY_DEPTH, RetrievalDepth
from schema.evidence import RetrievalResult

logger = logging.getLogger(__name__)

# 检索工具共用契约说明（拼进各工具 docstring，供模型理解返回值）
_EVIDENCE_PAYLOAD_NOTE = (
    "\n返回 JSON：优先读 `context` 作答；`docs` 含来源/chunk/分数供引用；"
    "`status=empty` 表示知识库无相关内容，`status=error` 表示检索失败"
    " —— 两者都不得编造内容。"
)


def resolve_context_mode(context_mode: str | None) -> str | None:
    """未显式传入时，从多轮上下文（LangGraph / Store / ContextVar）取。"""
    if context_mode is not None:
        return context_mode
    try:
        from agents.orchestration.task_context import get_context_mode

        return get_context_mode()
    except Exception:
        return None


def _record_retrieval_snapshot(
    result: RetrievalResult,
    *,
    task_mode: str | None,
    duration_ms: float,
) -> None:
    """线上检索埋点：把一次工具调用的检索结局写入 ``rag_metrics.jsonl``。

    只写轻量摘要（不含正文），供「用户回答记录 → 检索归因」按 ``thread_id`` 关联。
    埋点失败一律吞掉 —— 诊断不得影响问答主流程。
    """
    try:
        from infra.metrics import metrics
        from memory.remember import thread_id_from_config

        top = result.docs[0] if result.docs else None
        kp_ids: list[str] = []
        for doc in result.docs:
            kp_ids.extend(doc.knowledge_points or [])
        metrics.emit(
            event="retrieval_snapshot",
            stage="retrieval",
            status=result.status,
            duration_ms=round(duration_ms, 3),
            tags={
                "thread_id": thread_id_from_config(None),
                "task_mode": task_mode or "",
                "query": (result.query or "")[:120],
                "top1_source": (top.source if top else "")[:120],
                "top1_section": (top.section_path if top else "")[:120],
                "verification": result.verification,
            },
            values={
                "evidence_count": len(result.docs),
                "top1_score": round(float(top.score), 4) if top else None,
                "kp_ids": sorted(set(kp_ids)),
                "source_count": len(result.sources),
            },
        )
    except Exception:  # noqa: BLE001
        logger.debug("retrieval snapshot 写入失败", exc_info=True)


async def retrieve_payload(
    query: str,
    *,
    depth: RetrievalDepth | None = None,
    k: int = 5,
    task_mode: str | None = None,
    agent_prior: str = "",
    context_mode: str | None = None,
) -> dict[str, Any]:
    """统一的「检索 → Evidence Policy → 对外载荷」封装。

    catch-all 只允许出现在这类**最外层边界**（见 §2.2 规范 2），
    且必须分级处理 —— 具体分级见 `retrieval_error_payload`。

    工具一般传 `agent_prior` 而不是硬绑 task_mode，让 query 信号可覆盖。
    """
    # 多轮上下文（LangGraph / Store / ContextVar）
    context_mode = resolve_context_mode(context_mode)
    started = time.perf_counter()

    try:
        bundle = await retrieve_for_task(
            query,
            task_mode=task_mode,  # type: ignore[arg-type]
            depth=depth,
            k=k,
            context_mode=context_mode,  # type: ignore[arg-type]
            agent_prior=agent_prior,
            on_stage=stage_sink(),
        )
    except Exception as e:
        return retrieval_error_payload(query, e)

    result = build_retrieval_result(query=query, fused=bundle.pack, verification=bundle.verdict)
    _record_retrieval_snapshot(
        result,
        task_mode=task_mode,
        duration_ms=(time.perf_counter() - started) * 1000,
    )
    # 引用溯源：把来源文档下发到前端（拿不到 stream writer 时是 no-op）
    emit_docs = docs_sink()
    if emit_docs is not None:
        emit_docs(result)
    return result.as_tool_payload()


def make_search_tool(
    name: str,
    doc: str,
    *,
    depth: RetrievalDepth | None = None,
    agent_prior: str = "",
    task_mode: str | None = None,
) -> Any:
    """生成检索类 @tool（同一 `retrieve_payload` 封装）。

    `agent_prior`：专家默认倾向（knowledge→learn, question→practice, grading→grade），
    真正 mode 仍由 Classifier 按 query/context 修正。
    """
    full_doc = doc + _EVIDENCE_PAYLOAD_NOTE

    async def _search(query: str) -> dict[str, Any]:
        return await retrieve_payload(
            query,
            depth=depth,
            task_mode=task_mode,
            agent_prior=agent_prior,
        )

    # 先写 __doc__ 再包 @tool，否则 description 在装饰时已被捕获
    _search.__doc__ = full_doc
    _search.__name__ = f"a{name}"
    return tool(name)(_search)


aknowledge_search = make_search_tool(
    "knowledge_search",
    "知识库综合检索（多路召回+BM25+Reranker）。适合大多数概念讲解与原理理解问题。",
    agent_prior="learn",
)
atext_search = make_search_tool(
    "text_search",
    "纯教材文本检索（更快的浅层检索）。适合快速查询概念定义、原理说明。",
    depth=TEXT_ONLY_DEPTH,
    agent_prior="learn",
)
asearch_standard_answer = make_search_tool(
    "search_standard_answer",
    "检索教材知识库中的标准答案与评分依据。批改学生答案时使用。",
    agent_prior="grade",
)
asearch_question_templates = make_search_tool(
    "search_question_templates",
    "检索题库与教材中与知识点相关的题目模板、例题与知识依据。出题时使用。",
    agent_prior="practice",
)
