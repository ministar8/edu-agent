"""TaskPolicy 资格语义 → Chroma where 的翻译。

这是安全相关的翻译层：``$ne`` 写成 ``$eq`` 会让本该被挡住的 L3 答案进入候选池，
而下游 Evidence Policy 只做二次裁剪、不保证完全兜住。因此每个 mode 的
期望条件都写死在这里，方向错、少一条、多一条都会红。
"""

from __future__ import annotations

from rag.retrieval.policy_filter import eligibility_where, merge_where_filters
from schema import ExamResources, TaskPolicy


def test_learn_blocks_all_exam_roles_and_depth() -> None:
    policy = TaskPolicy(task_mode="learn")

    assert policy.blocked_doc_roles == ("exam_answer", "exam_item", "exam_paper")
    assert policy.blocks_exam_depth is True
    assert eligibility_where(policy) == {
        "$and": [
            {"doc_role": {"$ne": "exam_answer"}},
            {"doc_role": {"$ne": "exam_item"}},
            {"doc_role": {"$ne": "exam_paper"}},
            {"kb_depth": {"$ne": "exams"}},
        ]
    }


def test_verify_releases_question_but_not_answer() -> None:
    policy = TaskPolicy(
        task_mode="verify",
        exam_resources=ExamResources(question="allowed"),
        allow_question_id_leak=True,
    )

    assert policy.blocked_doc_roles == ("exam_answer", "exam_paper")
    assert policy.blocks_exam_depth is False
    assert eligibility_where(policy) == {
        "$and": [
            {"doc_role": {"$ne": "exam_answer"}},
            {"doc_role": {"$ne": "exam_paper"}},
        ]
    }


def test_explain_releases_answer_but_not_item() -> None:
    policy = TaskPolicy(
        task_mode="explain",
        exam_resources=ExamResources(answer="allowed"),
        answer_policy="released",
    )

    assert policy.blocked_doc_roles == ("exam_item", "exam_paper")
    assert eligibility_where(policy) == {
        "$and": [
            {"doc_role": {"$ne": "exam_item"}},
            {"doc_role": {"$ne": "exam_paper"}},
        ]
    }


def test_merge_where_filters_handles_empty_single_and_multi() -> None:
    assert merge_where_filters() is None
    assert merge_where_filters(None, None) is None
    assert merge_where_filters({"a": 1}) == {"a": 1}
    assert merge_where_filters(None, {"a": 1}) == {"a": 1}
    assert merge_where_filters({"a": 1}, {"b": 2}) == {"$and": [{"a": 1}, {"b": 2}]}
