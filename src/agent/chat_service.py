"""
edu 考研 408 辅导 Agent 核心对话编排服务（ChatService）。

整体流程：
    用户输入 → 多会话记忆写入 → 意图识别与查询改写
            → 启发式路由 / 任务规划（Planning）
            → 直接调用子代理 / ReAct 分步执行（依赖分组并行）
            → 结果返回或汇总（支持标准与 SSE 流式）

A2A 子代理网络（地址由 config.py / .env 配置）：
    - ConceptTutor（默认 5005）：概念精讲、考纲知识点树、关联真题索引
    - ProblemTutor（默认 5006）：查题/出题、批改记录、408 确定性计算
    - StudyCoach（默认 5007）：错题本与 SM-2 复习、薄弱点诊断、学习计划与打卡
"""

from __future__ import annotations

import asyncio
import json
import re
import uuid
from collections import OrderedDict
from typing import Any

import mysql.connector
from config import Config
from create_logger import logger
from langchain_openai import ChatOpenAI
from main_prompts import EduPrompts
from memory import ConversationMemory
from python_a2a import AgentNetwork, Message, MessageRole, Task, TextContent
from python_a2a.client import A2AClient

conf = Config()


class ChatService:
    """edu 考研 408 核心对话编排服务（支持多用户与多会话隔离）"""

    def __init__(self):
        # 1. 初始化 A2A 子代理网络
        self.agent_urls: dict[str, str] = dict(conf.a2a_urls)
        self.agent_network = AgentNetwork(name="edu 考研 408 辅导网络")
        for name, url in self.agent_urls.items():
            self.agent_network.add(name, A2AClient(url, timeout=120))

        # 2. 初始化主控 LLM
        self.llm = ChatOpenAI(
            model=conf.model_name,
            api_key=conf.api_key,
            base_url=conf.base_url,
            temperature=conf.temperature,
        )

        # 3. 数据库连接与多会话记忆缓存
        self._db_conn = self._create_db_connection()
        self._memories: dict[tuple[str, str], ConversationMemory] = {}
        self._active_sessions: dict[str, str] = {}
        self._available_tools_text: str = ""

        # 初始化默认用户会话（兼容旧的无参调用）
        self.memory = self.get_memory(conf.default_user_id)

    def _create_db_connection(self):
        """初始化 MySQL 连接，失败时降级为纯内存模式"""
        try:
            conn = mysql.connector.connect(**conf.get_mysql_config())
            logger.info(
                f"MySQL 连接成功: {conf.user}@{conf.host}:{conf.port}/{conf.database}"
            )
            return conn
        except Exception as e:
            logger.warning(f"MySQL 连接失败，自动降级为纯内存模式: {e}")
            return None

    # ==================== 多用户 / 多会话记忆管理 ====================

    def get_memory(
        self, user_id: str | None = None, session_id: str | None = None
    ) -> ConversationMemory:
        """获取或加载指定 (user_id, session_id) 的 ConversationMemory 实例"""
        uid = user_id or conf.default_user_id

        if session_id:
            key = (uid, session_id)
            if key in self._memories:
                self._active_sessions[uid] = session_id
                return self._memories[key]

            mem = ConversationMemory(user_id=uid, session_id=session_id, short_term_limit=10)
            mem.set_db_connection(self._db_conn)
            mem.load_profile_from_db()
            if self._db_conn is not None:
                if not mem.switch_session(session_id):
                    mem.ensure_session()
            self._memories[key] = mem
            self._active_sessions[uid] = mem.session_id
            return mem

        # 未显式传 session_id：优先复用该用户当前活跃会话
        active_sid = self._active_sessions.get(uid)
        if active_sid and (uid, active_sid) in self._memories:
            return self._memories[(uid, active_sid)]

        mem = ConversationMemory(user_id=uid, short_term_limit=10)
        mem.set_db_connection(self._db_conn)
        mem.load_profile_from_db()
        if self._db_conn is not None:
            mem.load_latest_or_create_session()
        self._memories[(uid, mem.session_id)] = mem
        self._active_sessions[uid] = mem.session_id
        return mem

    def create_session(
        self,
        user_id: str | None = None,
        title: str | None = None,
        subject: str | None = None,
    ) -> dict[str, Any]:
        """为指定用户创建新会话并切换为活跃会话"""
        uid = user_id or conf.default_user_id
        mem = ConversationMemory(user_id=uid, short_term_limit=10)
        mem.set_db_connection(self._db_conn)
        mem.load_profile_from_db()
        sid = mem.create_session(title=title, subject=subject)
        self._memories[(uid, sid)] = mem
        self._active_sessions[uid] = sid
        if uid == conf.default_user_id:
            self.memory = mem
        return {
            "user_id": uid,
            "session_id": sid,
            "title": mem.session_title,
            "subject": mem.session_subject,
        }

    def list_sessions(
        self,
        user_id: str | None = None,
        limit: int = 20,
        include_archived: bool = False,
    ) -> list[dict[str, Any]]:
        mem = self.get_memory(user_id=user_id)
        return mem.list_sessions(limit=limit, include_archived=include_archived)

    def archive_session(self, session_id: str, user_id: str | None = None):
        uid = user_id or conf.default_user_id
        mem = self.get_memory(user_id=uid, session_id=session_id)
        mem.archive_session(session_id)
        self._memories.pop((uid, session_id), None)
        if self._active_sessions.get(uid) == session_id:
            self._active_sessions.pop(uid, None)

    def update_user_profile(
        self,
        profile: dict[str, Any],
        user_id: str | None = None,
        session_id: str | None = None,
    ):
        uid = user_id or conf.default_user_id
        mem = self.get_memory(user_id=uid, session_id=session_id)
        mem.update_profile(profile)
        # 同步内存缓存中同用户其他会话的画像副本
        for (cached_uid, _), cached_mem in self._memories.items():
            if cached_uid == uid and cached_mem is not mem:
                cached_mem.user_profile = dict(mem.user_profile)

    def get_memory_state(
        self, user_id: str | None = None, session_id: str | None = None
    ) -> dict[str, Any]:
        mem = self.get_memory(user_id=user_id, session_id=session_id)
        return mem.to_dict()

    def clear_memory(
        self,
        user_id: str | None = None,
        session_id: str | None = None,
        clear_profile: bool = False,
    ):
        mem = self.get_memory(user_id=user_id, session_id=session_id)
        mem.clear(clear_profile=clear_profile)

    # ==================== A2A 卡片与工具发现 ====================

    def get_available_tools(self) -> str:
        if self._available_tools_text:
            return self._available_tools_text
        lines: list[str] = []
        for agent_name in self.agent_network.agents.keys():
            try:
                card = self.agent_network.get_agent_card(agent_name)
                if card:
                    lines.append(f"- {agent_name}: {card.description}")
                    for s in card.skills:
                        lines.append(f"    * {s.name}: {s.description}")
            except Exception as e:
                logger.warning(f"获取代理 {agent_name} 卡片失败: {e}")
        self._available_tools_text = "\n".join(lines) if lines else "暂无可用子代理"
        return self._available_tools_text

    def get_agent_cards(self) -> list[dict[str, Any]]:
        """获取所有子代理的卡片信息与真实在线状态"""
        cards: list[dict[str, Any]] = []
        for agent_name in self.agent_network.agents.keys():
            agent_url = self.agent_urls.get(agent_name, "未知地址")
            try:
                card = self.agent_network.get_agent_card(agent_name)
                if card is None:
                    raise RuntimeError("未返回 AgentCard")
                cards.append(
                    {
                        "name": agent_name,
                        "skills": [f"{s.name}: {s.description}" for s in card.skills],
                        "description": card.description,
                        "url": agent_url,
                        "status": "在线",
                    }
                )
            except Exception as e:
                logger.warning(f"探测子代理 {agent_name} ({agent_url}) 失败: {e}")
                cards.append(
                    {
                        "name": agent_name,
                        "skills": [],
                        "description": "子代理暂未启动或无法连接",
                        "url": agent_url,
                        "status": "离线",
                    }
                )
        return cards

    # ==================== 意图识别与任务规划 ====================

    @staticmethod
    def _strip_json_fence(text: str) -> str:
        cleaned = re.sub(r"^```(?:json)?\s*|\s*```$", "", text.strip(), flags=re.I)
        return cleaned.strip()

    def intent_agent(
        self, user_input: str, memory: ConversationMemory
    ) -> tuple[list[str], str | None, dict[str, str], str]:
        """识别用户意图、科目、改写查询与追问消息"""
        chain = EduPrompts.intent_prompt() | self.llm
        raw = chain.invoke(
            {
                "user_profile": memory.get_profile_text(),
                "task_context": json.dumps(memory.current_task, ensure_ascii=False),
                "conversation_history": memory.get_short_term_text(),
                "query": user_input,
            }
        ).content.strip()
        logger.info(f"意图识别响应: {raw}")

        data = json.loads(self._strip_json_fence(raw))
        intents = data.get("intents") or []
        subject = data.get("subject")
        user_queries = data.get("user_queries") or {}
        follow_up = data.get("follow_up_message") or ""
        return intents, subject, user_queries, follow_up

    def _should_skip_planning(self, intents: list[str]) -> bool:
        """启发式路由：单意图或独立查询多意图跳过 planning_agent，省去 1 次 LLM 调用"""
        if len(intents) <= 1 and "complex" not in intents:
            return True
        independent_intents = {"concept", "calc", "mastery"}
        return all(intent in independent_intents for intent in intents)

    def planning_agent(
        self,
        user_input: str,
        intents: list[str],
        user_queries: dict[str, str],
        memory: ConversationMemory,
    ) -> dict[str, Any]:
        """对复杂多步学习请求生成执行计划"""
        chain = EduPrompts.planning_prompt() | self.llm
        raw = chain.invoke(
            {
                "user_profile": memory.get_profile_text(),
                "conversation_history": memory.get_short_term_text(),
                "query": user_input,
                "intents": json.dumps(intents, ensure_ascii=False),
                "user_queries": json.dumps(user_queries, ensure_ascii=False),
            }
        ).content.strip()
        logger.info(f"任务规划响应: {raw}")
        return json.loads(self._strip_json_fence(raw))

    # ==================== 子代理调用与 ReAct 执行 ====================

    async def _call_agent_intent(
        self,
        intent: str,
        query_str: str,
        memory: ConversationMemory,
        subject: str | None = None,
    ) -> str:
        """通过 A2A 协议调用对应子代理并返回结果"""
        agent_name = conf.intent.get(intent)
        if not agent_name:
            return f"暂不支持意图：{intent}。"

        # 记录实体/查询轨迹到记忆
        memory.extract_entities(intent, query_str, subject=subject)
        memory.update_task_context(
            {"type": intent, "subject": subject, "query": query_str}
        )

        agent = self.agent_network.get_agent(agent_name)
        if agent is None:
            logger.warning(f"未找到子代理：{agent_name}")
            return f"抱歉，{agent_name} 暂时不可用，请稍后重试。"

        payload = json.dumps(
            {
                "user_id": memory.user_id,
                "session_id": memory.session_id,
                "profile": memory.get_profile_text(),
                "history": memory.get_short_term_text(),
                "query": query_str,
            },
            ensure_ascii=False,
        )
        msg = Message(content=TextContent(text=payload), role=MessageRole.USER)
        task = Task(id=f"task-{uuid.uuid4()}", message=msg.to_dict())

        try:
            raw_response = await asyncio.get_event_loop().run_in_executor(
                None, lambda: asyncio.run(agent.send_task_async(task))
            )
            logger.info(f"{agent_name} 返回状态: {getattr(raw_response.status, 'state', None)}")

            state = str(getattr(raw_response.status, "state", "")).lower()
            if state == "completed" and raw_response.artifacts:
                return raw_response.artifacts[0]["parts"][0]["text"]
            if raw_response.status.message:
                content = raw_response.status.message.get("content", {})
                if isinstance(content, dict) and content.get("text"):
                    return content["text"]
                return str(raw_response.status.message)
            return f"{agent_name} 执行失败：未知错误"
        except Exception as e:
            logger.error(f"{agent_name} 调用异常: {e}")
            return f"{agent_name} 服务暂时不可用（请确认已启动）：{e}"

    async def execute_step(
        self,
        step: dict[str, Any],
        user_queries: dict[str, str],
        user_input: str,
        memory: ConversationMemory,
        subject: str | None = None,
    ) -> str:
        intent = step.get("intent", "")
        query_str = user_queries.get(intent) or step.get("action") or user_input
        logger.info(f"执行步骤 {step.get('step')}: {step.get('action', '')} -> {intent}")
        return await self._call_agent_intent(intent, query_str, memory, subject=subject)

    async def _run_plan_steps(
        self,
        steps: list[dict[str, Any]],
        user_queries: dict[str, str],
        user_input: str,
        memory: ConversationMemory,
        subject: str | None = None,
    ) -> list[dict[str, Any]]:
        """按 depends_on 分组执行计划步骤（同组并行，组间串行）"""
        dep_groups: OrderedDict[int, list[dict[str, Any]]] = OrderedDict()
        for step in steps:
            dep = int(step.get("depends_on", 0))
            dep_groups.setdefault(dep, []).append(step)

        step_results: list[dict[str, Any]] = []
        for _, group_steps in dep_groups.items():
            if len(group_steps) > 1:
                logger.info(f"并行执行 {len(group_steps)} 个独立步骤")
                results = await asyncio.gather(
                    *[
                        self.execute_step(s, user_queries, user_input, memory, subject)
                        for s in group_steps
                    ],
                    return_exceptions=True,
                )
                for step, res in zip(group_steps, results):
                    text = f"执行失败：{res}" if isinstance(res, Exception) else res
                    step_results.append(
                        {
                            "step": step.get("step", 0),
                            "description": step.get("action", ""),
                            "result": text,
                        }
                    )
            else:
                step = group_steps[0]
                text = await self.execute_step(
                    step, user_queries, user_input, memory, subject
                )
                step_results.append(
                    {
                        "step": step.get("step", 0),
                        "description": step.get("action", ""),
                        "result": text,
                    }
                )
        return step_results

    async def react_loop(
        self,
        steps: list[dict[str, Any]],
        user_queries: dict[str, str],
        user_input: str,
        memory: ConversationMemory,
        subject: str | None = None,
    ) -> str:
        step_results = await self._run_plan_steps(
            steps, user_queries, user_input, memory, subject
        )
        if len(step_results) > 1:
            all_obs = "\n\n".join(
                f"步骤{s['step']} ({s['description']}):\n{s['result']}"
                for s in step_results
            )
            chain = EduPrompts.react_summary_prompt() | self.llm
            return chain.invoke(
                {
                    "user_profile": memory.get_profile_text(),
                    "query": user_input,
                    "all_observations": all_obs,
                }
            ).content.strip()
        return step_results[0]["result"] if step_results else "暂无结果。"

    async def _react_loop_stream(
        self,
        steps: list[dict[str, Any]],
        user_queries: dict[str, str],
        user_input: str,
        memory: ConversationMemory,
        subject: str | None = None,
    ):
        step_results = await self._run_plan_steps(
            steps, user_queries, user_input, memory, subject
        )
        if len(step_results) > 1:
            all_obs = "\n\n".join(
                f"步骤{s['step']} ({s['description']}):\n{s['result']}"
                for s in step_results
            )
            chain = EduPrompts.react_summary_prompt() | self.llm
            async for chunk in chain.astream(
                {
                    "user_profile": memory.get_profile_text(),
                    "query": user_input,
                    "all_observations": all_obs,
                }
            ):
                yield chunk.content if hasattr(chunk, "content") else str(chunk)
        else:
            yield step_results[0]["result"] if step_results else "暂无结果。"

    # ==================== 对外主入口（标准 & 流式） ====================

    async def chat(
        self,
        user_input: str,
        user_id: str | None = None,
        session_id: str | None = None,
    ) -> str:
        memory = self.get_memory(user_id=user_id, session_id=session_id)
        try:
            intents, subject, user_queries, follow_up = self.intent_agent(
                user_input, memory
            )
            memory.add_message("user", user_input, intent_types=intents)
            if subject and not memory.session_subject:
                memory.update_session_meta(subject=subject)

            if "out_of_scope" in intents:
                response = follow_up or "我是考研 408 辅导助手，目前仅支持数据结构、计组、操作系统、计网相关的答疑、刷题、计算与复习规划。"
            elif follow_up:
                response = follow_up
            else:
                if self._should_skip_planning(intents):
                    plan = {"need_plan": False, "steps": []}
                else:
                    plan = self.planning_agent(user_input, intents, user_queries, memory)

                if plan.get("need_plan") and plan.get("steps"):
                    response = await self.react_loop(
                        plan["steps"], user_queries, user_input, memory, subject=subject
                    )
                else:
                    results = []
                    for intent in intents:
                        q = user_queries.get(intent) or user_input
                        results.append(
                            await self._call_agent_intent(intent, q, memory, subject=subject)
                        )
                    response = "\n\n".join(results) if results else "请再具体描述一下你的 408 问题。"

            memory.add_message(
                "assistant",
                response,
                metadata={"intents": intents, "subject": subject},
            )
            return response
        except json.JSONDecodeError as e:
            logger.error(f"意图识别 JSON 解析失败: {e}")
            err = f"意图识别解析失败，请重试（{e}）。"
            memory.add_message("assistant", err)
            return err
        except Exception as e:
            logger.error(f"对话处理异常: {e}")
            err = f"处理失败：{e}。请稍后重试。"
            memory.add_message("assistant", err)
            return err

    async def chat_stream(
        self,
        user_input: str,
        user_id: str | None = None,
        session_id: str | None = None,
    ):
        memory = self.get_memory(user_id=user_id, session_id=session_id)
        try:
            intents, subject, user_queries, follow_up = self.intent_agent(
                user_input, memory
            )
            memory.add_message("user", user_input, intent_types=intents)
            if subject and not memory.session_subject:
                memory.update_session_meta(subject=subject)

            if "out_of_scope" in intents:
                response = follow_up or "我是考研 408 辅导助手，目前仅支持数据结构、计组、操作系统、计网相关的答疑、刷题、计算与复习规划。"
                yield response
            elif follow_up:
                response = follow_up
                yield response
            else:
                if self._should_skip_planning(intents):
                    plan = {"need_plan": False, "steps": []}
                else:
                    plan = self.planning_agent(user_input, intents, user_queries, memory)

                if plan.get("need_plan") and plan.get("steps"):
                    parts: list[str] = []
                    async for chunk in self._react_loop_stream(
                        plan["steps"], user_queries, user_input, memory, subject=subject
                    ):
                        parts.append(chunk)
                        yield chunk
                    response = "".join(parts)
                else:
                    responses: list[str] = []
                    for idx, intent in enumerate(intents):
                        q = user_queries.get(intent) or user_input
                        res = await self._call_agent_intent(
                            intent, q, memory, subject=subject
                        )
                        if idx > 0:
                            yield "\n\n"
                        yield res
                        responses.append(res)
                    response = "\n\n".join(responses)

            memory.add_message(
                "assistant",
                response,
                metadata={"intents": intents, "subject": subject},
            )
        except json.JSONDecodeError as e:
            logger.error(f"意图识别 JSON 解析失败: {e}")
            err = f"意图识别解析失败，请重试（{e}）。"
            memory.add_message("assistant", err)
            yield err
        except Exception as e:
            logger.error(f"流式处理异常: {e}")
            err = f"处理失败：{e}。请稍后重试。"
            memory.add_message("assistant", err)
            yield err
