"""SSE 流式响应生成器（从 service.py 拆出，行为等价）。

路由只负责鉴权与参数解析，流本身的帧构造、可见性过滤、失败回写都在这里。
"""

from __future__ import annotations

import json
import logging
from collections.abc import AsyncGenerator
from typing import Any

from fastapi import status

from schema import StreamInput
from service._sse import (
    _HANDOFF_BACK_PREFIXES,
    _collect_stream_messages,
    _is_user_visible_message,
    _normalize_messages,
    _token_sse,
)
from service.guard import _mark_failed
from service.utils import langchain_to_chat_message

logger = logging.getLogger(__name__)

_DONE_FRAME = "data: [DONE]\n\n"


def _error_frame(content: str) -> str:
    return f"data: {json.dumps({'type': 'error', 'content': content})}\n\n"


async def message_generator(
    user_input: StreamInput,
    agent: Any,
    kwargs: dict[str, Any],
    run_id: str,
    task_id: str,
) -> AsyncGenerator[str, None]:
    """SSE 消息生成器：区分 token 流与 message 流。

    agent / kwargs / run_id 由路由预先解析后传入 —— 这样鉴权失败、model 不可用等错误
    能在流开始前以正常的 HTTP 状态码返回，而不是变成流中途断开。

    **终帧不能放 `finally`**：客户端断开（点停止、关页面）时 Starlette 调用
    ``aclose()``，会在生成器的挂起点抛 ``GeneratorExit``；此时再 ``yield`` 违反
    生成器协议，抛 ``RuntimeError: async generator ignored GeneratorExit``，
    在日志里留下一条与真实故障无关的异常。因此 DONE 帧只在正常结束或已捕获
    异常的分支里发送 —— ``GeneratorExit`` 不是 ``Exception`` 子类，会自然传播。
    """
    # 同一条消息会经内层与外层节点重复上报，按消息 ID 全局去重
    seen_ids: set[str] = set()
    try:
        async for stream_event in agent.astream(  # type: ignore[no-matching-overload]
            **kwargs, stream_mode=["updates", "messages", "custom"], subgraphs=True
        ):
            if not isinstance(stream_event, tuple):
                continue
            if len(stream_event) == 3:
                _, stream_mode, event = stream_event
            else:
                stream_mode, event = stream_event

            processed_messages = _normalize_messages(_collect_stream_messages(stream_mode, event))

            for message in processed_messages:
                if not _is_user_visible_message(message):
                    continue
                msg_id = getattr(message, "id", None)
                if msg_id and msg_id in seen_ids:
                    continue
                if msg_id:
                    seen_ids.add(msg_id)
                try:
                    chat_message = langchain_to_chat_message(message)
                    chat_message.run_id = run_id
                except Exception as e:
                    logger.error("Error parsing message: %s", e)
                    yield _error_frame("Unexpected error")
                    continue
                if chat_message.type == "human" and chat_message.content == user_input.message:
                    continue
                if chat_message.content.startswith(_HANDOFF_BACK_PREFIXES):
                    continue
                yield (
                    f"data: {json.dumps({'type': 'message', 'content': chat_message.model_dump()})}\n\n"
                )

            if stream_mode == "messages":
                for frame in _token_sse(event, user_input):
                    yield frame
    except Exception as e:
        # 终态守卫在 _mark_failed 里：finalize 已写 completed 的不会被改写。
        await _mark_failed(agent, kwargs["config"], task_id, e)
        logger.error("Error in message generator: %s", e)
        yield _error_frame("Internal server error")
        yield _DONE_FRAME
    else:
        yield _DONE_FRAME


def _sse_response_example() -> dict[int | str, Any]:
    """OpenAPI 里给流式端点一个可读的响应示例。"""
    return {
        status.HTTP_200_OK: {
            "description": "Server Sent Event Response",
            "content": {
                "text/event-stream": {
                    "example": "data: {'type': 'token', 'content': 'Hello'}\n\ndata: [DONE]\n\n",
                    "schema": {"type": "string"},
                }
            },
        }
    }
