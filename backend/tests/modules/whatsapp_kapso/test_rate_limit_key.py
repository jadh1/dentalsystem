"""Per-clinic processing fairness in the staged-event processor, and the
concurrent-duplicate-delivery fix in NotificationGateway.record_inbound_reply.

Named `test_rate_limit_key` to match the approved plan's naming, even
though the actual mechanism is processor-side fairness, not a webhook-level
rate-limit key: the webhook endpoint deliberately accepts everything (see
``whatsapp_kapso/CLAUDE.md``) so a legitimate clinic's traffic can never
produce a failure response to Kapso. The "key" that matters is clinic_id as
the fairness partition in ``KapsoService.process_staged_events``.
"""

from __future__ import annotations

import asyncio
import json
from uuid import uuid4

import pytest
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth.models import Clinic
from app.database import async_session_maker
from app.modules.notifications.gateway import NotificationGateway
from app.modules.whatsapp_kapso.models import WhatsappKapsoInboundEvent
from app.modules.whatsapp_kapso.service import KapsoService


async def _second_clinic(db: AsyncSession) -> Clinic:
    clinic = Clinic(
        id=uuid4(),
        name="Second Test Clinic",
        tax_id="B99999999",
        address={"street": "Other St", "city": "Valencia"},
        settings={"slot_duration_min": 15},
    )
    db.add(clinic)
    await db.commit()
    return clinic


async def _stage(db: AsyncSession, clinic_id, n: int, prefix: str) -> None:
    for i in range(n):
        raw = json.dumps(
            {"message": {"id": f"{prefix}{i}", "kapso": {"direction": "inbound"}}}
        ).encode()
        await KapsoService.stage_event(db, clinic_id, raw, {})
    await db.commit()


@pytest.mark.asyncio
async def test_two_clinics_processed_independently_under_load(
    db_session: AsyncSession, test_patient
):
    other_clinic = await _second_clinic(db_session)
    await _stage(db_session, test_patient.clinic_id, 3, "a-")
    await _stage(db_session, other_clinic.id, 3, "b-")

    processed = await KapsoService.process_staged_events(db_session)
    assert processed == 6  # both clinics' events handled in one tick


@pytest.mark.asyncio
async def test_one_clinic_flooding_does_not_starve_another(db_session: AsyncSession, test_patient):
    other_clinic = await _second_clinic(db_session)
    # Flood clinic A with far more than its per-tick fair share.
    await _stage(db_session, test_patient.clinic_id, 50, "flood-")
    # Clinic B has exactly one, due at the same time.
    await _stage(db_session, other_clinic.id, 1, "quiet-")

    processed = await KapsoService.process_staged_events(db_session, limit=10, per_clinic_limit=3)
    # Clinic A capped at its fair share (3); clinic B's single event is
    # never crowded out regardless of how large clinic A's backlog is.
    assert processed == 4


@pytest.mark.asyncio
async def test_concurrent_duplicate_delivery_second_one_skipped_not_500(test_patient):
    """Two genuinely concurrent sessions racing to record the same
    dedup_key — the pre-check SELECT can't see an uncommitted sibling, so
    the unique index (caught IntegrityError) is the real guard."""

    async def _send():
        async with async_session_maker() as db:
            return await NotificationGateway.record_inbound_reply(
                db,
                test_patient.clinic_id,
                channel="whatsapp",
                from_address=test_patient.phone,
                body="race",
                patient_id=test_patient.id,
                dedup_key="race-concurrent-1",
            )

    results = await asyncio.gather(_send(), _send(), return_exceptions=True)
    assert not any(isinstance(r, Exception) for r in results), results
    successes = [r for r in results if r is not None]
    assert len(successes) == 1


async def _nth_clinic(db: AsyncSession, n: int) -> Clinic:
    clinic = Clinic(
        id=uuid4(),
        name=f"Fairness Test Clinic {n}",
        tax_id=f"B7{n:07d}",
        address={"street": "Test St", "city": "Zaragoza"},
        settings={"slot_duration_min": 15},
    )
    db.add(clinic)
    await db.commit()
    return clinic


@pytest.mark.asyncio
async def test_six_continuously_busy_clinics_all_eventually_fully_drain(
    db_session: AsyncSession,
):
    """More than four clinics, each with more events than any single
    tick's per-clinic cap — proves eventual processing for every clinic
    across a full drain, not merely the one-tick fairness cap the other
    test in this file already covers. `limit` (the overall per-tick cap)
    is deliberately set *below* `per_clinic_limit * clinic_count`, so a
    single tick can never satisfy every clinic's fair share at once —
    only repeated ticks, cycling fairness across clinics, converge on
    "every clinic eventually fully drains"."""
    clinic_count = 6
    per_clinic_backlog = 18
    clinics = [await _nth_clinic(db_session, i) for i in range(clinic_count)]
    for i, clinic in enumerate(clinics):
        await _stage(db_session, clinic.id, per_clinic_backlog, f"c{i}-")

    total = clinic_count * per_clinic_backlog
    drained = 0
    ticks = 0
    while drained < total and ticks < 100:
        # limit=20 < per_clinic_limit(5) * clinic_count(6) = 30: no single
        # tick can fully satisfy every clinic's fair share simultaneously.
        drained += await KapsoService.process_staged_events(
            db_session, limit=20, per_clinic_limit=5
        )
        ticks += 1

    assert drained == total, f"backlog did not fully drain: {drained}/{total} after {ticks} ticks"

    for i, clinic in enumerate(clinics):
        remaining = await db_session.scalar(
            select(func.count())
            .select_from(WhatsappKapsoInboundEvent)
            .where(
                WhatsappKapsoInboundEvent.clinic_id == clinic.id,
                WhatsappKapsoInboundEvent.status.in_(("pending", "failed")),
            )
        )
        assert remaining == 0, f"clinic {i} still has undrained events — starved, not just delayed"
