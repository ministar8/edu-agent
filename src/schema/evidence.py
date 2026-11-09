"""检索证据的**对外契约**（tools / 未来 API / 前端引用）。

`rag.retrieval.evidence.FusedEvidence` 是检索链内部模型，字段与演进绑定 Chroma/融合逻辑；
本模块只描述「工具与调用方看得见的证据」，**禁止 import rag**。

约定：
- LLM 优先读 `context`（已拼好的可引用正文）
- 机器/前端读 `docs`（含 chunk_id、路径、分数）
- `status` 显式区分 empty/error，避免只靠自然语言句子
"""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field, model_validator

# 工具结果里给模型看的正文最多保留的单文档字符数（完整正文仍在检索链内部）
DOC_EXCERPT_MAX_CHARS = 400

# 学科代码 → 中文名。与 `rag.ingest_layers._shared.SUBJECTS` 对齐；
# 本模块不 import rag（见文件头约定），故在此维护一份**纯展示**映射。
SUBJECT_LABELS: dict[str, str] = {
    "data_structure": "数据结构",
    "computer_organization": "计算机组成原理",
    "operating_system": "操作系统",
    "computer_network": "计算机网络",
}


class EvidenceDoc(BaseModel):
    """单条可引用证据（对外精简字段）。"""

    evidence_id: str = Field(default="", description="证据 ID")
    source: str = Field(default="unknown", description="来源文件名")
    section_path: str = Field(default="", description="章节路径")
    subject: str = Field(default="", description="学科代码，如 computer_network")
    subject_label: str = Field(default="", description="学科中文名，供 UI 直接展示")
    chunk_id: str = Field(default="", description="chunk ID（引用定位）")
    origin: str = Field(
        default="main",
        description="证据来源：main=主召回 / window=窗口展开 / parent=父窗口 / hyde=HyDE 兜底 / topup=层补齐",
    )
    score: float = Field(
        default=0.0,
        description=(
            "综合得分；★ B1（§1.5 R4）契约：**相似度语义，数值越高越相似**（唯一换算点 "
            "`infra.embeddings.similarity_from_distance`，距离→相似度）。主路径取 rerank_score，"
            "回退取 RRF recall_score，top-up 取向量相似度——三者均为「越高越好」的同向量。"
        ),
    )
    rerank_score: float = Field(default=0.0, description="重排得分")
    knowledge_points: list[str] = Field(default_factory=list)
    excerpt: str = Field(default="", description="正文摘录（可能截断）")

    @model_validator(mode="after")
    def _fill_subject_label(self) -> EvidenceDoc:
        """subject_label 留空时按 subject 自动补中文名，调用方只传代码即可。"""
        if not self.subject_label and self.subject:
            self.subject_label = SUBJECT_LABELS.get(self.subject, "")
        return self


class RetrievalResult(BaseModel):
    """一次检索工具调用的结构化结果。"""

    status: Literal["ok", "empty", "error"] = Field(description="检索结局")
    query: str = Field(default="", description="实际用于检索的查询")
    context: str = Field(
        default="",
        description="给 LLM 的正文（含来源/质量注记）；empty/error 时为说明句",
    )
    sources: list[str] = Field(default_factory=list, description="去重后的来源文件名")
    docs: list[EvidenceDoc] = Field(default_factory=list)
    verification: str = Field(default="", description="证据校验 verdict，如 pass/warn/fail")
    verification_reasons: list[str] = Field(default_factory=list)
    error: str | None = Field(default=None, description="status=error 时的错误摘要")
    error_kind: Literal["unavailable", "internal"] | None = Field(
        default=None,
        description=(
            "status=error 时的**机器可读**分类："
            "unavailable=外部依赖暂时不可用（可重试，别当故障上报）；"
            "internal=检索链内部缺陷（重试无用，需排查）。"
            "只有 status=error 时非空；empty 是正常结局，不属于错误。"
        ),
    )

    def as_tool_payload(self) -> dict[str, Any]:
        """工具返回值：模型读 context，程序读 docs/status。"""
        return self.model_dump()


def excerpt(text: str, limit: int = DOC_EXCERPT_MAX_CHARS) -> str:
    """截断正文摘录（超长加省略号）。"""
    text = text or ""
    if len(text) <= limit:
        return text
    return text[: limit - 1] + "…"
