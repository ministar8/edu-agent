"""进程内 Store 引用：lifespan 注入，业务侧经 get_store() 取用。

避免在 agents/tools 里各自持有连接；未初始化时返回 None，调用方跳过记忆。
"""

from __future__ import annotations

from typing import Any

_store: Any | None = None


def set_store(store: Any | None) -> None:
    """由 lifespan 在启动时注入，退出时传 None 清空。"""
    global _store
    _store = store


def get_store() -> Any | None:
    """取当前 Store；未初始化（或已清理）时返回 None，调用方据此跳过记忆。"""
    return _store
