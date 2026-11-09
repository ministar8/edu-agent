"""共享工具：检索类 + 出题/批改，供三个专家复用。

检索工具统一返回 `schema.evidence.RetrievalResult` 的 dict 载荷
（`as_tool_payload`），不再只给一截字符串 —— 引用 UI 与调试依赖 docs 中的
chunk_id / 路径 / 分数。

对外只暴露工具实例与 `build_retrieval_result`；内部实现按职责分在
`_payload`（载荷映射）/ `_sinks`（SSE 回调）/ `_search`（检索编排）/
`_business`（业务工具）四个模块。
"""

from agents.runtime.tools._business import (
    agenerate_practice_questions,
    agrade_student_answer,
)
from agents.runtime.tools._payload import build_retrieval_result
from agents.runtime.tools._search import (
    aknowledge_search,
    asearch_question_templates,
    asearch_standard_answer,
    atext_search,
)

__all__ = [
    "agenerate_practice_questions",
    "agrade_student_answer",
    "aknowledge_search",
    "asearch_question_templates",
    "asearch_standard_answer",
    "atext_search",
    "build_retrieval_result",
]
