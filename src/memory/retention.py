"""数据保留策略：episodes（TTL + 条数上限）与会话 checkpoint（TTL）。

启动时全量扫一遍并删除超限/过期项；失败由调用方 safe_remember 吞掉，
不影响服务启动。两类清理都只删「冷数据」，不碰热路径。
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from langchain_core.runnables import RunnableConfig
from langgraph.store.base import BaseStore

from core.settings import settings
from memory.episodes import coerce_episode
from memory.namespaces import student_episodes_ns
from memory.schemas import Episode, parse_iso

logger = logging.getLogger(__name__)


@dataclass
class CleanupStats:
    """episode 清理的统计结果。"""

    users: int = 0
    scanned: int = 0
    deleted_expired: int = 0
    deleted_over_cap: int = 0

    @property
    def deleted_total(self) -> int:
        return self.deleted_expired + self.deleted_over_cap


async def alist_episode_items(
    store: BaseStore, user_id: int | str, *, limit: int | None = None
) -> list[tuple[str, Episode]]:
    """列出 (store_key, Episode)。"""
    cap = limit if limit is not None else max(settings.MEMORY_EPISODE_MAX_PER_USER, 1) * 2
    cap = max(cap, 50)
    items = await store.asearch(student_episodes_ns(user_id), limit=cap)
    out: list[tuple[str, Episode]] = []
    for item in items:
        ep = coerce_episode(item.value)
        if ep is not None:
            out.append((item.key, ep))
    return out


async def acleanup_user_episodes(
    store: BaseStore,
    user_id: int | str,
    *,
    ttl_days: int | None = None,
    max_per_user: int | None = None,
    now: datetime | None = None,
) -> CleanupStats:
    """按 TTL 与条数上限删除该用户的 episodes。"""
    ttl_days = settings.MEMORY_EPISODE_TTL_DAYS if ttl_days is None else ttl_days
    max_per_user = settings.MEMORY_EPISODE_MAX_PER_USER if max_per_user is None else max_per_user
    now = now or datetime.now(UTC)
    stats = CleanupStats(users=1)

    pairs = await alist_episode_items(store, user_id)
    stats.scanned = len(pairs)
    if not pairs:
        return stats

    # 按时间新→旧
    pairs.sort(key=lambda kv: kv[1].at, reverse=True)
    cutoff = now - timedelta(days=ttl_days) if ttl_days > 0 else None

    keep: list[tuple[str, Episode]] = []
    for key, ep in pairs:
        at = parse_iso(ep.at)
        if cutoff is not None and at is not None and at < cutoff:
            await store.adelete(student_episodes_ns(user_id), key)
            stats.deleted_expired += 1
            continue
        keep.append((key, ep))

    if max_per_user > 0 and len(keep) > max_per_user:
        for key, _ep in keep[max_per_user:]:
            await store.adelete(student_episodes_ns(user_id), key)
            stats.deleted_over_cap += 1

    return stats


async def acleanup_all_student_episodes(
    store: BaseStore,
    *,
    namespace_limit: int = 500,
) -> CleanupStats:
    """遍历 student/*/episodes 并清理。"""
    total = CleanupStats()
    try:
        namespaces = await store.alist_namespaces(
            prefix=("student",),
            suffix=("episodes",),
            limit=namespace_limit,
        )
    except Exception:
        logger.warning("列出 episodes 命名空间失败", exc_info=True)
        return total

    for ns in namespaces:
        if len(ns) < 2:
            continue
        user_id = ns[1]
        try:
            part = await acleanup_user_episodes(store, user_id)
        except Exception:
            logger.warning("清理 user=%s episodes 失败", user_id, exc_info=True)
            continue
        total.users += part.users
        total.scanned += part.scanned
        total.deleted_expired += part.deleted_expired
        total.deleted_over_cap += part.deleted_over_cap

    if total.deleted_total:
        logger.info(
            "episodes 清理完成 users=%s scanned=%s expired=%s over_cap=%s",
            total.users,
            total.scanned,
            total.deleted_expired,
            total.deleted_over_cap,
        )
    return total


@dataclass
class CheckpointCleanupStats:
    """会话 checkpoint 清理的统计结果。"""

    scanned: int = 0
    deleted: int = 0
    failed: int = 0


async def _collect_thread_last_seen(
    checkpointer: Any, max_threads: int, page_size: int = 500
) -> dict[str, datetime | None]:
    """每个 thread 的最后活动时间。

    三条实测约束决定了这个写法：

    ① ``metadata`` 里**没有** ts，且 ``checkpoint`` 列是二进制序列化结果，
       用不了 ``json_extract`` —— 时间只能从官方 API 反序列化后的 dict 里取。
    ② ``filter={"step": -1}`` 不等于「每线程一条」：同一 thread 每轮 run 都会
       写一条输入快照（实测 234 个 thread 对应 1192 条），必须按 thread 去重。
    ③ ``alist`` 按 checkpoint_id 倒序，所以**每个 thread 第一次出现就是最新**，
       不需要再逐 thread 调 ``aget_tuple``。

    分页是因为倒序下最旧的排在最后，只取一页会恰好漏掉最该清理的那批。
    """
    latest: dict[str, datetime | None] = {}
    before: Any = None
    scanned = 0
    max_scan = max_threads * 8  # 每线程平均多条 step=-1，留余量

    while scanned < max_scan and len(latest) < max_threads:
        page: list[Any] = []
        async for item in checkpointer.alist(
            None, filter={"step": -1}, before=before, limit=page_size
        ):
            page.append(item)
        if not page:
            break

        for item in page:
            thread_id = item.config["configurable"]["thread_id"]
            if thread_id in latest:
                continue
            raw_ts = item.checkpoint.get("ts")
            latest[thread_id] = parse_iso(raw_ts) if isinstance(raw_ts, str) else None

        scanned += len(page)
        if len(page) < page_size:
            break
        before = RunnableConfig(
            configurable={"checkpoint_id": page[-1].config["configurable"]["checkpoint_id"]}
        )
    return latest


async def acleanup_stale_threads(
    checkpointer: Any,
    *,
    ttl_days: int | None = None,
    now: datetime | None = None,
    max_threads: int = 1000,
) -> CheckpointCleanupStats:
    """删除超过 TTL 未更新的会话线程（整 thread 删除）。

    为什么整 thread 删而不是删单个 checkpoint：checkpoint 之间靠
    ``parent_checkpoint_id`` 串成链，删中间节点会让后续恢复读到断链状态；
    ``adelete_thread`` 是官方原子操作，连同待写队列一起清。

    ``ttl_days <= 0`` 表示禁用清理。``max_threads`` 限制单次处理的线程数，
    按最后活动时间从旧到新取，超期的最先被处理，剩余留给下次启动。
    """
    ttl_days = settings.MEMORY_CHECKPOINT_TTL_DAYS if ttl_days is None else ttl_days
    stats = CheckpointCleanupStats()
    if ttl_days <= 0:
        return stats

    cutoff = (now or datetime.now(UTC)) - timedelta(days=ttl_days)
    latest = await _collect_thread_last_seen(checkpointer, max_threads)
    stats.scanned = len(latest)

    # 旧线程优先；时间不可解析的排最后，且下面会保守跳过
    epoch = datetime(1970, 1, 1, tzinfo=UTC)
    ordered = sorted(latest.items(), key=lambda kv: (kv[1] is None, kv[1] or epoch))

    for thread_id, last_seen in ordered:
        # 时间不可解析时保守保留：宁可留脏数据，也不要误删用户会话
        if last_seen is None or last_seen >= cutoff:
            continue
        try:
            await checkpointer.adelete_thread(thread_id)
            stats.deleted += 1
        except Exception:
            stats.failed += 1
            logger.warning("清理 thread=%s 失败", thread_id, exc_info=True)

    if stats.deleted or stats.failed:
        logger.info(
            "checkpoint 清理完成 scanned=%s deleted=%s failed=%s ttl=%sd",
            stats.scanned,
            stats.deleted,
            stats.failed,
            ttl_days,
        )
    return stats
