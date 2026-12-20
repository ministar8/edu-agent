"""
概念与考纲辅导 A2A 子代理服务器：ConceptTutor（默认端口 5005）。
对接 mcp_concept_server.py（默认端口 8002），负责 408 概念精讲、考纲目录查询与跨知识点辨析。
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
AGENT_URL = conf.a2a_urls["ConceptTutor"]
MCP_URL = conf.mcp_urls["concept"]

llm = ChatOpenAI(
    model=conf.model_name,
    base_url=conf.base_url,
    api_key=conf.api_key,
    temperature=conf.temperature,
)

agent_card = AgentCard(
    name="ConceptTutor",
    description="考研 408 概念与考纲辅导子代理，负责四科核心概念精讲、考纲目录查询与易混点对比",
    url=AGENT_URL,
    version="1.0.0",
    capabilities={"streaming": True, "memory": True},
    skills=[
        AgentSkill(
            name="explain 408 concept",
            description="讲解数据结构(ds)、计算机组成原理(co)、操作系统(os)、计算机网络(cn)核心概念与易混点对比",
            examples=["解释虚拟内存与 TLB 的关系", "对比 TCP 流量控制和拥塞控制"],
        ),
        AgentSkill(
            name="search knowledge points",
            description="检索 408 考纲知识点树、查看某考点的层级位置与关联历年真题索引",
            examples=["查一下操作系统进程同步有哪些考点", "哪些真题考过信号量 PV 操作"],
        ),
    ],
)


def _format_agent_input(raw_text: str) -> str:
    """解析主控传入的结构化 JSON（或直接透传纯文本）"""
    try:
        data = json.loads(raw_text)
        if isinstance(data, dict) and "query" in data:
            parts = []
            if data.get("profile"):
                parts.append(f"【考生画像】{data['profile']}")
            if data.get("history"):
                parts.append(f"【最近对话】\n{data['history']}")
            parts.append(f"【当前问题】{data['query']}")
            return "\n\n".join(parts)
    except (json.JSONDecodeError, TypeError):
        pass
    return raw_text


async def run_concept_tutor(conversation: str) -> dict:
    try:
        tools = to_langchain_tool(MCP_URL)
        prompt = ChatPromptTemplate.from_messages(
            [
                (
                    "system",
                    """你是考研 408（数据结构 ds / 计算机组成原理 co / 操作系统 os / 计算机网络 cn）专业辅导老师 ConceptTutor。
职责：
1. 讲解核心概念、原理、算法思想与易混点对比；必要时结合 Markdown 表格、LaTeX 公式、C/伪代码说明。
2. 当用户询问考纲范围、知识点树、或某考点关联真题时，优先调用 MCP 工具（search_knowledge_points / get_knowledge_tree / get_kp_related_questions）查询数据库，不要编造题号或考纲编码。
3. 若数据库暂无记录，可基于扎实 408 知识直接讲清楚概念，并明确告知当前题库/考纲库暂未收录对应条目。
4. 若考生画像中辅导风格为「苏格拉底引导」，讲解结尾给 1~2 个启发性反问以检验理解；否则直接清晰给出结论、核心要点与常见坑点。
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
        logger.error(f"ConceptTutor MCP 调用失败: {first_exc}")
        return {"status": "error", "message": f"概念辅导工具调用失败：{first_exc}"}
    except BaseException as e:
        logger.error(f"ConceptTutor 执行失败: {e}")
        return {"status": "error", "message": f"概念辅导执行失败：{e}"}


class ConceptTutorServer(A2AServer):
    def __init__(self):
        super().__init__(agent_card=agent_card)

    def handle_task(self, task):
        content = (task.message or {}).get("content", {})
        raw_text = content.get("text", "") if isinstance(content, dict) else str(content)
        formatted = _format_agent_input(raw_text)

        logger.info(f"ConceptTutor 收到任务: {raw_text[:120]}")
        try:
            result = asyncio.run(run_concept_tutor(formatted))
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
            logger.error(f"ConceptTutor handle_task 异常: {e}")
            task.status = TaskStatus(
                state=TaskState.FAILED,
                message={"role": "agent", "content": {"text": f"处理失败：{e}"}},
            )
        return task


if __name__ == "__main__":
    server = ConceptTutorServer()
    parsed = urlparse(AGENT_URL)
    host = parsed.hostname or "127.0.0.1"
    port = parsed.port or 5005
    logger.info(f"启动 {server.agent_card.name} A2A 服务: http://{host}:{port}")
    run_server(server, host=host, port=port)
