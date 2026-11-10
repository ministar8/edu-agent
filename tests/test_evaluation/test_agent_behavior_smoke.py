"""agent harness 的回归锁（2026-11-10 恢复 `scripts/lib/agent_behavior_smoke.py`）。

事故形状：该包在提交 `3e20b01 "clean"` 里被整包删除，但
`src/evaluation/task_eval/_runner_agent.py:41` 仍写着
`from lib.agent_behavior_smoke import make_user_id, run_sessions, run_turns`
⇒ 带 agent 的 `task_eval run` 全线 `No module named 'lib'`，被 runner 吞成
`tool_error`。因为 `--no-agent` 分支根本不触发这个 import，历史所有 task_eval
数字都来自检索探针，端到端**从未被测到**却一直被当作「验证通过」。

本测试锁三件事：

1. 包可导入 + 对外签名与 `_runner_agent` 的调用点逐字对齐；
2. LangGraph 1.x 下 `astream(subgraphs=True)` 的二元组/三元组事件都能解包
   （历史实现硬解三元组，遇二元组会抛错并被吞成「reply 空」）；
3. `run_turns` 用假 agent 能收集 reply 与 tool_payloads —— 不编译图、不调 LLM。
"""

from __future__ import annotations

import asyncio
import inspect
import json
import sys
from pathlib import Path
from typing import Any

from langchain_core.messages import AIMessageChunk, ToolMessage

# pytest 的 pythonpath 只含 src；`lib` 包在 scripts/ 下，需显式挂上。
_SCRIPTS = Path(__file__).resolve().parents[2] / "scripts"
if str(_SCRIPTS) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS))

from lib import agent_behavior_smoke as smoke  # noqa: E402
from lib._smoke_session import _unpack_stream_event  # noqa: E402


def test_public_api_matches_task_eval_contract() -> None:
    """少导出一个名字 / 改一个参数名，端到端就会再次静默失效。"""
    for name in ("CaseResult", "make_user_id", "run_turns", "run_sessions"):
        assert hasattr(smoke, name), name

    assert set(inspect.signature(smoke.run_turns).parameters) == {"agent", "turns"}
    params = inspect.signature(smoke.run_sessions).parameters
    assert set(params) == {
        "agent",
        "sessions",
        "user_id",
        "cleanup_first",
        "store_enabled",
    }
    assert params["user_id"].kind is inspect.Parameter.KEYWORD_ONLY

    # `_runner_agent._execute_agent_case` 用 getattr 取这些字段，缺了只会静默变空。
    for field in (
        "reply",
        "hard_fails",
        "tool_payloads",
        "memory_cards",
        "grade_scores",
        "turn_log",
        "episodes",
        "episodes_read_failed",
    ):
        assert field in smoke.CaseResult.__dataclass_fields__, field


def test_make_user_id_isolates_cases_and_reruns() -> None:
    """同 case 重跑也必须是新身份，否则 Store 里的旧画像会串味。"""
    a = smoke.make_user_id("mem-004")
    b = smoke.make_user_id("mem-004")
    assert a != b
    assert a.startswith("eval-mem-004-")
    assert " " not in smoke.make_user_id("qa 001/中文")


def test_unpack_stream_event_handles_both_langgraph_shapes() -> None:
    """与 `src/service/stream.py:59-64` 同款兼容：带 namespace 与不带都要能解。"""
    assert _unpack_stream_event((("node",), "messages", ("payload",))) == (
        "messages",
        ("payload",),
    )
    assert _unpack_stream_event(("updates", {"n": {}})) == ("updates", {"n": {}})
    assert _unpack_stream_event("garbage") == ("", None)
    assert _unpack_stream_event(("a", "b", "c", "d")) == ("", None)


class _FakeAgent:
    """只回放预设事件，不编译图、不联网。"""

    def __init__(self, events: list[Any]) -> None:
        self.events = events
        self.kwargs: dict[str, Any] = {}

    async def astream(self, *args: Any, **kwargs: Any):
        self.kwargs = kwargs
        for ev in self.events:
            yield ev


def test_run_turns_collects_reply_and_tool_payloads() -> None:
    payload = {
        "status": "ok",
        "query": "Cache 的作用",
        "docs": [{"source": "03_storage.md"}],
    }
    events: list[Any] = [
        (("supervisor",), "messages", (AIMessageChunk(content="Cache 用于"), {})),
        (
            "messages",
            (
                ToolMessage(
                    content=json.dumps(payload, ensure_ascii=False),
                    name="knowledge_search",
                    tool_call_id="tc-1",
                ),
                {},
            ),
        ),
        ("messages", (AIMessageChunk(content="缓解速度差异。"), {})),
        ("updates", {"some_node": {"messages": []}}),
    ]
    agent = _FakeAgent(events)
    case = asyncio.run(smoke.run_turns(agent, ["Cache 的作用是什么？"]))

    assert case.reply == "Cache 用于缓解速度差异。"
    assert case.hard_fails == []
    assert len(case.tool_payloads) == 1
    assert case.tool_payloads[0]["query"] == "Cache 的作用"
    assert agent.kwargs["subgraphs"] is True


def test_run_turns_reports_invoke_error_not_silent_empty() -> None:
    """调用失败必须进 hard_fails，不能退化成「reply 空但没报错」。"""

    class _Boom:
        def astream(self, *args: Any, **kwargs: Any):
            raise RuntimeError("boom")

    case = asyncio.run(smoke.run_turns(_Boom(), ["x"]))
    assert case.reply == ""
    assert any("invoke 抛错" in f for f in case.hard_fails)
