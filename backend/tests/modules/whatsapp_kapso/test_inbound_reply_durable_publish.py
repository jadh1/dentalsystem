"""GitHub #120 (DF-117): an inbound reply's NOTIFICATION_REPLY_RECEIVED must
never be published before the staged-event processor's own outer transaction
has actually committed — patient_timeline's subscriber is own-session and
durably commits a timeline-outbox row immediately, independent of the
publisher's own transaction outcome. Publishing inline (inside the per-item
SAVEPOINT, before process_staged_events' final db.commit()) let a later
sibling failure or a crash roll back the CommunicationMessage row while the
timeline entry pointing at it had already landed — an orphaned entry with no
matching source message.
"""

from __future__ import annotations

import json

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import engine
from app.modules.notifications.models import CommunicationMessage
from app.modules.patient_timeline.models import PatientTimelineOutbox
from app.modules.whatsapp_kapso.service import KapsoService


@pytest.fixture(autouse=True)
async def _dispose_global_pool():
    """patient_timeline's subscriber is own-session (``async_session_maker``,
    bound to the module-level ``app.database.engine``) — dispose it around
    every test, matching ``test_patient_timeline_outbox.py``'s own fixture,
    to avoid stale pooled connections bound to a prior test's closed loop."""
    await engine.dispose()
    yield
    await engine.dispose()


def _inbound_item(wamid: str, from_phone: str, body: str) -> dict:
    return {
        "message": {
            "id": wamid,
            "from": from_phone,
            "type": "text",
            "text": {"body": body},
            "kapso": {"direction": "inbound", "content": body},
        }
    }


async def _outbox_rows(db: AsyncSession, clinic_id) -> list[PatientTimelineOutbox]:
    return (
        (
            await db.execute(
                select(PatientTimelineOutbox).where(PatientTimelineOutbox.clinic_id == clinic_id)
            )
        )
        .scalars()
        .all()
    )


@pytest.mark.asyncio
async def test_rollback_before_outer_commit_never_publishes_a_reply_event(
    db_session: AsyncSession, test_patient
):
    """Simulates the exact scenario #120 was filed against: process one
    inbound item (flush, no commit — the processor's own per-item
    SAVEPOINT shape), then roll back as if a later sibling in the same
    batch had failed or the tick crashed before its own outer commit.
    Zero timeline footprint must exist — not just zero CommunicationMessage
    rows (trivially true of any rollback), but zero published event too.
    """
    clinic_id = test_patient.clinic_id  # read before rollback expires the attribute
    item = _inbound_item("wamid.df117.rollback", test_patient.phone, "hello before rollback")
    message = item["message"]
    kapso = message["kapso"]

    msg = await KapsoService._process_inbound_message(db_session, clinic_id, item, message, kapso)
    assert msg is not None  # genuinely recorded, not a duplicate

    await db_session.rollback()

    # Sanity: the row itself didn't survive the rollback.
    surviving = (
        await db_session.execute(
            select(CommunicationMessage).where(
                CommunicationMessage.dedup_key == "wamid.df117.rollback"
            )
        )
    ).scalar_one_or_none()
    assert surviving is None

    # The actual regression this ticket is about: no orphaned timeline
    # footprint, because nothing was ever published for a message whose
    # caller hadn't yet committed.
    assert await _outbox_rows(db_session, clinic_id) == []


@pytest.mark.asyncio
async def test_successful_tick_publishes_exactly_once_after_its_own_commit(
    db_session: AsyncSession, test_patient
):
    """The deferred publish must still actually happen once the tick's
    whole transaction genuinely commits — this isn't a permanent
    suppression, only a reordering relative to the outer commit."""
    item = _inbound_item("wamid.df117.success", test_patient.phone, "hello, real reply")
    raw = json.dumps(item).encode()
    event = await KapsoService.stage_event(db_session, test_patient.clinic_id, raw, {})
    await db_session.commit()

    processed = await KapsoService.process_staged_events(db_session)
    assert processed == 1

    await db_session.refresh(event)
    assert event.status == "done"

    msg = (
        await db_session.execute(
            select(CommunicationMessage).where(
                CommunicationMessage.dedup_key == "wamid.df117.success"
            )
        )
    ).scalar_one_or_none()
    assert msg is not None

    rows = await _outbox_rows(db_session, test_patient.clinic_id)
    assert len(rows) == 1
    assert rows[0].payload.get("source_id") == str(msg.id)


@pytest.mark.asyncio
async def test_replaying_the_same_delivery_twice_still_publishes_exactly_once(
    db_session: AsyncSession, test_patient
):
    """A provider redelivery (or a second staged copy of the identical
    webhook) must not duplicate the timeline entry — idempotent on the
    message's own dedup_key end to end, through the deferred-publish path
    too, not just on the CommunicationMessage row."""
    item = _inbound_item("wamid.df117.replay", test_patient.phone, "replayed message")
    raw = json.dumps(item).encode()

    first = await KapsoService.stage_event(db_session, test_patient.clinic_id, raw, {})
    await db_session.commit()
    assert await KapsoService.process_staged_events(db_session) == 1
    await db_session.refresh(first)
    assert first.status == "done"

    # A second, independent staged copy of the exact same delivery —
    # the processor must recognize it as a duplicate via dedup_key, not
    # re-record or re-publish it.
    second = await KapsoService.stage_event(db_session, test_patient.clinic_id, raw, {})
    await db_session.commit()
    assert await KapsoService.process_staged_events(db_session) == 1
    await db_session.refresh(second)
    assert second.status == "done"

    messages = (
        (
            await db_session.execute(
                select(CommunicationMessage).where(
                    CommunicationMessage.dedup_key == "wamid.df117.replay"
                )
            )
        )
        .scalars()
        .all()
    )
    assert len(messages) == 1

    rows = await _outbox_rows(db_session, test_patient.clinic_id)
    assert len(rows) == 1
