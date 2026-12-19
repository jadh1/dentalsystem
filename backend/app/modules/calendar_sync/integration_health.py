"""Integration-health contributor for calendar_sync (B24).

Owns the ``calendar`` entry. Unlike email/WhatsApp/SMS there is no
single per-clinic settings row — connections are per staff member, one
row per ``(clinic, user, provider)`` — so health here means "how many
of this clinic's staff connections are live," not one yes/no flag.
``verified`` has no equivalent concept and stays ``None``.

GitHub #110 (DF-109): grouping ``CalendarConnection.status`` alone used
to mean a connected account with every appointment write failing (a
provider rejecting the payload, rate limits, retries exhausted — none of
which raise ``CalendarAuthError``, the only case that flips
``connection.status`` to ``error``) still reported "ok". Now also rolls
up ``CalendarEventMapping.sync_status`` for connected accounts: a
currently-failing-but-still-retrying sync degrades the card, and one
that has exhausted its retry budget (``attempts >= max_attempts`` — the
same budget ``dispatch_pending`` itself stops retrying past) reports
"error". ``last_activity_at`` already meant "last successful appointment
write" (``CalendarConnection.last_synced_at``, stamped only by
``_dispatch_one``'s own success path) — it no longer gets silently
refreshed by a plain reconnect, now that ``complete_connect`` stamps the
separate ``last_connected_at`` for that instead.
"""

from __future__ import annotations

from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.integrations.types import IntegrationHealthStatus

from .models import CalendarConnection, CalendarEventMapping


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

    failed_mappings = (
        await db.scalar(
            select(func.count())
            .select_from(CalendarEventMapping)
            .join(CalendarConnection, CalendarEventMapping.connection_id == CalendarConnection.id)
            .where(
                CalendarConnection.clinic_id == clinic_id,
                CalendarConnection.status == "connected",
                CalendarEventMapping.sync_status == "failed",
            )
        )
        or 0
    )
    exhausted_mappings = (
        await db.scalar(
            select(func.count())
            .select_from(CalendarEventMapping)
            .join(CalendarConnection, CalendarEventMapping.connection_id == CalendarConnection.id)
            .where(
                CalendarConnection.clinic_id == clinic_id,
                CalendarConnection.status == "connected",
                CalendarEventMapping.sync_status == "failed",
                CalendarEventMapping.attempts >= CalendarEventMapping.max_attempts,
            )
        )
        or 0
    )

    reason_params: dict[str, str | int] | None = None
    if total == 0:
        state = "not_configured"
        reason_code = "calendar.not_configured"
        detail = "No staff member has connected a calendar yet."
    elif connected == 0:
        state = "error"
        reason_code = "calendar.error_none_connected"
        reason_params = {"total": total}
        detail = f"{total} connection(s) configured, none currently connected."
    elif counts.get("error", 0) > 0:
        state = "degraded"
        reason_code = "calendar.degraded_some_errored"
        reason_params = {"connected": connected, "errored": counts["error"]}
        detail = f"{connected} connected, {counts['error']} in an error state."
    elif exhausted_mappings > 0:
        state = "error"
        reason_code = "calendar.error_sync_retries_exhausted"
        reason_params = {"connected": connected, "exhausted": exhausted_mappings}
        detail = (
            f"{exhausted_mappings} appointment sync(s) failed and exhausted retries "
            "on an otherwise-connected account."
        )
    elif failed_mappings > 0:
        state = "degraded"
        reason_code = "calendar.degraded_sync_failures"
        reason_params = {"connected": connected, "failed": failed_mappings}
        detail = f"{failed_mappings} appointment sync(s) currently failing, still retrying."
    else:
        state = "ok"
        reason_code = "calendar.ok"
        reason_params = {"connected": connected}
        detail = f"{connected} staff calendar connection(s) active."

    return IntegrationHealthStatus(
        channel="calendar",
        display_name="Calendar sync",
        state=state,
        configured=total > 0,
        verified=None,
        detail=detail,
        reason_code=reason_code,
        reason_params=reason_params,
        last_activity_at=last_synced_at,
        counts=counts or None,
    )
