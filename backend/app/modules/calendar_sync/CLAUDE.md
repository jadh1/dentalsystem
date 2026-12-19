# calendar_sync module

One-way sync of Dentisflow appointments to a staff member's personal Google
Calendar or Microsoft Outlook. Dentisflow's `agenda` module stays the sole
source of truth; nothing is ever imported back from the external calendar.

**Scaffold status**: backend architecture, data model, migrations, OAuth
routes, provider adapters, and outbox dispatch are fully implemented and
unit/integration tested against **mocked HTTP only**. No test in this
module's suite makes a real network call or claims a verified live OAuth
exchange.

**Correction, 2026-12-07**: the claim that this is "not live-connectable
without real credentials" is now stale for this environment — a live
infrastructure audit confirmed all 7 `GOOGLE_CALENDAR_*`/
`MICROSOFT_CALENDAR_*` env vars are actually set (non-empty) in the running
backend container. What remains open is **E7 alone**: a human completing
the real browser OAuth consent click — not a missing-credentials blocker.
See "External setup" below for what those credentials still require
(redirect URI reachability from wherever the consenting human's browser
runs).

## Public API

Routes mounted at `/api/v1/calendar_sync/`. Every route always acts on the
signed-in staff member's own connection (`ctx.user_id`), never an arbitrary
target — Google/Microsoft accounts are personal.

- `GET    /settings`              — per-provider configured/connection state; `calendar_sync.settings.read`
- `GET    /{provider}/connect`    — 307-redirects to the provider's OAuth consent screen; `calendar_sync.settings.write`
- `GET    /{provider}/callback`   — exchanges `code`, verifies with a live "list calendars" call, persists tokens, 302-redirects to the settings page; `calendar_sync.settings.write`
- `DELETE /{provider}/connection` — disconnects (clears tokens, keeps the row for audit); `calendar_sync.settings.write`

`provider` is `google` or `microsoft`.

## Dependencies

`manifest.depends = ["agenda"]`. The only cross-module reach is reading
`agenda.models.Appointment` (allowed — declared in `depends`) to build the
external event payload and to decide create/update/delete at dispatch
time. Never imports `agenda` services directly for anything agenda itself
could reject — the module never writes to `agenda`'s tables.

## Permissions

`calendar_sync.settings.read`, `calendar_sync.settings.write`. Granted to
**every** role (admin + dentist/hygienist/assistant/receptionist), not just
admin — this is a *personal* integration (each staff member connects their
own calendar), so every staff role can self-serve it. The router enforces
"always my own connection" in code, independent of the role check.

## Events emitted

None.

## Events consumed

| Event | Handler | Contract (ADR 0019) | Effect |
|---|---|---|---|
| `appointment.scheduled` | `events.CalendarSyncHandlers.on_appointment_scheduled` | Transactional (`db=`) | Marks one pending `CalendarEventMapping` per active connection of the assigned professional. |
| `appointment.updated` | `events.CalendarSyncHandlers.on_appointment_updated` | Transactional (`db=`) | Same — a plain field edit, not a new row. |
| `appointment.cancelled` | `events.CalendarSyncHandlers.on_appointment_cancelled` | Transactional (`db=`) | Same — the dispatcher re-reads `Appointment.status` and deletes the external event when it sees `cancelled`. |
| `appointment.status_changed` | `events.CalendarSyncHandlers.on_appointment_status_changed` | Transactional (`db=`) | **Added 2026-12-19 (GitHub #71, DF-70)** — see below; same mark-pending effect as `appointment.updated`. |

**Correction, 2026-12-19 (GitHub #70, DF-69):** `appointment.updated`/`appointment.status_changed`
were originally own-session, reasoned as safe because "the appointment row already exists from an
earlier, already-committed request." True for the row's existence, not for the specific edit the
event describes (e.g. a professional reassignment) — `agenda.update_appointment`/`transition`
flush that change into their own session but do not commit before publishing, so an own-session
handler opened an independent connection and, under READ COMMITTED, read the PREVIOUS committed
`professional_id`: it could delete the old professional's event without ever creating the new
one's. Both handlers and both `agenda/service.py` publish call sites are now transactional,
reusing the publisher's own session — see `events.py`'s module docstring and
`test_reassignment_queues_the_new_professional_before_any_commit` in
`tests/modules/calendar_sync/test_events.py`.

**Correction, 2026-12-19 (GitHub #71, DF-70):** this module now DOES subscribe to
`appointment.status_changed` — the line below describing it as deliberately skipped was wrong in
one specific case: a request that submits a new `start_time` *and* a status change together (e.g.
a reschedule bundled with confirmation) makes `update_appointment` take the `transition()` branch
*exclusively*, so `appointment.updated` (the event this module otherwise relies on for a
reschedule) is never published for that request at all — only the generic `status_changed` event,
which always carries the fresh `start_time`. Subscribing unconditionally (not trying to detect
"did a calendar-relevant field actually change") is the same always-safe-to-requeue shape
`on_appointment_updated` already uses, and carries no duplicate-notification risk: marking a
mapping `pending` only affects the *external* calendar outbox, never `notifications` (which
doesn't subscribe to this event), and re-marking an already-`pending` row (e.g. one a concurrent
cancellation already touched) is a no-op, not a second row. Cancellation precedence is unaffected
— the dispatcher still decides create/update/delete from the appointment's *live* `status` at
dispatch time, never from which event triggered the reconciliation.

`appointment.cabinet_changed` stays deliberately unsubscribed (an internal scheduling detail with no
useful external-calendar projection in v1).

## Lifecycle

- `installable=True`, `auto_install=False`, `removable=True`.
- Own Alembic branch `calendar_sync` (`calsync_0001`).
- `get_scheduled_jobs()` registers `calendar_sync_dispatch_outbox` (every
  30s) — drains pending/failed `CalendarEventMapping` rows.
  **Corrected, GitHub #73 (DF-72):** this no longer claims a whole batch
  under one `FOR UPDATE SKIP LOCKED` SELECT held across per-row commits —
  that shape (still used by `integrations.gateway.WebhookGateway
  .dispatch_outbox` / `whatsapp_kapso.service.KapsoService
  .process_staged_events`, not touched by this fix) let a commit on row 1
  release the lock on every other row in the same batch before this
  worker's own loop reached them, so a second concurrent dispatch tick
  could grab — and a crashed/slow worker's own loop could then still
  blindly re-dispatch — a row with no actual lock protecting it.
  `dispatch_pending` now only lists unlocked candidate ids, then
  `_claim_and_dispatch_one` re-claims (`FOR UPDATE SKIP LOCKED`,
  re-checking eligibility) each one fresh, immediately before dispatching
  and committing it — see that method's own docstring.

## Data model

- `CalendarConnection` — one staff member's OAuth connection, scoped
  `(clinic_id, user_id, provider)` unique (mirrors
  `schedules.ProfessionalWeeklySchedule`'s `(clinic_id, user_id)`
  precedent, extended with `provider` since one person can connect both).
  Tokens Fernet-encrypted via `app.core.email.encryption`.
- `CalendarEventMapping` — outbox queue row **and** audit record for
  syncing one `(appointment_id, connection_id)` pair (same double-duty
  split as `integrations.WebhookDelivery`/`notifications.
  CommunicationMessage` — chosen over a separate outbox table because
  there is exactly one row to track per pair, never a one-to-many
  fan-out).

## Provider adapters

`adapters/base.py` declares `CalendarProviderAdapter` (ABC):
`build_authorization_url`, `exchange_code`, `refresh_access_token`,
`list_calendars`, `create_event`, `update_event`, `delete_event`. Pure
wire — plain strings/dataclasses in and out, no DB, no model imports (what
makes them unit-testable against mocked HTTP with no real network call).

- `adapters/google.py` — Google Calendar API v3
  (`oauth2.googleapis.com/token`, `www.googleapis.com/calendar/v3/...`).
- `adapters/outlook.py` — Microsoft Graph, **delegated/user** permissions
  (`/me/...`, not `/users/{id}/...` — a connection is one person's own
  mailbox, not an app-wide grant over every mailbox in the tenant).
  `login.microsoftonline.com/{tenant}/oauth2/v2.0/...`,
  `graph.microsoft.com/v1.0/me/...`.

## Honest status

`CalendarConnection.status` is one of `connected` / `error` /
`disconnected` (no `not_configured` row is ever written — that state is a
projection the `/settings` endpoint computes from whether the instance has
`GOOGLE_CALENDAR_CLIENT_ID`/`MICROSOFT_CALENDAR_CLIENT_ID` set, independent
of any row). `connected` is set **only** after the OAuth code exchange
*and* a live `list_calendars` call both succeed at connect time — mirrors
the `KapsoSettingsPage`/`TelephonySettingsPage` "only show connected after
a real provider call succeeded" pattern. A dispatch failure flips an
already-connected row to `error` with `last_error`; a later successful
dispatch flips it back.

## External setup (required before this can go live)

Nothing above is fabricated, but none of it can complete a real OAuth
round trip without credentials only a human with console access can
create:

**Google Cloud Console**
1. Create (or pick) a project, enable the **Google Calendar API**.
2. Configure the **OAuth consent screen** (External or Internal).
3. Create an **OAuth 2.0 Client ID** (type: Web application).
4. Add an **Authorized redirect URI** that exactly matches
   `GOOGLE_CALENDAR_REDIRECT_URI` (e.g.
   `https://<instance>/api/v1/calendar_sync/google/callback`).
5. Set `GOOGLE_CALENDAR_CLIENT_ID` / `GOOGLE_CALENDAR_CLIENT_SECRET` /
   `GOOGLE_CALENDAR_REDIRECT_URI` in the backend's environment.

**Microsoft Entra admin center**
1. **App registrations → New registration.** Supported account types:
   pick per the desired `MICROSOFT_CALENDAR_TENANT` (`common` = any
   Microsoft or work/school account).
2. Add a **Redirect URI** (platform: Web) matching
   `MICROSOFT_CALENDAR_REDIRECT_URI` exactly.
3. **Certificates & secrets → New client secret.**
4. **API permissions → Add a permission → Microsoft Graph → Delegated
   permissions**: `Calendars.ReadWrite`, `offline_access`. Grant admin
   consent if the tenant requires it.
5. Set `MICROSOFT_CALENDAR_CLIENT_ID` / `MICROSOFT_CALENDAR_CLIENT_SECRET`
   / `MICROSOFT_CALENDAR_TENANT` / `MICROSOFT_CALENDAR_REDIRECT_URI`.

Until both are done, the settings page shows "Not configured" for that
provider and its Connect button stays disabled — no other Dentisflow
feature is affected either way.

## Gotchas

- **Google only returns a refresh token on the user's first-ever consent**
  for a given client (`access_type=offline&prompt=consent` forces it on
  reconnect too). A later token response omitting it means "keep the
  stored one" — `service.complete_connect` handles this explicitly; a
  brand-new connection that still ends up with no refresh token at all is
  marked `error`, not silently `connected` (it would break the first time
  the access token expires).
- **Microsoft's v2 token endpoint rotates the refresh token on every
  refresh.** Always store whatever comes back.
- A cancelled appointment's mapping ends in `skipped`, not `synced` —
  there is nothing left to keep in sync once the external event is
  deleted.
- **Reconnecting a disconnected (or errored) connection reopens every one
  of its existing mappings to `pending` (GitHub #107, DF-106).**
  `complete_connect` captures whether the connection was already
  `connected` *before* any mutation; on a transition into `connected`
  from anything else, it bulk-updates every `CalendarEventMapping` for
  that connection that isn't already `pending`/`failed` back to
  `pending` (reset `attempts`/`last_error`), in the same transaction as
  the reconnect itself. Needed because `mark_pending_for_appointment`
  deliberately excludes a `disconnected` connection from the set it
  reopens — so an appointment cancelled or reassigned while this account
  was offline left its mapping frozen (`synced`/`skipped`) with nothing
  to re-evaluate it until some *unrelated* future edit on the same
  appointment happened to touch it. This reconciliation step is DB-only
  (no network call, same contract as `mark_pending_for_appointment`
  itself) — the next scheduled dispatch tick does the actual provider
  calls against each mapping's now-current, live appointment state.
- See `docs/adr/0045-calendar-sync-one-way.md` for why two-way sync is out
  of scope, and what it would require.

## Standing deferral, privacy configurability precedence (2026-12-08)

**Partially superseded, 2026-12-19 (GitHub #28, DF-27):** the event title is no longer ever the
treatment type — `_event_data` always emits a generic `"<product> appointment"` summary, with no
toggle. Full calendar privacy *configurability* (patient-name toggle, clinic name/location,
org-level default, per-professional preference, configurable description, privacy-settings UI) is
still confirmed **not implemented at all** — see `DENTISFLOW_MASTER_SYSTEM_RECONCILIATION_REPORT.md`
§Q.55/§Q.56. Addable through the single existing `_event_data` chokepoint (`service.py:522-535`)
without touching the sync engine or provider adapters. **Precedence rule, added §Q.56**: when
built, organization/clinic-level privacy policy must take precedence over individual professional
preference — a clinic admin can mandate a privacy mode that a staff member's own per-connection
preference cannot override. Stage C, not authorized to build.

## Standing deferral (2026-12-07)

The mandatory calendar expansion — Lebanese (or any country's) holiday retrieval, a centralized
auto-refreshing holiday registry, local caching + manual correction, and holiday-aware
organization/location closures — is confirmed mandatory core scope (Stage C) but **not yet
authorized to build**. See `DENTISFLOW_MASTER_SYSTEM_RECONCILIATION_REPORT.md` §Q.39/§Q.45 before
starting any of it. The existing sync engine (dual simultaneous Google+Microsoft connections,
reassignment, duplicate-event prevention, reminder retraction on reschedule/cancel) was
investigated for defects and found solid — nothing about it needs revisiting as part of this
deferral.

## Related ADRs

- `docs/adr/0045-calendar-sync-one-way.md`

## CHANGELOG

See `./CHANGELOG.md`.
