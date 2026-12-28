"""Grading-cache eviction + IR extract staggering (background jobs, §6)."""

from __future__ import annotations

import logging
from datetime import UTC, datetime, timedelta

from sqlalchemy import delete, func, select

from app.db import SessionLocal
from app.models import Extract, GradingCache, Source

log = logging.getLogger(__name__)

CACHE_TTL_DAYS = 30


async def evict_stale_cache() -> int:
    cutoff = datetime.now(UTC) - timedelta(days=CACHE_TTL_DAYS)
    async with SessionLocal() as db:
        result = await db.execute(delete(GradingCache).where(GradingCache.created_at < cutoff))
        await db.commit()
        count = result.rowcount or 0
    log.info("evicted %s stale grading-cache rows", count)
    return count


async def release_next_extracts() -> int:
    """Keep one extract per active source available at a time (§8.4).

    Sources are ingested chunked, with only the first chunk scheduled; as the
    reader works through them this releases the next one, so a 40-chunk article
    trickles into the queue instead of flooding it.
    """
    now = datetime.now(UTC)
    released = 0
    async with SessionLocal() as db:
        source_ids = (
            await db.scalars(
                select(Source.id).where(
                    Source.status == "active",
                    Source.for_reading.is_(True),
                )
            )
        ).all()
        if source_ids:
            already_due = set(
                (
                    await db.scalars(
                        select(Extract.source_id)
                        .where(
                            Extract.source_id.in_(source_ids),
                            Extract.status == "active",
                            Extract.next_shown_at.isnot(None),
                            Extract.next_shown_at <= now,
                        )
                        .distinct()
                    )
                ).all()
            )
            need_release = [sid for sid in source_ids if sid not in already_due]
            if need_release:
                next_subq = (
                    select(
                        Extract.id,
                        func.row_number()
                        .over(partition_by=Extract.source_id, order_by=Extract.position.asc())
                        .label("rn"),
                    )
                    .where(
                        Extract.source_id.in_(need_release),
                        Extract.status == "active",
                        Extract.next_shown_at.is_(None),
                    )
                    .subquery()
                )
                nxt_ids = (
                    await db.scalars(select(next_subq.c.id).where(next_subq.c.rn == 1))
                ).all()
                if nxt_ids:
                    nxts = (await db.scalars(select(Extract).where(Extract.id.in_(nxt_ids)))).all()
                    for nxt in nxts:
                        nxt.next_shown_at = now
                        released += 1
        await db.commit()
    if released:
        log.info("released %s next-up IR extracts", released)
    return released
