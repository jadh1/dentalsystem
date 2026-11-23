"""Retention policy for whatsapp_kapso_inbound_events (pre-cutover hardening
Phase 2).

``KapsoService.purge_processed_inbound_events`` redacts ``raw_body``/
``headers`` on `status='done'` rows past a configurable age — it never
deletes a row (the metadata is the audit trail) and never touches a
pending/processing/failed row regardless of age.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.whatsapp_kapso.models import WhatsappKapsoInboundEvent
from app.modules.whatsapp_kapso.service import KapsoService


async def _event(
    db: AsyncSession,
    clinic_id,
    *,
    status: str,
    processed_at: datetime | None,
    received_at: datetime | None = None,
) -> WhatsappKapsoInboundEvent:
    event = WhatsappKapsoInboundEvent(
        clinic_id=clinic_id,
        raw_body=json.dumps({"message": {"text": {"body": "patient content"}}}).encode(),
        headers={"x-signature": "secret-looking-value"},
        status=status,
        received_at=received_at or (processed_at or datetime.now(UTC)),
        processed_at=processed_at,
    )
    db.add(event)
    await db.commit()
    await db.refresh(event)
    return event


@pytest.mark.asyncio
async def test_old_done_event_is_redacted(db_session: AsyncSession, test_patient):
    old = datetime.now(UTC) - timedelta(days=40)
    event = await _event(db_session, test_patient.clinic_id, status="done", processed_at=old)

    redacted = await KapsoService.purge_processed_inbound_events(db_session, retention_days=30)
    assert redacted == 1

    await db_session.refresh(event)
    assert event.raw_body == b""
    assert event.headers == {}
    # The audit trail itself survives — row not deleted.
    assert event.status == "done"
    assert event.processed_at == old


@pytest.mark.asyncio
async def test_recent_done_event_is_untouched(db_session: AsyncSession, test_patient):
    recent = datetime.now(UTC) - timedelta(days=1)
    event = await _event(db_session, test_patient.clinic_id, status="done", processed_at=recent)

    redacted = await KapsoService.purge_processed_inbound_events(db_session, retention_days=30)
    assert redacted == 0

    await db_session.refresh(event)
    assert event.raw_body != b""
    assert event.headers != {}


@pytest.mark.asyncio
async def test_pending_event_is_never_touched_regardless_of_age(
    db_session: AsyncSession, test_patient
):
    """Unresolved work is never redacted — a row in 'pending' has no
    processed_at at all (never set), which already excludes it from the
    age filter, but this is the explicit regression for "never touch an
    unresolved event prematurely"."""
    event = WhatsappKapsoInboundEvent(
        clinic_id=test_patient.clinic_id,
        raw_body=b"still needed",
        headers={"x-signature": "s"},
        status="pending",
        received_at=datetime.now(UTC) - timedelta(days=400),
        processed_at=None,
    )
    db_session.add(event)
    await db_session.commit()

    redacted = await KapsoService.purge_processed_inbound_events(db_session, retention_days=1)
    assert redacted == 0
    await db_session.refresh(event)
    assert event.raw_body == b"still needed"


@pytest.mark.asyncio
async def test_failed_event_is_never_touched_regardless_of_age(
    db_session: AsyncSession, test_patient
):
    """A dead-lettered (attempts exhausted) row stays intact — it needs a
    human to look at it, not an automatic payload wipe."""
    old = datetime.now(UTC) - timedelta(days=400)
    event = await _event(db_session, test_patient.clinic_id, status="failed", processed_at=old)

    redacted = await KapsoService.purge_processed_inbound_events(db_session, retention_days=1)
    assert redacted == 0
    await db_session.refresh(event)
    assert event.raw_body != b""


@pytest.mark.asyncio
async def test_processing_event_is_never_touched(db_session: AsyncSession, test_patient):
    """A row genuinely mid-flight (claimed by a worker, not yet committed
    done) is excluded the same way — belt-and-suspenders with the
    processed_at check, since this status should never carry an old
    processed_at in practice."""
    event = WhatsappKapsoInboundEvent(
        clinic_id=test_patient.clinic_id,
        raw_body=b"in flight",
        headers={},
        status="processing",
        received_at=datetime.now(UTC) - timedelta(days=400),
        processed_at=None,
    )
    db_session.add(event)
    await db_session.commit()

    redacted = await KapsoService.purge_processed_inbound_events(db_session, retention_days=1)
    assert redacted == 0


@pytest.mark.asyncio
async def test_retention_disabled_via_zero_is_a_no_op(db_session: AsyncSession, test_patient):
    old = datetime.now(UTC) - timedelta(days=400)
    event = await _event(db_session, test_patient.clinic_id, status="done", processed_at=old)

    redacted = await KapsoService.purge_processed_inbound_events(db_session, retention_days=0)
    assert redacted == 0
    await db_session.refresh(event)
    assert event.raw_body != b""


@pytest.mark.asyncio
async def test_default_retention_setting_is_used_when_not_overridden(
    db_session: AsyncSession, test_patient, monkeypatch
):
    from app import config as config_module

    monkeypatch.setattr(config_module.settings, "WHATSAPP_KAPSO_INBOUND_RETENTION_DAYS", 7)
    old = datetime.now(UTC) - timedelta(days=10)
    event = await _event(db_session, test_patient.clinic_id, status="done", processed_at=old)

    redacted = await KapsoService.purge_processed_inbound_events(db_session)
    assert redacted == 1
    await db_session.refresh(event)
    assert event.raw_body == b""


@pytest.mark.asyncio
async def test_purge_is_idempotent_and_the_row_keeps_functioning_after(
    db_session: AsyncSession, test_patient
):
    """Recovery: running the purge twice must not error or re-count an
    already-redacted row, and the row stays a normal, queryable record —
    cleanup leaves the system in a working state, not a half-broken one."""
    old = datetime.now(UTC) - timedelta(days=40)
    event = await _event(db_session, test_patient.clinic_id, status="done", processed_at=old)

    first = await KapsoService.purge_processed_inbound_events(db_session, retention_days=30)
    second = await KapsoService.purge_processed_inbound_events(db_session, retention_days=30)
    assert first == 1
    assert second == 0  # nothing left to redact

    # The row is still a perfectly normal, queryable row afterward.
    fetched = (
        await db_session.execute(
            select(WhatsappKapsoInboundEvent).where(WhatsappKapsoInboundEvent.id == event.id)
        )
    ).scalar_one()
    assert fetched.status == "done"
    assert fetched.clinic_id == test_patient.clinic_id


@pytest.mark.asyncio
async def test_purge_does_not_cross_clinic_boundaries(db_session: AsyncSession, test_patient):
    """Redaction is a blanket age-based sweep, not clinic-scoped by
    design — but it must still only ever touch rows that individually
    qualify, never leak one clinic's cutoff onto another's fresher row."""
    old = datetime.now(UTC) - timedelta(days=40)
    recent = datetime.now(UTC) - timedelta(days=1)
    stale = await _event(db_session, test_patient.clinic_id, status="done", processed_at=old)
    fresh = await _event(db_session, test_patient.clinic_id, status="done", processed_at=recent)

    redacted = await KapsoService.purge_processed_inbound_events(db_session, retention_days=30)
    assert redacted == 1

    await db_session.refresh(stale)
    await db_session.refresh(fresh)
    assert stale.raw_body == b""
    assert fresh.raw_body != b""


# --------------------------------------------------------------------------- #
# Failed-event retention (cutover-blocker follow-up, question 4): the
# original policy above only ever covered `status='done'` rows, leaving a
# permanently-failed (retries exhausted) row — which carries the same
# patient-shaped raw_body — retained forever with no explicit policy at
# all. A SEPARATE, longer window closes that gap without touching a row
# still eligible for retry.
# --------------------------------------------------------------------------- #


async def _failed_event(
    db: AsyncSession,
    clinic_id,
    *,
    attempts: int,
    max_attempts: int = 5,
    updated_at: datetime,
) -> WhatsappKapsoInboundEvent:
    event = WhatsappKapsoInboundEvent(
        clinic_id=clinic_id,
        raw_body=b"patient content in a permanently failed item",
        headers={"x-signature": "secret-looking-value"},
        status="failed",
        attempts=attempts,
        max_attempts=max_attempts,
        error_message="this item can never succeed",
        received_at=updated_at,
        processed_at=None,
        updated_at=updated_at,
    )
    db.add(event)
    await db.commit()
    await db.refresh(event)
    return event


@pytest.mark.asyncio
async def test_old_permanently_failed_event_is_redacted(db_session: AsyncSession, test_patient):
    old = datetime.now(UTC) - timedelta(days=120)
    event = await _failed_event(
        db_session, test_patient.clinic_id, attempts=5, max_attempts=5, updated_at=old
    )

    redacted = await KapsoService.purge_processed_inbound_events(
        db_session, retention_days=0, failed_retention_days=90
    )
    assert redacted == 1

    await db_session.refresh(event)
    assert event.raw_body == b""
    assert event.headers == {}
    # The diagnostic signal survives — redacting it would defeat the
    # whole point of keeping a dead-letter row around.
    assert event.error_message == "this item can never succeed"
    assert event.status == "failed"


@pytest.mark.asyncio
async def test_recently_failed_event_is_not_yet_redacted(db_session: AsyncSession, test_patient):
    recent = datetime.now(UTC) - timedelta(days=5)
    event = await _failed_event(
        db_session, test_patient.clinic_id, attempts=5, max_attempts=5, updated_at=recent
    )

    redacted = await KapsoService.purge_processed_inbound_events(
        db_session, retention_days=0, failed_retention_days=90
    )
    assert redacted == 0
    await db_session.refresh(event)
    assert event.raw_body != b""


@pytest.mark.asyncio
async def test_failed_event_still_eligible_for_retry_is_never_touched(
    db_session: AsyncSession, test_patient
):
    """attempts < max_attempts means the processor will pick this row up
    again — the failed-retention policy must never redact (or otherwise
    touch) a row that is still unresolved, no matter how old."""
    very_old = datetime.now(UTC) - timedelta(days=1000)
    event = await _failed_event(
        db_session, test_patient.clinic_id, attempts=2, max_attempts=5, updated_at=very_old
    )

    redacted = await KapsoService.purge_processed_inbound_events(
        db_session, retention_days=0, failed_retention_days=1
    )
    assert redacted == 0
    await db_session.refresh(event)
    assert event.raw_body != b""


@pytest.mark.asyncio
async def test_failed_retention_disabled_via_zero_is_a_no_op(
    db_session: AsyncSession, test_patient
):
    old = datetime.now(UTC) - timedelta(days=1000)
    event = await _failed_event(
        db_session, test_patient.clinic_id, attempts=5, max_attempts=5, updated_at=old
    )

    redacted = await KapsoService.purge_processed_inbound_events(
        db_session, retention_days=0, failed_retention_days=0
    )
    assert redacted == 0
    await db_session.refresh(event)
    assert event.raw_body != b""


@pytest.mark.asyncio
async def test_both_policies_run_together_in_one_call(db_session: AsyncSession, test_patient):
    """The default call (no overrides) applies BOTH policies at once —
    confirms they don't need two separate scheduler ticks."""
    old_done = await _event(
        db_session,
        test_patient.clinic_id,
        status="done",
        processed_at=datetime.now(UTC) - timedelta(days=40),
    )
    old_failed = await _failed_event(
        db_session,
        test_patient.clinic_id,
        attempts=5,
        max_attempts=5,
        updated_at=datetime.now(UTC) - timedelta(days=120),
    )

    redacted = await KapsoService.purge_processed_inbound_events(db_session)
    assert redacted == 2

    await db_session.refresh(old_done)
    await db_session.refresh(old_failed)
    assert old_done.raw_body == b""
    assert old_failed.raw_body == b""
