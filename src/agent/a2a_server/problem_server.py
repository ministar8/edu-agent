"""
刷题、批改与确定性计算 A2A 子代理服务器：ProblemTutor（默认端口 5006）。
对接 mcp_problem_server.py（默认端口 8001），负责：
- 408 确定性计算（IEEE 754、原反补移码、CIDR 子网划分、Cache 地址划分）
- 题库检索、AI 出题入库、选择题自动批改、主观题批改入库与错题联动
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
AGENT_URL = conf.a2a_urls["ProblemTutor"]
MCP_URL = conf.mcp_urls["problem"]

llm = ChatOpenAI(
    model=conf.model_name,
    base_url=conf.base_url,
    api_key=conf.api_key,
    temperature=conf.temperature,
)

agent_card = AgentCard(
    name="ProblemTutor",
    description="考研 408 刷题、批改与计算校验子代理，支持题库检索、AI 出题、自动/智能批改与确定性计算",
    url=AGENT_URL,
    version="1.0.0",
    capabilities={"streaming": True, "memory": True},
    skills=[
        AgentSkill(
            name="deterministic 408 calculation",
            description="使用确定性工具精确计算 IEEE 754 浮点编码、原反补移码、CIDR 子网划分与 Cache 地址映射",
            examples=["把 -12.375 转成 IEEE 754 单精度十六进制", "192.168.1.0/24 划成 /26 子网"],
        ),
        AgentSkill(
            name="query and generate problems",
            description="按科目/年份/难度/知识点查题或生成 408 练习题并保存至题库",
            examples=["给我出 2 道操作系统页面置换选择题", "查 2019 年 408 计组真题"],
        ),
        AgentSkill(
            name="grade answers",
            description="批改选择题或综合应用题，记录作答并自动联动更新掌握度与错题本",
            examples=["2019-Q11 我选 C，帮我批改", "帮我批改这道 PV 操作解答"],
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
            if data.get("session_id"):
                parts.append(f"【session_id】{data['session_id']}")
            if data.get("profile"):
                parts.append(f"【考生画像】{data['profile']}")
            if data.get("history"):
                parts.append(f"【最近对话】\n{data['history']}")
            parts.append(f"【当前请求】{data['query']}")
            return "\n\n".join(parts)
    except (json.JSONDecodeError, TypeError):
        pass
    return raw_text


async def run_problem_tutor(conversation: str) -> dict:
    try:
        tools = to_langchain_tool(MCP_URL)
        prompt = ChatPromptTemplate.from_messages(
            [
                (
                    "system",
                    """你是考研 408 刷题、批改与计算专家 ProblemTutor。
严格遵守以下规则：
1. 【确定性计算优先调用工具】：凡涉及 IEEE 754 浮点转换、原码/反码/补码/移码、CIDR 子网划分、Cache 主存地址划分，必须调用对应的 calc_* MCP 工具算出精确结果，严禁心算编造。
2. 【查题与出题】：
   - 用户要查真题/题库时，调用 query_questions 或 get_question_detail。
   - 若题库为空或用户明确要求出新练习题，可生成高质量 408 题并调用 save_custom_question 入库（获得 question_id 方便后续批改与错题追踪）；出题时**默认先只展示题干和选项，不要提前剧透答案**，除非用户明确要求同时看答案。
3. 【批改与闭环】：
   - 题库选择题优先调用 grade_choice_question 自动判分并记录。
   - 主观题/综合应用题先仔细核对每一步得分点，再调用 record_attempt 写入得分、错因与评语（答错或部分正确会自动写入错题本）。
   - 调用需要 user_id / session_id 的工具时，使用输入中提供的 user_id 和 session_id。
4. 答案与解析结论必须前后一致，严禁自我改口或并列矛盾结论。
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
        logger.error(f"ProblemTutor MCP 调用失败: {first_exc}")
        return {"status": "error", "message": f"刷题与计算工具调用失败：{first_exc}"}
    except BaseException as e:
        logger.error(f"ProblemTutor 执行失败: {e}")
        return {"status": "error", "message": f"刷题与计算执行失败：{e}"}


class ProblemTutorServer(A2AServer):
    def __init__(self):
        super().__init__(agent_card=agent_card)

    def handle_task(self, task):
        content = (task.message or {}).get("content", {})
        raw_text = content.get("text", "") if isinstance(content, dict) else str(content)
        formatted = _format_agent_input(raw_text)

        logger.info(f"ProblemTutor 收到任务: {raw_text[:120]}")
        try:
            result = asyncio.run(run_problem_tutor(formatted))
            if result["status"] == "success":
                output = result["message"]
                if "缺少" in output and ("请提供" in output or "请补充" in output):
                    task.status = TaskStatus(
                        state=TaskState.INPUT_REQUIRED,
                        message={"role": "agent", "content": {"text": output}},
                    )
                else:
                    task.artifacts = [{"parts": [{"type": "text", "text": output}]}]
                    task.status = TaskStatus(state=TaskState.COMPLETED)
            else:
                task.status = TaskStatus(
                    state=TaskState.FAILED,
                    message={"role": "agent", "content": {"text": result["message"]}},
                )
        except Exception as e:
            logger.error(f"ProblemTutor handle_task 异常: {e}")
            task.status = TaskStatus(
                state=TaskState.FAILED,
                message={"role": "agent", "content": {"text": f"处理失败：{e}"}},
            )
        return task


if __name__ == "__main__":
    server = ProblemTutorServer()
    parsed = urlparse(AGENT_URL)
    host = parsed.hostname or "127.0.0.1"
    port = parsed.port or 5006
    logger.info(f"启动 {server.agent_card.name} A2A 服务: http://{host}:{port}")
    run_server(server, host=host, port=port)
