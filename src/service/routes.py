"""业务路由：agent 调用、会话历史与线程管理（从 service.py 拆出，行为等价）。

每个业务端点都有两种寻址方式，刻意拆成两个函数而不是共用一个带默认值的签名：

- ``/{agent_id}/xxx`` —— 显式指定 agent，``agent_id`` 是路径参数；
- ``/xxx`` —— 使用默认 agent。

若只写一个函数并把 ``agent_id`` 声明为普通参数，FastAPI 会在短路由上把它降级成
**查询参数**（``POST /api/invoke?agent_id=...``），形成一条未文档化的第二入口。
拆开后短路由没有该参数，契约只剩一种写法。
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Response, status
from fastapi.responses import StreamingResponse
from langchain_core.messages import AIMessage, BaseMessage, SystemMessage
from langchain_core.runnables import RunnableConfig

from agents import DEFAULT_AGENT, get_agent, get_all_agent_info
from agents import agents as agent_registry
from core import settings
from db import User
from schema import (
    ChatHistory,
    ChatHistoryInput,
    ChatMessage,
    ServiceMetadata,
    StreamInput,
    UserInput,
    UserThreads,
    UserThreadsInput,
)
from service._sse import _last_user_visible_message
from service.auth import get_current_user
from service.errors import CODE_UNKNOWN_AGENT, internal_error, not_found
from service.guard import _check_thread_owner, _handle_input, _mark_failed
from service.metrics import collect_metrics
from service.stream import _sse_response_example, message_generator
from service.threads import list_user_threads
from service.utils import langchain_to_chat_message, messages_from_checkpoint

logger = logging.getLogger(__name__)

router = APIRouter()


def _resolve_agent(agent_id: str) -> Any:
    """按路径取 agent 图；未注册时返回 404，避免 KeyError 变成 500。"""
    if agent_id not in agent_registry:
        raise not_found(CODE_UNKNOWN_AGENT, f"Unknown agent: {agent_id}")
    return get_agent(agent_id)


@router.get("/info")
async def info(_current_user: User = Depends(get_current_user)) -> ServiceMetadata:
    """服务元数据：可用 agents 与 models。

    **需要认证**：未认证时不应暴露部署结构（agent 清单、模型清单、默认模型）。
    这也让"服务是否在线"不再是匿名可探测的。

    形参名带下划线：依赖只用于鉴权，值本身不用。
    """
    models = list(settings.AVAILABLE_MODELS)
    models.sort()
    return ServiceMetadata(
        agents=get_all_agent_info(),
        models=models,
        default_agent=DEFAULT_AGENT,
        default_model=settings.DEFAULT_MODEL,
    )


@router.get("/metrics")
async def metrics(_current_user: User = Depends(get_current_user)) -> dict[str, Any]:
    """运行时观测指标：缓存命中率等（JSON）。

    **需要认证**：与 `/info` 同一口径 —— 缓存条目数、命中率、容量上限属于部署
    内部信息，不应匿名可读。

    **为什么不放 `/health`**：`/health` 被 Docker healthcheck 使用，
    要并发探测 embedding / reranker / chromadb 三个外部依赖，**必须快**；
    而缓存命中率是**运行统计**不是**依赖健康**，混进去会让 healthcheck
    语义模糊、payload 变重，采集方也可能误判。

    **为什么不是 Prometheus 文本格式**：本项目没有 Prometheus 采集端，
    返回 JSON 便于运维与前端直接查看，也便于测试断言。
    """
    return collect_metrics()


async def _invoke(user_input: UserInput, current_user: User, agent_id: str) -> ChatMessage:
    """单次调用的实现体，短路由与显式路由共用。"""
    agent = _resolve_agent(agent_id)
    kwargs, run_id, task_id = await _handle_input(user_input, agent, agent_id, str(current_user.id))
    try:
        response_events: list[tuple[str, Any]] = await agent.ainvoke(**kwargs, stream_mode=["updates", "values"])  # type: ignore[no-matching-overload]  # fmt: skip
    except asyncio.CancelledError:
        raise  # 客户端断开 ≠ 任务失败
    except Exception as e:
        # 只包图调用：之后的响应构建/序列化失败不属于任务失败
        await _mark_failed(agent, kwargs["config"], task_id, e)
        logger.error("Invoke failed: %s", e)
        raise internal_error("Unexpected error") from e

    try:
        # Supervisor 分派给子 Agent 时，最后一条事件可能是 updates 类型（仅含节点级更新），
        # 而非 values 类型（含完整 messages）。需从后向前找到最后一条 values 事件。
        response_type: str | None = None
        response: Any = None
        for rt, r in reversed(response_events):
            if rt == "values":
                response_type, response = rt, r
                break
        if response_type is None:
            # 兜底：使用最后一条事件
            response_type, response = response_events[-1]
        if "__interrupt__" in response:
            output = langchain_to_chat_message(
                AIMessage(content=response["__interrupt__"][0].value)
            )
        elif response_type == "values":
            output = langchain_to_chat_message(_last_user_visible_message(response["messages"]))
        else:
            raise ValueError(f"Unexpected response type: {response_type}")
        output.run_id = run_id
        return output
    except Exception as e:
        logger.error("Invoke response build failed: %s", e)
        raise internal_error("Unexpected error") from e


@router.post("/invoke", operation_id="invoke")
async def invoke(
    user_input: UserInput,
    current_user: User = Depends(get_current_user),
) -> ChatMessage:
    """单次调用默认 agent，返回最后一条消息。"""
    return await _invoke(user_input, current_user, DEFAULT_AGENT)


@router.post("/{agent_id}/invoke", operation_id="invoke_with_agent_id")
async def invoke_with_agent_id(
    user_input: UserInput,
    current_user: User = Depends(get_current_user),
    agent_id: str = DEFAULT_AGENT,
) -> ChatMessage:
    """单次调用指定 agent，返回最后一条消息。"""
    return await _invoke(user_input, current_user, agent_id)


async def _stream(user_input: StreamInput, current_user: User, agent_id: str) -> StreamingResponse:
    """流式调用的实现体，短路由与显式路由共用。"""
    agent = _resolve_agent(agent_id)
    # 先解析参数（含归属校验），再开始流，保证错误以 4xx 返回而非流中断
    kwargs, run_id, task_id = await _handle_input(user_input, agent, agent_id, str(current_user.id))
    return StreamingResponse(
        message_generator(user_input, agent, kwargs, run_id, task_id),
        media_type="text/event-stream",
        # 显式声明不缓存/不缓冲：即便某一层代理漏配，流式也不会退化成"整段返回"
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@router.post(
    "/stream",
    response_class=StreamingResponse,
    responses=_sse_response_example(),
    operation_id="stream",
)
async def stream(
    user_input: StreamInput,
    current_user: User = Depends(get_current_user),
) -> StreamingResponse:
    """流式返回默认 agent 的响应（含中间消息与 token）。"""
    return await _stream(user_input, current_user, DEFAULT_AGENT)


@router.post(
    "/{agent_id}/stream",
    response_class=StreamingResponse,
    responses=_sse_response_example(),
    operation_id="stream_with_agent_id",
)
async def stream_with_agent_id(
    user_input: StreamInput,
    current_user: User = Depends(get_current_user),
    agent_id: str = DEFAULT_AGENT,
) -> StreamingResponse:
    """流式返回指定 agent 的响应（含中间消息与 token）。"""
    return await _stream(user_input, current_user, agent_id)


async def _history(payload: ChatHistoryInput, current_user: User, agent_id: str) -> ChatHistory:
    """会话历史的实现体，短路由与显式路由共用。"""
    agent = _resolve_agent(agent_id)
    # checkpointer 由 lifespan 注入；缺失说明装配异常，按 500 报，
    # 不要伪装成「这个会话没有历史」——那会让依赖故障看起来像用户数据为空。
    checkpointer = getattr(agent, "checkpointer", None)
    if not checkpointer:
        raise internal_error("Checkpointer unavailable")

    config = RunnableConfig(configurable={"thread_id": payload.thread_id})
    try:
        tup = await checkpointer.aget_tuple(config)
        # thread_id 来自客户端，必须校验归属后才能返回内容
        _check_thread_owner(
            tup.metadata if tup else None,
            str(current_user.id),
            agent_id,
            has_history=tup is not None,
        )

        messages: list[BaseMessage] = []
        if tup is not None:
            # 正常 checkpoint 的 channel_values 只含 messages；__previous__ 是
            # functional API 的历史残留，messages_from_checkpoint 两种都兼容。
            messages = messages_from_checkpoint(tup.checkpoint)
            if not messages:
                # 兜底：checkpoint 里没有消息时再问图状态（新 thread 无 tuple，不查）
                state_snapshot = await agent.aget_state(config=config)
                messages = list((state_snapshot.values or {}).get("messages") or [])
        # 工作记忆卡（SystemMessage）是内部上下文，且 langchain_to_chat_message 不支持它
        return ChatHistory(
            messages=[
                langchain_to_chat_message(m) for m in messages if not isinstance(m, SystemMessage)
            ]
        )
    except HTTPException:
        raise  # 归属校验的 404 不能被下面的兜底 except 吞成 500
    except Exception as e:
        logger.error("History failed: %s", e)
        raise internal_error("Unexpected error") from e


@router.post("/history", operation_id="history")
async def history(
    payload: ChatHistoryInput,
    current_user: User = Depends(get_current_user),
) -> ChatHistory:
    """获取默认 agent 某 thread 的会话历史。"""
    return await _history(payload, current_user, DEFAULT_AGENT)


@router.post("/{agent_id}/history", operation_id="history_with_agent_id")
async def history_with_agent_id(
    payload: ChatHistoryInput,
    current_user: User = Depends(get_current_user),
    agent_id: str = DEFAULT_AGENT,
) -> ChatHistory:
    """获取指定 agent 某 thread 的会话历史。"""
    return await _history(payload, current_user, agent_id)


async def _threads(limit: int, current_user: User, agent_id: str) -> UserThreads:
    """线程列表的实现体，短路由与显式路由共用。"""
    agent = _resolve_agent(agent_id)
    # 与 history 同口径：依赖未装配是服务端错误，不伪装成「用户没有会话」
    checkpointer = getattr(agent, "checkpointer", None)
    if not checkpointer:
        raise internal_error("Checkpointer unavailable")
    try:
        summaries = await list_user_threads(checkpointer, str(current_user.id), agent_id, limit)
    except Exception as e:
        logger.error("Threads failed: %s", e)
        raise internal_error("Unexpected error") from e
    return UserThreads(threads=summaries)


@router.get("/threads", operation_id="threads")
async def threads(
    payload: UserThreadsInput = Depends(),
    current_user: User = Depends(get_current_user),
) -> UserThreads:
    """列出当前用户在默认 agent 下的会话线程。"""
    return await _threads(payload.limit, current_user, DEFAULT_AGENT)


@router.get("/{agent_id}/threads", operation_id="threads_with_agent_id")
async def threads_with_agent_id(
    payload: UserThreadsInput = Depends(),
    current_user: User = Depends(get_current_user),
    agent_id: str = DEFAULT_AGENT,
) -> UserThreads:
    """列出当前用户在指定 agent 下的会话线程。"""
    return await _threads(payload.limit, current_user, agent_id)


async def _delete_thread(thread_id: str, current_user: User, agent_id: str) -> Response:
    """删除会话的实现体，短路由与显式路由共用。

    只删 checkpointer 里的 checkpoint 与待写队列。长期记忆（memory store）按**用户**
    维度存放、本就跨会话生效，不随单个会话删除 —— 删会话不该顺手抹掉学习画像。
    thread 不存在时同样返回 204：DELETE 幂等，前端连点两次不应报错。
    """
    agent = _resolve_agent(agent_id)
    checkpointer = getattr(agent, "checkpointer", None)
    if not checkpointer:
        raise internal_error("Checkpointer unavailable")

    try:
        config = RunnableConfig(configurable={"thread_id": thread_id})
        tup = await checkpointer.aget_tuple(config)
        # thread_id 来自客户端，必须先校验归属再删；他人会话按「不存在」处理
        _check_thread_owner(
            tup.metadata if tup else None,
            str(current_user.id),
            agent_id,
            has_history=tup is not None,
        )
        await checkpointer.adelete_thread(thread_id)
    except HTTPException:
        raise
    except Exception as e:
        logger.error("Delete thread failed: %s", e)
        raise internal_error("Unexpected error") from e
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.delete("/threads/{thread_id}", operation_id="delete_thread")
async def delete_thread(
    thread_id: str,
    current_user: User = Depends(get_current_user),
) -> Response:
    """删除默认 agent 下的某 thread（幂等）。"""
    return await _delete_thread(thread_id, current_user, DEFAULT_AGENT)


@router.delete("/{agent_id}/threads/{thread_id}", operation_id="delete_thread_with_agent_id")
async def delete_thread_with_agent_id(
    thread_id: str,
    current_user: User = Depends(get_current_user),
    agent_id: str = DEFAULT_AGENT,
) -> Response:
    """删除指定 agent 下的某 thread（幂等）。"""
    return await _delete_thread(thread_id, current_user, agent_id)
