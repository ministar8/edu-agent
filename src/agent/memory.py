"""
edu 考研 408 辅导 Agent 记忆与会话管理模块。

职责：
1. 多用户隔离（user_id）与多会话隔离（session_id）
2. 短期对话记忆（chat_messages，追加写入 + 滚动摘要 chat_sessions.summary）
3. 考生画像管理（user_profiles 强类型字段 + extra_preferences 扩展 KV）
4. 意图与实体查询历史（query_history）
5. 支持 MySQL 持久化，数据库连接不可用时自动降级为纯内存模式
"""

from __future__ import annotations

import json
import uuid
from datetime import datetime
from typing import Any

import pytz
from config import Config
from create_logger import logger

# user_profiles 表的强类型列定义（不包含主键和时间戳）
PROFILE_TYPED_FIELDS = (
    "exam_year",
    "target_school",
    "target_major",
    "target_score_408",
    "current_level",
    "study_stage",
    "daily_minutes",
    "weak_subjects",
    "weak_kp_ids",
    "tutor_mode",
    "extra_preferences",
)

PROFILE_JSON_FIELDS = {"weak_subjects", "weak_kp_ids", "extra_preferences"}
PROFILE_INT_FIELDS = {"exam_year", "target_score_408", "daily_minutes"}

PROFILE_LABELS = {
    "exam_year": "考研年份",
    "target_school": "目标院校",
    "target_major": "目标专业",
    "target_score_408": "408目标分",
    "current_level": "当前基础",
    "study_stage": "备考阶段",
    "daily_minutes": "每日408时长(分钟)",
    "weak_subjects": "薄弱科目",
    "weak_kp_ids": "薄弱知识点",
    "tutor_mode": "辅导风格",
}

STUDY_STAGE_LABELS = {
    "foundation": "基础阶段",
    "enhance": "强化阶段",
    "sprint": "冲刺阶段",
}

TUTOR_MODE_LABELS = {
    "direct": "直接解答",
    "socratic": "苏格拉底引导",
}


def _parse_json_field(value: Any, default: Any) -> Any:
    """安全解析 MySQL JSON 字段（可能返回 str/bytes/已解析对象/None）"""
    if value is None:
        return default
    if isinstance(value, (dict, list)):
        return value
    if isinstance(value, (bytes, bytearray)):
        value = value.decode("utf-8")
    if isinstance(value, str):
        value = value.strip()
        if not value:
            return default
        try:
            return json.loads(value)
        except json.JSONDecodeError:
            return default
    return default


def _to_json_str(value: Any) -> str | None:
    if value is None:
        return None
    return json.dumps(value, ensure_ascii=False)


class ConversationMemory:
    """管理多用户、多会话的对话记忆、考生画像与任务上下文"""

    def __init__(
        self,
        user_id: str | None = None,
        session_id: str | None = None,
        short_term_limit: int = 10,
    ):
        conf = Config()
        self.user_id: str = user_id or conf.default_user_id
        self.session_id: str = session_id or f"sess-{uuid.uuid4().hex[:12]}"
        self.short_term_limit: int = short_term_limit
        self._tz = pytz.timezone(conf.timezone)

        # 内存状态
        self.short_term_messages: list[dict[str, Any]] = []
        self.session_title: str | None = None
        self.session_subject: str | None = None
        self.session_summary: str | None = None
        self.user_profile: dict[str, Any] = self._default_profile()
        self.current_task: dict[str, Any] = {}
        self.entity_history: list[dict[str, Any]] = []

        # 会话内下一个消息序号（append-only 写入 chat_messages）
        self._next_message_order: int = 0
        self._db_conn = None

    @staticmethod
    def _default_profile() -> dict[str, Any]:
        return {
            "exam_year": None,
            "target_school": None,
            "target_major": None,
            "target_score_408": None,
            "current_level": "unknown",
            "study_stage": "foundation",
            "daily_minutes": None,
            "weak_subjects": [],
            "weak_kp_ids": [],
            "tutor_mode": "direct",
            "extra_preferences": {},
        }

    def _now(self) -> datetime:
        return datetime.now(self._tz)

    # ==================== 连接与基础实体保障 ====================

    def set_db_connection(self, db_conn):
        """注入 MySQL 数据库连接（可为 None 表示纯内存模式）"""
        self._db_conn = db_conn

    def _ensure_db(self):
        """确保数据库连接有效，断开则自动重连"""
        if self._db_conn is None:
            raise RuntimeError("数据库连接未初始化")
        try:
            self._db_conn.ping(reconnect=True)
        except Exception as e:
            raise RuntimeError(f"数据库连接已断开: {e}") from e

    def ensure_user(self, username: str | None = None, nickname: str | None = None):
        """确保当前 user_id 在 users 表中存在（满足外键约束）"""
        if self._db_conn is None:
            return
        try:
            self._ensure_db()
            cursor = self._db_conn.cursor()
            cursor.execute(
                "INSERT IGNORE INTO users (user_id, username, nickname) VALUES (%s, %s, %s)",
                (self.user_id, username or self.user_id, nickname or self.user_id),
            )
            self._db_conn.commit()
            cursor.close()
        except Exception as e:
            logger.error(f"初始化用户记录失败: {e}")

    def ensure_session(self, title: str | None = None, subject: str | None = None):
        """确保当前 session_id 在 chat_sessions 表中存在"""
        if self._db_conn is None:
            return
        try:
            self.ensure_user()
            self._ensure_db()
            cursor = self._db_conn.cursor()
            cursor.execute(
                "INSERT IGNORE INTO chat_sessions (session_id, user_id, title, subject, status) "
                "VALUES (%s, %s, %s, %s, 'active')",
                (
                    self.session_id,
                    self.user_id,
                    title or self.session_title,
                    subject or self.session_subject,
                ),
            )
            self._db_conn.commit()
            cursor.close()
        except Exception as e:
            logger.error(f"初始化会话记录失败: {e}")

    # ==================== 多会话管理 ====================

    def create_session(
        self, title: str | None = None, subject: str | None = None
    ) -> str:
        """创建并切换到新会话"""
        new_session_id = f"sess-{uuid.uuid4().hex[:12]}"
        self.session_id = new_session_id
        self.session_title = title
        self.session_subject = subject
        self.session_summary = None
        self.short_term_messages = []
        self.current_task = {}
        self.entity_history = []
        self._next_message_order = 0
        self.ensure_session(title=title, subject=subject)
        return new_session_id

    def switch_session(self, session_id: str) -> bool:
        """切换到指定会话，并从数据库加载该会话的上下文与历史"""
        if self._db_conn is None:
            self.session_id = session_id
            return True
        try:
            self._ensure_db()
            cursor = self._db_conn.cursor(dictionary=True)
            cursor.execute(
                "SELECT session_id, title, subject, summary FROM chat_sessions "
                "WHERE session_id = %s AND user_id = %s",
                (session_id, self.user_id),
            )
            row = cursor.fetchone()
            cursor.close()
            if not row:
                return False

            self.session_id = row["session_id"]
            self.session_title = row["title"]
            self.session_subject = row["subject"]
            self.session_summary = row["summary"]
            self.current_task = {}
            self.load_messages_from_db()
            self.load_entities_from_db()
            return True
        except Exception as e:
            logger.error(f"切换会话失败: {e}")
            return False

    def load_latest_or_create_session(self) -> str:
        """启动时加载当前用户最近的活跃会话；若不存在则创建新会话"""
        if self._db_conn is None:
            return self.session_id
        try:
            self.ensure_user()
            self._ensure_db()
            cursor = self._db_conn.cursor(dictionary=True)
            cursor.execute(
                "SELECT session_id, title, subject, summary FROM chat_sessions "
                "WHERE user_id = %s AND status = 'active' "
                "ORDER BY COALESCE(last_message_at, created_at) DESC LIMIT 1",
                (self.user_id,),
            )
            row = cursor.fetchone()
            cursor.close()
            if row:
                self.session_id = row["session_id"]
                self.session_title = row["title"]
                self.session_subject = row["subject"]
                self.session_summary = row["summary"]
                self.load_messages_from_db()
                self.load_entities_from_db()
                return self.session_id
            return self.create_session()
        except Exception as e:
            logger.error(f"加载最近会话失败: {e}")
            return self.session_id

    def list_sessions(
        self, limit: int = 20, include_archived: bool = False
    ) -> list[dict[str, Any]]:
        """列出当前用户的会话列表"""
        if self._db_conn is None:
            return [
                {
                    "session_id": self.session_id,
                    "title": self.session_title or "当前会话",
                    "subject": self.session_subject,
                    "status": "active",
                    "last_message_at": None,
                }
            ]
        try:
            self._ensure_db()
            cursor = self._db_conn.cursor(dictionary=True)
            sql = (
                "SELECT session_id, title, subject, summary, status, "
                "last_message_at, created_at FROM chat_sessions WHERE user_id = %s"
            )
            params: list[Any] = [self.user_id]
            if not include_archived:
                sql += " AND status = 'active'"
            sql += " ORDER BY COALESCE(last_message_at, created_at) DESC LIMIT %s"
            params.append(limit)
            cursor.execute(sql, params)
            rows = cursor.fetchall()
            cursor.close()
            for row in rows:
                for ts_col in ("last_message_at", "created_at"):
                    if row.get(ts_col):
                        row[ts_col] = row[ts_col].strftime("%Y-%m-%d %H:%M:%S")
            return rows
        except Exception as e:
            logger.error(f"查询会话列表失败: {e}")
            return []

    def update_session_meta(
        self,
        title: str | None = None,
        subject: str | None = None,
        summary: str | None = None,
    ):
        """更新当前会话标题、科目或滚动摘要"""
        if title is not None:
            self.session_title = title
        if subject is not None:
            self.session_subject = subject
        if summary is not None:
            self.session_summary = summary

        if self._db_conn is None:
            return
        try:
            self.ensure_session()
            self._ensure_db()
            cursor = self._db_conn.cursor()
            cursor.execute(
                "UPDATE chat_sessions SET title = %s, subject = %s, summary = %s "
                "WHERE session_id = %s AND user_id = %s",
                (
                    self.session_title,
                    self.session_subject,
                    self.session_summary,
                    self.session_id,
                    self.user_id,
                ),
            )
            self._db_conn.commit()
            cursor.close()
        except Exception as e:
            logger.error(f"更新会话元信息失败: {e}")

    def archive_session(self, session_id: str | None = None):
        """归档指定会话（默认当前会话）"""
        target = session_id or self.session_id
        if self._db_conn is None:
            return
        try:
            self._ensure_db()
            cursor = self._db_conn.cursor()
            cursor.execute(
                "UPDATE chat_sessions SET status = 'archived' "
                "WHERE session_id = %s AND user_id = %s",
                (target, self.user_id),
            )
            self._db_conn.commit()
            cursor.close()
        except Exception as e:
            logger.error(f"归档会话失败: {e}")

    # ==================== 对话消息管理 ====================

    def add_message(
        self,
        role: str,
        content: str,
        intent_types: list[str] | None = None,
        metadata: dict[str, Any] | None = None,
    ):
        """追加单条消息到短期记忆，并持久化到 chat_messages 表"""
        now = self._now()
        order = self._next_message_order
        self._next_message_order += 1

        msg_item = {
            "role": role,
            "content": content,
            "timestamp": now.strftime("%H:%M:%S"),
            "message_order": order,
        }
        if intent_types is not None:
            msg_item["intent_types"] = intent_types
        if metadata is not None:
            msg_item["metadata"] = metadata

        self.short_term_messages.append(msg_item)
        if len(self.short_term_messages) > self.short_term_limit:
            self.short_term_messages = self.short_term_messages[-self.short_term_limit:]

        # 首条用户消息自动作为默认会话标题
        if role == "user" and not self.session_title and content.strip():
            self.session_title = content.strip()[:40]

        self._save_single_message_to_db(
            role=role,
            content=content,
            message_order=order,
            intent_types=intent_types,
            metadata=metadata,
            now=now,
        )

    def get_short_term_text(self) -> str:
        """获取短期对话文本（若有会话摘要则拼接在开头），用于意图识别与子代理调用"""
        lines: list[str] = []
        if self.session_summary:
            lines.append(f"[历史摘要] {self.session_summary}")
        for msg in self.short_term_messages:
            role_label = "User" if msg["role"] == "user" else "Assistant"
            lines.append(f"{role_label}: {msg['content']}")
        return "\n".join(lines)

    # ==================== 考生画像管理 ====================

    def update_profile(self, profile_update: dict[str, Any]):
        """更新考生画像并持久化；未定义字段自动归入 extra_preferences"""
        if not profile_update:
            return

        extra = dict(self.user_profile.get("extra_preferences") or {})
        for key, value in profile_update.items():
            if key == "extra_preferences" and isinstance(value, dict):
                extra.update(value)
            elif key in PROFILE_TYPED_FIELDS:
                if key in PROFILE_INT_FIELDS:
                    self.user_profile[key] = (
                        int(value) if value not in (None, "") else None
                    )
                else:
                    self.user_profile[key] = value
            else:
                extra[key] = value
        self.user_profile["extra_preferences"] = extra
        self.save_profile_to_db()

    def get_profile_text(self) -> str:
        """生成考生画像文本描述，用于注入 Prompt"""
        parts: list[str] = []
        for field, label in PROFILE_LABELS.items():
            val = self.user_profile.get(field)
            if val in (None, "", [], {}):
                continue
            if field == "study_stage":
                val = STUDY_STAGE_LABELS.get(str(val), val)
            elif field == "tutor_mode":
                val = TUTOR_MODE_LABELS.get(str(val), val)
            elif isinstance(val, list):
                val = "、".join(str(x) for x in val)
            parts.append(f"{label}: {val}")

        extra = self.user_profile.get("extra_preferences") or {}
        for k, v in extra.items():
            if v not in (None, ""):
                parts.append(f"{k}: {v}")

        return "，".join(parts) if parts else "无已知考生画像"

    # ==================== 任务上下文与实体历史 ====================

    def update_task_context(self, task_update: dict[str, Any]):
        """更新当前任务上下文"""
        self.current_task.update(task_update)

    def extract_entities(
        self,
        intent_type: str,
        query: str,
        subject: str | None = None,
        entities: dict[str, Any] | None = None,
    ):
        """记录查询意图与实体到内存，并持久化到 query_history"""
        now_str = self._now().strftime("%Y-%m-%d %H:%M:%S")
        record = {
            "type": intent_type,
            "subject": subject,
            "query": query,
            "entities": entities or {},
            "timestamp": now_str,
        }
        self.entity_history.append(record)
        if len(self.entity_history) > 20:
            self.entity_history = self.entity_history[-20:]
        self.save_entity_to_db(intent_type, query, subject=subject, entities=entities)

    def clear(self, clear_profile: bool = False):
        """清空当前会话记忆（默认保留考生画像，clear_profile=True 时一并清空）"""
        self.short_term_messages = []
        self.session_summary = None
        self.current_task = {}
        self.entity_history = []
        self._next_message_order = 0
        if clear_profile:
            self.user_profile = self._default_profile()
        self.clear_all_from_db(clear_profile=clear_profile)

    def to_dict(self) -> dict[str, Any]:
        """导出当前记忆状态"""
        return {
            "user_id": self.user_id,
            "session_id": self.session_id,
            "session_title": self.session_title,
            "session_subject": self.session_subject,
            "session_summary": self.session_summary,
            "short_term_messages": self.short_term_messages,
            "user_profile": self.user_profile,
            "current_task": self.current_task,
            "entity_history": self.entity_history[-5:],
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> ConversationMemory:
        """从字典恢复记忆实例"""
        memory = cls(
            user_id=data.get("user_id"),
            session_id=data.get("session_id"),
        )
        memory.session_title = data.get("session_title")
        memory.session_subject = data.get("session_subject")
        memory.session_summary = data.get("session_summary")
        memory.short_term_messages = data.get("short_term_messages", [])
        if data.get("user_profile"):
            memory.user_profile.update(data["user_profile"])
        memory.current_task = data.get("current_task", {})
        memory.entity_history = data.get("entity_history", [])
        if memory.short_term_messages:
            memory._next_message_order = max(
                m.get("message_order", idx)
                for idx, m in enumerate(memory.short_term_messages)
            ) + 1
        return memory

    # ==================== 数据库持久化 ====================

    def save_profile_to_db(self):
        """将考生画像 UPSERT 到 user_profiles 表"""
        if self._db_conn is None:
            return
        try:
            self.ensure_user()
            self._ensure_db()
            cursor = self._db_conn.cursor()
            p = self.user_profile
            cursor.execute(
                """
                INSERT INTO user_profiles (
                    user_id, exam_year, target_school, target_major, target_score_408,
                    current_level, study_stage, daily_minutes,
                    weak_subjects, weak_kp_ids, tutor_mode, extra_preferences
                ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                ON DUPLICATE KEY UPDATE
                    exam_year = VALUES(exam_year),
                    target_school = VALUES(target_school),
                    target_major = VALUES(target_major),
                    target_score_408 = VALUES(target_score_408),
                    current_level = VALUES(current_level),
                    study_stage = VALUES(study_stage),
                    daily_minutes = VALUES(daily_minutes),
                    weak_subjects = VALUES(weak_subjects),
                    weak_kp_ids = VALUES(weak_kp_ids),
                    tutor_mode = VALUES(tutor_mode),
                    extra_preferences = VALUES(extra_preferences)
                """,
                (
                    self.user_id,
                    p.get("exam_year"),
                    p.get("target_school"),
                    p.get("target_major"),
                    p.get("target_score_408"),
                    p.get("current_level") or "unknown",
                    p.get("study_stage") or "foundation",
                    p.get("daily_minutes"),
                    _to_json_str(p.get("weak_subjects") or []),
                    _to_json_str(p.get("weak_kp_ids") or []),
                    p.get("tutor_mode") or "direct",
                    _to_json_str(p.get("extra_preferences") or {}),
                ),
            )
            self._db_conn.commit()
            cursor.close()
        except Exception as e:
            logger.error(f"保存考生画像到数据库失败: {e}")

    def load_profile_from_db(self):
        """从 user_profiles 表加载当前用户画像"""
        if self._db_conn is None:
            return
        try:
            self._ensure_db()
            cursor = self._db_conn.cursor(dictionary=True)
            cursor.execute(
                "SELECT exam_year, target_school, target_major, target_score_408, "
                "current_level, study_stage, daily_minutes, weak_subjects, "
                "weak_kp_ids, tutor_mode, extra_preferences "
                "FROM user_profiles WHERE user_id = %s",
                (self.user_id,),
            )
            row = cursor.fetchone()
            cursor.close()
            profile = self._default_profile()
            if row:
                for field in PROFILE_TYPED_FIELDS:
                    val = row.get(field)
                    if field in PROFILE_JSON_FIELDS:
                        default = {} if field == "extra_preferences" else []
                        profile[field] = _parse_json_field(val, default)
                    elif val is not None:
                        profile[field] = val
            self.user_profile = profile
        except Exception as e:
            logger.error(f"从数据库加载考生画像失败: {e}")

    def save_entity_to_db(
        self,
        intent_type: str,
        query: str,
        subject: str | None = None,
        entities: dict[str, Any] | None = None,
    ):
        """将单条查询历史持久化到 query_history 表"""
        if self._db_conn is None:
            return
        try:
            self.ensure_session()
            self._ensure_db()
            cursor = self._db_conn.cursor()
            now_str = self._now().strftime("%Y-%m-%d %H:%M:%S")
            payload = {"query": query, "entities": entities or {}}
            cursor.execute(
                "INSERT INTO query_history "
                "(user_id, session_id, intent_type, subject, query_content, query_time) "
                "VALUES (%s, %s, %s, %s, %s, %s)",
                (
                    self.user_id,
                    self.session_id,
                    intent_type,
                    subject,
                    json.dumps(payload, ensure_ascii=False),
                    now_str,
                ),
            )
            self._db_conn.commit()
            cursor.close()
        except Exception as e:
            logger.error(f"保存查询历史到数据库失败: {e}")

    def load_entities_from_db(self, limit: int = 20):
        """从 query_history 表加载当前用户/会话的最近 N 条查询历史"""
        if self._db_conn is None:
            return
        try:
            self._ensure_db()
            cursor = self._db_conn.cursor(dictionary=True)
            cursor.execute(
                "SELECT intent_type, subject, query_content, query_time "
                "FROM query_history "
                "WHERE user_id = %s AND session_id = %s "
                "ORDER BY query_time DESC, id DESC LIMIT %s",
                (self.user_id, self.session_id, limit),
            )
            rows = cursor.fetchall()
            cursor.close()
            rows.reverse()
            self.entity_history = []
            for row in rows:
                data = _parse_json_field(row["query_content"], {})
                self.entity_history.append(
                    {
                        "type": row["intent_type"],
                        "subject": row.get("subject"),
                        "query": data.get("query", "") if isinstance(data, dict) else "",
                        "entities": data.get("entities", {}) if isinstance(data, dict) else {},
                        "timestamp": (
                            row["query_time"].strftime("%Y-%m-%d %H:%M:%S")
                            if row.get("query_time")
                            else ""
                        ),
                    }
                )
        except Exception as e:
            logger.error(f"从数据库加载查询历史失败: {e}")

    def _save_single_message_to_db(
        self,
        role: str,
        content: str,
        message_order: int,
        intent_types: list[str] | None,
        metadata: dict[str, Any] | None,
        now: datetime,
    ):
        """追加写入单条消息到 chat_messages，并刷新 chat_sessions.last_message_at"""
        if self._db_conn is None:
            return
        try:
            self.ensure_session()
            self._ensure_db()
            now_str = now.strftime("%Y-%m-%d %H:%M:%S")
            cursor = self._db_conn.cursor()
            cursor.execute(
                "INSERT INTO chat_messages "
                "(session_id, user_id, role, content, intent_types, metadata, message_order) "
                "VALUES (%s, %s, %s, %s, %s, %s, %s)",
                (
                    self.session_id,
                    self.user_id,
                    role,
                    content,
                    _to_json_str(intent_types),
                    _to_json_str(metadata),
                    message_order,
                ),
            )
            cursor.execute(
                "UPDATE chat_sessions SET last_message_at = %s, title = COALESCE(title, %s) "
                "WHERE session_id = %s AND user_id = %s",
                (now_str, self.session_title, self.session_id, self.user_id),
            )
            self._db_conn.commit()
            cursor.close()
        except Exception as e:
            logger.error(f"保存对话消息到数据库失败: {e}")

    def load_messages_from_db(self):
        """从 chat_messages 表加载当前会话最近 short_term_limit 条消息"""
        if self._db_conn is None:
            return
        try:
            self._ensure_db()
            cursor = self._db_conn.cursor(dictionary=True)
            cursor.execute(
                "SELECT role, content, intent_types, metadata, message_order, created_at "
                "FROM chat_messages "
                "WHERE session_id = %s AND user_id = %s "
                "ORDER BY message_order DESC LIMIT %s",
                (self.session_id, self.user_id, self.short_term_limit),
            )
            rows = cursor.fetchall()
            cursor.close()
            rows.reverse()

            self.short_term_messages = []
            max_order = -1
            for row in rows:
                order = row["message_order"]
                if order > max_order:
                    max_order = order
                item: dict[str, Any] = {
                    "role": row["role"],
                    "content": row["content"],
                    "timestamp": (
                        row["created_at"].strftime("%H:%M:%S")
                        if row.get("created_at")
                        else ""
                    ),
                    "message_order": order,
                }
                intents = _parse_json_field(row.get("intent_types"), None)
                if intents is not None:
                    item["intent_types"] = intents
                meta = _parse_json_field(row.get("metadata"), None)
                if meta is not None:
                    item["metadata"] = meta
                self.short_term_messages.append(item)

            self._next_message_order = max_order + 1
        except Exception as e:
            logger.error(f"从数据库加载对话消息失败: {e}")

    def clear_all_from_db(self, clear_profile: bool = False):
        """清空当前会话的数据库记录（可选是否清空考生画像）"""
        if self._db_conn is None:
            return
        try:
            self._ensure_db()
            cursor = self._db_conn.cursor()
            cursor.execute(
                "DELETE FROM chat_messages WHERE session_id = %s AND user_id = %s",
                (self.session_id, self.user_id),
            )
            cursor.execute(
                "DELETE FROM query_history WHERE session_id = %s AND user_id = %s",
                (self.session_id, self.user_id),
            )
            cursor.execute(
                "UPDATE chat_sessions SET summary = NULL, last_message_at = NULL "
                "WHERE session_id = %s AND user_id = %s",
                (self.session_id, self.user_id),
            )
            if clear_profile:
                cursor.execute(
                    "DELETE FROM user_profiles WHERE user_id = %s",
                    (self.user_id,),
                )
            self._db_conn.commit()
            cursor.close()
        except Exception as e:
            logger.error(f"清空数据库记忆失败: {e}")
