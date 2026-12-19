"""GitHub #26 (DF-25/AUD-090): budget reminders must not repeat within a
milestone cycle.

Before the fix, eligibility was a rolling 5-day cooldown against a
single ``last_reminder_sent_at`` timestamp with no record of which
milestone had actually been delivered. A budget reminded on day 7
became eligible again on day 13 (5 days after the day-7 send) and
received a second, duplicate 7-day reminder instead of the intended
14-day one — which then only fired late, on day 19+.

Walks the exact day sequence from the acceptance criteria (7, 13, 14,
19), each under two genuinely concurrent cron ticks
(``asyncio.gather``), confirming:
- day 7: exactly one reminder (milestone 7).
- day 13: zero reminders — the bug's duplicate-7d-reminder day.
- day 14: exactly one reminder (milestone 14) — not skipped by a
  lingering cooldown from a day-13 duplicate.
- day 19: zero reminders — nothing left to deliver for this budget.
"""

from __future__ import annotations

import asyncio
from datetime import UTC, date, datetime
from decimal import Decimal
from uuid import uuid4

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth.models import Clinic, User
from app.core.events.types import EventType
from app.core.utils import dates as dates_module
from app.modules.budget.models import Budget
from app.modules.budget.tasks import send_budget_reminders
from app.modules.patients.models import Patient


def _freeze_dates_module(monkeypatch: pytest.MonkeyPatch, instant: datetime) -> None:
    """Same helper as test_budget_scheduler_coordination.py: freeze "now"
    in app.core.utils.dates so clinic-local-day resolution is
    deterministic regardless of when the test actually runs."""

    class _FrozenDatetime(datetime):
        @classmethod
        def now(cls, tz=None):  # noqa: ANN001
            return instant.astimezone(tz) if tz else instant

    monkeypatch.setattr(dates_module, "datetime", _FrozenDatetime)


@pytest.mark.asyncio
async def test_reminder_cycle_days_7_13_14_19_under_concurrent_ticks(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    user = User(
        id=uuid4(),
        email=f"milestone-{uuid4().hex[:8]}@test.com",
        password_hash="x",
        first_name="Mile",
        last_name="Stone",
    )
    db_session.add(user)
    clinic = Clinic(
        id=uuid4(),
        name="Milestone Clinic",
        tax_id="B66600005",
        address={},
        settings={"budget_reminders_enabled": True},
    )
    db_session.add(clinic)
    await db_session.flush()

    patient = Patient(
        id=uuid4(),
        clinic_id=clinic.id,
        first_name="Ana",
        last_name="Test",
        email="ana-milestone@test.com",
        phone="+34600111222",
    )
    db_session.add(patient)
    await db_session.flush()

    # Sent on 2026-06-01 (clinic-local). Walk 06-08 (day 7), 06-14
    # (day 13), 06-15 (day 14), 06-20 (day 19).
    sent_date = date(2026, 6, 1)
    budget = Budget(
        id=uuid4(),
        clinic_id=clinic.id,
        patient_id=patient.id,
        budget_number="PRES-MILE-0001",
        status="sent",
        valid_from=sent_date,
        created_by=user.id,
        total=Decimal("200.00"),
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

    async def _tick_on(day: date) -> None:
        _freeze_dates_module(monkeypatch, datetime(day.year, day.month, day.day, 12, 0, tzinfo=UTC))
        await asyncio.gather(send_budget_reminders(), send_budget_reminders())

    def _milestones_so_far() -> list[int]:
        return [d["milestone_days"] for t, d in published if t == EventType.BUDGET_REMINDER_SENT]

    try:
        # Day 7 — the first, legitimate reminder.
        await _tick_on(date(2026, 6, 8))
        assert _milestones_so_far() == [7], "day 7 must send exactly one 7-day reminder"

        # Day 13 — the bug's trigger day: a rolling 5-day cooldown from
        # the day-7 send becomes eligible again here, before day 14.
        await _tick_on(date(2026, 6, 14))
        assert _milestones_so_far() == [7], "day 13 must send nothing — no duplicate 7-day reminder"

        # Day 14 — the real, intended second milestone, not pushed out
        # by a day-13 duplicate.
        await _tick_on(date(2026, 6, 15))
        assert _milestones_so_far() == [7, 14], "day 14 must send exactly one 14-day reminder"

        # Day 19 — nothing left to deliver for this budget cycle.
        await _tick_on(date(2026, 6, 20))
        assert _milestones_so_far() == [7, 14], "day 19 must send nothing — cycle already complete"
    finally:
        workflow_module.event_bus.publish = orig

    refreshed = (
        await db_session.execute(select(Budget).where(Budget.id == budget.id))
    ).scalar_one()
    assert refreshed.reminder_7d_sent_at is not None
    assert refreshed.reminder_14d_sent_at is not None
