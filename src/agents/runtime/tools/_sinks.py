"""SSE 回调注入：检索阶段进度与引用来源下发。

为什么放在 agents 层而不是 `rag/`：检索链是纯计算层，不该知道 SSE 的存在；
由这一层把回调注入进去，UI 关注点就留在上层。

两个工厂都**必须守卫 `get_stream_writer()`** —— 它内部读 runnable 上下文，
在没有 graph 上下文时（直接调用工具、离线评测、脚本）会抛
``RuntimeError: Called get_config outside of a runnable context``。
不守卫的话检索链会崩在「进度上报」这种锦上添花的事情上；返回 None 时
`rag/` 走 no-op 分支，检索行为与加这个功能之前完全一致。
"""

from __future__ import annotations

import logging
from collections.abc import Callable

from langgraph.config import get_stream_writer

from agents.runtime.utils import CustomData
from rag.retrieval.retriever import StageSink
from schema.evidence import RetrievalResult

logger = logging.getLogger(__name__)


def stage_sink() -> StageSink | None:
    """把「检索阶段进度」接到 SSE 的回调；拿不到 writer 时返回 None。"""
    try:
        writer = get_stream_writer()
    except Exception:
        # 拿不到 writer 是正常情况（非流式调用），绝不能影响检索
        logger.debug("无 stream writer，跳过检索阶段进度上报", exc_info=True)
        return None

    def emit(stage: str) -> None:
        CustomData(data={"kind": "retrieval_stage", "stage": stage}).dispatch(writer)

    return emit


def docs_sink() -> Callable[[RetrievalResult], None] | None:
    """把「检索到的来源文档」接到 SSE 的回调；拿不到 writer 时返回 None。

    引用溯源 UI 的数据源：前端在 `custom` 流上按 ``kind == "retrieval_docs"``
    收集，回答渲染完成后折叠展示（文件名 + 章节路径 + 分数 + 摘录）。
    发端在这里、收端在 ``static/app.js``。
    """
    try:
        writer = get_stream_writer()
    except Exception:
        logger.debug("无 stream writer，跳过引用来源下发", exc_info=True)
        return None

    def emit(result: RetrievalResult) -> None:
        # 没有 docs（empty / error）就不发 —— 前端据此不必处理空列表
        if not result.docs:
            return
        CustomData(
            data={
                "kind": "retrieval_docs",
                "query": result.query,
                # mode="json" 保证可 JSON 序列化（前端按普通对象消费）
                "docs": [doc.model_dump(mode="json") for doc in result.docs],
            }
        ).dispatch(writer)

    return emit
