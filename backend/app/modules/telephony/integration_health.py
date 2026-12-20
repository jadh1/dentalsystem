"""Integration-health contributor for telephony (B24).

Owns the ``telephony`` entry. There is no outbound "send" here to
report delivery counts for — this is an inbound CTI ingest gateway — so
``counts`` is a call-status breakdown from ``telephony_call_logs``
instead of a message-status breakdown, and ``verified`` has no meaning
(``None``): a webhook secret existing proves nothing about whether a
PBX is actually configured to call it.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.integrations.types import IntegrationHealthStatus

from .models import CallLog
from .service import TelephonyService

#: Same reporting window as the notifications module's message counts.
_HEALTH_WINDOW_DAYS = 7


async def telephony_integration_health(
    db: AsyncSession, clinic_id: UUID
) -> IntegrationHealthStatus:
    settings = await TelephonyService.get_settings(db, clinic_id)
    configured = settings is not None and settings.is_active

    since = datetime.now(UTC) - timedelta(days=_HEALTH_WINDOW_DAYS)
    rows = (
        await db.execute(
            select(CallLog.status, func.count())
            .where(CallLog.clinic_id == clinic_id, CallLog.created_at >= since)
            .group_by(CallLog.status)
        )
    ).all()
    counts = {status: count for status, count in rows}
    last_activity_at = settings.last_event_at if settings is not None else None

    reason_params: dict[str, str | int] | None = None
    if not configured:
        state = "not_configured"
        reason_code = "telephony.not_configured"
        detail = "Telephony is not configured for this clinic."
    elif last_activity_at is None:
        state = "ok"
        reason_code = "telephony.ok_no_calls_yet"
        detail = "Configured; no calls received yet."
    else:
        state = "ok"
        reason_code = "telephony.ok_calls_logged"
        reason_params = {"count": sum(counts.values())}
        detail = f"{sum(counts.values())} call(s) logged in the last 7 days."

    return IntegrationHealthStatus(
        channel="telephony",
        display_name="Telephony",
        state=state,
        configured=configured,
        verified=None,
        detail=detail,
        reason_code=reason_code,
        reason_params=reason_params,
        last_activity_at=last_activity_at,
        counts=counts or None,
    )
