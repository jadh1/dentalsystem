"""Batch envelope expansion in the staged-event processor."""

from __future__ import annotations

import json

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.notifications.models import CommunicationMessage
from app.modules.whatsapp_kapso.service import KapsoService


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


@pytest.mark.asyncio
async def test_batch_envelope_expands_to_n_items(db_session: AsyncSession, test_patient):
    batch = {
        "batch": True,
        "batch_info": {"size": 2},
        "data": [
            _inbound_item("wamid.batch.1", test_patient.phone, "first"),
            _inbound_item("wamid.batch.2", test_patient.phone, "second"),
        ],
    }
    raw = json.dumps(batch).encode()
    event = await KapsoService.stage_event(db_session, test_patient.clinic_id, raw, {})
    await db_session.commit()

    processed = await KapsoService.process_staged_events(db_session)
    assert processed == 1  # one staged row ...

    await db_session.refresh(event)
    assert event.status == "done"

    rows = (
        (
            await db_session.execute(
                select(CommunicationMessage).where(
                    CommunicationMessage.dedup_key.in_(["wamid.batch.1", "wamid.batch.2"])
                )
            )
        )
        .scalars()
        .all()
    )
    assert len(rows) == 2  # ... expands to both inner events


@pytest.mark.asyncio
async def test_one_bad_item_in_batch_does_not_block_siblings(
    db_session: AsyncSession, test_patient, monkeypatch
):
    batch = {
        "batch": True,
        "data": [
            _inbound_item("wamid.batch.ok1", test_patient.phone, "fine"),
            {"message": {"id": "wamid.batch.bad", "kapso": {"direction": "inbound"}}},
            _inbound_item("wamid.batch.ok2", test_patient.phone, "also fine"),
        ],
    }
    raw = json.dumps(batch).encode()
    event = await KapsoService.stage_event(db_session, test_patient.clinic_id, raw, {})
    await db_session.commit()

    real_process_item = KapsoService._process_item

    async def _poison_one(db, clinic_id, item, headers):
        if (item.get("message") or {}).get("id") == "wamid.batch.bad":
            raise RuntimeError("malformed item")
        return await real_process_item(db, clinic_id, item, headers)

    monkeypatch.setattr(KapsoService, "_process_item", staticmethod(_poison_one))

    # One poisoned item fails only ITS OWN sibling savepoint — marked
    # failed-and-retryable at the row level (there's still an unresolved
    # item), but the good siblings' writes are NOT rolled back with it.
    await KapsoService.process_staged_events(db_session)
    await db_session.refresh(event)
    assert event.status == "failed"
    assert event.attempts == 1

    ok_rows_after_first_attempt = (
        (
            await db_session.execute(
                select(CommunicationMessage).where(
                    CommunicationMessage.dedup_key.in_(["wamid.batch.ok1", "wamid.batch.ok2"])
                )
            )
        )
        .scalars()
        .all()
    )
    # Already durable after the FIRST (still-poisoned) attempt — proves the
    # bad item's per-item savepoint rollback didn't touch its siblings',
    # which released into this tick's transaction before the bad item ran.
    assert len(ok_rows_after_first_attempt) == 2

    monkeypatch.setattr(KapsoService, "_process_item", real_process_item)
    await KapsoService.process_staged_events(db_session)
    await db_session.refresh(event)
    assert event.status == "done"

    rows = (
        (
            await db_session.execute(
                select(CommunicationMessage).where(
                    CommunicationMessage.dedup_key.in_(
                        ["wamid.batch.ok1", "wamid.batch.ok2", "wamid.batch.bad"]
                    )
                )
            )
        )
        .scalars()
        .all()
    )
    # The retry re-processes all three items again, but the two good ones
    # are idempotent no-ops (dedup_key proves no double-write) — only the
    # previously-failing item is new.
    assert len(rows) == 3
    assert len({r.dedup_key for r in rows}) == 3


@pytest.mark.asyncio
async def test_permanently_malformed_item_does_not_lose_good_siblings_after_exhaustion(
    db_session: AsyncSession, test_patient, monkeypatch
):
    """A sibling that will NEVER succeed (not transiently poisoned, always
    poisoned) must not cost the batch's good items their data once
    max_attempts is exhausted and the row stops being retried for good."""
    batch = {
        "batch": True,
        "data": [
            _inbound_item("wamid.perm.ok1", test_patient.phone, "fine"),
            {"message": {"id": "wamid.perm.bad", "kapso": {"direction": "inbound"}}},
            _inbound_item("wamid.perm.ok2", test_patient.phone, "also fine"),
        ],
    }
    raw = json.dumps(batch).encode()
    event = await KapsoService.stage_event(db_session, test_patient.clinic_id, raw, {})
    event.max_attempts = 3
    await db_session.commit()

    real_process_item = KapsoService._process_item

    async def _always_poison_one(db, clinic_id, item, headers):
        if (item.get("message") or {}).get("id") == "wamid.perm.bad":
            raise RuntimeError("this item can never succeed")
        return await real_process_item(db, clinic_id, item, headers)

    monkeypatch.setattr(KapsoService, "_process_item", staticmethod(_always_poison_one))

    for _ in range(5):  # more ticks than max_attempts — must self-limit
        await KapsoService.process_staged_events(db_session)

    await db_session.refresh(event)
    assert event.status == "failed"
    assert event.attempts == 3  # capped at max_attempts, never exceeded

    rows = (
        (
            await db_session.execute(
                select(CommunicationMessage).where(
                    CommunicationMessage.dedup_key.in_(["wamid.perm.ok1", "wamid.perm.ok2"])
                )
            )
        )
        .scalars()
        .all()
    )
    assert len(rows) == 2, "good siblings must not be silently lost once retries are exhausted"

    bad_row = (
        await db_session.execute(
            select(CommunicationMessage).where(CommunicationMessage.dedup_key == "wamid.perm.bad")
        )
    ).first()
    assert bad_row is None  # never succeeded, correctly never recorded as if it had


@pytest.mark.asyncio
async def test_unparseable_envelope_fails_permanently_without_wasting_retries(
    db_session: AsyncSession, test_patient
):
    """Malformed JSON can never parse no matter how many times it's
    retried — distinguished from an ordinary (retryable) per-item failure
    by failing fast to the terminal state instead of spending
    max_attempts ticks re-discovering the same unparseable bytes."""
    event = await KapsoService.stage_event(
        db_session, test_patient.clinic_id, b"{not valid json", {}
    )
    await db_session.commit()

    processed = await KapsoService.process_staged_events(db_session)
    assert processed == 1

    await db_session.refresh(event)
    assert event.status == "failed"
    assert event.attempts == event.max_attempts  # short-circuited, not incremented by 1

    processed_again = await KapsoService.process_staged_events(db_session)
    assert processed_again == 0  # never picked up again
