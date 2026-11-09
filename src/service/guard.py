"""图调用的前置编排与失败守卫（从 service.py 拆出，行为等价）。

这两类逻辑都不属于 HTTP 传输：一个负责组装 agent 调用参数并校验会话归属，
一个负责在图外回写失败状态。拆出后 service.py 只保留应用装配与路由声明。
"""

from __future__ import annotations

import logging
from collections.abc import Mapping
from typing import Any
from uuid import uuid4

from langchain_core.messages import HumanMessage
from langchain_core.runnables import RunnableConfig
from langgraph.types import Command

from agents.orchestration.state import stage_of
from core import settings
from prompts import PROMPT_SET_VERSION
from schema import UserInput
from service.errors import (
    CODE_INVALID_CONFIG,
    CODE_THREAD_NOT_FOUND,
    bad_request,
    not_found,
)
from service.utils import ensure_model_available

logger = logging.getLogger(__name__)


def _check_thread_owner(
    metadata: Mapping[str, Any] | None,
    user_id: str,
    agent_id: str,
    *,
    has_history: bool = False,
) -> None:
    """校验 thread 归属，不匹配时按「不存在」处理，避免泄漏他人会话是否存在。

    thread_id 由客户端提供，等同于 bearer capability：若不校验，拿到别人的 thread_id
    即可读取并续写其会话。新建 thread 尚无 checkpoint（metadata 为空且无历史）时放行；
    但若 thread 已有历史却缺 metadata，说明归属信息缺失，同样拒绝。
    """
    if not metadata:
        if has_history:
            raise not_found(CODE_THREAD_NOT_FOUND, "对话不存在")
        return
    if metadata.get("user_id") != user_id or metadata.get("agent_id") != agent_id:
        raise not_found(CODE_THREAD_NOT_FOUND, "对话不存在")


async def _handle_input(
    user_input: UserInput, agent: Any, agent_id: str, user_id: str
) -> tuple[dict[str, Any], str, str]:
    """组装 agent 调用参数，并处理 interrupt 恢复；返回 (kwargs, run_id, task_id)。

    ``request_id`` 由服务端生成并写入 ``configurable``：MVP 不做客户端幂等，
    但它让 ``prepare_task`` 能算出稳定 task_id，供失败守卫使用。
    """
    run_id = uuid4()
    thread_id = user_input.thread_id or str(uuid4())
    request_id = str(uuid4())
    task_id = f"{thread_id}:{request_id}"

    configurable: dict[str, Any] = {
        "thread_id": thread_id,
        "user_id": user_id,
        "request_id": request_id,
    }

    if user_input.agent_config:
        reserved_keys = {"thread_id", "user_id", "model", "request_id"}
        if overlap := reserved_keys & user_input.agent_config.keys():
            raise bad_request(
                CODE_INVALID_CONFIG, f"agent_config contains reserved keys: {overlap}"
            )
        configurable.update(user_input.agent_config)

    config = RunnableConfig(
        configurable=configurable,
        recursion_limit=settings.AGENT_RECURSION_LIMIT,
        metadata={
            "user_id": user_id,
            "agent_id": agent_id,
            "prompt_set_version": PROMPT_SET_VERSION,
        },
        run_id=run_id,
    )

    state = await agent.aget_state(config=config)
    # 先校验归属再决定是否恢复/续写，防止他人 thread 被读取或追加
    has_history = bool(state.values and state.values.get("messages"))
    _check_thread_owner(state.metadata, user_id, agent_id, has_history=has_history)

    # 归属通过后才校验 model。反过来的话，「他人 thread_id + 非法 model」会收到
    # model_unavailable 而不是 thread_not_found，又形成可探测的响应差异。
    # configurable 与 config["configurable"] 是同一个 dict，此处写入即对本次调用生效。
    if user_input.model is not None:
        ensure_model_available(user_input.model)
        configurable["model"] = user_input.model

    interrupted_tasks = [
        task for task in state.tasks if hasattr(task, "interrupts") and task.interrupts
    ]

    input: Command | dict[str, Any]
    if interrupted_tasks:
        input = Command(resume=user_input.message)
    else:
        input = {"messages": [HumanMessage(content=user_input.message)]}

    return {"input": input, "config": config}, str(run_id), task_id


async def _mark_failed(agent: Any, config: RunnableConfig, task_id: str, exc: Exception) -> None:
    """把未闭环的任务标记为 failed。

    两道守卫（缺一不可）：
    ① ``task_id`` —— 同 thread 并发时，读到的可能是另一个请求的 State；
    ② ``task_status`` —— 已经 completed 的任务，不能被响应/传输层异常改写。

    图内节点抛异常时它返回的 update 不会提交，所以只能由图外的服务层写。
    """
    try:
        current = await agent.aget_state(config=config)
        values = current.values or {}
        if values.get("task_id") != task_id:
            return
        if values.get("task_status") in ("completed", "failed"):
            return
        await agent.aupdate_state(
            config,
            {
                "task_status": "failed",
                "error": {
                    "code": "GRAPH_RUN_FAILED",
                    "message": str(exc)[:500],
                    # prepare / finalize 由节点自写；图运行失败按包装类型分段（§4.5/§5.4）
                    "stage": stage_of(exc),
                    "recoverable": False,
                },
            },
        )
    except Exception:
        # 标记失败本身失败时不能掩盖原始异常：只记日志
        logger.error("mark task failed unsuccessful: task_id=%s", task_id, exc_info=True)
