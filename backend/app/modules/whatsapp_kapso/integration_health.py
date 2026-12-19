"""Integration-health contributor for whatsapp_kapso (B24).

Owns the ``whatsapp`` channel entry. Delegates the actual readiness
judgment to :mod:`readiness` (the Phase 2 authoritative mechanism) and
maps its richer, evidence-based dimensions down onto the shared
``IntegrationHealthState`` contract every other channel (email, SMS,
telephony, calendar) also reports through — deliberately not a second,
independently-computed notion of "is WhatsApp healthy": before this
change, this function judged health from ``is_active``/``is_verified``
(a one-time manual-test flag) plus raw failure counts, which could
disagree with what ``/whatsapp_kapso/readiness`` reports for the exact
same clinic. ``readiness.get_readiness`` is now the only place that
decision is made.
"""

from __future__ import annotations

from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth.models import Clinic
from app.core.integrations.types import IntegrationHealthStatus
from app.modules.notifications.service import NotificationService

from .readiness import ReadinessState, get_readiness
from .service import KapsoService


async def whatsapp_integration_health(db: AsyncSession, clinic_id: UUID) -> IntegrationHealthStatus:
    counts = await NotificationService.message_counts_by_status(db, clinic_id, "whatsapp")
    # Phase 6 (monitoring): merge in dead-lettered-event counts alongside
    # the existing message-status counts — same free-form "channel's own
    # vocabulary" contract (IntegrationHealthStatus.counts), not a second
    # mechanism. Only merged in when non-zero, so a clinic with no
    # dead-lettered rows (the overwhelming majority) keeps today's exact
    # ``counts or None`` collapse behaviour for "no activity to report".
    dead_letter_counts = {
        k: v for k, v in (await KapsoService.count_dead_lettered_events(db, clinic_id)).items() if v
    }
    counts = {**counts, **dead_letter_counts}
    last_activity_at = await NotificationService.last_message_at(db, clinic_id, "whatsapp")
    # GitHub #109 (DF-108): the comment this replaced claimed
    # organization_id "isn't needed... already folded into
    # operational_detail" — wrong. readiness.py's quota provider is
    # skipped entirely when organization_id is None (not merely
    # reported as unavailable), so this view could report `operational`
    # (and therefore "ok") while the real, organization-level quota was
    # fully exhausted and router.py's own /readiness endpoint (which
    # does resolve the real organization) correctly reported the
    # blocker — the exact contradiction this unified view exists to
    # prevent. Resolving it costs one indexed lookup on the clinic's own
    # row, already loaded elsewhere in this same health-check pass.
    organization_id = (
        await db.execute(select(Clinic.organization_id).where(Clinic.id == clinic_id))
    ).scalar_one_or_none()
    readiness = await get_readiness(db, clinic_id, organization_id=organization_id)

    configured = readiness.connection.state not in (
        ReadinessState.UNKNOWN,
        ReadinessState.NOT_APPLICABLE,
    )
    verified = readiness.outbound_evidence.state == ReadinessState.VERIFIED

    if not configured:
        state = "not_configured"
        detail = "WhatsApp (Kapso) is not configured for this clinic."
    elif readiness.connection.state == ReadinessState.BLOCKED or any(
        dim.state == ReadinessState.BLOCKED
        for dim in (readiness.payment_eligibility, readiness.provider_availability)
    ):
        state = "error"
        detail = readiness.operational_detail
    elif readiness.operational and not dead_letter_counts:
        state = "ok"
        detail = readiness.operational_detail
    elif readiness.operational:
        # Operational by every gating signal, but a dead-lettered event
        # exists (see event_processing_health, deliberately non-gating —
        # Phase 6). Surfaced as "degraded" rather than silently "ok" so
        # it isn't invisible on the unified health view.
        state = "degraded"
        detail = readiness.event_processing_health.detail
    else:
        state = "degraded"
        detail = readiness.operational_detail

    return IntegrationHealthStatus(
        channel="whatsapp",
        display_name="WhatsApp",
        state=state,
        configured=configured,
        verified=verified,
        detail=detail,
        last_activity_at=last_activity_at,
        counts=counts or None,
    )
