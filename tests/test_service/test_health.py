"""health 的 SQLite 探针：正常、缺失、损坏三种情形。

只读探针不写库，因此用 tmp_path 造一次性库，不碰 `data/sqlite/` 下的真实数据。
"""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

import service.health as health_module
from service.health import _check_sqlite_file, _probe_sqlite


def _make_db(path: Path) -> Path:
    conn = sqlite3.connect(path)
    try:
        conn.execute("CREATE TABLE t (id INTEGER)")
        conn.commit()
    finally:
        conn.close()
    return path


def test_probe_ok(tmp_path: Path) -> None:
    result = _check_sqlite_file(_make_db(tmp_path / "ok.db"))

    assert result["status"] == "up"
    assert result["latency_ms"] >= 0


def test_probe_missing_file(tmp_path: Path) -> None:
    result = _check_sqlite_file(tmp_path / "absent.db")

    assert result["status"] == "down"
    assert result["error"] == "文件不存在"


def test_probe_corrupted_file(tmp_path: Path) -> None:
    """不是 SQLite 格式：能打开连接，但读 schema 时报 DatabaseError。"""
    bad = tmp_path / "bad.db"
    bad.write_bytes(b"this is definitely not a sqlite database" * 50)

    result = _check_sqlite_file(bad)

    assert result["status"] == "down"
    assert "DatabaseError" in result["error"]


@pytest.mark.asyncio
async def test_probe_sqlite_marks_overall_down_when_any_missing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    good = _make_db(tmp_path / "good.db")
    missing = tmp_path / "missing.db"
    monkeypatch.setattr(
        health_module, "_sqlite_targets", lambda: {"good": good, "missing": missing}
    )

    result = await _probe_sqlite()

    assert result["status"] == "down"
    assert result["databases"]["good"]["status"] == "up"
    assert result["databases"]["missing"]["status"] == "down"


@pytest.mark.asyncio
async def test_probe_sqlite_all_up(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    a = _make_db(tmp_path / "a.db")
    b = _make_db(tmp_path / "b.db")
    monkeypatch.setattr(health_module, "_sqlite_targets", lambda: {"a": a, "b": b})

    result = await _probe_sqlite()

    assert result["status"] == "up"
    assert set(result["databases"]) == {"a", "b"}
