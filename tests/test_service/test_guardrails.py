"""服务层护栏测试：锁住 P0/P1 的修复，防止重构时被改回去。

每条用例对应一个已修复的缺陷，用例名即"该缺陷回来了会怎样"：

1. SSE 生成器在客户端断开时不得抛 RuntimeError（`finally` 里不能 yield）
2. `/api/metrics` 必须鉴权
3. 422 必须走统一错误体，且不回显 `input`（密码会进响应）
4. 短路由不得把 `agent_id` 暴露成查询参数
5. thread 归属校验必须先于 model 白名单校验
6. checkpointer 缺失必须报 500，而不是返回空结果
7. 缺 JWT_SECRET 必须启动失败

纯本地：`TestClient` 不进 lifespan（不建库），stub agent 不碰真 Store/Chroma。
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from langchain_core.messages import AIMessage, HumanMessage

import service.routes as routes_module
from core import settings
from schema import ChatHistoryInput, StreamInput, UserInput
from service.guard import _handle_input
from service.routes import _history, _threads
from service.service import app, lifespan
from service.stream import message_generator

client = TestClient(app)


class _StreamingStubAgent:
    """先吐一条消息再挂起，模拟"LLM 还在生成时客户端点了停止"。"""

    def astream(self, **kwargs):  # noqa: ARG002
        async def _gen():
            yield ("updates", {"model": {"messages": [AIMessage(content="回答", id="m1")]}})
            await asyncio.sleep(60)

        return _gen()


class _ForeignThreadAgent:
    """state 属于另一个用户，且已有历史。"""

    async def aget_state(self, config=None):  # noqa: ARG002
        return SimpleNamespace(
            values={"messages": [HumanMessage(content="别人的")]},
            metadata={"user_id": "2", "agent_id": "agent1"},
            tasks=[],
        )


class _NoCheckpointerAgent:
    """模拟 lifespan 未注入 checkpointer 的 agent。"""


# ── 1. SSE 生命周期 ────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_stream_generator_survives_client_disconnect() -> None:
    """`aclose()` 触发 GeneratorExit；`finally` 里若再 yield 会抛 RuntimeError。"""
    gen = message_generator(
        StreamInput(message="hi"),
        _StreamingStubAgent(),
        {"config": {"configurable": {"thread_id": "t1"}}},
        "run-1",
        "task-1",
    )
    first = await gen.__anext__()
    assert '"type": "message"' in first

    # 不抛即通过：抛 RuntimeError 说明终帧又回到 finally 里了
    await gen.aclose()


# ── 2. 观测端点的鉴权 ──────────────────────────────────────────────


def test_metrics_requires_auth() -> None:
    assert client.get("/api/metrics").status_code == 401


def test_info_requires_auth() -> None:
    assert client.get("/api/info").status_code == 401


# ── 3. 入参校验的错误契约 ──────────────────────────────────────────


def test_validation_error_uses_unified_body_and_hides_input() -> None:
    resp = client.post("/api/auth/register", json={"username": "ab", "password": "123"})

    assert resp.status_code == 422
    detail = resp.json()["detail"]
    assert detail["code"] == "validation_error"
    assert detail["errors"]
    # input 会把用户输入的密码原样带回客户端
    assert all("input" not in err for err in detail["errors"])


# ── 4. 路由契约 ────────────────────────────────────────────────────


def test_short_routes_do_not_expose_agent_id_query() -> None:
    spec = app.openapi()
    cases = [
        ("/api/invoke", "post"),
        ("/api/stream", "post"),
        ("/api/history", "post"),
        ("/api/threads", "get"),
    ]
    for path, method in cases:
        params = spec["paths"][path][method].get("parameters", [])
        assert "agent_id" not in {p["name"] for p in params}, path

    # 显式路由仍以路径参数提供 agent_id
    long_params = spec["paths"]["/api/{agent_id}/invoke"]["post"]["parameters"]
    assert any(p["name"] == "agent_id" and p["in"] == "path" for p in long_params)


# ── 5. 校验顺序 ────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_thread_owner_checked_before_model_whitelist() -> None:
    """用他人 thread_id + 非法 model，必须得到 404 而不是 400。"""
    with pytest.raises(HTTPException) as exc:
        await _handle_input(
            UserInput(message="hi", thread_id="t1", model="nope:none"),
            _ForeignThreadAgent(),
            "agent1",
            "1",
        )

    assert exc.value.status_code == 404
    assert exc.value.detail["code"] == "thread_not_found"


# ── 6. 依赖缺失不得静默 ────────────────────────────────────────────


@pytest.mark.asyncio
async def test_history_without_checkpointer_returns_500(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(routes_module, "_resolve_agent", lambda _agent_id: _NoCheckpointerAgent())

    with pytest.raises(HTTPException) as exc:
        await _history(ChatHistoryInput(thread_id="t1"), SimpleNamespace(id=1), "agent1")

    assert exc.value.status_code == 500


@pytest.mark.asyncio
async def test_threads_without_checkpointer_returns_500(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(routes_module, "_resolve_agent", lambda _agent_id: _NoCheckpointerAgent())

    with pytest.raises(HTTPException) as exc:
        await _threads(20, SimpleNamespace(id=1), "agent1")

    assert exc.value.status_code == 500


# ── 7. 启动期配置校验 ──────────────────────────────────────────────


@pytest.mark.asyncio
async def test_lifespan_refuses_to_start_without_jwt_secret(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "JWT_SECRET", None)

    with pytest.raises(RuntimeError, match="JWT_SECRET"):
        async with lifespan(app):
            pass
