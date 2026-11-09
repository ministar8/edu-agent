"""SQLAlchemy 声明式基类。

单独成模块是为了打断 ``models → session`` 的反向依赖：模型只需要 Base，
不该顺带拉起 engine 与会话工厂。
"""

from __future__ import annotations

from sqlalchemy.orm import declarative_base

Base = declarative_base()

__all__ = ["Base"]
