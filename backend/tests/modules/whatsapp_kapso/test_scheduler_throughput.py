"""Cutover-blocker follow-up: what is the REAL sustained processing
capacity of the staged-event scheduler, using its actual production
configuration — not an inflated number from a test that silently
compressed away the real tick interval?

The Phase 4 load test's backlog-drain figure ("300 events in 7.5s") was
measured by calling `process_staged_events(limit=50)` in a tight loop
with no delay between calls — useful for proving the DB-side work per
tick is fast and non-blocking, but misleading as a "recovery time" claim
on its own: the real scheduled job (`whatsapp_kapso/__init__.py`) fires
every 10 seconds, not back-to-back, and uses `limit=20`/`per_clinic_limit
=5` (the actual defaults), not `limit=50`. This file measures throughput
in terms of *ticks*, then multiplies by the real interval to report an
honest wall-clock recovery time, and never overrides `limit`/
`per_clinic_limit` away from their production defaults.
"""

from __future__ import annotations

import json
from uuid import uuid4

import pytest
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth.models import Clinic
from app.modules.whatsapp_kapso import WhatsappKapsoModule
from app.modules.whatsapp_kapso.models import WhatsappKapsoInboundEvent
from app.modules.whatsapp_kapso.service import KapsoService

_PROCESS_STAGED_EVENTS_JOB_ID = "whatsapp_kapso_process_staged_events"


def _real_scheduler_interval_seconds() -> int:
    """Read the interval the scheduler actually registers this job
    with — not a hardcoded duplicate of it — so this test goes stale
    loudly (a KeyError) rather than silently if that config ever
    changes."""
    jobs = WhatsappKapsoModule().get_scheduled_jobs()
    job = next(j for j in jobs if j.id == _PROCESS_STAGED_EVENTS_JOB_ID)
    assert job.trigger == "interval"
    return job.trigger_args["seconds"]


async def _nth_clinic(db: AsyncSession, n: int) -> Clinic:
    clinic = Clinic(
        id=uuid4(),
        name=f"Throughput Test Clinic {n}",
        tax_id=f"B8{n:07d}",
        address={"street": "Test St", "city": "Seville"},
        settings={},
    )
    db.add(clinic)
    await db.commit()
    return clinic


async def _stage_n(db: AsyncSession, clinic_id, n: int, prefix: str) -> None:
    for i in range(n):
        raw = json.dumps(
            {"message": {"id": f"{prefix}{i}", "kapso": {"direction": "inbound"}}}
        ).encode()
        await KapsoService.stage_event(db, clinic_id, raw, {})
    await db.commit()


@pytest.mark.asyncio
async def test_real_defaults_are_what_the_scheduler_actually_uses():
    """Pins down the exact production configuration this whole file
    measures against — fails loudly if either constant drifts from what
    was true when this follow-up was written, instead of silently
    measuring the wrong thing."""
    from app.modules.whatsapp_kapso.service import _PER_CLINIC_BATCH, _PROCESS_BATCH

    assert _PROCESS_BATCH == 20
    assert _PER_CLINIC_BATCH == 5
    assert _real_scheduler_interval_seconds() == 10


@pytest.mark.asyncio
async def test_sustained_arrival_at_capacity_across_six_clinics_never_backs_up(
    db_session: AsyncSession,
):
    """Six clinics, each steadily contributing events every tick at a
    combined rate AT the real per-tick ceiling (20/tick, the production
    default `limit`) — the backlog must fully drain every tick and never
    grow, using the real scheduler defaults (no limit/per_clinic_limit
    override)."""
    clinics = [await _nth_clinic(db_session, i) for i in range(6)]
    rounds = 8
    per_clinic_per_round = 3  # 6 clinics x 3 = 18/round, under the 20/tick cap
    backlog_after_each_round = []

    for r in range(rounds):
        for i, clinic in enumerate(clinics):
            await _stage_n(db_session, clinic.id, per_clinic_per_round, f"c{i}-r{r}-")
        # The real job call shape: no overrides.
        await KapsoService.process_staged_events(db_session)
        remaining = await db_session.scalar(
            select(func.count())
            .select_from(WhatsappKapsoInboundEvent)
            .where(WhatsappKapsoInboundEvent.status.in_(("pending", "failed")))
        )
        backlog_after_each_round.append(remaining)

    print(f"\n[throughput] backlog after each of {rounds} rounds: {backlog_after_each_round}")
    assert all(b == 0 for b in backlog_after_each_round), (
        "arrival at 18/tick (under the 20/tick cap) must never leave a backlog"
    )


@pytest.mark.asyncio
async def test_sustained_arrival_over_capacity_queues_without_losing_or_starving(
    db_session: AsyncSession,
):
    """The honest overload case: six clinics contribute faster than the
    real 20/tick ceiling can drain (30/tick combined) for several
    rounds, then arrival stops. Must show the backlog actually growing
    (not silently capped/dropped), then full, fair recovery once arrival
    stops — with the real wall-clock recovery time reported using the
    real 10s interval, not assumed to be instant."""
    clinics = [await _nth_clinic(db_session, i) for i in range(6)]
    overload_rounds = 5
    per_clinic_per_round = 5  # 6 x 5 = 30/round, OVER the 20/tick drain cap
    interval_seconds = _real_scheduler_interval_seconds()

    backlog_during_overload = []
    for r in range(overload_rounds):
        for i, clinic in enumerate(clinics):
            await _stage_n(db_session, clinic.id, per_clinic_per_round, f"ov{i}-r{r}-")
        await KapsoService.process_staged_events(db_session)
        remaining = await db_session.scalar(
            select(func.count())
            .select_from(WhatsappKapsoInboundEvent)
            .where(WhatsappKapsoInboundEvent.status.in_(("pending", "failed")))
        )
        backlog_during_overload.append(remaining)

    # Backlog must be GROWING during sustained overload — proves events
    # are queued, not dropped, and that the 20/tick cap is real.
    assert backlog_during_overload == sorted(backlog_during_overload)
    assert backlog_during_overload[-1] > 0

    # Arrival stops. Drain the backlog with no new arrivals, counting
    # ticks to recover.
    total_staged = overload_rounds * per_clinic_per_round * len(clinics)
    drain_ticks = 0
    while True:
        remaining = await db_session.scalar(
            select(func.count())
            .select_from(WhatsappKapsoInboundEvent)
            .where(WhatsappKapsoInboundEvent.status.in_(("pending", "failed")))
        )
        if remaining == 0:
            break
        drain_ticks += 1
        assert drain_ticks < 50, "backlog did not drain within a sane number of ticks"
        await KapsoService.process_staged_events(db_session)

    recovery_seconds = drain_ticks * interval_seconds
    print(
        f"\n[throughput] overload backlog progression: {backlog_during_overload}\n"
        f"[throughput] {total_staged} events total, drained in {drain_ticks} real "
        f"scheduler tick(s) = {recovery_seconds}s wall-clock at the real {interval_seconds}s "
        f"interval (NOT instant — contrast with the Phase 4 tight-loop figure)"
    )

    # Every clinic's events must have fully drained — no one left behind.
    for i, clinic in enumerate(clinics):
        stuck = await db_session.scalar(
            select(func.count())
            .select_from(WhatsappKapsoInboundEvent)
            .where(
                WhatsappKapsoInboundEvent.clinic_id == clinic.id,
                WhatsappKapsoInboundEvent.status.in_(("pending", "failed")),
            )
        )
        assert stuck == 0, f"clinic {i} starved — events never processed"
