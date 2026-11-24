"""Event handlers: agenda appointment lifecycle -> pending outbox rows.

Subscribes to `agenda`'s already-published events (never modifies
`agenda` itself — this module only declares `depends: ["agenda"]` and
reacts via the event bus, per ADR 0003).

Per the ADR 0019 audit in `docs/technical/creating-modules.md` §6:

- `appointment.scheduled` / `appointment.cancelled` (the specific status
  event) are published WITH `db=` by `agenda/service.py` — the appointment
  row this module's `CalendarEventMapping.appointment_id` FK points at is
  brand-new (scheduled) or was just re-flushed (cancelled) in the
  publisher's own, not-yet-committed transaction. An own-session handler
  could not even see that row from a second connection, so these two MUST
  be transactional.
- `appointment.updated` is published WITHOUT `db=` by `agenda/service.py`
  (a plain field edit, not a status transition) — the appointment row it
  points at already exists from an earlier, already-committed request, so
  an own-session handler is fine and is what's used here.

One-way, outbound-only sync (ADR 0045): these handlers only ever mark a
mapping row `pending`. They never read from the external calendar.

``professional_id`` is deliberately read from the live ``Appointment`` row
here, never trusted from the event payload: ``agenda/service.py`` only
puts it on the ``appointment.scheduled`` and specific-status-transition
payloads (``appointment.cancelled`` included) — the generic
``appointment.updated`` payload (a pure reschedule) carries only
``appointment_id``/``clinic_id``/``patient_id``. Requiring it from
``data`` would make this handler silently no-op on every reschedule
(caught by the broad except below, logged, nothing synced) — the same
class of bug the `notifications` module's reminder fix had to work around
for the same event.
"""

from __future__ import annotations

import logging
from typing import Any
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import async_session_maker
from app.modules.agenda.models import Appointment

from .service import CalendarSyncService

logger = logging.getLogger(__name__)


async def _mark_pending(data: dict[str, Any], *, db: AsyncSession, event_name: str) -> None:
    try:
        clinic_id = UUID(data["clinic_id"])
        appointment_id = UUID(data["appointment_id"])
    except (KeyError, ValueError, TypeError) as exc:
        logger.error("calendar_sync: malformed %s payload: %s", event_name, exc)
        return

    professional_id = (
        await db.execute(
            select(Appointment.professional_id).where(
                Appointment.id == appointment_id, Appointment.clinic_id == clinic_id
            )
        )
    ).scalar_one_or_none()
    if professional_id is None:
        logger.error(
            "calendar_sync: %s for unknown/foreign appointment %s", event_name, appointment_id
        )
        return

    await CalendarSyncService.mark_pending_for_appointment(
        db, clinic_id=clinic_id, professional_id=professional_id, appointment_id=appointment_id
    )


class CalendarSyncHandlers:
    """Event handlers registered via ``get_event_handlers()``."""

    @staticmethod
    async def on_appointment_scheduled(data: dict[str, Any], *, db: AsyncSession) -> None:
        """Transactional (ADR 0019): the appointment row is new in the
        publisher's own transaction. Best-effort — wrapped in a savepoint
        so a malformed payload or a DB hiccup here never fails the
        publisher's booking request."""
        async with db.begin_nested():
            await _mark_pending(data, db=db, event_name="appointment.scheduled")

    @staticmethod
    async def on_appointment_cancelled(data: dict[str, Any], *, db: AsyncSession) -> None:
        """Transactional, same reasoning as scheduled — this is the specific
        status-transition event, published with `db=` alongside the
        generic `appointment.status_changed`. Marking the mapping
        `pending` here is enough: the dispatcher re-reads the appointment's
        current `status` from the DB and deletes the external event when
        it sees `cancelled`."""
        async with db.begin_nested():
            await _mark_pending(data, db=db, event_name="appointment.cancelled")

    @staticmethod
    async def on_appointment_updated(data: dict[str, Any]) -> None:
        """Own-session (ADR 0019): a plain field edit, not a status
        transition — the appointment row already exists from an earlier,
        already-committed request. A tick-level failure here is logged and
        swallowed (own-session contract), never propagated."""
        try:
            async with async_session_maker() as db:
                await _mark_pending(data, db=db, event_name="appointment.updated")
                await db.commit()
        except Exception as exc:  # noqa: BLE001 — own-session handler, never raise
            logger.error(
                "calendar_sync: appointment.updated handler failed: %s", exc, exc_info=True
            )
