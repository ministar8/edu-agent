"""LLM 工厂：整合 DashScope/DeepSeek 的思考模式处理，提供两类入口。

- get_model(model_ref, temperature): agent 层使用，model_ref 形如 ``<gateway>:<model_id>``
- get_llm(streaming, temperature): RAG 检索链使用；模型优先级为
  显式 ``model_ref`` > ``configurable.model``（用户所选）> ``settings.LLM_MODEL``

两条入口共用一份缓存，键为 ``(gateway, model_id, temperature, streaming, 思考开关)``。
"""

from __future__ import annotations

import logging
import re

from langchain_core.language_models.fake_chat_models import FakeListChatModel
from langchain_openai import ChatOpenAI
from langgraph.config import get_config

from core.cache import BoundedCache
from core.settings import settings
from schema.models import Gateway, parse_model_ref

logger = logging.getLogger(__name__)


def config_model_ref() -> str | None:
    """从当前 ``RunnableConfig`` 读取用户选择的模型标识（``<gateway>:<model_id>``）。

    服务层把它写进 ``config["configurable"]["model"]``。**agent 层与 RAG 检索链共用
    这一个读取点**：只给 agent 层用的话，「换模型」只改变回答措辞，而意图分类、
    查询改写、HyDE 仍走 ``settings.LLM_MODEL`` —— 检索口径与回答口径分家，
    换更强的模型也拿不到更好的检索结果。

    **必须守卫异常**：直接调工具、离线评测、脚本里没有 runnable 上下文，
    ``get_config()`` 会抛 ``RuntimeError``（同 ``agents.runtime.tools._sinks.stage_sink``）。
    拿不到就返回 None，调用方各自回落到自己的默认值。
    """
    try:
        config = get_config() or {}
    except Exception:
        return None
    configurable = config.get("configurable") or {}
    model_ref = configurable.get("model")
    return model_ref if isinstance(model_ref, str) and model_ref else None


class FakeToolModel(FakeListChatModel):
    """支持 bind_tools 的假模型，用于测试。

    注意：本模型**有状态**（responses 队列会被消费，且耗尽后静默循环复用），
    因此绝不能进缓存 —— 共享实例会让多个 agent 的响应互相穿插。详见 core.cache 文档。
    """

    def bind_tools(self, tools, *, tool_choice=None, **kwargs):
        """假模型不绑定工具，原样返回自身（`create_agent` 装配期会调用它）。"""
        return self


def _is_qwen3(model: str) -> bool:
    return "qwen3" in (model or "").lower()


def _is_qwen3_max(model: str) -> bool:
    return bool(re.search(r"qwen[\d.]+-max", (model or "").lower()))


# 缓存键 = 网关 + 模型 ID + 温度 + 是否流式 + 是否禁用思考。
# - **必须含网关**：同一个模型 ID 可以走不同网关（如 dashscope:deepseek-v4-flash 与
#   deepseek:deepseek-v4-flash），不含网关会让两家的客户端互相串用
# - 含 streaming → agent 层恒 True、RAG 层多为 False，行为不同必须区分
# - 含 disable_thinking → 同一模型在「思考开/关」下是真的不同客户端，混用会串口径
type LlmCacheKey = tuple[str, str, float, bool, bool]

# 实际用量 = 模型数 × 温度（常量）× streaming，上限设 64 几乎不会触发淘汰。
_MAX_CACHED_CLIENTS = 64


def _close_llm_client(model: ChatOpenAI) -> None:
    """淘汰时释放客户端，避免 httpx 连接池随缓存项一起泄漏。

    已知限制：langchain-openai 的异步客户端是懒建的，关闭需要 ``await aclose()``，
    而淘汰发生在同步路径里无法 await —— 这里只关同步客户端，异步池交给 GC 兜底。
    """
    client = getattr(model, "root_client", None)
    if client is None:
        return
    try:
        client.close()
    except Exception:
        logger.debug("关闭被淘汰的 LLM 客户端失败", exc_info=True)


# 缓存只存真实客户端（假模型走早返回，永不入库）
_LLM_CACHE: BoundedCache[LlmCacheKey, ChatOpenAI] = BoundedCache(
    max_size=_MAX_CACHED_CLIENTS, name="llm", on_evict=_close_llm_client
)


def _build_client(
    model_ref: str,
    model_id: str,
    temperature: float,
    *,
    streaming: bool,
    disable_thinking: bool = False,
    client_cls: type[ChatOpenAI] = ChatOpenAI,
) -> ChatOpenAI:
    """构建 ChatOpenAI，并按厂商注入思考模式参数。

    ``disable_thinking=True``：**强制**关闭思考（优先级高于下面的厂商默认）。
    唯一用户是 RAGAS judge —— `answer_relevancy` 需要 `n>1`，而 DashScope 在
    thinking 开启时直接拒绝 `n>1`（实测 400 `The n parameter must be 1 when
    enable_thinking is true`）。judge 只需输出结构化打分，不需要思维链。

    ``client_cls``：改用 ChatOpenAI 的子类来承载（供运行时模型代理使用）。
    """
    extra_body: dict = {}
    # 以网关为准判断厂商；URL 字符串可能不含 "dashscope"（例如 MaaS 自定义域名）
    gateway = parse_model_ref(model_ref)[0]
    is_deepseek = gateway is Gateway.DEEPSEEK
    is_dashscope = gateway is Gateway.DASHSCOPE
    is_qwen3_max = _is_qwen3_max(model_id)

    if disable_thinking and is_dashscope and _is_qwen3(model_id):
        extra_body["enable_thinking"] = False
        return _finish_client(
            model_ref, model_id, temperature, streaming, extra_body, client_cls=client_cls
        )

    # DeepSeek / Qwen3.x：默认禁用思考模式（reasoning token 暴增输出费用）
    if (is_deepseek or _is_qwen3(model_id)) and not (is_qwen3_max and is_dashscope):
        if is_deepseek:
            extra_body["thinking"] = {"type": "disabled"}
        else:
            extra_body["enable_thinking"] = False

    # Qwen3.x-max 思考模型通过 DashScope 必须 enable_thinking=True
    if is_qwen3_max and is_dashscope:
        extra_body["enable_thinking"] = True

    return _finish_client(
        model_ref, model_id, temperature, streaming, extra_body, client_cls=client_cls
    )


def _finish_client(
    model_ref: str,
    model_id: str,
    temperature: float,
    streaming: bool,
    extra_body: dict,
    *,
    client_cls: type[ChatOpenAI] = ChatOpenAI,
) -> ChatOpenAI:
    kwargs: dict = dict(
        api_key=settings.api_key_for_model(model_ref),
        base_url=settings.api_base_for_model(model_ref),
        model=model_id,
        temperature=temperature,
        streaming=streaming,
        request_timeout=settings.LLM_TIMEOUT,
        max_retries=2,
    )
    if extra_body:
        kwargs["extra_body"] = extra_body

    return client_cls(**kwargs)


def _cached_client(
    model_ref: str, temperature: float, *, streaming: bool, disable_thinking: bool = False
) -> ChatOpenAI:
    """按 (网关, 模型 ID, 温度, streaming, disable_thinking) 单飞获取客户端。"""
    gateway, model_id = parse_model_ref(model_ref)
    return _LLM_CACHE.get_or_create(
        (gateway, model_id, temperature, streaming, disable_thinking),
        lambda: _build_client(
            model_ref, model_id, temperature, streaming=streaming, disable_thinking=disable_thinking
        ),
    )


def build_uncached_client(
    model_ref: str,
    temperature: float,
    *,
    client_cls: type[ChatOpenAI] = ChatOpenAI,
) -> ChatOpenAI:
    """构造一个**不进缓存**的客户端，可指定 ChatOpenAI 子类来承载。

    唯一用户是运行时模型代理（`agents.runtime.runtime_model`）：代理需要以子类形态
    存在才能覆盖 `_generate` 等生成方法，而缓存键只含
    ``(网关, 模型, 温度, streaming, 思考开关)`` —— 把子类混进缓存会让同键不同类，
    取到哪一个取决于谁先建。因此代理刻意绕开缓存。

    代理本身只做转发，真正发请求的仍是 ``get_model`` 返回的缓存实例，
    所以这里每进程只多出一个轻量对象，不额外占连接池。
    """
    gateway, model_id = parse_model_ref(model_ref)
    return _build_client(model_ref, model_id, temperature, streaming=True, client_cls=client_cls)


def get_model(
    model_ref: str | None = None, /, temperature: float | None = None
) -> ChatOpenAI | FakeToolModel:
    """获取 LLM 实例（单飞缓存），agent 层使用。

    model_ref 形如 ``<gateway>:<model_id>``；缺省用 ``settings.DEFAULT_MODEL``。
    """
    if model_ref is None:
        model_ref = settings.DEFAULT_MODEL

    temp = settings.TEMP_DEFAULT if temperature is None else temperature

    # 假模型刻意不进缓存：FakeToolModel 有状态，共享会让响应互相穿插（见 core.cache 文档）
    if parse_model_ref(model_ref)[0] is Gateway.FAKE:
        return FakeToolModel(responses=["This is a test response from the fake model."])

    return _cached_client(model_ref, temp, streaming=True)


def get_llm(
    streaming: bool = False,
    temperature: float = 0.3,
    model_ref: str | None = None,
    disable_thinking: bool = False,
) -> ChatOpenAI | FakeToolModel:
    """获取 LLM 实例（RAG 检索链使用），模型按三级优先级解析。

    **优先级**：``model_ref`` 参数 > ``configurable.model``（用户在下拉里选的）>
    ``settings.LLM_MODEL``（进程级默认）。

    中间这一级是 2026-11-09 补的：此前检索链固定读 ``LLM_MODEL``，用户在界面上
    换模型只影响回答措辞，**意图分类 / 查询改写 / HyDE 仍用旧模型** —— 检索口径与
    回答口径分家，换更强的模型拿不到更好的检索结果。加上之后「换模型」才作用于
    整条知识问答链路。

    ``configurable.model`` 的读取必须容错（见 :func:`config_model_ref`）：
    离线评测、脚本、直接调工具时没有 runnable 上下文，读不到就回落 ``LLM_MODEL``。

    默认非流式 —— 与全部 RAG 调用点一致；需要流式时显式传 ``streaming=True``。

    ``model_ref``：显式覆盖模型（形如 ``<gateway>:<model_id>``），**优先级最高**。
    供「同一进程里必须用指定模型、不受用户选择影响」的场景，目前唯一用户是
    RAGAS judge（`settings.ragas_judge_model`，默认仍跟随 ``LLM_MODEL``）。
    —— 之所以要能覆盖：judge 与检索链/生成的**配额是按模型分配的**，实测
    `qwen3.8-flash` 免费额度用尽而其余模型可用；若不能分离，judge 只能被迫换掉
    整条链的口径。

    ``disable_thinking``：强制关闭思考模式。同样给 judge 用 —— RAGAS 的
    `answer_relevancy` 需要 `n>1`，DashScope 在 thinking 开启时拒绝 `n>1`。

    ``LLM_MODEL`` 指向 fake 网关时返回 ``FakeToolModel``（与 ``get_model`` 同款处理）。

    **为什么必须补这个分支**：本函数此前直接走 ``_cached_client``，**没有 fake 分支**，
    而 ``get_model``（agent 层）有。后果是 ``USE_FAKE_MODEL=true`` 只让 agent 层变假，
    RAG 检索链仍去构造真实客户端：

    - 本地 ``.env`` 配了真实 key 时 → **真的调用线上模型**。检索链的 decompose / HyDE
      用温度 0.3，于是"评测"结果每次不同且产生费用 —— 基线失去可复现性。
    - CI 无 key 时 → ``openai.OpenAIError: Missing credentials`` 直接抛出，
      实测 40 条门禁 query 里有 6 条因此崩溃（异常一路穿透到
      ``aretrieve_evidence_raw`` 之外）。

    ``FakeToolModel`` 无法满足 structured output，因此 ``call_structured_*`` 会返回 None、
    检索链回落到规则路径 —— 这正是无外部依赖评测想要的行为。
    """
    ref = model_ref or config_model_ref() or settings.LLM_MODEL
    # 与 get_model 同理：FakeToolModel 有状态（responses 队列会被消费），不进缓存
    if parse_model_ref(ref)[0] is Gateway.FAKE:
        return FakeToolModel(responses=["This is a test response from the fake model."])
    return _cached_client(ref, temperature, streaming=streaming, disable_thinking=disable_thinking)
