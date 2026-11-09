"""运行时按 RunnableConfig 选择模型。

服务层会把用户指定的 ``<gateway>:<model_id>`` 写入
``config["configurable"]["model"]``。让它在运行时生效有两条路，因为编排层里
**两类 Agent 的装配方式不同**：

1. **专家 Agent**（knowledge / question / grading）走 ``build_agent`` →
   ``create_agent``，支持 ``middleware`` → 用 :class:`RuntimeModelMiddleware`
   在每次模型调用前 ``request.override(model=...)``。

2. **Supervisor** 走 ``create_supervisor``，**不接受 middleware 参数**，
   无法插中间件。于是改用 :class:`ConfigAwareChatModel`：它本身仍是一个可
   ``bind_tools`` 的 ChatOpenAI（create_react_agent 需要），但真正发请求前按
   ``configurable.model`` 解析出目标客户端再委派。

两条路都必须覆盖，否则「换模型」只对专家生效：supervisor 的寒暄直答仍会走
``settings.DEFAULT_MODEL``，用户选了 qwen 却收到 deepseek 的回复。
"""

from __future__ import annotations

from collections.abc import AsyncIterator, Iterator
from typing import Any

from langchain.agents.middleware import AgentMiddleware
from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import BaseMessage
from langchain_core.outputs import ChatGenerationChunk, ChatResult
from langchain_openai import ChatOpenAI

from core.llm import build_uncached_client, config_model_ref, get_model
from core.settings import settings
from schema.models import Gateway, parse_model_ref


def _temperature_of(model: BaseChatModel) -> float:
    """沿用当前装配模型的温度，避免覆盖 grading 等分级温度。"""
    raw = getattr(model, "temperature", None)
    if isinstance(raw, (int, float)):
        return float(raw)
    return settings.TEMP_DEFAULT


def _resolve_override(request_model: BaseChatModel) -> BaseChatModel | None:
    model_ref = config_model_ref()
    if not model_ref:
        return None
    return get_model(model_ref, temperature=_temperature_of(request_model))


class RuntimeModelMiddleware(AgentMiddleware):
    """若 config 指定了 model，则在调用前换成对应客户端。"""

    @property
    def name(self) -> str:
        return "runtime_model"

    def wrap_model_call(self, request: Any, handler: Any) -> Any:
        override = _resolve_override(request.model)
        if override is not None:
            request = request.override(model=override)
        return handler(request)

    async def awrap_model_call(self, request: Any, handler: Any) -> Any:
        override = _resolve_override(request.model)
        if override is not None:
            request = request.override(model=override)
        return await handler(request)


runtime_model_middleware = RuntimeModelMiddleware()


class ConfigAwareChatModel(ChatOpenAI):
    """按 ``configurable.model`` 委派的 ChatOpenAI 代理（给 supervisor 用）。

    **为什么是子类而不是包装器**：``create_react_agent`` 会对模型调
    ``bind_tools``，包装器（如 RunnableLambda）没有这个方法；而子类可以继承
    ``ChatOpenAI.bind_tools``，它返回的 ``RunnableBinding`` 仍绑定在**本代理**
    上，调用时落到下面被覆写的生成方法 —— 委派点正好在「每次真实请求前」。

    **四条生成路径都要覆写**：只实现 ``_generate`` 会让 supervisor 的回复退化成
    一次性返回，前端看不到逐字流式效果（``_stream`` / ``_astream`` 才是 token 来源）。

    委派目标来自 ``get_model`` 的缓存，永远是普通 ChatOpenAI，不会再返回代理本身，
    因此不存在递归。
    """

    def _target(self) -> BaseChatModel:
        """本次调用该用哪个客户端：有 config 覆盖就用它，否则用自身配置。"""
        model_ref = config_model_ref()
        if not model_ref:
            return self
        return get_model(model_ref, temperature=_temperature_of(self))

    def _generate(
        self,
        messages: list[BaseMessage],
        stop: list[str] | None = None,
        run_manager: Any = None,
        **kwargs: Any,
    ) -> ChatResult:
        target = self._target()
        if target is self:
            return super()._generate(messages, stop=stop, run_manager=run_manager, **kwargs)
        return target._generate(messages, stop=stop, run_manager=run_manager, **kwargs)

    async def _agenerate(
        self,
        messages: list[BaseMessage],
        stop: list[str] | None = None,
        run_manager: Any = None,
        **kwargs: Any,
    ) -> ChatResult:
        target = self._target()
        if target is self:
            return await super()._agenerate(messages, stop=stop, run_manager=run_manager, **kwargs)
        return await target._agenerate(messages, stop=stop, run_manager=run_manager, **kwargs)

    def _stream(
        self,
        messages: list[BaseMessage],
        stop: list[str] | None = None,
        run_manager: Any = None,
        **kwargs: Any,
    ) -> Iterator[ChatGenerationChunk]:
        target = self._target()
        if target is self:
            yield from super()._stream(messages, stop=stop, run_manager=run_manager, **kwargs)
            return
        yield from target._stream(messages, stop=stop, run_manager=run_manager, **kwargs)

    async def _astream(
        self,
        messages: list[BaseMessage],
        stop: list[str] | None = None,
        run_manager: Any = None,
        **kwargs: Any,
    ) -> AsyncIterator[ChatGenerationChunk]:
        target = self._target()
        if target is self:
            async for chunk in super()._astream(
                messages, stop=stop, run_manager=run_manager, **kwargs
            ):
                yield chunk
            return
        async for chunk in target._astream(messages, stop=stop, run_manager=run_manager, **kwargs):
            yield chunk


def make_config_aware_model(model_ref: str, *, temperature: float) -> BaseChatModel:
    """构造 supervisor 用的模型：默认走 ``model_ref``，有 config 覆盖时改走它。

    ``fake`` 网关必须早返回：假模型没有 base_url / api_key，构造 ChatOpenAI 子类会
    直接抛 ``Missing credentials``（测试环境 ``USE_FAKE_MODEL=true`` 时必然触发）。
    假模型也不需要代理 —— 它本身就是确定性桩，没有「换模型」的语义。
    """
    if parse_model_ref(model_ref)[0] is Gateway.FAKE:
        return get_model(model_ref, temperature=temperature)
    return build_uncached_client(model_ref, temperature, client_cls=ConfigAwareChatModel)
