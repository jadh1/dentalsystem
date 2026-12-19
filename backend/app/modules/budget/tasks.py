"""Budget background tasks (APScheduler entry points).

These functions are called by ``app.core.scheduler``. Each opens its
own session and commits explicitly. They are idempotent — re-running
without state change is a no-op.

Per-clinic work runs concurrently behind an ``asyncio.Semaphore`` so
a slow clinic does not delay the rest. The cap (``_CLINIC_CONCURRENCY``)
stays comfortably under the DB pool size to avoid contention with
in-flight requests sharing the same engine.
"""

from __future__ import annotations

import asyncio
import logging
from datetime import UTC, date, datetime, timedelta
from uuid import UUID

from sqlalchemy import func, select, text

from app.core.auth.models import Clinic, Organization
from app.core.utils.dates import clinic_today
from app.database import async_session_maker

from .models import Budget
from .workflow import BudgetWorkflowService

logger = logging.getLogger(__name__)

_CLINIC_CONCURRENCY = 5


# ORM selects, not raw SQL: the old ``WHERE deleted_at IS NULL`` referenced
# a column NO migration ever created, so every cron tick raised — the
# deeper half of issue #287's "reminders are logged, nothing is sent".
# Clinics have no soft delete; there is nothing to filter.
async def _list_clinics() -> list[UUID]:
    async with async_session_maker() as db:
        rows = (await db.execute(select(Clinic.id))).all()
    return [row.id for row in rows]


async def _list_clinics_with_settings() -> list[tuple[UUID, dict, str]]:
    # 2026-12-08: effective (org-inherited-or-overridden) timezone,
    # resolved in bulk — same COALESCE logic effective_clinic_timezone()
    # does per-clinic, done once here instead of N indexed round trips.
    async with async_session_maker() as db:
        rows = (
            await db.execute(
                select(
                    Clinic.id,
                    Clinic.settings,
                    func.coalesce(Clinic.timezone, Organization.timezone, "UTC").label("timezone"),
                ).outerjoin(Organization, Organization.id == Clinic.organization_id)
            )
        ).all()
    return [(row.id, row.settings or {}, row.timezone) for row in rows]


async def _expire_for_clinic(clinic_id: UUID, sem: asyncio.Semaphore) -> None:
    async with sem, async_session_maker() as db:
        try:
            await BudgetWorkflowService.check_expired_budgets(db, clinic_id)
            await db.commit()
        except Exception as exc:
            logger.error("expire_budgets failed for clinic %s: %s", clinic_id, exc, exc_info=True)
            await db.rollback()


async def expire_budgets() -> None:
    """Mark every draft/sent budget past ``valid_until`` as ``expired``.

    Wraps ``BudgetWorkflowService.check_expired_budgets`` per clinic.
    """
    clinic_ids = await _list_clinics()
    sem = asyncio.Semaphore(_CLINIC_CONCURRENCY)
    await asyncio.gather(
        *(_expire_for_clinic(cid, sem) for cid in clinic_ids),
        return_exceptions=False,
    )


async def _send_reminders_for_clinic(clinic_id: UUID, today: date, sem: asyncio.Semaphore) -> None:
    async with sem, async_session_maker() as db:
        try:
            seven_ago = today - timedelta(days=7)
            # Fetch sent budgets at least 7 days old with their terminal
            # milestone (14d) not yet delivered — once that fires there
            # is nothing left to send for this budget cycle. Eligibility
            # is per-milestone (reminder_7d_sent_at / reminder_14d_sent_at,
            # GitHub #26, DF-25/AUD-090), not a rolling cooldown against a
            # single timestamp: a rolling cooldown has no memory of which
            # milestone was actually delivered, so a budget reminded on
            # day 7 became eligible again on day 13 and got a second,
            # duplicate 7-day reminder instead of the intended 14-day one.
            # B16-dep (multi-replica scheduler coordination): FOR UPDATE
            # SKIP LOCKED, same shape as check_expired_budgets above — a
            # second replica's concurrent tick skips any budget this one
            # already holds mid-transaction instead of racing to send
            # (and double-queue) the same milestone reminder.
            rows = (
                (
                    await db.execute(
                        select(Budget)
                        .where(
                            Budget.clinic_id == clinic_id,
                            Budget.status == "sent",
                            Budget.deleted_at.is_(None),
                            Budget.valid_from <= seven_ago,
                            Budget.reminder_14d_sent_at.is_(None),
                        )
                        .with_for_update(skip_locked=True)
                        .execution_options(populate_existing=True)
                    )
                )
                .scalars()
                .all()
            )

            for budget in rows:
                days_since_send = (today - budget.valid_from).days
                if days_since_send >= 14 and budget.reminder_14d_sent_at is None:
                    milestone = 14
                elif days_since_send >= 7 and budget.reminder_7d_sent_at is None:
                    milestone = 7
                else:
                    continue
                await BudgetWorkflowService.send_reminder(db, budget, milestone_days=milestone)
            await db.commit()
        except Exception as exc:
            logger.error(
                "send_budget_reminders failed for clinic %s: %s",
                clinic_id,
                exc,
                exc_info=True,
            )
            await db.rollback()


async def send_budget_reminders() -> None:
    """Send 7-day / 14-day reminders for sent budgets without response.

    Honours the per-clinic toggle ``budget_reminders_enabled`` (default
    off). The function only emits the ``budget.reminder_sent`` event;
    the notifications module subscribes and queues the patient message
    through its gateway (preferred channel + fallback, issue #287).
    """
    clinics = await _list_clinics_with_settings()
    enabled = [
        (cid, timezone)
        for cid, settings_json, timezone in clinics
        if settings_json.get("budget_reminders_enabled")
    ]
    sem = asyncio.Semaphore(_CLINIC_CONCURRENCY)
    # Each clinic's own calendar: "7 days after sending" is a local date.
    await asyncio.gather(
        *(_send_reminders_for_clinic(cid, clinic_today(tz), sem) for cid, tz in enabled),
        return_exceptions=False,
    )


async def purge_budget_access_logs() -> None:
    """Drop ``budget_access_logs`` rows older than 90 days.

    Retention policy from ADR 0006. Single bulk DELETE per run.
    """
    cutoff = datetime.now(UTC) - timedelta(days=90)
    async with async_session_maker() as db:
        try:
            result = await db.execute(
                text("DELETE FROM budget_access_logs WHERE attempted_at < :cutoff"),
                {"cutoff": cutoff},
            )
            await db.commit()
            logger.info("purge_budget_access_logs: removed %s rows", result.rowcount or 0)
        except Exception as exc:
            logger.error("purge_budget_access_logs failed: %s", exc, exc_info=True)
            await db.rollback()
