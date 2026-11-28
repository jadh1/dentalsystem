# 0045 — calendar_sync syncs one-way, Dentisflow → external, in v1

- **Status:** accepted
- **Date:** 2026-11-24
- **Deciders:** Dentisflow Core Team
- **Tags:** modules, calendar_sync, agenda, architecture

## Context

The `calendar_sync` module projects a staff member's Dentisflow
appointments onto their personal Google Calendar or Microsoft Outlook
calendar. `agenda` is Dentisflow's own scheduling system and the
authoritative record of every appointment — it validates slot overlap,
cabinet assignment, status transitions, and every other scheduling rule
in this codebase depends on that authority holding. A calendar sync
feature could, in principle, go either direction: push Dentisflow's
appointments outward, or also pull external changes back in (full
two-way sync).

This module ships **outward only**: when an appointment is scheduled,
updated, or cancelled in Dentisflow, the change is projected onto the
connected external calendar. Nothing is ever read back from Google or
Microsoft into Dentisflow.

## Decision

`calendar_sync` is one-way, Dentisflow → external calendar, for v1. There
is no polling, no webhook subscription to provider calendar changes, and
no code path that writes to `agenda.Appointment` from this module at all.

## Consequences

### Good

- `agenda` remains the single source of truth for every appointment,
  with no new path that could let an external change bypass its
  scheduling validation (slot overlap, cabinet rules, status machine).
- No conflict-resolution logic is needed: there is never a case where
  Dentisflow's and the external calendar's view of an appointment can
  legitimately disagree about which one wins — Dentisflow always wins,
  by construction.
- The provider adapters and outbox dispatcher stay simple: one direction
  of data flow, no incremental-sync tokens, no webhook signature
  verification for inbound provider pushes, no idempotency problem for
  external-origin events.
- `calendar_sync` depends only on `agenda` (declared in `manifest.
  depends`) and never needs `agenda` to depend back on it — the module
  boundary stays a clean one-way arrow, matching the event-bus-over-
  direct-imports posture (ADR 0003).

### Bad / accepted trade-offs

- A change made directly in the external calendar (the user drags the
  event to a new time in Google Calendar, or deletes it there) is
  invisible to Dentisflow. The next Dentisflow-side change to that
  appointment will overwrite whatever the user did externally the next
  time the dispatcher runs.
- Staff who expect "the two calendars stay in sync" in the colloquial,
  bidirectional sense will be surprised the first time they edit the
  external copy. This must be stated plainly in the settings page copy
  and the user manual (both done, see
  `docs/user-manual/{en,es}/calendar_sync/index.md`).
- A deleted-on-the-provider-side event is not detected until the next
  dispatch attempt tries to `update_event`/`delete_event` against it and
  gets a 404/410 — handled (treated as success, matching the "already
  gone" outcome we wanted), but there is no proactive reconciliation.

## Alternatives considered

- **Full two-way sync** — rejected for v1. Would require: an incremental
  sync mechanism per provider (Google's `syncToken`, Graph's delta
  queries), a webhook/push-notification subscription per connection
  (Google Calendar push notifications, Graph change notifications) with
  its own renewal lifecycle, a conflict-resolution policy for
  concurrent edits on both sides, and — the hardest part — a decision
  about whether an externally-created event is allowed to create a new
  Dentisflow appointment (and if so, through which validation path,
  given `agenda`'s scheduling rules were never designed to be invoked
  from a provider webhook). None of this exists today; building it
  would roughly double the module's surface area for a use case
  (external-initiated changes) this version does not claim to support.
- **Read-only import (external → Dentisflow, no push)** — rejected as
  solving the wrong problem: the ask here is "put my Dentisflow
  appointments on my phone's calendar app", not "let me schedule
  Dentisflow appointments from Google Calendar".

## How to verify the rule still holds

- `grep -rn "agenda" backend/app/modules/calendar_sync/` should show only
  the `manifest.depends` declaration, the event-bus subscriptions in
  `events.py`, and the read-only `db.get(Appointment, ...)` call in
  `service.py` — no write to any `agenda` table.
- No scheduled job or route in `calendar_sync` calls `list_calendars`'s
  sibling "list events" endpoint on either provider, and no webhook
  route exists for inbound provider push notifications.
- `backend/tests/modules/calendar_sync/` has no test asserting an
  `agenda.Appointment` row changes as a result of anything this module
  does.

## Future work (if two-way sync is ever approved)

- Per-connection incremental sync state (`sync_token`/delta link) and a
  renewal job for provider push-notification subscriptions.
- An explicit decision (its own ADR) on whether an externally-created
  event is allowed to create a Dentisflow appointment, and if so, which
  `agenda` service method it goes through — never a direct table write.
- A conflict-resolution policy (likely "Dentisflow wins" by default, with
  an explicit override surface) and a visible way for a user to see a
  detected conflict instead of it resolving silently.

## References

- `backend/app/modules/calendar_sync/events.py`
- `backend/app/modules/calendar_sync/service.py`
- `docs/adr/0003-event-bus-over-direct-imports.md`
- `docs/technical/calendar_sync/overview.md`
