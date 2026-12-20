"""GitHub #23 (DF-22/CL-02): the enqueue commit in ``events._record`` is
the only place an event's existence on the timeline is ever durably
recorded. Before this fix, a transient failure during that commit meant
the handler logged and returned with nothing written anywhere — the
retry sweep (``TimelineService.process_outbox``) had no row to retrieve,
so the timeline entry was permanently lost.

Covers:
- A single transient failure on the first enqueue attempt is retried and
  recovers — exactly one outbox row (and, after draining, exactly one
  timeline entry) is created.
- Exhausting every retry attempt still fails cleanly (logged, not
  raised) — the handler must never be able to fail the event it logs.
"""

from __future__ import annotations

from datetime import UTC, datetime
from unittest.mock import AsyncMock, patch
from uuid import uuid4

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth.models import Clinic
from app.database import async_session_maker, engine
from app.modules.patient_timeline import events as timeline_events
from app.modules.patient_timeline.models import PatientTimeline, PatientTimelineOutbox
from app.modules.patient_timeline.service import TimelineService
from app.modules.patients.models import Patient


@pytest.fixture(autouse=True)
async def _dispose_global_pool():
    """Same reasoning as ``test_patient_timeline.py``'s own fixture:
    handlers go through the global ``async_session_maker`` pool, not the
    per-test ``db_session`` engine — dispose it around every test."""
    await engine.dispose()
    yield
    await engine.dispose()


def _payload(test_clinic: Clinic, test_patient: Patient) -> dict:
    return {
        "clinic_id": str(test_clinic.id),
        "patient_id": str(test_patient.id),
        "appointment_id": str(uuid4()),
        "treatment_type": "Limpieza",
        "start_time": datetime.now(UTC).isoformat(),
        "cabinet": "Gabinete 1",
    }


async def _drain_outbox() -> None:
    async with async_session_maker() as db:
        while await TimelineService.process_outbox(db):
            pass


@pytest.mark.asyncio
async def test_transient_enqueue_failure_is_retried_and_recovers(
    db_session: AsyncSession, test_clinic: Clinic, test_patient: Patient
):
    """Force the first enqueue attempt to raise (simulating a dropped
    connection / transient deadlock); the second must succeed. Before
    the fix there was no retry at all — a single failure meant nothing
    was ever written, with no outbox row for the sweep to retrieve."""
    real_enqueue = TimelineService.enqueue_outbox
    call_count = 0

    async def _flaky(*args, **kwargs):
        nonlocal call_count
        call_count += 1
        if call_count == 1:
            raise OSError("simulated transient connection failure")
        return await real_enqueue(*args, **kwargs)

    with patch.object(TimelineService, "enqueue_outbox", side_effect=_flaky):
        await timeline_events.on_appointment_scheduled(_payload(test_clinic, test_patient))

    assert call_count == 2, "expected exactly one retry after the simulated failure"

    async with async_session_maker() as db:
        outbox_rows = (
            (
                await db.execute(
                    select(PatientTimelineOutbox).where(
                        PatientTimelineOutbox.clinic_id == test_clinic.id
                    )
                )
            )
            .scalars()
            .all()
        )
    assert len(outbox_rows) == 1, "exactly one outbox row — no duplicate from the retry"

    await _drain_outbox()
    async with async_session_maker() as db:
        entries = (
            (
                await db.execute(
                    select(PatientTimeline).where(PatientTimeline.patient_id == test_patient.id)
                )
            )
            .scalars()
            .all()
        )
    assert len(entries) == 1
    assert entries[0].title == "patients.timeline.titles.appointmentScheduled"
    assert entries[0].event_data["treatment"] == "Limpieza"


@pytest.mark.asyncio
async def test_enqueue_failure_exhausting_all_retries_does_not_raise(
    db_session: AsyncSession, test_clinic: Clinic, test_patient: Patient
):
    """Every attempt fails — the handler must still return cleanly
    (never propagate into the publisher's own request) and must not
    leave a half-written outbox row behind."""
    with patch.object(
        TimelineService,
        "enqueue_outbox",
        new=AsyncMock(side_effect=OSError("simulated permanent connection failure")),
    ) as mocked:
        await timeline_events.on_appointment_scheduled(_payload(test_clinic, test_patient))

    assert mocked.call_count == timeline_events._ENQUEUE_MAX_ATTEMPTS

    async with async_session_maker() as db:
        outbox_rows = (
            (
                await db.execute(
                    select(PatientTimelineOutbox).where(
                        PatientTimelineOutbox.clinic_id == test_clinic.id
                    )
                )
            )
            .scalars()
            .all()
        )
    assert outbox_rows == []
