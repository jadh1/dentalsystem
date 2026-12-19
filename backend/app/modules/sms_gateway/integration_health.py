"""Integration-health contributor for sms_gateway (B24).

Owns the ``sms`` channel entry. No analogous "verified" concept exists
for this module today (unlike email/WhatsApp, which both confirm a
connection) — ``verified`` stays ``None`` rather than a fabricated
``False``. Message counts are shared with ``notifications`` the same
way ``whatsapp_kapso`` does.
"""

from __future__ import annotations

from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.integrations.types import IntegrationHealthStatus
from app.modules.notifications.service import NotificationService

from .service import SmsGatewayService

#: The settings model's own default before any real vendor is wired —
#: see the module CHANGELOG: SMS ships provider-pluggable but
#: deliberately unconnected pending vendor selection (product decision,
#: not an engineering gap).
_DEV_PLACEHOLDER_PROVIDER = "log"


async def sms_integration_health(db: AsyncSession, clinic_id: UUID) -> IntegrationHealthStatus:
    settings = await SmsGatewayService.get_settings(db, clinic_id)
    counts = await NotificationService.message_counts_by_status(db, clinic_id, "sms")
    last_activity_at = await NotificationService.last_message_at(db, clinic_id, "sms")

    has_real_vendor = (
        settings is not None
        and settings.is_active
        and settings.provider != _DEV_PLACEHOLDER_PROVIDER
    )

    reason_params: dict[str, str | int] | None = None
    if not has_real_vendor:
        state = "not_configured"
        reason_code = "sms.not_configured"
        detail = "No SMS vendor is connected yet (dev/log provider only)."
    elif counts.get("failed", 0) > 0 or counts.get("needs_manual_review", 0) > 0:
        state = "degraded"
        reason_code = "sms.degraded_failures"
        reason_params = {
            "failed": counts.get("failed", 0),
            "needsReview": counts.get("needs_manual_review", 0),
        }
        detail = (
            f"{counts.get('failed', 0)} failed, "
            f"{counts.get('needs_manual_review', 0)} need manual review (last 7 days)."
        )
    else:
        state = "ok"
        reason_code = "sms.ok"
        reason_params = {"provider": settings.provider}
        detail = f"SMS is connected via {settings.provider}."

    return IntegrationHealthStatus(
        channel="sms",
        display_name="SMS",
        state=state,
        configured=has_real_vendor,
        verified=None,
        detail=detail,
        reason_code=reason_code,
        reason_params=reason_params,
        last_activity_at=last_activity_at,
        counts=counts or None,
    )
