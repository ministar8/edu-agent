"""
edu 考研 408 辅导 Agent FastAPI 后端服务入口。
提供对话（标准 / SSE 流式）、多会话管理、考生画像与记忆、错题本/薄弱点/学习计划、子代理状态接口。
"""

from __future__ import annotations

import json
import os
import sys
from typing import Any

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import uvicorn
from chat_service import ChatService
from config import Config, project_root
from fastapi import FastAPI
from fastapi.responses import FileResponse, StreamingResponse
from mcp_server.mcp_coach_server import CoachService
from pydantic import BaseModel, Field

conf = Config()

app = FastAPI(
    title="edu 考研 408 辅导 Agent API",
    description="基于 A2A + MCP + Planning/ReAct 的考研 408 智能辅导系统",
    version="1.0.0",
)

chat_service = ChatService()
coach_service = CoachService()


# ==================== 请求模型 ====================


class ChatRequest(BaseModel):
    message: str
    user_id: str | None = None
    session_id: str | None = None


class ProfileRequest(BaseModel):
    profile: dict[str, Any] = Field(default_factory=dict)
    user_id: str | None = None
    session_id: str | None = None


class ClearMemoryRequest(BaseModel):
    user_id: str | None = None
    session_id: str | None = None
    clear_profile: bool = False


class CreateSessionRequest(BaseModel):
    user_id: str | None = None
    title: str | None = None
    subject: str | None = None


class ReviewWrongRequest(BaseModel):
    quality: int = Field(..., ge=0, le=5, description="SM-2 掌握评分 0-5")
    note: str | None = None
    user_id: str | None = None


class UpdateTaskStatusRequest(BaseModel):
    status: str = Field(..., pattern="^(pending|done|skipped)$")
    actual_minutes: int | None = None
    user_id: str | None = None


# ==================== 页面与健康检查 ====================


@app.get("/")
async def index():
    """返回前端页面"""
    static_dir = os.path.join(project_root, "static")
    return FileResponse(os.path.join(static_dir, "index.html"))


@app.get("/api/health")
async def health():
    """健康检查"""
    return {
        "status": "ok",
        "service": "edu",
        "database": conf.database,
        "db_connected": chat_service._db_conn is not None,
    }


# ==================== 对话接口 ====================


@app.post("/api/chat")
async def chat(request: ChatRequest):
    """标准对话接口"""
    mem = chat_service.get_memory(
        user_id=request.user_id, session_id=request.session_id
    )
    response = await chat_service.chat(
        request.message, user_id=mem.user_id, session_id=mem.session_id
    )
    return {
        "status": "success",
        "user_id": mem.user_id,
        "session_id": mem.session_id,
        "message": response,
    }


async def sse_generator(
    message: str, user_id: str | None = None, session_id: str | None = None
):
    """SSE 流式生成器"""
    async for chunk in chat_service.chat_stream(
        message, user_id=user_id, session_id=session_id
    ):
        yield f"data: {json.dumps({'chunk': chunk}, ensure_ascii=False)}\n\n"
    yield "data: [DONE]\n\n"


@app.post("/api/chat/stream")
async def chat_stream(request: ChatRequest):
    """SSE 流式对话接口"""
    return StreamingResponse(
        sse_generator(
            request.message, user_id=request.user_id, session_id=request.session_id
        ),
        media_type="text/event-stream",
    )


# ==================== 会话管理接口 ====================


@app.get("/api/sessions")
async def list_sessions(
    user_id: str | None = None, limit: int = 20, include_archived: bool = False
):
    """获取当前用户的会话列表"""
    sessions = chat_service.list_sessions(
        user_id=user_id, limit=limit, include_archived=include_archived
    )
    return {"status": "success", "data": sessions}


@app.post("/api/sessions")
async def create_session(request: CreateSessionRequest | None = None):
    """新建会话"""
    req = request or CreateSessionRequest()
    session_info = chat_service.create_session(
        user_id=req.user_id, title=req.title, subject=req.subject
    )
    return {"status": "success", "data": session_info}


@app.post("/api/sessions/{session_id}/archive")
async def archive_session(session_id: str, user_id: str | None = None):
    """归档会话"""
    chat_service.archive_session(session_id=session_id, user_id=user_id)
    return {"status": "success", "message": f"会话 {session_id} 已归档"}


# ==================== 记忆与考生画像接口 ====================


@app.get("/api/memory")
async def get_memory(user_id: str | None = None, session_id: str | None = None):
    """获取当前会话记忆与考生画像"""
    return {
        "status": "success",
        "data": chat_service.get_memory_state(
            user_id=user_id, session_id=session_id
        ),
    }


@app.post("/api/memory/clear")
async def clear_memory(request: ClearMemoryRequest | None = None):
    """清空当前会话记忆（默认保留考生画像）"""
    req = request or ClearMemoryRequest()
    chat_service.clear_memory(
        user_id=req.user_id,
        session_id=req.session_id,
        clear_profile=req.clear_profile,
    )
    return {"status": "success", "message": "会话记忆已清空"}


@app.post("/api/memory/profile")
async def update_profile(request: ProfileRequest):
    """更新考生画像"""
    chat_service.update_user_profile(
        request.profile, user_id=request.user_id, session_id=request.session_id
    )
    return {"status": "success", "message": "考生画像已更新"}


# ==================== 错题本、薄弱点与学习计划接口 ====================


@app.get("/api/wrong-questions")
async def list_wrong_questions(
    user_id: str | None = None,
    subject: str | None = None,
    mastery_status: str | None = None,
    due_only: bool = False,
    limit: int = 20,
):
    """查询错题本列表"""
    raw = coach_service.query_wrong_questions(
        user_id=user_id,
        subject=subject,
        mastery_status=mastery_status,
        due_only=due_only,
        limit=limit,
    )
    return json.loads(raw)


@app.post("/api/wrong-questions/{question_id}/review")
async def review_wrong_question(question_id: str, request: ReviewWrongRequest):
    """错题复习打卡（SM-2 算法更新下次复习时间）"""
    raw = coach_service.review_wrong_question(
        question_id=question_id,
        quality=request.quality,
        note=request.note,
        user_id=request.user_id,
    )
    return json.loads(raw)


@app.get("/api/mastery/weak")
async def get_weak_points(
    user_id: str | None = None, subject: str | None = None, limit: int = 10
):
    """获取薄弱知识点排行"""
    raw = coach_service.get_weak_knowledge_points(
        user_id=user_id, subject=subject, limit=limit
    )
    return json.loads(raw)


@app.get("/api/plans/today")
async def get_today_plan_tasks(
    user_id: str | None = None, target_date: str | None = None
):
    """查询今日（或指定日期）学习任务"""
    raw = coach_service.get_today_tasks(target_date=target_date, user_id=user_id)
    return json.loads(raw)


@app.post("/api/plans/tasks/{task_id}/status")
async def update_plan_task_status(task_id: int, request: UpdateTaskStatusRequest):
    """更新学习任务完成状态"""
    raw = coach_service.update_task_status(
        task_id=task_id,
        status=request.status,
        actual_minutes=request.actual_minutes,
        user_id=request.user_id,
    )
    return json.loads(raw)


# ==================== A2A 子代理信息 ====================


@app.get("/api/agents")
async def get_agents():
    """获取子代理卡片信息与在线状态"""
    return {"status": "success", "data": chat_service.get_agent_cards()}


if __name__ == "__main__":
    uvicorn.run(app, host=conf.api_host, port=conf.api_port, log_level="info")
