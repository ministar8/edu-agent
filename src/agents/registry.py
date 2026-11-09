"""Agent 注册表：对外暴露可用的 agent 图与元信息。"""

from dataclasses import dataclass

from langgraph.graph.state import CompiledStateGraph

from agents.orchestration.teaching_graph import edu_supervisor
from schema import AgentInfo

DEFAULT_AGENT = "edu-assistant"


@dataclass
class Agent:
    """注册表条目：给前端看的描述 + 已编译的图。"""

    description: str
    graph_like: CompiledStateGraph


agents: dict[str, Agent] = {
    DEFAULT_AGENT: Agent(
        description="408 考研智能辅导助手：知识讲解、出题练习、答案批改。",
        graph_like=edu_supervisor,
    ),
}


def get_agent(agent_id: str) -> CompiledStateGraph:
    """取已注册的图。

    未注册时直接 ``KeyError`` —— 存在性判断由调用方先做
    （服务层 ``_resolve_agent`` 会转成 404 ``unknown_agent``）。
    """
    return agents[agent_id].graph_like


def get_all_agent_info() -> list[AgentInfo]:
    """列出全部 agent 的元信息（供 ``/api/info`` 与前端 agent 选择器）。"""
    return [
        AgentInfo(key=agent_id, description=agent.description) for agent_id, agent in agents.items()
    ]
