"""出题与批改工具：对话路径的业务入口。

两个工具都在函数内延迟 import `specialists` —— 本包顶层禁止 import
specialists / orchestration（见 ``agents/runtime/__init__.py`` 的依赖方向约定），
否则 ``specialists → runtime.tools → specialists`` 成环。
"""

from __future__ import annotations

from langchain_core.runnables import RunnableConfig
from langchain_core.tools import tool

from agents.runtime.tools._search import retrieve_payload

# 工具失败文案统一用「动作失败：原因」全角冒号，便于模型与日志对齐
_ERR_GENERATE = "出题失败"
_ERR_GRADE = "批改失败"


@tool("generate_practice_questions")
async def agenerate_practice_questions(
    topic: str,
    count: int = 1,
    difficulty: str = "mixed",
    config: RunnableConfig | None = None,
) -> str:
    """按知识点生成练习题（选择/填空/简答/综合）。返回已排版的题目文本。

    与专用出题 API 共用同一结构化生成核心；本工具只负责对话展示。
    difficulty: basic | medium | hard | mixed
    """
    # 延迟导入：question 依赖本模块的 asearch_question_templates
    from agents.specialists.question import agenerate_question_set, format_questions_for_chat
    from memory.remember import record_question, thread_id_from_config, user_id_from_config

    try:
        result = await agenerate_question_set(topic=topic, count=count, difficulty=difficulty)
    except Exception as e:
        return f"{_ERR_GENERATE}：{e}"
    uid = user_id_from_config(config)
    batch_id = ""
    if uid:
        _, batch_id = await record_question(
            user_id=uid,
            topic=topic,
            thread_id=thread_id_from_config(config),
            agent_path="chat_question",
            count=count,
        )
    body = format_questions_for_chat(result)
    if batch_id:
        body += f"\n\n（练习批次 batch_id: `{batch_id}`，批改时可带上以便关联）"
    return body


@tool("grade_student_answer")
async def agrade_student_answer(
    stem: str,
    user_answer: str,
    standard_answer: str = "",
    config: RunnableConfig | None = None,
) -> str:
    """对单题学生作答打分（与专用批改 API 共用 grading_core）。

    stem 必须是**题干本身**，不要包含标准答案或解析。
    standard_answer 可空：为空时会先用题干检索知识库作为评分依据。
    返回已排版的评分/反馈文本，不要自行编造分数。
    """
    from agents.specialists.grading import agrade_answer, format_grading_for_chat
    from memory.remember import (
        batch_id_from_config,
        record_grade,
        thread_id_from_config,
        user_id_from_config,
    )

    std = standard_answer
    if not std.strip():
        payload = await retrieve_payload(stem)
        if payload.get("status") == "ok":
            std = str(payload.get("context") or "")
        elif payload.get("status") == "error":
            return f"{_ERR_GRADE}：检索标准答案失败（{payload.get('error') or '未知错误'}）"
    try:
        result = await agrade_answer(stem=stem, user_answer=user_answer, standard_answer=std)
    except Exception as e:
        return f"{_ERR_GRADE}：{e}"
    uid = user_id_from_config(config)
    if uid:
        await record_grade(
            user_id=uid,
            # `topic` 保留原语义（题干截断）**仅作 legacy 兼容**，不参与 Memory 语义；
            # Memory 聚合的唯一事实源是下面的 `knowledge_points`（2026-10-06 Phase 1.5）。
            topic=stem[:80],
            score=float(result.score),
            error_analysis=result.error_analysis or "",
            stem=stem,
            knowledge_points=result.knowledge_points,
            thread_id=thread_id_from_config(config),
            agent_path="chat_grade",
            batch_id=batch_id_from_config(config),
        )
    return format_grading_for_chat(result)
