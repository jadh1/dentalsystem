"""Integration-health contributor for calendar_sync (B24).

Owns the ``calendar`` entry. Unlike email/WhatsApp/SMS there is no
single per-clinic settings row — connections are per staff member, one
row per ``(clinic, user, provider)`` — so health here means "how many
of this clinic's staff connections are live," not one yes/no flag.
``verified`` has no equivalent concept and stays ``None``.
"""

from __future__ import annotations

from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.integrations.types import IntegrationHealthStatus

from .models import CalendarConnection


async def calendar_integration_health(db: AsyncSession, clinic_id: UUID) -> IntegrationHealthStatus:
    rows = (
        await db.execute(
            select(CalendarConnection.status, func.count())
            .where(CalendarConnection.clinic_id == clinic_id)
            .group_by(CalendarConnection.status)
        )
    ).all()
    counts = {status: count for status, count in rows}
    connected = counts.get("connected", 0)
    total = sum(counts.values())

    last_synced_at = await db.scalar(
        select(func.max(CalendarConnection.last_synced_at)).where(
            CalendarConnection.clinic_id == clinic_id
        )
    )

    if total == 0:
        state = "not_configured"
        detail = "No staff member has connected a calendar yet."
    elif connected == 0:
        state = "error"
        detail = f"{total} connection(s) configured, none currently connected."
    elif counts.get("error", 0) > 0:
        state = "degraded"
        detail = f"{connected} connected, {counts['error']} in an error state."
    else:
        state = "ok"
        detail = f"{connected} staff calendar connection(s) active."

    return IntegrationHealthStatus(
        channel="calendar",
        display_name="Calendar sync",
        state=state,
        configured=total > 0,
        verified=None,
        detail=detail,
        last_activity_at=last_synced_at,
        counts=counts or None,
    )
