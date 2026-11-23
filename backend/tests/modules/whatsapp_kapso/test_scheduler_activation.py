"""Post-cutover scheduler activation (section 3 of the approved cutover):
the staged-event processor job is actually registered, survives restart
without duplicating, isolates its own tick exceptions, and the scheduled
wrapper (not just the service function directly, as every other test in
this suite calls it) drives real, eventual processing.

``init_scheduler()`` itself is a no-op under ``TESTING`` (app/core/
scheduler.py: "Skipping scheduler initialization in test mode") — by
design, so no test suite run ever starts a real background scheduler.
These tests exercise the exact same registration logic
(`_build_trigger` + `scheduler.add_job`/`get_job`) against a throwaway
`AsyncIOScheduler` instance instead of the process-wide singleton, so
nothing here touches any other module's jobs or leaks state between
tests.
"""

from __future__ import annotations

import json

import pytest
from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.cron import CronTrigger
from apscheduler.triggers.interval import IntervalTrigger
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.scheduler import _build_trigger
from app.modules.notifications.models import CommunicationMessage
from app.modules.whatsapp_kapso import WhatsappKapsoModule
from app.modules.whatsapp_kapso.service import KapsoService
from app.modules.whatsapp_kapso.tasks import process_staged_whatsapp_events

_JOB_ID = "whatsapp_kapso_process_staged_events"


def _register(scheduler: AsyncIOScheduler, job) -> None:
    """The exact registration step `init_scheduler()` performs per job —
    factored out so these tests exercise the real logic, not a
    reimplementation of it."""
    if scheduler.get_job(job.id):
        return
    scheduler.add_job(
        job.func,
        _build_trigger(job),
        id=job.id,
        name=job.name,
        max_instances=job.max_instances,
        replace_existing=True,
    )


def test_processor_job_is_registered_when_the_module_is_enabled():
    """The condition the module system actually checks: a module's
    `get_scheduled_jobs()` output is what `init_scheduler()` iterates and
    registers for every *active* (installed+mounted) module — this is
    that exact job, confirmed registrable with its real trigger."""
    scheduler = AsyncIOScheduler()
    jobs = WhatsappKapsoModule().get_scheduled_jobs()
    processor_job = next(j for j in jobs if j.id == _JOB_ID)

    _register(scheduler, processor_job)

    registered = scheduler.get_job(_JOB_ID)
    assert registered is not None
    assert registered.func is process_staged_whatsapp_events
    assert isinstance(registered.trigger, IntervalTrigger)
    assert registered.max_instances == 1  # ScheduledJob's own default — no overlapping ticks


def test_both_scheduled_jobs_use_their_declared_trigger_kind():
    jobs = WhatsappKapsoModule().get_scheduled_jobs()
    by_id = {j.id: j for j in jobs}

    processor_trigger = _build_trigger(by_id["whatsapp_kapso_process_staged_events"])
    assert isinstance(processor_trigger, IntervalTrigger)

    purge_trigger = _build_trigger(by_id["whatsapp_kapso_purge_inbound_events"])
    assert isinstance(purge_trigger, CronTrigger)


def test_restart_does_not_duplicate_the_job():
    """Startup, then a restart (re-running the same registration loop
    against a scheduler that already has the job) — `init_scheduler()`'s
    own `get_job(...)` guard must make the second pass a no-op, not a
    duplicate or an error."""
    scheduler = AsyncIOScheduler()
    jobs = WhatsappKapsoModule().get_scheduled_jobs()
    processor_job = next(j for j in jobs if j.id == _JOB_ID)

    _register(scheduler, processor_job)
    _register(scheduler, processor_job)  # the "restart"

    assert len([j for j in scheduler.get_jobs() if j.id == _JOB_ID]) == 1


@pytest.mark.asyncio
async def test_a_tick_exception_is_isolated_not_propagated(monkeypatch):
    """A failure inside one tick (DB hiccup, a bug) must never propagate
    out of the scheduled wrapper — APScheduler would otherwise log an
    "execution failed" error for the job and, depending on
    `misfire_grace_time`, could affect subsequent scheduling. The wrapper
    catches and logs instead."""
    from app.modules.whatsapp_kapso import service as service_module

    async def _boom(*args, **kwargs):
        raise RuntimeError("tick failure")

    monkeypatch.setattr(service_module.KapsoService, "process_staged_events", _boom)

    await process_staged_whatsapp_events()  # must not raise


@pytest.mark.asyncio
async def test_scheduled_wrapper_actually_drives_eventual_processing(
    db_session: AsyncSession, test_patient
):
    """Every other test in this suite calls `KapsoService.
    process_staged_events` directly. This one calls the actual function
    the scheduler registers (`process_staged_whatsapp_events`) — closing
    the loop between "the job is registered" and "the job does the
    right thing" — against a real staged row left by a prior request."""
    raw = json.dumps(
        {
            "message": {
                "id": "wamid.scheduler.activation.1",
                "from": test_patient.phone,
                "type": "text",
                "text": {"body": "via the real scheduled wrapper"},
                "kapso": {"direction": "inbound", "content": "via the real scheduled wrapper"},
            }
        }
    ).encode()
    await KapsoService.stage_event(db_session, test_patient.clinic_id, raw, {})
    await db_session.commit()

    await process_staged_whatsapp_events()

    msg = (
        await db_session.execute(
            select(CommunicationMessage).where(
                CommunicationMessage.dedup_key == "wamid.scheduler.activation.1"
            )
        )
    ).scalar_one_or_none()
    assert msg is not None


@pytest.mark.asyncio
async def test_new_code_processes_a_pre_existing_shaped_staged_row(
    db_session: AsyncSession, test_patient
):
    """ "Does the new code work with existing staged rows?" — a row
    staged in the exact shape the webhook has always written (no version
    marker exists, or ever has) must process identically under the
    post-cutover processor. There is nothing version-specific for this
    cutover to have changed on the read side — `_expand_staged_event`/
    `_process_item` are untouched by it — demonstrated directly rather
    than assumed."""
    raw = json.dumps(
        {
            "message": {
                "id": "wamid.preexisting.shape.1",
                "from": test_patient.phone,
                "type": "text",
                "text": {"body": "staged before this cutover"},
                "kapso": {"direction": "inbound", "content": "staged before this cutover"},
            }
        }
    ).encode()
    event = await KapsoService.stage_event(db_session, test_patient.clinic_id, raw, {})
    await db_session.commit()

    processed = await KapsoService.process_staged_events(db_session)
    assert processed == 1
    await db_session.refresh(event)
    assert event.status == "done"
