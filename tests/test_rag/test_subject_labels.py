"""学科代码的单一真源校验。

``schema.evidence.SUBJECT_LABELS`` 是给 UI 展示的中文名映射。按契约层约定它
不 import rag，因此与 ``rag.ingest_layers._shared.SUBJECTS`` 各存一份学科代码
集合。这条测试锁定两者一致 —— 只在一处加学科时会立刻变红。
"""

from __future__ import annotations

from rag.ingest_layers._shared import SUBJECTS
from schema.evidence import SUBJECT_LABELS


def test_subject_labels_cover_all_ingest_subjects() -> None:
    assert set(SUBJECT_LABELS) == set(SUBJECTS)


def test_subject_labels_are_non_empty_and_unique() -> None:
    labels = list(SUBJECT_LABELS.values())
    assert all(label.strip() for label in labels)
    assert len(labels) == len(set(labels))
