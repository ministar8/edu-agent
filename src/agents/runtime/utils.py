"""Agent 共享工具：自定义流事件等。"""

from typing import Any

from langchain_core.messages import ChatMessage
from langgraph.types import StreamWriter
from pydantic import BaseModel, Field


class CustomData(BaseModel):
    """Agent 通过 custom 流模式下发的结构化数据。"""

    data: dict[str, Any] = Field(description="自定义数据载荷。")

    def to_langchain(self) -> ChatMessage:
        """包成 ``role="custom"`` 的 ChatMessage，供 custom 流下发。"""
        return ChatMessage(content=[self.data], role="custom")

    def dispatch(self, writer: StreamWriter) -> None:
        """经 graph 的 stream writer 发出。

        非流式上下文（直接调工具、离线评测）拿不到 writer，调用方需先守卫 ——
        见 ``agents.runtime.tools._sinks`` 的两个工厂。
        """
        writer(self.to_langchain())
