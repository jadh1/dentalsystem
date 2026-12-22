"""The monthly limits: an admin can remove one, and a negative one is refused.

A negative token limit is worse than a typo: ``used < limit`` is then never
true, so the copilot stops for the whole clinic.
"""

from types import SimpleNamespace

import pytest
from pydantic import ValidationError
from sqlalchemy import update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from app.modules.copilot.models import CopilotSettings
from app.modules.copilot.schemas import SettingsUpdate
from app.modules.copilot.service import ClinicBudgetGuard, CopilotSettingsService
from tests.conftest import TEST_DATABASE_URL


async def _update(db, clinic, **body):
    data = SettingsUpdate(**body).model_dump(exclude_unset=True)
    return await CopilotSettingsService.update(db, clinic.id, data)


@pytest.mark.asyncio
async def test_null_removes_a_limit_and_unsent_keeps_it(db_session, test_clinic):
    row = await _update(
        db_session, test_clinic, monthly_token_limit=1000, monthly_cost_limit_micro_usd=500
    )
    assert (row.monthly_token_limit, row.monthly_cost_limit_micro_usd) == (1000, 500)

    row = await _update(db_session, test_clinic, digest_hour=8)
    assert (row.monthly_token_limit, row.monthly_cost_limit_micro_usd) == (1000, 500)

    row = await _update(
        db_session, test_clinic, monthly_token_limit=None, monthly_cost_limit_micro_usd=None
    )
    assert (row.monthly_token_limit, row.monthly_cost_limit_micro_usd) == (None, None)
    # GitHub #37 (DF-36): check() now always consults the (off-by-
    # default) platform-wide cap too, even with no per-clinic limit
    # configured — a real session is required here now, unlike before
    # this fix, when "no limit set" meant check() never touched the DB
    # at all. `has_api_key` is False for this row, so the platform-wide
    # check proceeds to a real (here, empty) PlatformSetting lookup.
    assert await ClinicBudgetGuard(db_session, row, SimpleNamespace()).check() is True


@pytest.mark.asyncio
async def test_check_sees_usage_committed_by_a_concurrent_request(db_session, test_clinic) -> None:
    """A2-dep.copilot-budget (Phase 1 reconciliation D.3/D.4): a plain
    read-then-increment on ``period_input_tokens``/``period_output_tokens``
    let two simultaneous turns both read "under limit" before either
    committed, so a clinic's cap could be silently exceeded. ``check()``
    now takes a row lock and refreshes from the DB first — this pins that
    fix by committing usage from a genuinely separate connection (not just
    a stale in-memory object) and confirming this guard's ``check()``
    sees it, not the value the row had when this test's own session first
    read it.
    """
    row = await _update(db_session, test_clinic, monthly_token_limit=1000)
    assert row.period_input_tokens == row.period_output_tokens == 0
    # Commit so the row is visible to the genuinely separate connection
    # below — service methods only flush, leaving the commit to the
    # caller, so without this the other connection would see no row at
    # all under READ COMMITTED and its UPDATE would silently match zero.
    await db_session.commit()

    # A second, independent connection — the thing a second concurrent
    # request would actually be — commits usage that pushes the clinic
    # to the limit, entirely outside this test's own session.
    other_engine = create_async_engine(TEST_DATABASE_URL, poolclass=NullPool)
    try:
        other_sessionmaker = async_sessionmaker(other_engine, class_=AsyncSession)
        async with other_sessionmaker() as other_db:
            await other_db.execute(
                update(CopilotSettings)
                .where(CopilotSettings.clinic_id == row.clinic_id)
                .values(period_input_tokens=900, period_output_tokens=100)
            )
            await other_db.commit()
    finally:
        await other_engine.dispose()

    # This session's own `row` object still has the stale in-memory
    # counters (0, 0) from before the other connection's commit — exactly
    # the shape of the race. check() must not trust them.
    guard = ClinicBudgetGuard(db_session, row, SimpleNamespace())
    assert await guard.check() is False


@pytest.mark.asyncio
async def test_get_or_create_survives_a_concurrent_first_create(test_clinic) -> None:
    """A brand-new clinic's first-ever ``/copilot/settings`` visit fires
    ``/settings`` and ``/providers`` in parallel — both call
    ``get_or_create`` for a clinic_id with no row yet. Both see no row,
    both try to INSERT; Postgres serializes the two inserts and the
    loser gets ``UniqueViolationError`` on ``clinic_id`` (the primary
    key) once the winner commits. Reproduced here with two genuinely
    separate connections (not just two calls on one session, which
    would never collide) — both must complete without raising, and
    both must return a row for this clinic.
    """
    import asyncio

    engine_a = create_async_engine(TEST_DATABASE_URL, poolclass=NullPool)
    engine_b = create_async_engine(TEST_DATABASE_URL, poolclass=NullPool)

    async def _get_or_create_and_commit(engine):
        # expire_on_commit=False: the returned row is read after this
        # function's own session closes — the default would expire its
        # attributes on commit() and then raise DetachedInstanceError on
        # the assertions below.
        sessionmaker = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
        async with sessionmaker() as db:
            row = await CopilotSettingsService.get_or_create(db, test_clinic.id)
            await db.commit()
            return row

    try:
        row_a, row_b = await asyncio.gather(
            _get_or_create_and_commit(engine_a),
            _get_or_create_and_commit(engine_b),
        )
    finally:
        await engine_a.dispose()
        await engine_b.dispose()

    assert row_a.clinic_id == row_b.clinic_id == test_clinic.id
    assert row_a.provider == row_b.provider


@pytest.mark.parametrize("field", ["monthly_token_limit", "monthly_cost_limit_micro_usd"])
def test_negative_limit_is_refused(field):
    with pytest.raises(ValidationError):
        SettingsUpdate(**{field: -1})


def test_zero_limit_is_accepted():
    """Zero stops the copilot without removing the limit, as it does today."""
    assert SettingsUpdate(monthly_token_limit=0).monthly_token_limit == 0
