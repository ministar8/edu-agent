"""编排层内部的依赖方向护栏（AST 静态扫描，不执行任何模块）。

`agents/runtime/__init__.py` 与 `agents/orchestration/__init__.py` 的 docstring 都
写了「禁止反向 import」，但此前只靠注释与代码评审维持 —— 这里把约定变成机制：

1. ``runtime`` 顶层不得 import ``specialists`` / ``orchestration``
   —— 否则 ``specialists → runtime.tools → specialists`` 成环。
2. ``specialists`` 顶层不得 import ``orchestration``
   —— 专家不该知道自己被谁编排。

**函数内延迟导入不在检查范围**：出题/批改工具确实要调专家核心
（见 ``runtime/tools/_business.py``），那是刻意的、且只在调用时发生。
"""

from __future__ import annotations

import ast
from pathlib import Path

AGENTS_DIR = Path(__file__).resolve().parents[2] / "src" / "agents"


def _top_level_imports(path: Path) -> set[str]:
    """模块顶层的 import 目标（不递归进函数体）。"""
    tree = ast.parse(path.read_text(encoding="utf-8"))
    found: set[str] = set()
    for node in tree.body:
        if isinstance(node, ast.ImportFrom) and node.module:
            found.add(node.module)
        elif isinstance(node, ast.Import):
            found.update(alias.name for alias in node.names)
    return found


def test_runtime_does_not_import_upper_layers_at_top_level() -> None:
    """runtime 是底座，顶层反向 import 上层会立刻成环。"""
    offenders: list[str] = []
    for path in (AGENTS_DIR / "runtime").rglob("*.py"):
        bad = {
            module
            for module in _top_level_imports(path)
            if module.startswith(("agents.specialists", "agents.orchestration"))
        }
        if bad:
            offenders.append(f"{path.relative_to(AGENTS_DIR)}: {sorted(bad)}")

    assert not offenders, "runtime 顶层 import 了上层模块（应改为函数内延迟导入）：\n" + "\n".join(
        offenders
    )


def test_specialists_do_not_import_orchestration() -> None:
    """专家层只依赖 runtime，不感知编排层。"""
    offenders: list[str] = []
    for path in (AGENTS_DIR / "specialists").rglob("*.py"):
        bad = {
            module
            for module in _top_level_imports(path)
            if module.startswith("agents.orchestration")
        }
        if bad:
            offenders.append(f"{path.relative_to(AGENTS_DIR)}: {sorted(bad)}")

    assert not offenders, (
        "specialists 顶层 import 了编排层（依赖方向应为 specialists → runtime）：\n"
        + "\n".join(offenders)
    )
