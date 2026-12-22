"""GitHub #38 (DF-37): persistent, multi-worker-safe email provider usage.

Before this fix, ``EmailUsageSummary.provider_reported`` was
unconditionally hardcoded to ``None`` in ``usage.get_local_email_usage``
— nothing in the codebase ever wrote to it. ``PlatformEmailProviderUsageService``
replaces it with a real singleton DB row, so the figure survives a
worker restart and is visible to every worker process (proven here via
two independent sessions, not a same-session simulation — the exact
distinction CLAUDE.md's own "Backend patterns" section calls out for
this class of fix).
"""

from __future__ import annotations

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import async_session_maker
from app.modules.notifications.usage import PlatformEmailProviderUsageService


@pytest.mark.asyncio
async def test_record_then_get_returns_the_persisted_snapshot(db_session: AsyncSession):
    await PlatformEmailProviderUsageService.record(
        db_session,
        "resend",
        {
            "x-resend-daily-quota": "100",
            "x-resend-monthly-quota": "3000",
            "ratelimit-limit": "10",
            "ratelimit-remaining": "9",
        },
    )
    await db_session.commit()

    result = await PlatformEmailProviderUsageService.get(db_session)
    synced_at = result.pop("synced_at")
    assert result == {
        "provider": "resend",
        "daily_quota": 100,
        "monthly_quota": 3000,
        "rate_limit_limit": 10,
        "rate_limit_remaining": 9,
    }
    assert synced_at is not None


@pytest.mark.asyncio
async def test_get_returns_none_when_nothing_ever_recorded(db_session: AsyncSession):
    assert await PlatformEmailProviderUsageService.get(db_session) is None


@pytest.mark.asyncio
async def test_record_is_a_singleton_upsert_not_a_growing_table(db_session: AsyncSession):
    await PlatformEmailProviderUsageService.record(
        db_session, "resend", {"x-resend-daily-quota": "100"}
    )
    await db_session.commit()
    await PlatformEmailProviderUsageService.record(
        db_session, "resend", {"x-resend-daily-quota": "200"}
    )
    await db_session.commit()

    from sqlalchemy import func, select

    from app.modules.notifications.models import PlatformEmailProviderUsage

    count = (
        await db_session.execute(select(func.count()).select_from(PlatformEmailProviderUsage))
    ).scalar_one()
    assert count == 1

    result = await PlatformEmailProviderUsageService.get(db_session)
    assert result["daily_quota"] == 200


@pytest.mark.asyncio
async def test_a_write_from_one_session_is_visible_to_a_second_independent_session(
    db_session: AsyncSession,
):
    """The real defect this fix closes: the old value lived only in the
    process/request that produced it. Simulate a second worker process
    by opening a genuinely separate session (not db_session itself) and
    confirming it independently sees the committed row."""
    await PlatformEmailProviderUsageService.record(
        db_session, "resend", {"x-resend-daily-quota": "42"}
    )
    await db_session.commit()

    async with async_session_maker() as other_session:
        result = await PlatformEmailProviderUsageService.get(other_session)
        assert result is not None
        assert result["daily_quota"] == 42


@pytest.mark.asyncio
async def test_record_with_empty_headers_is_a_noop(db_session: AsyncSession):
    await PlatformEmailProviderUsageService.record(db_session, "resend", {})
    await db_session.commit()
    assert await PlatformEmailProviderUsageService.get(db_session) is None


@pytest.mark.asyncio
async def test_record_ignores_unparseable_header_values_without_raising(
    db_session: AsyncSession,
):
    await PlatformEmailProviderUsageService.record(
        db_session, "resend", {"x-resend-daily-quota": "not-a-number"}
    )
    await db_session.commit()
    result = await PlatformEmailProviderUsageService.get(db_session)
    assert result is not None
    assert result["daily_quota"] is None
