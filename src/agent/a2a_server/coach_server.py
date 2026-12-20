"""
错题诊断与复习规划 A2A 子代理服务器：StudyCoach（默认端口 5007）。
对接 mcp_coach_server.py（默认端口 8003），负责：
- 错题本查询、录入、SM-2 间隔重复复习打卡
- 薄弱知识点诊断（knowledge_mastery）
- 复习计划制定、今日任务查询与打卡
"""

from __future__ import annotations

import asyncio
import json
import os
import sys
from datetime import datetime
from urllib.parse import urlparse

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import pytz
from config import Config
from create_logger import logger
from langchain.agents import AgentExecutor, create_tool_calling_agent
from langchain_core.prompts import ChatPromptTemplate
from langchain_openai import ChatOpenAI
from python_a2a import (
    A2AServer,
    AgentCard,
    AgentSkill,
    TaskState,
    TaskStatus,
    run_server,
    to_langchain_tool,
)

conf = Config()
AGENT_URL = conf.a2a_urls["StudyCoach"]
MCP_URL = conf.mcp_urls["coach"]

llm = ChatOpenAI(
    model=conf.model_name,
    base_url=conf.base_url,
    api_key=conf.api_key,
    temperature=conf.temperature,
)

agent_card = AgentCard(
    name="StudyCoach",
    description="考研 408 学习教练子代理，负责错题本与 SM-2 复习调度、薄弱点诊断与个性化复习计划管理",
    url=AGENT_URL,
    version="1.0.0",
    capabilities={"streaming": True, "memory": True},
    skills=[
        AgentSkill(
            name="manage wrong questions",
            description="查询错题本、查看今日到期复习错题、收录错题与 SM-2 复习打卡",
            examples=["查看我今天需要复习的操作系统错题", "把 2019-Q11 标记为已掌握（4分）"],
        ),
        AgentSkill(
            name="diagnose weak knowledge points",
            description="基于作答掌握度统计找出各科薄弱知识点并给出补弱建议",
            examples=["分析一下我目前最薄弱的 408 知识点"],
        ),
        AgentSkill(
            name="manage study plans",
            description="根据考生阶段与每日时长制定 408 复习计划、查看今日任务与打卡完成状态",
            examples=["帮我制定接下来 7 天的操作系统强化计划", "今天有什么学习任务"],
        ),
    ],
)


def _format_agent_input(raw_text: str) -> str:
    try:
        data = json.loads(raw_text)
        if isinstance(data, dict) and "query" in data:
            parts = []
            if data.get("user_id"):
                parts.append(f"【user_id】{data['user_id']}")
            if data.get("profile"):
                parts.append(f"【考生画像】{data['profile']}")
            if data.get("history"):
                parts.append(f"【最近对话】\n{data['history']}")
            parts.append(f"【当前请求】{data['query']}")
            return "\n\n".join(parts)
    except (json.JSONDecodeError, TypeError):
        pass
    return raw_text


async def run_study_coach(conversation: str) -> dict:
    try:
        tools = to_langchain_tool(MCP_URL)
        prompt = ChatPromptTemplate.from_messages(
            [
                (
                    "system",
                    """你是考研 408 学习教练 StudyCoach，擅长错题管理、薄弱点诊断与可执行复习规划。
规则：
1. 涉及错题本、薄弱点、今日任务、制定计划或打卡时，必须调用对应的 MCP 工具读取/写入真实数据，严禁虚构记录。
2. 调用工具时务必传入输入中提供的 user_id（若未提供则留空使用默认值）。
3. 制定复习计划时，先结合考生画像（备考阶段、每日可用时长、薄弱科目）和薄弱知识点，将计划拆解为具体到日期、科目、时长（分钟）的任务，并通过 create_study_plan 落库。
4. 错题复习打卡时，引导或按用户反馈将掌握程度映射为 0-5 分（0-2 未掌握，3 勉强记住，4 熟练，5 非常熟练）调用 review_wrong_question，并告知下次复习时间。
当前日期：{current_date}。""",
                ),
                ("human", "{input}"),
                ("placeholder", "{agent_scratchpad}"),
            ]
        )
        agent = create_tool_calling_agent(llm, tools, prompt)
        executor = AgentExecutor(agent=agent, tools=tools, verbose=True)
        current_date = datetime.now(pytz.timezone(conf.timezone)).strftime("%Y-%m-%d")
        res = await executor.ainvoke(
            {"input": conversation, "current_date": current_date}
        )
        return {"status": "success", "message": res["output"]}
    except ExceptionGroup as eg:
        first_exc = eg.exceptions[0] if eg.exceptions else eg
        logger.error(f"StudyCoach MCP 调用失败: {first_exc}")
        return {"status": "error", "message": f"学习教练工具调用失败：{first_exc}"}
    except BaseException as e:
        logger.error(f"StudyCoach 执行失败: {e}")
        return {"status": "error", "message": f"学习教练执行失败：{e}"}


class StudyCoachServer(A2AServer):
    def __init__(self):
        super().__init__(agent_card=agent_card)

    def handle_task(self, task):
        content = (task.message or {}).get("content", {})
        raw_text = content.get("text", "") if isinstance(content, dict) else str(content)
        formatted = _format_agent_input(raw_text)

        logger.info(f"StudyCoach 收到任务: {raw_text[:120]}")
        try:
            result = asyncio.run(run_study_coach(formatted))
            if result["status"] == "success":
                output = result["message"]
                task.artifacts = [{"parts": [{"type": "text", "text": output}]}]
                task.status = TaskStatus(state=TaskState.COMPLETED)
            else:
                task.status = TaskStatus(
                    state=TaskState.FAILED,
                    message={"role": "agent", "content": {"text": result["message"]}},
                )
        except Exception as e:
            logger.error(f"StudyCoach handle_task 异常: {e}")
            task.status = TaskStatus(
                state=TaskState.FAILED,
                message={"role": "agent", "content": {"text": f"处理失败：{e}"}},
            )
        return task


if __name__ == "__main__":
    server = StudyCoachServer()
    parsed = urlparse(AGENT_URL)
    host = parsed.hostname or "127.0.0.1"
    port = parsed.port or 5007
    logger.info(f"启动 {server.agent_card.name} A2A 服务: http://{host}:{port}")
    run_server(server, host=host, port=port)
