"""B16 (Phase 1 reconciliation, Phase 3): multi-replica scheduler
coordination for budget's jobs.

Two angles pinned here per the finding's own closure criteria
(``BASE_SYSTEM_ROADMAP_RESTRUCTURE_REPORT.md`` §8):

1. ``B16-dep.clinic_local_confirm`` — each job's "due" computation uses
   the clinic's own local day, not a raw server date.
2. The B16 direction itself (row-claim) — ``FOR UPDATE SKIP LOCKED`` on
   ``expire_budgets``/``send_budget_reminders`` so two concurrent
   replicas processing the same clinic at the same tick never both
   expire/remind the same budget (double `budget.expired` /
   `budget.reminder_sent`, confirmed via real concurrent connections,
   not asserted by inspection — same shape as
   ``test_copilot_settings_limits.py``'s concurrent-request test).

``purge_budget_access_logs`` (budget's third scheduled job) is a bulk
``DELETE`` with no claim semantics to add: two concurrent deletes against
the same cutoff are already idempotent (the second finds nothing to
delete) and there is no external side effect to duplicate — not
exercised here for that reason, not an oversight.
"""

from __future__ import annotations

import asyncio
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from uuid import uuid4

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth.models import Clinic, User
from app.core.events import event_bus
from app.core.events.types import EventType
from app.core.utils import dates as dates_module
from app.modules.budget.models import Budget
from app.modules.budget.tasks import expire_budgets, send_budget_reminders
from app.modules.patients.models import Patient


def _freeze_dates_module(monkeypatch: pytest.MonkeyPatch, instant: datetime) -> None:
    """Same helper as test_clinic_today.py: freeze "now" in
    app.core.utils.dates so a non-UTC-adjacent-timezone scenario lands
    deterministically regardless of when the test actually runs."""

    class _FrozenDatetime(datetime):
        @classmethod
        def now(cls, tz=None):  # noqa: ANN001
            return instant.astimezone(tz) if tz else instant

    monkeypatch.setattr(dates_module, "datetime", _FrozenDatetime)


def _record_published(monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, dict]]:
    calls: list[tuple[str, dict]] = []
    original_publish = event_bus.publish

    async def recording_publish(event_type, data, **kwargs):
        calls.append((event_type, data))
        return await original_publish(event_type, data, **kwargs)

    monkeypatch.setattr(event_bus, "publish", recording_publish)
    return calls


async def _patient(db: AsyncSession, clinic_id) -> Patient:
    patient = Patient(
        id=uuid4(), clinic_id=clinic_id, first_name="Ana", last_name="Test", email="a@test.com"
    )
    db.add(patient)
    await db.flush()
    return patient


async def _user(db: AsyncSession) -> User:
    user = User(
        id=uuid4(),
        email=f"budget-race-{uuid4().hex[:8]}@test.com",
        password_hash="x",
        first_name="Race",
        last_name="User",
    )
    db.add(user)
    await db.flush()
    return user


@pytest.mark.asyncio
async def test_expire_budgets_uses_clinic_local_day_not_server(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A budget whose valid_until is "yesterday" in the clinic's own
    timezone, but still "today" in UTC, must be judged expired by the
    clinic's date — Pacific/Kiritimati (UTC+14) is 26h off UTC (same
    zone test_clinic_today.py uses), so one of the two dates always
    disagrees with server/UTC."""
    user = await _user(db_session)
    clinic = Clinic(id=uuid4(), name="TZ Clinic", tax_id="B55500001", address={}, settings={})
    clinic.timezone = "Pacific/Kiritimati"
    db_session.add(clinic)
    await db_session.flush()
    patient = await _patient(db_session, clinic.id)

    # Frozen instant: 2026-06-15 23:30 UTC = Kiritimati-local
    # 2026-06-16 13:30 (UTC+14) — local date is the 16th, UTC date is
    # still the 15th.
    _freeze_dates_module(monkeypatch, datetime(2026, 6, 15, 23, 30, tzinfo=UTC))

    budget = Budget(
        id=uuid4(),
        clinic_id=clinic.id,
        patient_id=patient.id,
        budget_number="PRES-TZ-0001",
        status="sent",
        valid_from=date(2026, 6, 1),
        # Expired as of the clinic's local date (16th) but NOT yet as
        # of the server/UTC date (15th) — distinguishes the two clocks.
        valid_until=date(2026, 6, 15),
        created_by=user.id,
        total=Decimal("100.00"),
    )
    db_session.add(budget)
    await db_session.commit()

    await expire_budgets()

    await db_session.refresh(budget)
    assert budget.status == "expired", (
        "must expire by the clinic's local date (16th > valid_until 15th), "
        "not the server/UTC date (15th == valid_until, not yet overdue)"
    )


@pytest.mark.asyncio
async def test_send_budget_reminders_uses_clinic_local_day_not_server(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Same clock-disagreement shape as above, for the 7-day reminder
    milestone: a budget sent exactly 7 local-clinic days ago, but only
    6 UTC/server days ago, must still trigger the reminder."""
    user = await _user(db_session)
    clinic = Clinic(
        id=uuid4(),
        name="TZ Reminder Clinic",
        tax_id="B55500002",
        address={},
        settings={"budget_reminders_enabled": True},
    )
    clinic.timezone = "Pacific/Kiritimati"
    db_session.add(clinic)
    await db_session.flush()
    patient = await _patient(db_session, clinic.id)
    patient.phone = "+34600111222"

    # Kiritimati-local "today" = 2026-06-23 (13:30 local); 7 days back
    # locally is the 16th. In UTC it is still the 22nd, so "7 days ago"
    # in UTC would be the 15th — one day earlier than the clinic's own
    # answer. valid_from = 16th is exactly due by the clinic's clock.
    _freeze_dates_module(monkeypatch, datetime(2026, 6, 22, 23, 30, tzinfo=UTC))

    budget = Budget(
        id=uuid4(),
        clinic_id=clinic.id,
        patient_id=patient.id,
        budget_number="PRES-TZ-0002",
        status="sent",
        valid_from=date(2026, 6, 16),
        created_by=user.id,
        total=Decimal("100.00"),
    )
    db_session.add(budget)
    await db_session.commit()
    calls = _record_published(monkeypatch)

    await send_budget_reminders()

    reminder_events = [d for t, d in calls if t == EventType.BUDGET_REMINDER_SENT]
    assert len(reminder_events) == 1, (
        "the 7-day milestone must fire on the clinic's local 7th day, "
        "not be one day short on the server/UTC clock"
    )


@pytest.mark.asyncio
async def test_expire_budgets_concurrent_replicas_do_not_double_expire(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    """B16 direction: FOR UPDATE SKIP LOCKED means two replicas ticking
    at the same moment never both expire (and double-publish
    budget.expired for) the same budget — reproduced with two genuinely
    concurrent top-level job invocations (asyncio.gather), each opening
    its own real DB connection via async_session_maker, same as two
    actual replicas would.

    Frozen "now" (same mechanism as the clinic-local-day tests above):
    production resolves "today" via `clinic_today_for` (clinic-local),
    while `date.today()` here would read the test *runner's* system
    clock — those two disagree for part of every day in any timezone
    east of UTC (all of Europe, including this clinic's own default
    "Europe/Madrid"), which made this test fail deterministically on
    backend-test-east-of-utc without ever actually exercising the
    concurrency behavior under test."""
    _freeze_dates_module(monkeypatch, datetime(2026, 6, 15, 12, 0, tzinfo=UTC))
    user = await _user(db_session)
    clinic = Clinic(id=uuid4(), name="Race Clinic", tax_id="B55500003", address={}, settings={})
    db_session.add(clinic)
    await db_session.flush()
    patient = await _patient(db_session, clinic.id)

    budget = Budget(
        id=uuid4(),
        clinic_id=clinic.id,
        patient_id=patient.id,
        budget_number="PRES-RACE-0001",
        status="sent",
        valid_from=date(2026, 5, 16),
        valid_until=date(2026, 6, 14),
        created_by=user.id,
        total=Decimal("100.00"),
    )
    db_session.add(budget)
    await db_session.commit()

    published: list[tuple[str, dict]] = []
    original_publish = event_bus.publish

    async def recording_publish(event_type, data, **kwargs):
        published.append((event_type, data))
        return await original_publish(event_type, data, **kwargs)

    import app.modules.budget.workflow as workflow_module

    orig = workflow_module.event_bus.publish
    workflow_module.event_bus.publish = recording_publish
    try:
        await asyncio.gather(expire_budgets(), expire_budgets())
    finally:
        workflow_module.event_bus.publish = orig

    expired_events = [d for t, d in published if t == EventType.BUDGET_EXPIRED]
    assert len(expired_events) == 1, (
        f"exactly one replica must win the row claim and publish budget.expired "
        f"once, got {len(expired_events)}"
    )

    # The DB state agrees too: exactly one expiry, no double-transition.
    fresh = await db_session.get(Budget, budget.id)
    await db_session.refresh(fresh)
    assert fresh.status == "expired"


@pytest.mark.asyncio
async def test_send_budget_reminders_concurrent_replicas_do_not_double_send(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Same real-concurrency shape as the expiry test, for the reminder
    job: two simultaneous replica ticks must not both queue a reminder
    for the same budget milestone.

    Frozen "now" for the same clinic-local-day-vs-system-clock reason
    as the expiry test above."""
    _freeze_dates_module(monkeypatch, datetime(2026, 6, 15, 12, 0, tzinfo=UTC))
    user = await _user(db_session)
    clinic = Clinic(
        id=uuid4(),
        name="Race Reminder Clinic",
        tax_id="B55500004",
        address={},
        settings={"budget_reminders_enabled": True},
    )
    db_session.add(clinic)
    await db_session.flush()
    patient = await _patient(db_session, clinic.id)
    patient.phone = "+34600111222"

    budget = Budget(
        id=uuid4(),
        clinic_id=clinic.id,
        patient_id=patient.id,
        budget_number="PRES-RACE-0002",
        status="sent",
        valid_from=date(2026, 6, 7),
        created_by=user.id,
        total=Decimal("100.00"),
    )
    db_session.add(budget)
    await db_session.commit()

    published: list[tuple[str, dict]] = []

    import app.modules.budget.workflow as workflow_module

    orig = workflow_module.event_bus.publish

    async def recording_publish(event_type, data, **kwargs):
        published.append((event_type, data))
        return await orig(event_type, data, **kwargs)

    workflow_module.event_bus.publish = recording_publish
    try:
        await asyncio.gather(send_budget_reminders(), send_budget_reminders())
    finally:
        workflow_module.event_bus.publish = orig

    reminder_events = [d for t, d in published if t == EventType.BUDGET_REMINDER_SENT]
    assert len(reminder_events) == 1, (
        f"exactly one replica must win the row claim and queue the reminder "
        f"once, got {len(reminder_events)}"
    )


@pytest.mark.asyncio
async def test_expire_budgets_crash_mid_tick_leaves_no_partial_state(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    """B16-dep.crash_recovery / B16-dep.external_ambiguity, closed by a
    different, simpler answer than a stale-claim sweep: unlike
    notifications' CommunicationMessage (a real 2-phase "sending" ->
    terminal status that can get stuck), expire_budgets does the status
    flip, the history row, and the event publish all inside ONE
    transaction per clinic, committed once at the end
    (``_expire_for_clinic``). A crash before that commit rolls back
    everything — there is no persisted intermediate state to recover,
    so no sweep is needed. Pinned here by forcing a real exception
    between the first budget's status flip and the tick's commit, with
    two budgets due: if the row-claim/transaction design were only
    "mostly" atomic, the first budget could end up expired while the
    crash aborts the second — this asserts neither one does, the whole
    tick rolls back as a unit.

    Also closes B16-dep.external_ambiguity for this job specifically:
    the "real send" the finding worries about doesn't happen here at
    all — this only enqueues a CommunicationMessage row (notifications'
    own, already-protected dispatch_outbox owns the actual SMTP call,
    on a later, separate tick) — so there is no window where a crash
    could land between "patient actually notified" and "row marked
    done"; a rollback here means the patient was never notified, full
    stop, not an ambiguous partial state.
    """
    _freeze_dates_module(monkeypatch, datetime(2026, 6, 15, 12, 0, tzinfo=UTC))
    import app.modules.budget.workflow as workflow_module

    user = await _user(db_session)
    clinic = Clinic(id=uuid4(), name="Crash Clinic", tax_id="B55500005", address={}, settings={})
    db_session.add(clinic)
    await db_session.flush()
    patient_a = await _patient(db_session, clinic.id)
    patient_b = await _patient(db_session, clinic.id)

    budget_a = Budget(
        id=uuid4(),
        clinic_id=clinic.id,
        patient_id=patient_a.id,
        budget_number="PRES-CRASH-0001",
        status="sent",
        valid_from=date(2026, 5, 16),
        valid_until=date(2026, 6, 14),
        created_by=user.id,
        total=Decimal("100.00"),
    )
    budget_b = Budget(
        id=uuid4(),
        clinic_id=clinic.id,
        patient_id=patient_b.id,
        budget_number="PRES-CRASH-0002",
        status="sent",
        valid_from=date(2026, 5, 16),
        valid_until=date(2026, 6, 14),
        created_by=user.id,
        total=Decimal("100.00"),
    )
    db_session.add(budget_a)
    db_session.add(budget_b)
    await db_session.commit()

    # Simulate a crash right after the status-flip loop, before the
    # event-publish loop and the commit — the exact mid-tick point the
    # finding worries a stale/partial state could survive from.
    call_count = {"n": 0}
    original_add_entry = workflow_module.BudgetHistoryService.add_entry

    async def _crash_on_second_call(*args, **kwargs):
        call_count["n"] += 1
        if call_count["n"] == 2:
            raise RuntimeError("simulated crash mid-tick")
        return await original_add_entry(*args, **kwargs)

    monkeypatch.setattr(workflow_module.BudgetHistoryService, "add_entry", _crash_on_second_call)

    await expire_budgets()  # the task's own try/except logs and rolls back, never raises

    await db_session.refresh(budget_a)
    await db_session.refresh(budget_b)
    assert budget_a.status == "sent", (
        "a crashed tick must leave even the first-touched row untouched"
    )
    assert budget_b.status == "sent", "a crashed tick must leave the second row untouched too"
