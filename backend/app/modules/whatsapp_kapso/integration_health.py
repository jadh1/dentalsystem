"""Integration-health contributor for whatsapp_kapso (B24).

Owns the ``whatsapp`` channel entry: this module's own
``WhatsappKapsoSettings`` (configured/verified) plus message counts from
``communication_messages``, reusing
:meth:`NotificationService.message_counts_by_status` since this module
already depends on ``notifications`` (``manifest.depends``).
"""

from __future__ import annotations

from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.integrations.types import IntegrationHealthStatus
from app.modules.notifications.service import NotificationService

from .service import KapsoService


async def whatsapp_integration_health(db: AsyncSession, clinic_id: UUID) -> IntegrationHealthStatus:
    settings = await KapsoService.get_settings(db, clinic_id)
    counts = await NotificationService.message_counts_by_status(db, clinic_id, "whatsapp")
    last_activity_at = await NotificationService.last_message_at(db, clinic_id, "whatsapp")

    configured = settings is not None and settings.is_active
    verified = settings.is_verified if settings is not None else None

    if not configured:
        state = "not_configured"
        detail = "WhatsApp (Kapso) is not configured for this clinic."
    elif verified is False:
        state = "degraded"
        detail = "Configured but not yet verified."
    elif counts.get("failed", 0) > 0 or counts.get("needs_manual_review", 0) > 0:
        state = "degraded"
        detail = (
            f"{counts.get('failed', 0)} failed, "
            f"{counts.get('needs_manual_review', 0)} need manual review (last 7 days)."
        )
    else:
        state = "ok"
        detail = "WhatsApp is configured and verified."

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
