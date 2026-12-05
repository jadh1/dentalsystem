"""Integration-health contributor for the notifications module (B24).

Owns the ``email`` channel entry: this module is the only one with
direct access to ``ClinicSmtpSettings`` (configured/verified) and is the
channel's full owner end-to-end. ``whatsapp_kapso``/``sms_gateway``
report their *own* channel entries the same way, reusing
:meth:`NotificationService.message_counts_by_status` since both already
depend on this module.
"""

from __future__ import annotations

from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.integrations.types import IntegrationHealthStatus

from .service import NotificationService


async def email_integration_health(db: AsyncSession, clinic_id: UUID) -> IntegrationHealthStatus:
    settings = await NotificationService.get_smtp_settings(db, clinic_id)
    counts = await NotificationService.message_counts_by_status(db, clinic_id, "email")
    last_activity_at = await NotificationService.last_message_at(db, clinic_id, "email")

    configured = settings is not None and settings.is_active and settings.provider != "disabled"
    verified = settings.is_verified if settings is not None else None

    if not configured:
        state = "not_configured"
        detail = "Email sending is not configured for this clinic."
    elif (
        counts.get("failed", 0) > 0
        and counts.get("sent", 0) == 0
        and counts.get("delivered", 0) == 0
    ):
        state = "error"
        detail = f"{counts['failed']} message(s) failed in the last 7 days, none sent."
    elif counts.get("failed", 0) > 0 or counts.get("needs_manual_review", 0) > 0:
        state = "degraded"
        detail = (
            f"{counts.get('failed', 0)} failed, "
            f"{counts.get('needs_manual_review', 0)} need manual review (last 7 days)."
        )
    elif verified is False:
        state = "degraded"
        detail = "Configured but the SMTP connection has not been verified yet."
    else:
        state = "ok"
        detail = "Email sending is configured and working."

    return IntegrationHealthStatus(
        channel="email",
        display_name="Email",
        state=state,
        configured=configured,
        verified=verified,
        detail=detail,
        last_activity_at=last_activity_at,
        counts=counts or None,
    )
