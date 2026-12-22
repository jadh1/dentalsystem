"""Copilot background tasks (APScheduler entry points).

Morning digest (proactivity v1): a deterministic — no LLM — daily email
per opted-in clinic summarising today's agenda, overdue recalls and
budgets awaiting response. Data is gathered **through the tool
registry** with the recipient's real role permissions, so RBAC parity
holds mechanically and no cross-module import is needed (same
chokepoint the chat bridge uses). Tools the recipient can't call (or
whose module is uninstalled) are silently omitted from the digest.

Follows ``budget/tasks.py``: one session per clinic behind a semaphore;
idempotent (re-running just sends another email — the cron fires once
per hour and matches ``digest_hour`` against the server-local hour).

See ``docs/technical/copilot/proactivity.md`` + the ADR for the design
decisions (delivery channel, timezone caveat, deferred nudges).
"""

from __future__ import annotations

import asyncio
import logging
from datetime import UTC, date, datetime
from typing import Any
from uuid import UUID
from zoneinfo import ZoneInfo

from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings as app_settings
from app.core.agents.context import AgentContext, AgentMode
from app.core.agents.models import AgentSession
from app.core.agents.service import AgentService
from app.core.agents.tools.registry import tool_registry
from app.core.auth.models import ClinicMembership, User
from app.core.auth.rbac import granted_permissions_for
from app.core.events import event_bus
from app.core.events.types import EventType
from app.core.utils.dates import clinic_zone_for
from app.database import async_session_maker

from .bridge import COPILOT_GUARDRAILS
from .models import CopilotSettings

logger = logging.getLogger(__name__)

_CLINIC_CONCURRENCY = 5

_SUBJECT = {
    "es": "Briefing del día — {clinic_name}",
    "en": "Daily briefing — {clinic_name}",
    "fr": "Briefing du jour — {clinic_name}",
    "pt": "Briefing do dia — {clinic_name}",
    "ta": "இன்றைய சுருக்கம் — {clinic_name}",
    "te": "ఈరోజు సారాంశం — {clinic_name}",
    "hi": "आज का सारांश — {clinic_name}",
    "de": "Tagesbriefing — {clinic_name}",
    "hu": "Napi összefoglaló — {clinic_name}",
    "pl": "Poranne podsumowanie — {clinic_name}",
    "it": "Briefing del giorno — {clinic_name}",
    "ar": "الملخص اليومي — {clinic_name}",
}


async def _clinic_locale(db: AsyncSession, clinic_id: UUID) -> str:
    # Same lookup as notifications.resolve_clinic_communication_locale,
    # inlined to keep copilot's depends = [] (notifications is a module).
    row = (
        await db.execute(text("SELECT settings FROM clinics WHERE id = :id"), {"id": clinic_id})
    ).first()
    settings = (row.settings or {}) if row else {}
    lang = settings.get("communication_language") if isinstance(settings, dict) else None
    return lang or "es"


async def _clinic_name(db: AsyncSession, clinic_id: UUID) -> str:
    name = await db.scalar(text("SELECT name FROM clinics WHERE id = :id"), {"id": clinic_id})
    return name or app_settings.DENTISFLOW_PRODUCT_NAME


async def _clinic_tz(db: AsyncSession, clinic_id: UUID) -> ZoneInfo:
    """Clinic's effective IANA timezone (org-inherited-or-overridden).

    2026-12-08: redirected to the shared resolver — was its own raw-SQL
    copy reading only ``clinics.timezone``, which no longer tells the
    whole story once that column became an optional override.
    """
    return await clinic_zone_for(db, clinic_id)


class _AlreadyClaimed:
    """Sentinel: another concurrent run already owns this dedup_key."""


async def _claim_digest_session(
    db: AsyncSession, clinic_id: UUID, user_id: UUID, dedup_key: str
) -> AgentSession | type[_AlreadyClaimed] | None:
    """Atomically claim this (clinic, recipient, day) before any tool/LLM
    call runs (A2-dep.copilot). The claim is the INSERT itself, inside a
    savepoint: ``dedup_key``'s DB-level unique constraint makes a second
    concurrent caller's flush raise ``IntegrityError`` instead of both
    callers passing a read-then-write check before either commits — the
    race the old ``SELECT ... session_metadata`` check still had despite
    running before the tool calls. Returns ``None`` when the recipient
    itself is undeliverable (checked first so an undeliverable recipient
    never consumes a claim at all)."""
    user = await db.get(User, user_id)
    if user is None or not user.is_active or not user.email:
        return None
    role = await db.scalar(
        select(ClinicMembership.role).where(
            ClinicMembership.user_id == user.id,
            ClinicMembership.clinic_id == clinic_id,
        )
    )
    if role is None:
        return None

    try:
        async with db.begin_nested():
            agent = await AgentService.create_agent(
                db, clinic_id, name="Copilot digest", type="copilot", mode="autonomous"
            )
            session = await AgentService.start_session(
                db,
                agent_id=agent.id,
                clinic_id=clinic_id,
                supervisor_id=user.id,
                metadata={"surface": "copilot_digest"},
                dedup_key=dedup_key,
            )
    except IntegrityError:
        return _AlreadyClaimed
    return session


async def _digest_context(
    db: AsyncSession, clinic_id: UUID, user_id: UUID, today: date, session: AgentSession
) -> dict | None:
    """Gather digest data for one recipient via the registry, scoped to
    that recipient's role permissions, or None when undeliverable.

    The claim (``_claim_digest_session``) already confirmed the
    recipient is deliverable and created ``session`` — this only runs
    the actual tool calls."""
    user = await db.get(User, user_id)
    role = await db.scalar(
        select(ClinicMembership.role).where(
            ClinicMembership.user_id == user.id,
            ClinicMembership.clinic_id == clinic_id,
        )
    )
    ctx = AgentContext(
        agent_id=session.agent_id,
        session_id=session.id,
        clinic_id=clinic_id,
        mode=AgentMode.AUTONOMOUS,
        permissions=await granted_permissions_for(db, clinic_id, role),
        tools=tool_registry,
        db=db,
        supervisor_id=user.id,
        guardrail_config=COPILOT_GUARDRAILS,
    )

    async def call(name: str, args: dict) -> dict[str, Any] | None:
        if name not in tool_registry.list():
            return None  # module uninstalled
        res = await tool_registry.call(ctx, name, args)
        return res.data if res.ok else None  # permission denied → omit section

    overview = await call("agenda.get_day_overview", {"date": today.isoformat()})
    recalls = await call("recalls.list_due_recalls", {"overdue": True})
    budgets = await call("budget.list_budgets", {"status": ["sent"]})
    if overview is None and recalls is None and budgets is None:
        return None

    return {
        "recipient": user,
        "today": today.strftime("%d/%m/%Y"),
        "appointments": (overview or {}).get("appointments"),
        "recalls": (recalls or {}).get("recalls"),
        "budgets": (budgets or {}).get("budgets"),
    }


async def _send_for_clinic(clinic_id: UUID, today: date, sem: asyncio.Semaphore) -> None:
    async with sem, async_session_maker() as db:
        try:
            row = await db.get(CopilotSettings, clinic_id)
            if row is None or not row.digest_enabled or not row.digest_recipient_user_ids:
                return
            locale = await _clinic_locale(db, clinic_id)
            clinic_name = await _clinic_name(db, clinic_id)
            subject = _SUBJECT.get(locale, _SUBJECT["es"]).format(clinic_name=clinic_name)
            # One email per recipient, each scoped to that recipient's role.
            for raw_id in row.digest_recipient_user_ids:
                try:
                    user_id = UUID(str(raw_id))
                except (ValueError, TypeError):
                    continue

                dedup_key = f"copilot_digest:{clinic_id}:{user_id}:{today.isoformat()}"
                # A2-dep.copilot: the claim is the atomic step — an
                # INSERT guarded by dedup_key's DB-level unique
                # constraint, not a read-then-write check. It runs
                # BEFORE any tool/LLM call, so a genuine double-fire
                # (two concurrent scheduler ticks/replicas) never starts
                # the expensive, duplicative work at all; only the loser
                # of the race hits IntegrityError, and it costs nothing
                # beyond the failed INSERT itself.
                session = await _claim_digest_session(db, clinic_id, user_id, dedup_key)
                if session is None:
                    logger.info(
                        "copilot digest: clinic %s recipient %s undeliverable, skipped",
                        clinic_id,
                        raw_id,
                    )
                    continue
                if session is _AlreadyClaimed:
                    logger.info(
                        "copilot digest: clinic %s recipient %s already ran for %s "
                        "(scheduler double-fire) — skipped, not re-run",
                        clinic_id,
                        raw_id,
                        today.isoformat(),
                    )
                    continue

                context = await _digest_context(db, clinic_id, user_id, today, session)
                if context is None:
                    logger.info(
                        "copilot digest: clinic %s recipient %s undeliverable, skipped",
                        clinic_id,
                        raw_id,
                    )
                    continue
                recipient: User = context.pop("recipient")
                # Bug A3: this used to call EmailService directly,
                # bypassing the notifications outbox entirely — no
                # dedup_key (a scheduler double-fire sent the digest
                # twice with nothing to catch it), no retry/backoff, no
                # audit row. copilot keeps manifest.depends = [] (ADR
                # 0003) and must not import notifications.gateway
                # directly, so this publishes the fully-resolved send
                # request instead — notifications subscribes
                # (COPILOT_DIGEST_REQUESTED) and calls
                # NotificationGateway.enqueue itself, using only the data
                # carried in this payload. The dedup_key is keyed on
                # clinic+recipient+date, so a scheduler double-fire (the
                # multi-replica risk this module's own scheduled job has
                # no row-claim to prevent on its own) collapses to one
                # queued message, not two sent ones.
                await event_bus.publish(
                    EventType.COPILOT_DIGEST_REQUESTED,
                    {
                        "clinic_id": str(clinic_id),
                        "recipient_user_id": str(recipient.id),
                        "to_email": recipient.email,
                        "to_name": f"{recipient.first_name} {recipient.last_name}",
                        "subject": subject,
                        "locale": locale,
                        "context": {**context, "clinic_name": clinic_name},
                        "date": today.isoformat(),
                        "dedup_key": f"copilot_digest:{clinic_id}:{recipient.id}:{today.isoformat()}",
                    },
                )
                # The agent + session rows _digest_context created for
                # this recipient's tool calls still need committing —
                # unrelated to the email send, which now happens
                # asynchronously via the notifications outbox.
                await db.commit()
        except Exception as exc:
            logger.error("copilot digest failed for clinic %s: %s", clinic_id, exc, exc_info=True)
            await db.rollback()


async def send_morning_digests(now: datetime | None = None) -> None:
    """Hourly entry point: send the digest to clinics whose ``digest_hour``
    matches the current hour **in the clinic's own timezone** (v2). The
    "today" passed to each clinic is its local date, too."""
    now_utc = now or datetime.now(UTC)
    if now_utc.tzinfo is None:
        now_utc = now_utc.replace(tzinfo=UTC)
    async with async_session_maker() as db:
        rows = (
            await db.execute(
                select(CopilotSettings.clinic_id, CopilotSettings.digest_hour).where(
                    CopilotSettings.digest_enabled.is_(True)
                )
            )
        ).all()
        due: list[tuple[UUID, date]] = []
        for clinic_id, digest_hour in rows:
            local_now = now_utc.astimezone(await _clinic_tz(db, clinic_id))
            if local_now.hour == digest_hour:
                due.append((clinic_id, local_now.date()))
    if not due:
        return
    sem = asyncio.Semaphore(_CLINIC_CONCURRENCY)
    await asyncio.gather(
        *(_send_for_clinic(cid, today, sem) for cid, today in due),
        return_exceptions=False,
    )


async def refresh_all_provider_usage() -> None:
    """GitHub #37 (DF-36), CLAUDE.md SC-1 "automatic usage monitoring":
    periodically live-check OpenRouter's own ``/key`` endpoint for every
    clinic that configured its own API key, instead of relying entirely
    on an admin manually hitting ``POST /provider-usage/refresh``.

    **Own-key clinics only** — ``CopilotSettingsService
    .refresh_provider_usage`` itself already enforces this (resolves the
    key via ``decrypted_api_key``, no-ops with a clear
    ``provider_usage_sync_error`` when absent) and it is the only
    correct scope here too: the deployment-wide shared key's own
    OpenRouter balance is a platform-aggregate figure across every
    managed clinic funded off it, never one clinic's own usage — the
    same leak this deployment's own leak-fix (``_provider_usage_response``
    in ``router.py``) already guards against on the read path. Refreshing
    it here on a schedule for a managed clinic would do nothing useful
    (it would no-op) and risks someone later "fixing" the no-op into the
    exact leak that was already closed — so this task deliberately never
    even queries a managed-mode row.

    One session per clinic, isolated failures (same shape as the digest
    task) — a timeout or an invalid key for one clinic must never block
    the rest.
    """
    async with async_session_maker() as db:
        clinic_ids = (
            (
                await db.execute(
                    select(CopilotSettings.clinic_id).where(
                        CopilotSettings.provider == "openrouter",
                        CopilotSettings.api_key_encrypted.isnot(None),
                    )
                )
            )
            .scalars()
            .all()
        )
    if not clinic_ids:
        return
    sem = asyncio.Semaphore(_CLINIC_CONCURRENCY)
    await asyncio.gather(
        *(_refresh_provider_usage_for_clinic(cid, sem) for cid in clinic_ids),
        return_exceptions=False,
    )


async def _refresh_provider_usage_for_clinic(clinic_id: UUID, sem: asyncio.Semaphore) -> None:
    from .service import CopilotSettingsService

    async with sem, async_session_maker() as db:
        try:
            await CopilotSettingsService.refresh_provider_usage(db, clinic_id)
            await db.commit()
        except Exception:
            logger.warning(
                "Scheduled provider-usage refresh failed for clinic %s", clinic_id, exc_info=True
            )
