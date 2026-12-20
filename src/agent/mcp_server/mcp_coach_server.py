"""
错题本、薄弱点诊断与复习计划 MCP Server（端口 8003）。
对接 edu.wrong_questions / knowledge_mastery / study_plans / plan_tasks，
内置 SM-2 间隔重复复习算法。
"""

from __future__ import annotations

import json
import os
import sys
from datetime import date, datetime, timedelta
from decimal import Decimal
from urllib.parse import urlparse

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import mysql.connector
import uvicorn
from config import Config
from create_logger import logger
from python_a2a import FastMCP, create_fastapi_app
from utils.format import DateEncoder, default_encoder

conf = Config()


def compute_sm2(
    quality: int,
    ease_factor: float,
    interval_days: int,
    correct_streak: int,
) -> dict:
    """
    SM-2 间隔重复算法（纯函数）。
    quality: 0-5（>=3 表示本次回忆成功，<3 表示遗忘/答错）
    """
    q = max(0, min(5, int(quality)))
    ef = float(ease_factor)

    if q < 3:
        new_streak = 0
        new_interval = 1
        status = "reviewing"
    else:
        new_streak = int(correct_streak) + 1
        if new_streak == 1:
            new_interval = 1
        elif new_streak == 2:
            new_interval = 6
        else:
            new_interval = max(1, round(int(interval_days) * ef))
        status = "mastered" if new_streak >= 3 and new_interval >= 14 else "reviewing"

    new_ef = ef + (0.1 - (5 - q) * (0.08 + (5 - q) * 0.02))
    new_ef = round(max(1.30, new_ef), 2)

    return {
        "ease_factor": new_ef,
        "interval_days": new_interval,
        "correct_streak": new_streak,
        "mastery_status": status,
    }


class CoachService:
    """错题本、掌握度诊断与学习计划管理服务"""

    def __init__(self):
        self._conn = None

    def _get_conn(self):
        if self._conn is None or not self._conn.is_connected():
            self._conn = mysql.connector.connect(**conf.get_mysql_config())
        else:
            self._conn.ping(reconnect=True)
        return self._conn

    @staticmethod
    def _serialize_rows(rows: list[dict]) -> list[dict]:
        for row in rows:
            for k, v in row.items():
                if isinstance(v, (date, datetime, timedelta, Decimal)):
                    row[k] = default_encoder(v)
        return rows

    def _ensure_user(self, cursor, user_id: str):
        cursor.execute(
            "INSERT IGNORE INTO users (user_id, username, nickname) VALUES (%s, %s, %s)",
            (user_id, user_id, user_id),
        )

    # ---- 错题本 ----

    def query_wrong_questions(
        self,
        user_id: str | None = None,
        subject: str | None = None,
        mastery_status: str | None = None,
        due_only: bool = False,
        limit: int = 10,
    ) -> str:
        """查询考生错题本（支持按科目、掌握状态、是否到期复习筛选）"""
        uid = user_id or conf.default_user_id
        try:
            conn = self._get_conn()
            cursor = conn.cursor(dictionary=True)
            sql = (
                "SELECT w.id, w.question_id, q.subject, q.exam_year, q.question_type, "
                "q.primary_kp, q.stem, w.error_reason, w.note, w.wrong_count, "
                "w.correct_streak, w.mastery_status, w.interval_days, w.next_review_at "
                "FROM wrong_questions w "
                "JOIN questions q ON w.question_id = q.question_id "
                "WHERE w.user_id = %s"
            )
            params: list = [uid]
            if subject:
                sql += " AND q.subject = %s"
                params.append(subject.lower())
            if mastery_status:
                sql += " AND w.mastery_status = %s"
                params.append(mastery_status.lower())
            else:
                sql += " AND w.mastery_status != 'archived'"
            if due_only:
                sql += " AND (w.next_review_at IS NULL OR w.next_review_at <= NOW())"
            sql += " ORDER BY w.next_review_at ASC, w.wrong_count DESC LIMIT %s"
            params.append(max(1, min(int(limit), 50)))

            cursor.execute(sql, params)
            rows = self._serialize_rows(cursor.fetchall())
            cursor.close()
            if not rows:
                return json.dumps(
                    {"status": "no_data", "message": "当前条件下没有错题记录。"},
                    ensure_ascii=False,
                )
            return json.dumps(
                {"status": "success", "count": len(rows), "data": rows},
                cls=DateEncoder,
                ensure_ascii=False,
            )
        except Exception as e:
            logger.error(f"查询错题本失败: {e}")
            return json.dumps({"status": "error", "message": str(e)}, ensure_ascii=False)

    def upsert_wrong_question(
        self,
        question_id: str,
        error_reason: str | None = None,
        note: str | None = None,
        user_id: str | None = None,
    ) -> str:
        """将题目加入错题本或更新错因与笔记"""
        uid = user_id or conf.default_user_id
        try:
            conn = self._get_conn()
            cursor = conn.cursor()
            self._ensure_user(cursor, uid)
            now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            next_review = (datetime.now() + timedelta(days=1)).strftime("%Y-%m-%d %H:%M:%S")
            cursor.execute(
                """
                INSERT INTO wrong_questions
                    (user_id, question_id, error_reason, note, wrong_count, correct_streak,
                     mastery_status, interval_days, next_review_at, last_wrong_at)
                VALUES (%s, %s, %s, %s, 1, 0, 'new', 1, %s, %s)
                ON DUPLICATE KEY UPDATE
                    error_reason = COALESCE(VALUES(error_reason), error_reason),
                    note = COALESCE(VALUES(note), note),
                    wrong_count = wrong_count + 1,
                    correct_streak = 0,
                    mastery_status = 'reviewing',
                    interval_days = 1,
                    next_review_at = VALUES(next_review_at),
                    last_wrong_at = VALUES(last_wrong_at)
                """,
                (uid, question_id, error_reason, note, next_review, now_str),
            )
            conn.commit()
            cursor.close()
            return json.dumps(
                {
                    "status": "success",
                    "question_id": question_id,
                    "next_review_at": next_review,
                    "message": f"题目 {question_id} 已加入/更新至错题本。",
                },
                ensure_ascii=False,
            )
        except Exception as e:
            logger.error(f"写入错题本失败: {e}")
            return json.dumps({"status": "error", "message": str(e)}, ensure_ascii=False)

    def review_wrong_question(
        self,
        question_id: str,
        quality: int,
        note: str | None = None,
        user_id: str | None = None,
    ) -> str:
        """根据本次复习评分（0-5）使用 SM-2 更新错题状态与下次复习时间"""
        uid = user_id or conf.default_user_id
        try:
            conn = self._get_conn()
            cursor = conn.cursor(dictionary=True)
            cursor.execute(
                "SELECT ease_factor, interval_days, correct_streak "
                "FROM wrong_questions WHERE user_id = %s AND question_id = %s",
                (uid, question_id),
            )
            row = cursor.fetchone()
            cursor.close()
            if not row:
                return json.dumps(
                    {"status": "no_data", "message": f"错题本中未找到题目 {question_id}。"},
                    ensure_ascii=False,
                )

            sm2 = compute_sm2(
                quality=quality,
                ease_factor=float(row["ease_factor"]),
                interval_days=int(row["interval_days"]),
                correct_streak=int(row["correct_streak"]),
            )
            now = datetime.now()
            next_review = (now + timedelta(days=sm2["interval_days"])).strftime(
                "%Y-%m-%d %H:%M:%S"
            )
            now_str = now.strftime("%Y-%m-%d %H:%M:%S")

            w_cursor = conn.cursor()
            w_cursor.execute(
                """
                UPDATE wrong_questions
                SET ease_factor = %s,
                    interval_days = %s,
                    correct_streak = %s,
                    mastery_status = %s,
                    next_review_at = %s,
                    last_review_at = %s,
                    note = COALESCE(%s, note)
                WHERE user_id = %s AND question_id = %s
                """,
                (
                    sm2["ease_factor"],
                    sm2["interval_days"],
                    sm2["correct_streak"],
                    sm2["mastery_status"],
                    next_review,
                    now_str,
                    note,
                    uid,
                    question_id,
                ),
            )
            conn.commit()
            w_cursor.close()
            return json.dumps(
                {
                    "status": "success",
                    "question_id": question_id,
                    **sm2,
                    "next_review_at": next_review,
                },
                ensure_ascii=False,
            )
        except Exception as e:
            logger.error(f"更新错题复习状态失败: {e}")
            return json.dumps({"status": "error", "message": str(e)}, ensure_ascii=False)

    # ---- 薄弱点诊断 ----

    def get_weak_knowledge_points(
        self,
        user_id: str | None = None,
        subject: str | None = None,
        limit: int = 10,
    ) -> str:
        """按掌握度从低到高查询考生的薄弱知识点"""
        uid = user_id or conf.default_user_id
        try:
            conn = self._get_conn()
            cursor = conn.cursor(dictionary=True)
            sql = (
                "SELECT m.kp_id, k.name, k.subject, k.importance, m.mastery_score, "
                "m.practice_count, m.correct_count, m.wrong_count, m.last_practiced_at "
                "FROM knowledge_mastery m "
                "JOIN knowledge_points k ON m.kp_id = k.kp_id "
                "WHERE m.user_id = %s"
            )
            params: list = [uid]
            if subject:
                sql += " AND k.subject = %s"
                params.append(subject.lower())
            sql += " ORDER BY m.mastery_score ASC, m.wrong_count DESC LIMIT %s"
            params.append(max(1, min(int(limit), 30)))

            cursor.execute(sql, params)
            rows = self._serialize_rows(cursor.fetchall())
            cursor.close()
            if not rows:
                return json.dumps(
                    {"status": "no_data", "message": "暂无知识点掌握度统计数据。"},
                    ensure_ascii=False,
                )
            return json.dumps(
                {"status": "success", "count": len(rows), "data": rows},
                cls=DateEncoder,
                ensure_ascii=False,
            )
        except Exception as e:
            logger.error(f"查询薄弱知识点失败: {e}")
            return json.dumps({"status": "error", "message": str(e)}, ensure_ascii=False)

    # ---- 学习计划与每日任务 ----

    def create_study_plan(
        self,
        title: str,
        start_date: str,
        end_date: str,
        stage: str | None = None,
        goal: str | None = None,
        tasks_json: str | None = None,
        user_id: str | None = None,
    ) -> str:
        """创建复习计划，并可一次性写入每日任务列表（tasks_json 为 JSON 数组）"""
        uid = user_id or conf.default_user_id
        try:
            conn = self._get_conn()
            cursor = conn.cursor()
            self._ensure_user(cursor, uid)
            cursor.execute(
                """
                INSERT INTO study_plans (user_id, title, stage, goal, start_date, end_date, status, generated_by)
                VALUES (%s, %s, %s, %s, %s, %s, 'active', 'agent')
                """,
                (uid, title, stage, goal, start_date, end_date),
            )
            plan_id = cursor.lastrowid

            inserted_tasks = 0
            if tasks_json:
                tasks = json.loads(tasks_json) if isinstance(tasks_json, str) else tasks_json
                for idx, t in enumerate(tasks or []):
                    cursor.execute(
                        """
                        INSERT INTO plan_tasks (
                            plan_id, user_id, task_date, subject, kp_id, task_type,
                            title, description, target_minutes, target_question_count, sort_order
                        ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                        """,
                        (
                            plan_id,
                            uid,
                            t.get("task_date", start_date),
                            t.get("subject"),
                            t.get("kp_id"),
                            t.get("task_type", "learn"),
                            t.get("title", "学习任务"),
                            t.get("description"),
                            t.get("target_minutes"),
                            t.get("target_question_count"),
                            idx,
                        ),
                    )
                    inserted_tasks += 1

            conn.commit()
            cursor.close()
            return json.dumps(
                {
                    "status": "success",
                    "plan_id": plan_id,
                    "title": title,
                    "tasks_created": inserted_tasks,
                },
                ensure_ascii=False,
            )
        except Exception as e:
            logger.error(f"创建学习计划失败: {e}")
            return json.dumps({"status": "error", "message": str(e)}, ensure_ascii=False)

    def get_today_tasks(
        self, target_date: str | None = None, user_id: str | None = None
    ) -> str:
        """查询指定日期（默认今天）的学习任务"""
        uid = user_id or conf.default_user_id
        day = target_date or date.today().strftime("%Y-%m-%d")
        try:
            conn = self._get_conn()
            cursor = conn.cursor(dictionary=True)
            cursor.execute(
                "SELECT id, plan_id, task_date, subject, kp_id, task_type, title, "
                "description, target_minutes, actual_minutes, target_question_count, status "
                "FROM plan_tasks "
                "WHERE user_id = %s AND task_date = %s "
                "ORDER BY sort_order ASC, id ASC",
                (uid, day),
            )
            rows = self._serialize_rows(cursor.fetchall())
            cursor.close()
            if not rows:
                return json.dumps(
                    {"status": "no_data", "message": f"{day} 暂无安排的学习任务。"},
                    ensure_ascii=False,
                )
            return json.dumps(
                {"status": "success", "date": day, "count": len(rows), "data": rows},
                cls=DateEncoder,
                ensure_ascii=False,
            )
        except Exception as e:
            logger.error(f"查询学习任务失败: {e}")
            return json.dumps({"status": "error", "message": str(e)}, ensure_ascii=False)

    def update_task_status(
        self,
        task_id: int,
        status: str,
        actual_minutes: int | None = None,
        user_id: str | None = None,
    ) -> str:
        """更新每日任务状态（pending / done / skipped）"""
        uid = user_id or conf.default_user_id
        try:
            conn = self._get_conn()
            cursor = conn.cursor()
            completed_at = (
                datetime.now().strftime("%Y-%m-%d %H:%M:%S")
                if status == "done"
                else None
            )
            cursor.execute(
                "UPDATE plan_tasks "
                "SET status = %s, actual_minutes = COALESCE(%s, actual_minutes), "
                "completed_at = %s "
                "WHERE id = %s AND user_id = %s",
                (status, actual_minutes, completed_at, int(task_id), uid),
            )
            affected = cursor.rowcount
            conn.commit()
            cursor.close()
            if affected == 0:
                return json.dumps(
                    {"status": "no_data", "message": f"未找到任务 #{task_id}。"},
                    ensure_ascii=False,
                )
            return json.dumps(
                {"status": "success", "task_id": int(task_id), "new_status": status},
                ensure_ascii=False,
            )
        except Exception as e:
            logger.error(f"更新任务状态失败: {e}")
            return json.dumps({"status": "error", "message": str(e)}, ensure_ascii=False)


def create_coach_mcp_server():
    coach_mcp = FastMCP(name="CoachTools")
    service = CoachService()

    @coach_mcp.tool(
        name="query_wrong_questions",
        description=(
            "查询考生错题本。参数：user_id(可选), subject(可选: ds/co/os/cn), "
            "mastery_status(可选: new/reviewing/mastered), due_only(是否仅看今日到期复习，默认False), limit(默认10)"
        ),
    )
    def tool_query_wrong_questions(
        user_id: str | None = None,
        subject: str | None = None,
        mastery_status: str | None = None,
        due_only: bool = False,
        limit: int = 10,
    ) -> str:
        return service.query_wrong_questions(
            user_id, subject, mastery_status, due_only, limit
        )

    @coach_mcp.tool(
        name="upsert_wrong_question",
        description=(
            "将题目加入错题本或更新错因与笔记。"
            "参数：question_id, error_reason(concept/calculation/careless/timeout/unfamiliar/other), note(笔记), user_id(可选)"
        ),
    )
    def tool_upsert_wrong_question(
        question_id: str,
        error_reason: str | None = None,
        note: str | None = None,
        user_id: str | None = None,
    ) -> str:
        return service.upsert_wrong_question(question_id, error_reason, note, user_id)

    @coach_mcp.tool(
        name="review_wrong_question",
        description=(
            "记录一次错题复习结果，按 SM-2 算法计算下次复习时间。"
            "参数：question_id, quality(0-5分，>=3为掌握较好，<3需重新复习), note(可选), user_id(可选)"
        ),
    )
    def tool_review_wrong_question(
        question_id: str,
        quality: int,
        note: str | None = None,
        user_id: str | None = None,
    ) -> str:
        return service.review_wrong_question(question_id, quality, note, user_id)

    @coach_mcp.tool(
        name="get_weak_knowledge_points",
        description=(
            "诊断考生薄弱知识点（按掌握度从低到高排序）。"
            "参数：user_id(可选), subject(可选: ds/co/os/cn), limit(默认10)"
        ),
    )
    def tool_get_weak_knowledge_points(
        user_id: str | None = None,
        subject: str | None = None,
        limit: int = 10,
    ) -> str:
        return service.get_weak_knowledge_points(user_id, subject, limit)

    @coach_mcp.tool(
        name="create_study_plan",
        description=(
            "为考生创建 408 复习计划及每日任务。"
            "参数：title(计划名), start_date(YYYY-MM-DD), end_date(YYYY-MM-DD), "
            "stage(foundation/enhance/sprint), goal(目标), "
            "tasks_json(可选JSON数组，元素含 task_date/subject/kp_id/task_type/title/target_minutes), user_id(可选)"
        ),
    )
    def tool_create_study_plan(
        title: str,
        start_date: str,
        end_date: str,
        stage: str | None = None,
        goal: str | None = None,
        tasks_json: str | None = None,
        user_id: str | None = None,
    ) -> str:
        return service.create_study_plan(
            title, start_date, end_date, stage, goal, tasks_json, user_id
        )

    @coach_mcp.tool(
        name="get_today_tasks",
        description="查询指定日期（默认今天）的学习计划任务。参数：target_date(YYYY-MM-DD，可选), user_id(可选)",
    )
    def tool_get_today_tasks(
        target_date: str | None = None, user_id: str | None = None
    ) -> str:
        return service.get_today_tasks(target_date, user_id)

    @coach_mcp.tool(
        name="update_task_status",
        description="更新某条学习任务状态。参数：task_id, status(pending/done/skipped), actual_minutes(可选), user_id(可选)",
    )
    def tool_update_task_status(
        task_id: int,
        status: str,
        actual_minutes: int | None = None,
        user_id: str | None = None,
    ) -> str:
        return service.update_task_status(task_id, status, actual_minutes, user_id)

    parsed = urlparse(conf.mcp_urls["coach"])
    port = parsed.port or 8003
    logger.info(f"启动错题与计划 MCP 服务: http://127.0.0.1:{port}/mcp")
    app = create_fastapi_app(coach_mcp)
    uvicorn.run(app, host="0.0.0.0", port=port)


if __name__ == "__main__":
    create_coach_mcp_server()
