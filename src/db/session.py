"""用户库（edu_agent.db）的 engine、会话工厂与建表逻辑。

Base 在 ``db.base``，本模块只负责连接与会话；模型注册由 ``init_db`` 显式触发，
导入本模块不会顺带把模型定义拉进来。
"""

from __future__ import annotations

from collections.abc import Generator
from pathlib import Path

from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker

from db.base import Base

PROJECT_ROOT = Path(__file__).resolve().parents[2]
# 用户库与 checkpointer/store 同目录：data/sqlite/（gitignored 运行态）
DB_PATH = PROJECT_ROOT / "data" / "sqlite" / "edu_agent.db"
DATABASE_URL = f"sqlite:///{DB_PATH}"

engine = create_engine(
    DATABASE_URL,
    echo=False,
    connect_args={"check_same_thread": False},
)
SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)

__all__ = [
    "Base",
    "DATABASE_URL",
    "DB_PATH",
    "SessionLocal",
    "engine",
    "get_db",
    "init_db",
]


def init_db() -> None:
    """建表（幂等）。

    ``create_all`` 只建缺失的表，**不会**给已有表加列 —— 加字段需手动
    ``ALTER TABLE`` 或删库重建。函数内导入 models 是为了触发模型向
    ``Base.metadata`` 注册，否则这里只能看到一份空元数据。
    """
    import db.models  # noqa: F401  导入即注册全部模型

    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    Base.metadata.create_all(bind=engine)


def get_db() -> Generator[Session, None, None]:
    """FastAPI 依赖：每请求一个会话，用完即关。

    刻意用同步生成器：内部是阻塞的 SQLAlchemy 调用，FastAPI 会把它放进
    线程池执行，不占用事件循环。
    """
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
