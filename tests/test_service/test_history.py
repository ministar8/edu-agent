"""会话历史接口的取数与归属校验。

回归点：正常 checkpoint 的 `channel_values` 只有 `messages`（没有 functional API 的
`__previous__`）。旧实现只在 `__previous__` 存在时才从 checkpoint 取消息，导致
`aget_state().values["messages"]` 抛 KeyError，接口恒定 500。

纯本地：checkpointer / agent 都是 stub，不碰真数据库。
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from langchain_core.messages import AIMessage, HumanMessage

import service.routes as routes_module
from service.routes import _history


class _StubCheckpointer:
    def __init__(self, tup: object | None) -> None:
        self._tup = tup

    async def aget_tuple(self, config: object) -> object | None:  # noqa: ARG002
        return self._tup


class _StubAgent:
    def __init__(self, tup: object | None, values: dict | None = None) -> None:
        self.checkpointer = _StubCheckpointer(tup)
        self._values = values
        self.aget_state_calls = 0

    async def aget_state(self, config: object = None) -> SimpleNamespace:  # noqa: ARG002
        self.aget_state_calls += 1
        return SimpleNamespace(values=self._values or {})


def _tuple(metadata: dict, messages: list) -> SimpleNamespace:
    return SimpleNamespace(
        checkpoint={"channel_values": {"messages": messages}},
        metadata=metadata,
    )


async def _call(monkeypatch: pytest.MonkeyPatch, agent: _StubAgent):  # noqa: ANN202
    monkeypatch.setattr(routes_module, "_resolve_agent", lambda agent_id: agent)
    return await _history(
        SimpleNamespace(thread_id="t1"),
        SimpleNamespace(id=1),
        "agent1",
    )


@pytest.mark.asyncio
async def test_history_reads_messages_from_plain_checkpoint(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """正常 checkpoint（无 __previous__）必须能取到消息，且不再回退 aget_state。"""
    agent = _StubAgent(
        _tuple(
            {"user_id": "1", "agent_id": "agent1"},
            [HumanMessage(content="问题"), AIMessage(content="回答")],
        )
    )

    result = await _call(monkeypatch, agent)

    assert [m.content for m in result.messages] == ["问题", "回答"]
    assert agent.aget_state_calls == 0


@pytest.mark.asyncio
async def test_history_returns_empty_for_new_thread(monkeypatch: pytest.MonkeyPatch) -> None:
    """新 thread 没有 checkpoint：返回空历史，而不是 500。"""
    agent = _StubAgent(tup=None)

    result = await _call(monkeypatch, agent)

    assert result.messages == []
    assert agent.aget_state_calls == 0


@pytest.mark.asyncio
async def test_history_rejects_thread_of_another_user(monkeypatch: pytest.MonkeyPatch) -> None:
    agent = _StubAgent(
        _tuple({"user_id": "2", "agent_id": "agent1"}, [HumanMessage(content="别人的")])
    )

    with pytest.raises(Exception) as exc:
        await _call(monkeypatch, agent)

    assert exc.value.status_code == 404
