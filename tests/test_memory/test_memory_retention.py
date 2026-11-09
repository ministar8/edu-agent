"""会话 checkpoint 的 TTL 清理：只删超期 thread，且整 thread 删。

stub checkpointer 模拟 ``alist`` 的倒序返回与 ``adelete_thread``，
不碰真实 checkpoints.db。
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any

import pytest

from memory.retention import acleanup_stale_threads

NOW = datetime(2026, 11, 9, tzinfo=UTC)


class _StubCheckpointer:
    """rows 形如 (thread_id, 该条 checkpoint 的 ts)，按 ts 倒序返回以模拟 alist。"""

    def __init__(self, rows: list[tuple[str, Any]]) -> None:
        self._rows = sorted(rows, key=lambda r: r[1] or "", reverse=True)
        self.deleted: list[str] = []
        self.fail_on: set[str] = set()

    async def alist(self, config, *, filter=None, before=None, limit=None):  # noqa: A002, ARG002
        for thread_id, ts in self._rows[:limit]:
            yield SimpleNamespace(
                config={"configurable": {"thread_id": thread_id, "checkpoint_id": thread_id}},
                checkpoint={"ts": ts},
            )

    async def adelete_thread(self, thread_id: str) -> None:
        if thread_id in self.fail_on:
            raise RuntimeError("delete failed")
        self.deleted.append(thread_id)


@pytest.mark.asyncio
async def test_deletes_only_expired_threads() -> None:
    cp = _StubCheckpointer(
        [
            ("old", (NOW - timedelta(days=40)).isoformat()),
            ("fresh", (NOW - timedelta(days=1)).isoformat()),
        ]
    )

    stats = await acleanup_stale_threads(cp, ttl_days=30, now=NOW)

    assert cp.deleted == ["old"]
    assert stats.scanned == 2
    assert stats.deleted == 1


@pytest.mark.asyncio
async def test_dedupes_multiple_checkpoints_per_thread() -> None:
    """同一 thread 多条 step=-1 时只取最新那条，避免旧快照被误判为超期。"""
    cp = _StubCheckpointer(
        [
            ("t1", "2026-11-01T00:00:00+00:00"),  # 最新，8 天前 → 保留
            ("t1", "2026-10-01T00:00:00+00:00"),  # 同 thread 旧快照，应被忽略
            ("t2", "2026-09-01T00:00:00+00:00"),  # 69 天前 → 删除
        ]
    )

    stats = await acleanup_stale_threads(cp, ttl_days=30, now=NOW)

    assert cp.deleted == ["t2"]
    assert stats.scanned == 2


@pytest.mark.asyncio
async def test_keeps_thread_exactly_at_cutoff() -> None:
    """刚好等于 TTL 边界时保留：只有严格早于 cutoff 才算过期。"""
    cp = _StubCheckpointer([("edge", (NOW - timedelta(days=30)).isoformat())])

    stats = await acleanup_stale_threads(cp, ttl_days=30, now=NOW)

    assert cp.deleted == []
    assert stats.deleted == 0


@pytest.mark.asyncio
async def test_zero_ttl_disables_cleanup() -> None:
    cp = _StubCheckpointer([("ancient", (NOW - timedelta(days=999)).isoformat())])

    stats = await acleanup_stale_threads(cp, ttl_days=0, now=NOW)

    assert cp.deleted == []
    assert stats.scanned == 0


@pytest.mark.asyncio
async def test_keeps_thread_when_timestamp_missing() -> None:
    """时间不可解析时保守保留，宁可留脏数据也不误删用户会话。"""
    cp = _StubCheckpointer([("bad", None), ("bad2", "not-a-timestamp")])

    stats = await acleanup_stale_threads(cp, ttl_days=30, now=NOW)

    assert cp.deleted == []
    assert stats.deleted == 0


@pytest.mark.asyncio
async def test_naive_timestamp_treated_as_utc() -> None:
    naive = (NOW - timedelta(days=40)).replace(tzinfo=None).isoformat()
    cp = _StubCheckpointer([("naive", naive)])

    stats = await acleanup_stale_threads(cp, ttl_days=30, now=NOW)

    assert cp.deleted == ["naive"]
    assert stats.deleted == 1


@pytest.mark.asyncio
async def test_continues_after_single_failure() -> None:
    cp = _StubCheckpointer(
        [
            ("bad", (NOW - timedelta(days=40)).isoformat()),
            ("ok", (NOW - timedelta(days=40)).isoformat()),
        ]
    )
    cp.fail_on = {"bad"}

    stats = await acleanup_stale_threads(cp, ttl_days=30, now=NOW)

    assert cp.deleted == ["ok"]
    assert stats.failed == 1
    assert stats.deleted == 1
