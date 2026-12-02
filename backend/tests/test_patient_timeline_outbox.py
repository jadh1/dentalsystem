"""B15 — durable-dispatch outbox mechanics for patient_timeline.

Covers the two remaining closure criteria from
``BASE_SYSTEM_ROADMAP_RESTRUCTURE_REPORT.md`` §8 that are testable at
the ORM/service layer (the third, B15-dep.rollback, is covered by
``test_patient_timeline_outbox_rollback.py`` since it needs a real
Alembic downgrade):

- B15-dep.partial_failure: one poisoned row in a batch must not block
  the rest — confirmed per-row commit, not batch-level.
- B15-dep.dup_delivery: re-applying the same outbox row (simulating a
  crash-and-reclaim) must not create a duplicate ``patient_timeline``
  row.
"""

from __future__ import annotations

from datetime import UTC, datetime
from uuid import uuid4

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth.models import Clinic
from app.database import async_session_maker, engine
from app.modules.patient_timeline.models import PatientTimeline, PatientTimelineOutbox
from app.modules.patient_timeline.service import TimelineService
from app.modules.patients.models import Patient


@pytest.fixture(autouse=True)
async def _dispose_global_pool():
    """Same reasoning as ``test_patient_timeline.py``'s own fixture:
    handlers/service calls here go through the global
    ``async_session_maker`` pool, not the per-test ``db_session``
    engine — dispose it around every test to avoid stale connections."""
    await engine.dispose()
    yield
    await engine.dispose()


def _valid_payload(test_clinic: Clinic, test_patient: Patient, *, source_id=None) -> dict:
    return {
        "clinic_id": str(test_clinic.id),
        "patient_id": str(test_patient.id),
        "source_id": str(source_id or uuid4()),
        "event_category": "visit",
        "source_table": "appointments",
        "title": "Cita programada: Limpieza",
        "description": None,
        "event_data": {},
        "occurred_at": datetime.now(UTC).isoformat(),
        "created_by": None,
    }


async def _enqueue(clinic_id, event_type: str, payload: dict) -> PatientTimelineOutbox:
    async with async_session_maker() as db:
        row = await TimelineService.enqueue_outbox(db, clinic_id, event_type, payload)
        await db.commit()
        return row


@pytest.mark.asyncio
async def test_partial_batch_failure_commits_per_row_not_once_per_batch(
    db_session: AsyncSession, test_clinic: Clinic, test_patient: Patient
):
    """3-row batch, the middle row's payload is poisoned (missing the
    required ``clinic_id`` key — a ``KeyError`` during apply). The other
    two rows must still land as real, committed ``patient_timeline``
    rows; a batch-level (not per-row) commit would have rolled all three
    back together."""
    good_1 = await _enqueue(
        test_clinic.id, "appointment.scheduled", _valid_payload(test_clinic, test_patient)
    )
    poisoned = await _enqueue(test_clinic.id, "appointment.scheduled", {"event_category": "visit"})
    good_2 = await _enqueue(
        test_clinic.id, "appointment.scheduled", _valid_payload(test_clinic, test_patient)
    )

    async with async_session_maker() as db:
        processed = await TimelineService.process_outbox(db)
    assert processed == 3

    async with async_session_maker() as db:
        rows = {
            row.id: row
            for row in (
                await db.execute(
                    select(PatientTimelineOutbox).where(
                        PatientTimelineOutbox.id.in_([good_1.id, poisoned.id, good_2.id])
                    )
                )
            )
            .scalars()
            .all()
        }
        entries = (
            (
                await db.execute(
                    select(PatientTimeline).where(
                        PatientTimeline.source_outbox_id.in_([good_1.id, poisoned.id, good_2.id])
                    )
                )
            )
            .scalars()
            .all()
        )

    assert rows[good_1.id].status == "done"
    assert rows[good_2.id].status == "done"
    # The poisoned row stays pending (will retry), not silently dropped,
    # and its failure is recorded, not swallowed.
    assert rows[poisoned.id].status == "pending"
    assert rows[poisoned.id].attempts == 1
    assert rows[poisoned.id].last_error

    applied_outbox_ids = {e.source_outbox_id for e in entries}
    assert applied_outbox_ids == {good_1.id, good_2.id}


@pytest.mark.asyncio
async def test_duplicate_apply_of_the_same_row_does_not_duplicate_the_entry(
    db_session: AsyncSession, test_clinic: Clinic, test_patient: Patient
):
    """Forced double-execution: apply the same outbox row twice — as a
    reclaim after a crash, or an operator re-running the apply step,
    would. Exactly one ``patient_timeline`` row must exist afterward."""
    row = await _enqueue(
        test_clinic.id, "appointment.scheduled", _valid_payload(test_clinic, test_patient)
    )

    async with async_session_maker() as db:
        fetched = await db.get(PatientTimelineOutbox, row.id)
        await TimelineService._apply_outbox_row(db, fetched)
        await db.commit()

    # Second, independent apply of the SAME row — simulates a reclaim.
    async with async_session_maker() as db:
        fetched = await db.get(PatientTimelineOutbox, row.id)
        await TimelineService._apply_outbox_row(db, fetched)
        await db.commit()

    async with async_session_maker() as db:
        entries = (
            (
                await db.execute(
                    select(PatientTimeline).where(PatientTimeline.source_outbox_id == row.id)
                )
            )
            .scalars()
            .all()
        )
    assert len(entries) == 1


@pytest.mark.asyncio
async def test_process_outbox_applied_row_is_readable_via_the_service(
    db_session: AsyncSession, test_clinic: Clinic, test_patient: Patient
):
    """End-to-end sanity: enqueue -> sweep -> real row with the right fields."""
    source_id = uuid4()
    await _enqueue(
        test_clinic.id,
        "appointment.scheduled",
        _valid_payload(test_clinic, test_patient, source_id=source_id),
    )

    async with async_session_maker() as db:
        processed = await TimelineService.process_outbox(db)
    assert processed == 1

    entries, total = await TimelineService.get_timeline(db_session, test_clinic.id, test_patient.id)
    assert total == 1
    assert entries[0].event_category == "visit"
