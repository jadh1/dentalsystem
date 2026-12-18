"""GitHub #24 (DF-23/CL-03): a timeline entry must never outlive its
source action.

``ClinicalNoteService.create()`` used to publish its event (which
``patient_timeline``'s non-transactional handler independently commits
in its own session) *before* committing the note itself. If anything
later in the same request forced a rollback of that same session — an
unrelated failure after ``create()`` already returned — the note insert
was undone but the already-committed, independent timeline entry
survived: a "ghost" history entry for an action that never became
final.

Covers the acceptance criteria directly: tie timeline visibility to the
source commit, and verify a later source rollback leaves no visible
history entry inconsistent with the source.
"""

from __future__ import annotations

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth.models import Clinic, User
from app.database import async_session_maker, engine
from app.modules.clinical_notes.models import ClinicalNote
from app.modules.clinical_notes.service import NoteService
from app.modules.patient_timeline.models import PatientTimeline
from app.modules.patient_timeline.service import TimelineService
from app.modules.patients.models import Patient


@pytest.fixture(autouse=True)
async def _dispose_global_pool():
    """patient_timeline's handler commits through the global
    ``async_session_maker`` pool, not the per-test ``db_session``
    engine — dispose it around every test, same as the other
    patient_timeline test files."""
    await engine.dispose()
    yield
    await engine.dispose()


async def _drain_outbox() -> None:
    async with async_session_maker() as db:
        while await TimelineService.process_outbox(db):
            pass


@pytest.mark.asyncio
async def test_note_rollback_after_create_leaves_no_orphaned_timeline_entry(
    db_session: AsyncSession, test_clinic: Clinic, test_patient: Patient
):
    """Simulates the real failure shape: ``NoteService.create()``
    returns, and something else later in the *same* request/session
    fails and forces a rollback — exactly what ``get_db``'s except
    branch does on any exception raised after the service call already
    returned. Before the fix the note vanished but the timeline entry
    (committed independently, earlier) survived — a genuine
    inconsistency. After the fix the note is already committed by the
    time the event fires, so the two can never disagree."""
    user = (
        await db_session.execute(select(User).where(User.email == "test@example.com"))
    ).scalar_one()

    note = await NoteService.create(
        db_session,
        clinic_id=test_clinic.id,
        user_id=user.id,
        note_type="administrative",
        owner_type="patient",
        owner_id=test_patient.id,
        body="Nota de prueba",
    )
    note_id = note.id

    await db_session.rollback()

    async with async_session_maker() as read_db:
        persisted_note = await read_db.get(ClinicalNote, note_id)

    await _drain_outbox()
    async with async_session_maker() as read_db:
        timeline_entries = (
            (
                await read_db.execute(
                    select(PatientTimeline).where(PatientTimeline.source_id == note_id)
                )
            )
            .scalars()
            .all()
        )

    assert persisted_note is not None, (
        "the note must already be committed by the time the event fires, "
        "so a later rollback of the same session cannot undo it"
    )
    assert len(timeline_entries) == 1
    assert timeline_entries[0].source_id == note_id
