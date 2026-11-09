"""检索策略上下文的读取优先级：ContextVar → RunnableConfig → LangGraph config。

优先级写反的后果是「同一轮里检索用了上一轮的模式」，而这种错误不会报错，
只会让召回策略静默跑偏，所以三条来源各钉一条。
"""

from __future__ import annotations

from collections.abc import Iterator

import pytest

from agents.orchestration import task_context


@pytest.fixture(autouse=True)
def _clean_context_var() -> Iterator[None]:
    """每个用例前后清空 ContextVar —— 它是模块级变量，不清会跨用例污染。"""
    task_context._CONTEXT_VAR.set(None)
    yield
    task_context._CONTEXT_VAR.set(None)


def test_reads_context_var_first() -> None:
    task_context.set_context_mode("practice")

    assert task_context.get_context_mode() == "practice"


def test_falls_back_to_runnable_config() -> None:
    config = {"configurable": {"context_mode": "verify"}}

    assert task_context.get_context_mode(config) == "verify"


def test_context_var_beats_config() -> None:
    task_context.set_context_mode("grade")
    config = {"configurable": {"context_mode": "verify"}}

    assert task_context.get_context_mode(config) == "grade"


def test_invalid_mode_is_ignored() -> None:
    """非法值不写入，读取时回落为 None（而不是把脏值传下去）。"""
    task_context.set_context_mode("not-a-mode")

    assert task_context.get_context_mode() is None


def test_invalid_config_value_is_ignored() -> None:
    config = {"configurable": {"context_mode": "not-a-mode"}}

    assert task_context.get_context_mode(config) is None
