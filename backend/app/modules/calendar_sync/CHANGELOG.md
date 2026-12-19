# Changelog — calendar_sync module

## Unreleased

- fix(GitHub #28, DF-27): event titles no longer carry `appointment.treatment_type` —
  `_event_data` always uses a generic `"<product> appointment"` summary. A calendar title is
  commonly surfaced separately from the description (shared calendars, notification previews,
  synced devices), so the procedure must never land there. A configurable privacy mode (patient
  name, clinic name/location, per-professional/org precedence) stays a deferred Stage C feature
  (see this module's own CLAUDE.md) — this is the minimal, always-generic fix the issue's own
  acceptance criteria asked for.
- feat: B24 unified cross-channel integration health view —
  `get_integration_health` owns the `calendar` entry: a per-clinic
  roll-up of `CalendarConnection.status` across every connected staff
  member (there is no single clinic-wide settings row for this
  module), plus the most recent `last_synced_at`.
- feat: initial scaffold. One-way sync (Dentisflow → external only) of
  appointments to a staff member's personal Google Calendar or Microsoft
  Outlook (delegated Graph permissions). `CalendarConnection` (OAuth
  tokens, Fernet-encrypted) scoped `(clinic_id, user_id, provider)`;
  `CalendarEventMapping` as outbox queue + audit record. Alembic branch
  `calendar_sync` (`calsync_0001`).
- feat: `GoogleCalendarAdapter` (Calendar API v3) and
  `OutlookCalendarAdapter` (Microsoft Graph, `/me/...`) implementing a
  shared `CalendarProviderAdapter` contract — OAuth code exchange, token
  refresh, list calendars, create/update/delete event. Pure wire, no DB —
  unit tested against mocked HTTP only, no real network call.
- feat: OAuth connect/callback routes (`GET /{provider}/connect`,
  `GET /{provider}/callback`), a signed short-lived `state` JWT for CSRF
  protection, and a `DELETE /{provider}/connection` disconnect endpoint.
- feat: subscribes to `agenda`'s `appointment.scheduled` / `.updated` /
  `.cancelled` events (never modifies `agenda`) to mark pending outbox
  rows; a scheduled job (`calendar_sync_dispatch_outbox`, every 30s)
  drains them with `FOR UPDATE SKIP LOCKED` batching, mirroring
  `integrations.gateway.WebhookGateway.dispatch_outbox`.
- feat: settings page (Settings → Integrations → Calendar sync) with
  honest Not configured / Connect / Connected / Error / Disconnect
  states. i18n: en/ar/fr.
- feat: RBAC `calendar_sync.settings.read`/`.write`, granted to every
  staff role (personal integration — not admin-only); the router enforces
  "always my own connection" independent of the role grant.
- docs: `docs/adr/0045-calendar-sync-one-way.md` records the one-way
  scope decision and what two-way sync would require.
- **Known limitation (by design, v1)**: nothing is ever read back from
  the external calendar. A manual edit or deletion made directly in
  Google Calendar/Outlook is invisible to Dentisflow until the next
  Dentisflow-side change re-syncs that appointment.
- **Not yet live**: this scaffold has no real `GOOGLE_CALENDAR_*`/
  `MICROSOFT_CALENDAR_*` OAuth client credentials configured anywhere —
  see the module CLAUDE.md "External setup" for the exact Google Cloud
  Console / Microsoft Entra steps an operator must complete first.
