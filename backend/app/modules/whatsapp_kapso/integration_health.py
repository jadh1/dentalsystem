"""Integration-health contributor for whatsapp_kapso (B24).

NOTE (2026-12-19, product owner): Kapso/WhatsApp is being retired — this
integration will not be used going forward. The reason_code/reason_params
fields below were added for GitHub #112 (DF-111)'s i18n pass alongside
every other channel's contributor, since the shared
``IntegrationHealthStatus`` schema requires them — but no further Kapso-
specific work (i18n keys for the ``whatsapp.*`` codes, readiness.py's own
free-text refactor, etc.) should be done here. The frontend's unknown-
code fallback to ``detail`` (plain English) covers this channel
adequately until it's removed.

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

    # GitHub #112 (DF-111): `readiness.operational_detail`/
    # `.event_processing_health.detail` are themselves free English prose
    # generated deep inside `readiness.py` — unlike every other
    # module here, there is no small, closed set of states to name as
    # reason codes without a second, separate refactor of that module's
    # own text generation (out of scope for this pass; flagged, not
    # silently left). Passed through as a `detail` reason_param instead:
    # the frontend's translated sentence names the category
    # ("WhatsApp is not operational: {detail}"), with the untranslated
    # readiness text interpolated in — honest about what's actually
    # translated vs passed through, rather than claiming a fully
    # localized sentence this module can't yet produce.
    reason_params: dict[str, str | int] | None = None
    if not configured:
        state = "not_configured"
        reason_code = "whatsapp.not_configured"
        detail = "WhatsApp (Kapso) is not configured for this clinic."
    elif readiness.connection.state == ReadinessState.BLOCKED or any(
        dim.state == ReadinessState.BLOCKED
        for dim in (readiness.payment_eligibility, readiness.provider_availability)
    ):
        state = "error"
        reason_code = "whatsapp.error_blocked"
        reason_params = {"detail": readiness.operational_detail}
        detail = readiness.operational_detail
    elif readiness.operational and not dead_letter_counts:
        state = "ok"
        reason_code = "whatsapp.ok"
        reason_params = {"detail": readiness.operational_detail}
        detail = readiness.operational_detail
    elif readiness.operational:
        # Operational by every gating signal, but a dead-lettered event
        # exists (see event_processing_health, deliberately non-gating —
        # Phase 6). Surfaced as "degraded" rather than silently "ok" so
        # it isn't invisible on the unified health view.
        state = "degraded"
        reason_code = "whatsapp.degraded_dead_letter"
        reason_params = {"detail": readiness.event_processing_health.detail}
        detail = readiness.event_processing_health.detail
    else:
        state = "degraded"
        reason_code = "whatsapp.degraded_not_operational"
        reason_params = {"detail": readiness.operational_detail}
        detail = readiness.operational_detail

    return IntegrationHealthStatus(
        channel="whatsapp",
        display_name="WhatsApp",
        state=state,
        configured=configured,
        verified=verified,
        detail=detail,
        reason_code=reason_code,
        reason_params=reason_params,
        last_activity_at=last_activity_at,
        counts=counts or None,
    )
