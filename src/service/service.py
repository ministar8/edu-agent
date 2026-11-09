"""FastAPI 应用装配：lifespan、中间件、错误契约、路由挂载与静态资源。

本模块只做"把各部件装成一个 app"，不含业务路由：

- 业务路由 → ``service.routes``
- SSE 生成器 → ``service.stream``
- 图调用编排与失败守卫 → ``service.guard``
- 认证 → ``service.auth``
"""

import logging
import warnings
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from fastapi import FastAPI, Request, status
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from fastapi.routing import APIRoute
from fastapi.staticfiles import StaticFiles
from langchain_core._api import LangChainBetaWarning

from agents import get_agent, get_all_agent_info
from core import settings
from db import init_db
from memory import initialize_database, initialize_store
from memory.retention import acleanup_all_student_episodes, acleanup_stale_threads
from memory.runtime import set_store
from memory.safe import safe_remember
from service.auth import router as auth_router
from service.errors import CODE_VALIDATION
from service.health import collect_health
from service.routes import router

logger = logging.getLogger(__name__)

# 过滤 LangChain beta 特性告警，避免日志噪音
warnings.filterwarnings("ignore", category=LangChainBetaWarning)


def custom_generate_unique_id(route: APIRoute) -> str:
    """用函数名作为 OpenAPI operationId。"""
    return route.name


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncGenerator[None, None]:
    """启动时初始化追踪、建表，并把 checkpointer / store 挂到各 agent。"""
    # 配置错误必须在启动期暴露：缺 JWT_SECRET 时注册/登录必然 500，
    # 与其让第一个用户撞上，不如让进程直接起不来（容器也会立即重启告警）。
    if not settings.JWT_SECRET:
        raise RuntimeError("JWT_SECRET 未配置，服务拒绝启动（无法签发访问令牌）")

    if settings.export_langsmith_env():
        if settings.LANGCHAIN_API_KEY:
            logger.info(
                "LangSmith tracing enabled (project=%s, endpoint=%s)",
                settings.LANGCHAIN_PROJECT,
                settings.LANGCHAIN_ENDPOINT,
            )
        else:
            logger.warning("LANGCHAIN_TRACING_V2 已开启但缺少 LANGCHAIN_API_KEY，追踪将无法上报")
    else:
        logger.debug("LangSmith tracing disabled")

    init_db()
    async with initialize_database() as saver, initialize_store() as store:
        if hasattr(saver, "setup"):
            await saver.setup()
        set_store(store)
        for a in get_all_agent_info():
            agent = get_agent(a.key)
            agent.checkpointer = saver
            agent.store = store
            logger.info("Agent configured with checkpointer: %s", a.key)
        # 启动时清理过期/超量 episodes；失败不阻断启动
        await safe_remember(lambda: acleanup_all_student_episodes(store), label="episode_retention")
        # 会话 checkpoint 按 TTL 整 thread 清理；超时则本次只清一部分，下次启动继续
        await safe_remember(lambda: acleanup_stale_threads(saver), label="checkpoint_retention")
        try:
            yield
        finally:
            set_store(None)


app = FastAPI(lifespan=lifespan, generate_unique_id_function=custom_generate_unique_id)


@app.exception_handler(RequestValidationError)
async def _on_validation_error(_request: Request, exc: RequestValidationError) -> JSONResponse:
    """把入参校验失败统一成 {code, message} 契约，且不回显原始输入。

    FastAPI 默认返回 ``detail=list``，每条还带 ``input`` 字段 —— 注册/登录时
    密码等敏感值会原样进入响应体。这里只保留定位信息（loc/msg/type）。
    """
    errors = [{"loc": list(e["loc"]), "msg": e["msg"], "type": e["type"]} for e in exc.errors()]
    return JSONResponse(
        status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
        content={
            "detail": {
                "code": CODE_VALIDATION,
                "message": "请求参数校验失败",
                "errors": errors,
            }
        },
    )


_origins = [o.strip() for o in settings.CORS_ORIGINS.split(",") if o.strip()]
app.add_middleware(
    CORSMiddleware,
    allow_origins=_origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.get("/health")
async def health_check() -> dict[str, Any]:
    """健康检查：返回各外部依赖状态。

    永远返回 200（该端点同时被 Docker healthcheck 使用），整体状态放在 body 的 status 字段。
    """
    return await collect_health()


app.include_router(auth_router, prefix="/api")
app.include_router(router, prefix="/api")

# 静态前端（纯 HTML/CSS/JS）：挂在根路径，/api 路由优先级更高
STATIC_DIR = Path(__file__).resolve().parents[2] / "static"
if STATIC_DIR.exists():
    app.mount("/", StaticFiles(directory=str(STATIC_DIR), html=True), name="static")
