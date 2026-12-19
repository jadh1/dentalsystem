"""Event handlers: agenda appointment lifecycle -> pending outbox rows.

Subscribes to `agenda`'s already-published events (never modifies
`agenda` itself — this module only declares `depends: ["agenda"]` and
reacts via the event bus, per ADR 0003).

Per the ADR 0019 audit in `docs/technical/creating-modules.md` §6:

- `appointment.scheduled` / `appointment.cancelled` (the specific status
  event) / `appointment.updated` / `appointment.status_changed` are all
  published WITH `db=` by `agenda/service.py` — every one of them fires
  right after a `db.flush()` of the field(s) it describes, inside the
  publisher's own, not-yet-committed transaction. All four handlers here
  are therefore transactional (`db=` parameter), sharing that session.

  **Corrected, GitHub #70 (DF-69):** this module used to treat
  `appointment.updated` as safe to read own-session, reasoning "the
  appointment row already exists from an earlier, already-committed
  request." That's true for the row's *existence* but not for the
  *specific edit this event describes* — e.g. a professional
  reassignment. An own-session handler opens an independent connection,
  which under READ COMMITTED sees only the previously *committed*
  values, not what the publisher just flushed — so reading
  `professional_id` there raced the publisher's eventual commit and
  could see the OLD professional, deleting that professional's event
  without ever creating the new one's. Transactional dispatch (this
  module reusing the publisher's own session) closes that race: by the
  time `_mark_pending` runs, the flush is already visible on the shared
  connection.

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
    async def on_appointment_updated(data: dict[str, Any], *, db: AsyncSession) -> None:
        """Transactional (ADR 0019), corrected GitHub #70 (DF-69): a plain
        field edit (e.g. a professional reassignment) is flushed but not
        yet committed in the publisher's own transaction when this fires.
        An own-session handler would open an independent connection and,
        under READ COMMITTED, read the PREVIOUS committed `professional_id`
        — reconciling against the professional this appointment no longer
        belongs to. Reusing the publisher's session (same shape as
        `on_appointment_scheduled`/`on_appointment_cancelled` above) sees
        the live, in-transaction value instead. Best-effort via a
        savepoint — a malformed payload or DB hiccup here must not fail
        the publisher's update request."""
        async with db.begin_nested():
            await _mark_pending(data, db=db, event_name="appointment.updated")

    @staticmethod
    async def on_appointment_status_changed(data: dict[str, Any], *, db: AsyncSession) -> None:
        """GitHub #71 (DF-70): a request that submits a new start_time
        and a status change (e.g. confirmation) together takes
        ``update_appointment``'s ``transition()`` branch exclusively —
        ``appointment.updated`` (what this module otherwise relies on for
        a reschedule) is never published for that request, only the
        generic ``appointment.status_changed`` plus the specific status
        event. Without this handler the new start_time silently never
        reached the outbox, leaving the provider showing the old slot.

        Subscribing to the generic event (published on every transition,
        regardless of which other fields also changed) queues
        reconciliation unconditionally rather than trying to detect
        "did a calendar-relevant field actually change" here — the same
        always-safe-to-requeue shape ``on_appointment_updated`` already
        uses. This never risks a duplicate patient-facing message:
        marking a mapping ``pending`` only affects the *external*
        calendar sync outbox, never the ``notifications`` module (which
        does not subscribe to this event at all) — and re-marking an
        already-`pending` row (e.g. a cancellation already handled by
        ``on_appointment_cancelled``) is a no-op, not a second row.
        Cancellation precedence is unaffected: the dispatcher still
        decides create/update/delete from the appointment's live
        ``status`` at dispatch time, never from which event triggered
        the reconciliation.

        Transactional (ADR 0019), corrected GitHub #70 (DF-69) alongside
        ``on_appointment_updated`` above — same same-session-race reasoning
        (e.g. a reassignment bundled with a status transition)."""
        async with db.begin_nested():
            await _mark_pending(data, db=db, event_name="appointment.status_changed")
