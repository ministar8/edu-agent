"""检索结果 → 对外契约的转换（``build_retrieval_result``）。

这段决定**模型看到什么**：context 怎么拼、empty 怎么判、降级注记加不加。
写错的后果不是报错，而是模型误判「知识库里没有」——所以每条分支都要钉住。
"""

from __future__ import annotations

from agents.runtime.tools import build_retrieval_result
from rag.retrieval.evidence import FusedEvidence


def test_ok_result_carries_context_and_sources() -> None:
    fused = FusedEvidence(final_context="栈是一种后进先出结构。", sources=["ds.md", "os.md"])

    result = build_retrieval_result(query="什么是栈", fused=fused, verification=None)

    assert result.status == "ok"
    assert result.query == "什么是栈"
    assert "栈是一种后进先出结构。" in result.context
    assert "来源: ds.md, os.md" in result.context
    assert result.sources == ["ds.md", "os.md"]


def test_blank_context_maps_to_empty_status() -> None:
    fused = FusedEvidence(final_context="   ", sources=[])

    result = build_retrieval_result(query="q", fused=fused, verification=None)

    assert result.status == "empty"
    assert "未找到相关内容" in result.context


def test_degraded_layer_pack_is_announced() -> None:
    """主池不足时明确告知模型，避免它以为「库里就是没有」。"""
    fused = FusedEvidence(
        final_context="正文",
        metadata={"layer_pack": {"degraded": True, "dropped_legacy": 3, "n_pack": 2, "keep": 5}},
    )

    result = build_retrieval_result(query="q", fused=fused, verification=None)

    assert "证据包降级" in result.context
    assert "剔除 legacy 3 条" in result.context


def test_fallback_note_mentions_legacy_count() -> None:
    fused = FusedEvidence(
        final_context="正文",
        metadata={"layer_pack": {"used_fallback": 2, "n_pack": 4, "keep": 5}},
    )

    result = build_retrieval_result(query="q", fused=fused, verification=None)

    assert "fallback 池补入 legacy 2 条" in result.context


def test_no_layer_pack_adds_no_note() -> None:
    fused = FusedEvidence(final_context="正文", metadata={})

    result = build_retrieval_result(query="q", fused=fused, verification=None)

    assert "降级" not in result.context
    assert "fallback" not in result.context
