"""把 TaskPolicy 的资格语义翻译成 Chroma where。

契约层（``schema.task_policy``）只表达「哪些 doc_role 被禁止」，不感知具体
向量库的查询 DSL；翻译集中在本模块 —— 换存储引擎只改这里，不用动 schema，
也不用改调用方签名。

安全口径（见 `docs/RAG_BOUNDARY_MAP.md` I7）：exam 资源过滤在召回侧（本模块）
与出包侧（``evidence_policy._resource_blocked``）各一道，缺一不可。
"""

from __future__ import annotations

from schema.task_policy import TaskPolicy


def eligibility_where(policy: TaskPolicy) -> dict | None:
    """TaskPolicy 的资格约束 → Chroma where；无任何约束时返回 None。"""
    ne: list[dict] = [{"doc_role": {"$ne": role}} for role in policy.blocked_doc_roles]
    if policy.blocks_exam_depth:
        ne.append({"kb_depth": {"$ne": "exams"}})
    return merge_where_filters(*ne)


def merge_where_filters(*filters: dict | None) -> dict | None:
    """合并多个 Chroma where；全空返回 None。"""
    parts = [f for f in filters if f]
    if not parts:
        return None
    if len(parts) == 1:
        return parts[0]
    return {"$and": parts}
