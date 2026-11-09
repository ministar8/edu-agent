"""metadata 字段规范与实际写入的一致性。

``infra._metadata_spec.FIELDS`` 此前是一份**没有消费方**的文档：入库脚本写了
``doc_role`` / ``kb_depth``，规范里却没有 —— 而召回侧的 ``eligibility_where``
正是按这两个字段做 ``$ne`` 过滤。规范漏字段不会报错，只会让过滤静默落空。

这两条测试把「规范」从会过期的文档变成有机制保证的契约：字段必须在规范里，
且必须真的在入库脚本里被写入。
"""

from __future__ import annotations

import ast
from pathlib import Path

from infra._metadata_spec import FIELDS

INGEST_DIR = Path(__file__).resolve().parents[2] / "src" / "rag" / "ingest_layers"

DECLARED = {name for name, *_ in FIELDS}
# 召回侧过滤依赖的字段：漏一个就会让某类过滤条件落空
RETRIEVAL_FIELDS = {"doc_role", "kb_depth", "subject"}


def _written_keys() -> set[str]:
    """扫描入库脚本里所有 dict 字面量的字符串键。"""
    keys: set[str] = set()
    for path in INGEST_DIR.glob("*.py"):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if not isinstance(node, ast.Dict):
                continue
            for key in node.keys:
                if isinstance(key, ast.Constant) and isinstance(key.value, str):
                    keys.add(key.value)
    return keys


def test_retrieval_fields_are_declared() -> None:
    """检索过滤字段必须出现在规范里。"""
    missing = RETRIEVAL_FIELDS - DECLARED
    assert not missing, f"检索字段未登记进 _metadata_spec.FIELDS：{sorted(missing)}"


def test_retrieval_fields_are_actually_written() -> None:
    """规范里声明了，入库时也必须真的写 —— 否则召回过滤会落空。"""
    written = _written_keys()
    missing = RETRIEVAL_FIELDS - written
    assert not missing, f"入库脚本没有写入这些已声明的检索字段：{sorted(missing)}"
