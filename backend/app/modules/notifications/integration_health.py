"""Integration-health contributor for the notifications module (B24).

Owns the ``email`` channel entry: this module is the only one with
direct access to ``ClinicSmtpSettings`` (configured/verified) and is the
channel's full owner end-to-end. ``whatsapp_kapso``/``sms_gateway``
report their *own* channel entries the same way, reusing
:meth:`NotificationService.message_counts_by_status` since both already
depend on this module.

GitHub #108 (DF-107): this used to classify "configured"/"verified"
straight off the clinic's own ``ClinicSmtpSettings`` row, ignoring the
same organization/global resolution tiers ``email_service
.resolve_email_availability`` actually applies at send time — an
organization with working SMTP and no clinic override reported
``not_configured`` (the real send would have gone through fine via the
org tier), and a verified clinic row sitting behind an org policy that
disallows the override (``allow_clinic_smtp_override=False``) reported
"ok"/verified even though a real send never touches that row at all.
Now delegates to the same side-effect-free ``email_service
.resolve_email_availability`` ``send()``/``supports()`` already use —
not ``describe_availability`` (which health-checks the live provider
over the network on every call; this view must stay side-effect-free,
matching this issue's own acceptance criteria) — and gates ``verified``
on ``clinic_smtp_override_in_effect`` so a clinic row's own flag is only
ever surfaced when that row is the one actually governing delivery.
"""

from __future__ import annotations

from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.email.service import EmailAvailability, email_service
from app.core.integrations.types import IntegrationHealthStatus

from .service import NotificationService


async def email_integration_health(db: AsyncSession, clinic_id: UUID) -> IntegrationHealthStatus:
    availability, _provider = await email_service.resolve_email_availability(db, clinic_id)
    counts = await NotificationService.message_counts_by_status(db, clinic_id, "email")
    last_activity_at = await NotificationService.last_message_at(db, clinic_id, "email")

    configured = availability in (
        EmailAvailability.AVAILABLE,
        EmailAvailability.GLOBAL_FALLBACK,
    )
    verified: bool | None = None
    if configured and await email_service.clinic_smtp_override_in_effect(db, clinic_id):
        settings = await NotificationService.get_smtp_settings(db, clinic_id)
        verified = settings.is_verified if settings is not None else None

    reason_params: dict[str, str | int] | None = None
    if availability is EmailAvailability.DISABLED:
        state = "not_configured"
        reason_code = "email.disabled"
        detail = "Email sending has been explicitly disabled for this clinic."
    elif availability is EmailAvailability.UNCONFIGURED:
        state = "not_configured"
        reason_code = "email.not_configured"
        detail = "Email sending is not configured for this clinic."
    elif availability is EmailAvailability.INVALID_CONFIG:
        state = "error"
        reason_code = "email.invalid_config"
        detail = "Email provider selected but incompletely configured — nothing will send."
    elif (
        counts.get("failed", 0) > 0
        and counts.get("sent", 0) == 0
        and counts.get("delivered", 0) == 0
    ):
        state = "error"
        reason_code = "email.failed_none_sent"
        reason_params = {"failed": counts["failed"]}
        detail = f"{counts['failed']} message(s) failed in the last 7 days, none sent."
    elif counts.get("failed", 0) > 0 or counts.get("needs_manual_review", 0) > 0:
        state = "degraded"
        reason_code = "email.degraded_failures"
        reason_params = {
            "failed": counts.get("failed", 0),
            "needsReview": counts.get("needs_manual_review", 0),
        }
        detail = (
            f"{counts.get('failed', 0)} failed, "
            f"{counts.get('needs_manual_review', 0)} need manual review (last 7 days)."
        )
    elif verified is False:
        state = "degraded"
        reason_code = "email.degraded_unverified"
        detail = "Configured but the SMTP connection has not been verified yet."
    else:
        state = "ok"
        reason_code = "email.ok"
        detail = "Email sending is configured and working."

    return IntegrationHealthStatus(
        channel="email",
        display_name="Email",
        state=state,
        configured=configured,
        verified=verified,
        detail=detail,
        reason_code=reason_code,
        reason_params=reason_params,
        last_activity_at=last_activity_at,
        counts=counts or None,
    )
