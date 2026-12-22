"""GitHub #37 (DF-36): real dollar-based AI cost accounting + concurrency-
safe budget enforcement.

Before this fix: ``cost_cents``/``period_cost_cents`` existed on
``copilot_conversations``/``copilot_settings`` since the very first
migration but were never written to by any code path (confirmed by
grep), and ``monthly_cost_limit_cents`` had zero enforcement call sites
— ``ClinicBudgetGuard.check()`` only ever read ``monthly_token_limit``,
so a clinic with no token limit but a configured dollar limit was never
actually restricted at all, regardless of real spend. This file proves
the replacement (micro-USD columns, real provider-reported cost,
enforcement that evaluates both dimensions independently) end to end.
"""

from __future__ import annotations

import pytest
from sqlalchemy import update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from app.core.auth.models import PlatformSetting, User
from app.core.auth.service import hash_password
from app.modules.copilot.models import CopilotConversation, CopilotSettings
from app.modules.copilot.service import (
    _MANAGED_DEFAULT_MONTHLY_COST_LIMIT_MICRO_USD,
    _PLATFORM_WIDE_CAP_SETTING_KEY,
    ClinicBudgetGuard,
    CopilotSettingsService,
)
from tests.conftest import TEST_DATABASE_URL


async def _conv(db: AsyncSession, clinic_id) -> CopilotConversation:
    import uuid

    user = User(
        id=uuid.uuid4(),
        email=f"budget-test-{uuid.uuid4()}@dentisflow.test",
        password_hash=hash_password("Str0ngPassw0rd!!"),
        first_name="Test",
        last_name="User",
    )
    db.add(user)
    await db.flush()

    conv = CopilotConversation(
        id=uuid.uuid4(),
        clinic_id=clinic_id,
        user_id=user.id,
        provider="openrouter",
        model="test-model",
    )
    db.add(conv)
    await db.flush()
    return conv


@pytest.mark.asyncio
async def test_get_or_create_seeds_the_authorized_10_dollar_managed_default(
    db_session: AsyncSession, test_clinic
) -> None:
    row = await CopilotSettingsService.get_or_create(db_session, test_clinic.id)
    assert row.has_api_key is False
    assert row.monthly_cost_limit_micro_usd == _MANAGED_DEFAULT_MONTHLY_COST_LIMIT_MICRO_USD
    assert row.monthly_cost_limit_micro_usd == 10_000_000  # $10.00, the literal authorized figure


@pytest.mark.asyncio
async def test_cost_cap_is_enforced_even_with_no_token_limit_configured(
    db_session: AsyncSession, test_clinic
) -> None:
    """The exact defect #37 reports: a clinic with `monthly_token_limit
    is None` used to pass `check()` unconditionally, silently ignoring
    any configured dollar ceiling."""
    row = await CopilotSettingsService.get_or_create(db_session, test_clinic.id)
    row.monthly_token_limit = None
    row.monthly_cost_limit_micro_usd = 1_000_000  # $1.00
    row.period_cost_micro_usd = 999_999
    await db_session.commit()

    conv = await _conv(db_session, test_clinic.id)
    guard = ClinicBudgetGuard(db_session, row, conv)
    assert await guard.check() is True  # just under the cap

    row.period_cost_micro_usd = 1_000_000  # at the cap
    await db_session.commit()
    assert await guard.check() is False


@pytest.mark.asyncio
async def test_record_converts_real_cost_usd_to_micro_usd_and_accumulates(
    db_session: AsyncSession, test_clinic
) -> None:
    row = await CopilotSettingsService.get_or_create(db_session, test_clinic.id)
    conv = await _conv(db_session, test_clinic.id)
    guard = ClinicBudgetGuard(db_session, row, conv)

    guard.record(100, 50, cost_usd=0.00037)
    assert row.period_cost_micro_usd == 370
    assert conv.cost_micro_usd == 370
    assert guard.last_cost_micro_usd == 370

    guard.record(100, 50, cost_usd=0.00013)
    assert row.period_cost_micro_usd == 500
    assert conv.cost_micro_usd == 500


@pytest.mark.asyncio
async def test_record_with_no_reported_cost_does_not_advance_the_dollar_total(
    db_session: AsyncSession, test_clinic
) -> None:
    """A provider that doesn't report cost must never silently zero out
    (or otherwise fabricate) the dollar total — it simply isn't
    advanced for that one call."""
    row = await CopilotSettingsService.get_or_create(db_session, test_clinic.id)
    conv = await _conv(db_session, test_clinic.id)
    guard = ClinicBudgetGuard(db_session, row, conv)

    guard.record(100, 50, cost_usd=0.001)
    assert row.period_cost_micro_usd == 1000

    guard.record(100, 50, cost_usd=None)
    assert row.period_cost_micro_usd == 1000  # unchanged
    assert guard.last_cost_micro_usd is None


@pytest.mark.asyncio
async def test_a_clinic_with_its_own_api_key_is_never_dollar_capped_by_dentisflow(
    db_session: AsyncSession, test_clinic
) -> None:
    """Reconciling the managed allowance with customer-owned-key policy
    (CLAUDE.md SC-1 / ADR 0055): a clinic paying its own provider bill
    must never be restricted by Dentisflow's own $10 managed default,
    no matter how high its real spend climbs."""
    row = await CopilotSettingsService.get_or_create(db_session, test_clinic.id)
    row.api_key_encrypted = "enc:the-clinics-own-key"
    row.period_cost_micro_usd = 999_999_999_999  # astronomically over the managed default
    await db_session.commit()

    conv = await _conv(db_session, test_clinic.id)
    guard = ClinicBudgetGuard(db_session, row, conv)
    assert await guard.check() is True


@pytest.mark.asyncio
async def test_concurrent_turns_cannot_jointly_exceed_the_dollar_cap(
    db_session: AsyncSession, test_clinic
) -> None:
    """Mirrors the existing token-concurrency regression
    (test_copilot_settings_limits.py) for the dollar dimension: a plain
    read-then-increment would let two simultaneous turns both read
    "under cap" before either committed. `check()`'s row lock must
    serialize them."""
    row = await CopilotSettingsService.get_or_create(db_session, test_clinic.id)
    row.monthly_cost_limit_micro_usd = 1_000_000  # $1.00
    row.period_cost_micro_usd = 0
    await db_session.commit()

    other_engine = create_async_engine(TEST_DATABASE_URL, poolclass=NullPool)
    try:
        other_sessionmaker = async_sessionmaker(other_engine, class_=AsyncSession)
        async with other_sessionmaker() as other_db:
            await other_db.execute(
                update(CopilotSettings)
                .where(CopilotSettings.clinic_id == row.clinic_id)
                .values(period_cost_micro_usd=950_000)  # a "concurrent" turn already spent $0.95
            )
            await other_db.commit()
    finally:
        await other_engine.dispose()

    # This session's own `row` still has the stale in-memory value (0)
    # from before the other connection's commit.
    conv = await _conv(db_session, test_clinic.id)
    guard = ClinicBudgetGuard(db_session, row, conv)
    assert await guard.check() is True  # 950_000 < 1_000_000, still room
    guard.record(0, 0, cost_usd=0.05)  # +50_000 micro-USD -> 1_000_000 total
    await db_session.commit()
    assert await guard.check() is False  # now at the cap


@pytest.mark.asyncio
async def test_platform_wide_cap_is_off_by_default(db_session: AsyncSession, test_clinic) -> None:
    """Do not introduce unapproved platform-funded allowances: absent a
    PlatformSetting row, there is no platform-wide ceiling at all —
    never a silently-invented default number."""
    row = await CopilotSettingsService.get_or_create(db_session, test_clinic.id)
    row.monthly_token_limit = None
    row.monthly_cost_limit_micro_usd = None
    await db_session.commit()
    conv = await _conv(db_session, test_clinic.id)
    guard = ClinicBudgetGuard(db_session, row, conv)
    assert await guard.check() is True


@pytest.mark.asyncio
async def test_platform_wide_cap_blocks_every_managed_clinic_once_exhausted(
    db_session: AsyncSession, test_clinic
) -> None:
    db_session.add(
        PlatformSetting(key=_PLATFORM_WIDE_CAP_SETTING_KEY, value={"amount_micro_usd": 1_000_000})
    )
    row = await CopilotSettingsService.get_or_create(db_session, test_clinic.id)
    row.monthly_token_limit = None
    row.monthly_cost_limit_micro_usd = None  # no per-clinic cap at all
    row.period_cost_micro_usd = 1_000_000  # but the platform-wide total is already at the cap
    await db_session.commit()

    conv = await _conv(db_session, test_clinic.id)
    guard = ClinicBudgetGuard(db_session, row, conv)
    assert await guard.check() is False


@pytest.mark.asyncio
async def test_platform_wide_cap_never_applies_to_an_own_key_clinic(
    db_session: AsyncSession, test_clinic
) -> None:
    db_session.add(
        PlatformSetting(key=_PLATFORM_WIDE_CAP_SETTING_KEY, value={"amount_micro_usd": 1})
    )
    row = await CopilotSettingsService.get_or_create(db_session, test_clinic.id)
    row.api_key_encrypted = "enc:own-key"
    row.monthly_token_limit = None
    row.monthly_cost_limit_micro_usd = None
    await db_session.commit()

    conv = await _conv(db_session, test_clinic.id)
    guard = ClinicBudgetGuard(db_session, row, conv)
    # Platform-wide cap is set to an absurdly low value (1 micro-USD) —
    # if it were (wrongly) applied to this own-key clinic, check() would
    # fail. It must not even look at the aggregate for this clinic.
    assert await guard.check() is True
