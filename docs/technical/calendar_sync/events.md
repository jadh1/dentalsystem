---
module: calendar_sync
last_verified_commit: d22eff27
---

# calendar_sync — events

Per-module slice of [`docs/events-catalog.md`](../../events-catalog.md)
(auto-generated). Update both files when adding or removing events.

## Published

_This module does not publish any events._

## Subscribed

| Event | Handler | ADR 0019 contract | Effect |
|-------|---------|--------------------|--------|
| `appointment.scheduled` | `calendar_sync.events.CalendarSyncHandlers.on_appointment_scheduled` | Transactional (`db=`) — the appointment row is new in the publisher's own transaction | Marks one pending `CalendarEventMapping` per active connection of the assigned professional. DB-only, no network I/O. |
| `appointment.updated` | `calendar_sync.events.CalendarSyncHandlers.on_appointment_updated` | Own-session — published without `db=`; the appointment row already exists from an earlier, already-committed request | Same effect as above. |
| `appointment.cancelled` | `calendar_sync.events.CalendarSyncHandlers.on_appointment_cancelled` | Transactional (`db=`) — the specific status-transition event | Same effect; the scheduled dispatcher re-reads `Appointment.status` and deletes the external event once it sees `cancelled`. |
| `appointment.status_changed` | `calendar_sync.events.CalendarSyncHandlers.on_appointment_status_changed` | Own-session — published without `db=` | Added 2026-12-19 (GitHub #71, DF-70): a reschedule submitted together with a status change (e.g. confirmation) only ever publishes this generic event, never `appointment.updated` — same mark-pending effect as above. |

Deliberately not subscribed: `appointment.cabinet_changed` (no useful
external-calendar projection in v1 — see the module `CLAUDE.md` Gotchas).

## Adding a new event

1. Add the constant to `backend/app/core/events/types.py` (`EventType`) —
   only if `agenda` doesn't already publish it.
2. Add a handler to `calendar_sync/events.py`, choosing transactional vs.
   own-session per whether the publisher passes `db=` (see
   `docs/technical/creating-modules.md` §6).
3. Register it in `CalendarSyncModule.get_event_handlers()`.
4. Add the row to the table above.
5. Run `python backend/scripts/generate_catalogs.py` to refresh the
   global catalog.
