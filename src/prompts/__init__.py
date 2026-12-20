"""RAG 提示词统一入口：集中导出 + import 期校验。

按消费方分模块：
  - `prompts.rag.retrieval` RAG 检索层单轮任务模板（ChatPromptTemplate）
  - `prompts.common`        公共行为规则
"""

import hashlib

from langchain_core.prompts import ChatPromptTemplate

from prompts._validate import validate_template
from prompts.common import (
    JSON_ONLY_RULE,
    LENGTH_LIMIT_RULE,
    OUTPUT_FORMAT_RULES,
    SAFETY_RULES,
    STRUCTURED_OUTPUT_RULE,
)
from prompts.rag import CLASSIFY_PROMPT, DECOMPOSE_PROMPT, HYDE_PROMPT

__all__ = [
    "SAFETY_RULES",
    "OUTPUT_FORMAT_RULES",
    "LENGTH_LIMIT_RULE",
    "STRUCTURED_OUTPUT_RULE",
    "JSON_ONLY_RULE",
    "CLASSIFY_PROMPT",
    "DECOMPOSE_PROMPT",
    "HYDE_PROMPT",
    "PROMPT_SET_VERSION",
]

# 带变量的模板 → 期望变量（集中登记；改模板必须同步这里）
_TEMPLATES: dict = {
    "prompts.rag.retrieval.HYDE_PROMPT": (HYDE_PROMPT, {"query", "max_chars"}),
    "prompts.rag.retrieval.CLASSIFY_PROMPT": (CLASSIFY_PROMPT, {"query"}),
    "prompts.rag.retrieval.DECOMPOSE_PROMPT": (DECOMPOSE_PROMPT, {"query", "max_subs"}),
}

for _name, (_template, _variables) in _TEMPLATES.items():
    validate_template(_template, name=_name, variables=_variables)


def _template_source(template: ChatPromptTemplate) -> str:
    """取模板的原始文本（未渲染），用于计算版本 hash。"""
    parts = []
    for message in template.messages:
        prompt = getattr(message, "prompt", None)
        parts.append(getattr(prompt, "template", None) or str(message))
    return "\n".join(parts)


def _compute_prompt_set_version() -> str:
    """全部 RAG 提示词内容的 hash —— 改任何一条，版本号就变。"""
    parts = [_template_source(template) for template, _ in _TEMPLATES.values()]
    digest = hashlib.sha256("\n\x00\n".join(parts).encode("utf-8")).hexdigest()
    return digest[:12]


PROMPT_SET_VERSION = _compute_prompt_set_version()
