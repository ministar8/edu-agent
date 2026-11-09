"""模型解析优先级：显式参数 > 用户选择（configurable.model）> 进程默认。

这三级的顺序是「换模型」这个功能的地基：RAG 检索链曾经固定读 ``LLM_MODEL``，
用户在界面上换模型只改变回答措辞，意图分类与查询改写仍走旧模型。本文件把
优先级钉死，避免以后有人为了「省事」把中间一级去掉。
"""

from __future__ import annotations

import pytest

from core import llm
from core.llm import FakeToolModel, config_model_ref, get_llm
from core.settings import settings
from schema.models import parse_model_ref


def test_config_model_ref_is_none_outside_runnable_context() -> None:
    """没有 graph 上下文时必须返回 None 而不是抛错（离线评测/脚本会走到这里）。"""
    assert config_model_ref() is None


def test_explicit_ref_wins_over_runtime_config(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(llm, "config_model_ref", lambda: "deepseek:deepseek-v4-pro")
    model = get_llm(streaming=False, temperature=0.0, model_ref="dashscope:qwen3.8-flash")
    assert model.model_name == "qwen3.8-flash"  # type: ignore[union-attr]


def test_runtime_config_wins_over_settings(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(llm, "config_model_ref", lambda: "deepseek:deepseek-v4-pro")
    model = get_llm(streaming=False, temperature=0.0)
    assert model.model_name == "deepseek-v4-pro"  # type: ignore[union-attr]


def test_falls_back_to_settings_when_no_config(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(llm, "config_model_ref", lambda: None)
    model = get_llm(streaming=False, temperature=0.0)
    expected_gateway, expected_model = parse_model_ref(settings.LLM_MODEL)
    if expected_gateway == "fake":
        # 测试环境 USE_FAKE_MODEL=true：走假模型早返回分支
        assert isinstance(model, FakeToolModel)
    else:
        assert model.model_name == expected_model  # type: ignore[union-attr]
