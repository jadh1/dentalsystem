---
module: calendar_sync
last_verified_commit: d22eff27
---

# calendar_sync — overview

One-way sync of Dentisflow appointments to a staff member's **personal**
Google Calendar or Microsoft Outlook calendar. Dentisflow's own `agenda`
module stays the sole source of truth for appointments — nothing is ever
read back from the external calendar. See
[`docs/adr/0045-calendar-sync-one-way.md`](../../adr/0045-calendar-sync-one-way.md)
for the scope decision.

**Scaffold status**: the backend architecture below — models, migration,
provider adapters, OAuth routes, outbox dispatch — is fully implemented
and covered by unit/integration tests that mock every HTTP call. It is
**not** live-connectable without real OAuth client credentials from
Google Cloud Console and Microsoft Entra, which only an operator with
console access can provision (see the module's `CLAUDE.md` "External
setup"). No test in this suite performs a real network call or claims a
verified live OAuth exchange.

## What it is

Each staff member can connect their own Google Calendar and/or Outlook
account. Once connected, Dentisflow projects their appointment lifecycle
(create, reschedule, cancel) onto one calendar on that account. The
connection is personal, not clinic-shared — two dentists in the same
clinic each connect their own account independently.

### Admin/staff surface (JWT + RBAC)

- `GET /api/v1/calendar_sync/settings` — this clinic/user's per-provider state.
- `GET /api/v1/calendar_sync/{provider}/connect` — redirects to the provider's OAuth consent screen.
- `GET /api/v1/calendar_sync/{provider}/callback` — OAuth redirect target; exchanges the code, verifies with a live "list calendars" call, persists tokens.
- `DELETE /api/v1/calendar_sync/{provider}/connection` — disconnect.

`provider` is `google` or `microsoft`. Every route acts on the signed-in
user's own connection only.

## Data model

`calendar_connections` — one staff member's OAuth connection, unique on
`(clinic_id, user_id, provider)` (mirrors `schedules.
ProfessionalWeeklySchedule`'s `(clinic_id, user_id)` precedent, extended
with `provider` because the same person can connect both Google and
Outlook). Tokens Fernet-encrypted via `app.core.email.encryption`.
`status` is `connected` / `error` / `disconnected` — `connected` only
after a live provider call has actually succeeded.

`calendar_event_mappings` — outbox queue row **and** audit record for
syncing one `(appointment_id, connection_id)` pair. Same double-duty split
as `integrations.WebhookDelivery`/`notifications.CommunicationMessage`
(chosen over a dedicated outbox table — there is exactly one row per
pair, never a one-to-many fan-out needing its own queue identity).

Migration: `calsync_0001` (initial schema, own Alembic branch
`calendar_sync`).

## Provider adapters

`CalendarProviderAdapter` (ABC, `adapters/base.py`): OAuth
(`build_authorization_url`, `exchange_code`, `refresh_access_token`) +
calendar (`list_calendars`, `create_event`, `update_event`,
`delete_event`). Pure wire — plain strings/dataclasses, no DB, no model
imports.

- `GoogleCalendarAdapter` — Google Calendar API v3
  (`oauth2.googleapis.com/token`,
  `www.googleapis.com/calendar/v3/calendars/{id}/events`).
- `OutlookCalendarAdapter` — Microsoft Graph, delegated/user permissions
  (`/me/...`, never `/users/{id}/...` — a connection represents one
  person's own mailbox, not an app-wide grant).
  `login.microsoftonline.com/{tenant}/oauth2/v2.0/...`,
  `graph.microsoft.com/v1.0/me/...`.

Both are unit-tested against mocked HTTP (monkeypatched request
functions, matching this repo's existing convention in
`whatsapp_kapso`/`integrations` — no `respx` dependency exists in this
codebase) plus a direct `httpx.MockTransport` test per adapter asserting
the exact request shape (method, URL, headers, JSON body) with no real
transport involved.

## Sync flow

1. `agenda` publishes `appointment.scheduled` / `.updated` / `.cancelled`
   (unchanged — `calendar_sync` only subscribes, never modifies `agenda`).
2. `events.CalendarSyncHandlers` marks one pending `CalendarEventMapping`
   per active connection belonging to the appointment's assigned
   professional. DB-only, no network I/O.
3. The scheduled job `calendar_sync_dispatch_outbox` (every 30s) claims a
   batch of pending/failed rows with `FOR UPDATE SKIP LOCKED`, re-reads
   the live `Appointment` row, and calls the right adapter method:
   - no `external_event_id` yet, appointment not cancelled → `create_event`
   - `external_event_id` set, appointment not cancelled → `update_event`
   - appointment cancelled → `delete_event` (if an external event exists), mapping ends `skipped`
4. A token past `token_expires_at` is refreshed first via
   `refresh_access_token`. A refresh or provider-call failure marks the
   connection `error` with `last_error`; the next successful dispatch
   flips it back to `connected`.

## External setup required before this can go live

See the module `CLAUDE.md` "External setup" section for the exact Google
Cloud Console / Microsoft Entra admin center steps (OAuth consent screen,
client ID/secret, redirect URI, API permissions). Until both providers
are configured via `GOOGLE_CALENDAR_*`/`MICROSOFT_CALENDAR_*` env vars,
the settings page reports "Not configured" and the Connect button stays
disabled, with no effect on any other Dentisflow feature.
