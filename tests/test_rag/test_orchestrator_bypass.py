"""编排层的旁路送达：``_deliver_bypass_state``。

它从 ``aretrieve_documents`` 的 ``finally`` 里抽出，承担一个容易漏的语义：
**空结果包与异常路径都没有 doc 可挂状态**，``rerank_status`` 和已解析计划
必须靠调用方传入的可变对象带回去。只在成功分支写 = 这些事实被整包丢弃。
"""

from __future__ import annotations

from rag.retrieval.pipeline._internals import _PlanSink, _RunState
from rag.retrieval.pipeline._orchestrator import _deliver_bypass_state


def _state() -> _RunState:
    state = _RunState(
        depth=None, k=8, use_rerank=True, effective_threshold=0.35, coarse_k=24, cat=None
    )
    state.retrieval_layer = "advanced"
    state.route_type = "hybrid"
    state.sub_queries = ["子查询 A", "子查询 B"]
    state.decomposed = True
    state.rerank_status = "degraded"
    return state


def test_delivers_rerank_status_and_plan() -> None:
    state = _state()
    rerank_out: dict[str, str] = {}
    plan_out = _PlanSink()

    _deliver_bypass_state(state, {"decompose_ms": 12.5}, rerank_out, plan_out)

    assert rerank_out["rerank_status"] == "degraded"
    assert plan_out.k == 8
    assert plan_out.coarse_k == 24
    assert plan_out.effective_threshold == 0.35
    assert plan_out.retrieval_layer == "advanced"
    assert plan_out.route_type == "hybrid"
    assert plan_out.sub_queries == ["子查询 A", "子查询 B"]
    assert plan_out.decomposed is True
    assert plan_out.decompose_ms == 12.5


def test_none_outputs_are_safe() -> None:
    """两个旁路出参都可缺省（大部分调用方不传）。"""

    _deliver_bypass_state(_state(), {}, None, None)


def test_sub_queries_are_copied_not_shared() -> None:
    """出参持有的是副本，后续改 state 不会串改已送达的计划。"""
    state = _state()
    plan_out = _PlanSink()

    _deliver_bypass_state(state, {}, None, plan_out)
    state.sub_queries.append("事后追加")

    assert plan_out.sub_queries == ["子查询 A", "子查询 B"]
