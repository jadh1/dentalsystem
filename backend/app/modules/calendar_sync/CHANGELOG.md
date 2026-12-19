# Changelog — calendar_sync module

## Unreleased

- fix(GitHub #110, DF-109 · logic-defect resolution program, Phase P6): `calendar_integration_health`
  grouped only `CalendarConnection.status`, so a connected account with every appointment write
  failing (a provider rejecting the payload, rate limits, retries exhausted — none of which raise
  `CalendarAuthError`, the only case that flips `connection.status` to `error`) still reported
  "ok". Now also rolls up `CalendarEventMapping.sync_status` for connected accounts: a
  still-retrying failure degrades the card (`calendar.degraded_sync_failures`), one that has
  exhausted its retry budget (`attempts >= max_attempts`, the same budget `dispatch_pending`
  itself stops retrying past) reports `calendar.error_sync_retries_exhausted`. Separately,
  `last_activity_at` used to conflate "last successful appointment write" with "last successful
  OAuth reconnect" — `complete_connect`'s own connect-success path stamped the identical
  `last_synced_at` column `_dispatch_one` stamps on a real appointment write, so a staff member
  simply reconnecting (zero appointments synced since) made the card look like recent sync
  activity. New `CalendarConnection.last_connected_at` (migration `calsync_0003`, additive/
  nullable) now carries the OAuth-success timestamp instead, leaving `last_synced_at` exclusively
  for `_dispatch_one`'s own success. New tests:
  `tests/modules/calendar_sync/test_integration_health_sync_outcomes.py` (4 tests, confirmed red
  against the pre-fix code).

- fix(GitHub #27, DF-26 · logic-defect resolution program, Phase P4): `_dispatch_one`'s
  cancellation/reassignment branch deleted the external event via
  `connection.external_calendar_id` — the connection's CURRENT active calendar selection —
  instead of `mapping.synced_calendar_id`, the calendar the event was actually created on
  (already the correct pattern in the calendar-selection-change branch just below, added for
  GitHub #106). If the connection's selected calendar changed after the event was created, a
  later cancellation or reassignment asked the NEW calendar to delete an id that only ever
  existed on the OLD one — the provider call fails or silently no-ops, and the real stale event
  stays visible on the original calendar. Fixed by reading `mapping.synced_calendar_id` instead,
  matching the already-correct sibling branch. New regression:
  `test_cancellation_deletes_from_the_calendar_the_event_actually_lives_on` (confirmed to fail
  against the pre-fix code, pass after); the existing
  `test_dispatch_deletes_event_for_cancelled_appointment` fixture updated to set
  `synced_calendar_id` like a real synced mapping always has it (the old fixture's omission
  masked this bug entirely, since the old code never read that field at all).

- fix(GitHub #107, DF-106): an appointment cancelled or reassigned while its professional's
  calendar connection was disconnected left its mapping frozen (`synced`/`skipped`) indefinitely
  — `mark_pending_for_appointment` deliberately excludes a `disconnected` connection from the set
  it reopens to `pending`, and `dispatch_pending` only ever selects `pending`/`failed` rows.
  Reconnecting the same account did nothing to reconcile this; the stale external event stayed
  visible until some unrelated future edit on the same appointment happened to touch it.
  `complete_connect` now captures whether the connection was already `connected` before any
  mutation, and on a transition into `connected` from anything else (disconnected, error, or
  brand new), bulk-updates every mapping for that connection that isn't already `pending`/`failed`
  back to `pending` — in the same transaction as the reconnect, DB-only, no network call. The
  next scheduled dispatch tick resolves each one against the appointment's current, live state on
  its own. Verified with two new tests: one drives the full disconnect → cancel-while-offline →
  reconnect → dispatch sequence and confirms the stale event is correctly deleted without any
  other appointment edit; the other confirms a mapping already `pending`/`failed` at reconnect
  time is left untouched (not clobbered mid-flight). Confirmed the first fails against the
  reverted old code. Full `calendar_sync` suite green (84 passed).

- fix(GitHub #106, DF-105): the calendar-selection-change reconciliation branch (Phase 2
  closure) used to catch and merely LOG a `delete_event` failure on the former calendar, then
  clear `external_event_id`/`synced_calendar_id` and mark the mapping `pending` regardless of
  whether the delete actually succeeded — discarding the only record needed to retry cleanup. The
  next tick, seeing `external_event_id is None`, created a SECOND event on the new calendar while
  the first stayed orphaned, undeleted, on the old one: two visible visits for one appointment.
  Removed the inner try/except so the failure now propagates to the method's own outer
  `except CalendarProviderAdapterError`, which marks the mapping `failed` without touching either
  field — same contract every other provider call in `_dispatch_one` already follows (including
  the reassignment/cancellation branch right above this one, which never had this bug). A later
  retry re-enters this exact branch (its condition depends only on the two still-unchanged
  fields) and retries the SAME delete against the SAME id. Verified with a new test
  (`test_calendar_selection_change_cleanup_failure_preserves_the_stale_reference`) that forces a
  `delete_event` failure, confirms the mapping lands `failed` with both fields intact and no
  second event created, then confirms a later successful retry completes the reconciliation
  normally. Confirmed the test fails against the reverted old code.

- fix(GitHub #73, DF-72): `dispatch_pending` claimed a WHOLE batch with one `FOR UPDATE SKIP
  LOCKED` SELECT, then committed per row inside the loop (the deliberate Bug A2 fix, to bound a
  crash's blast radius). The first commit ends that transaction, releasing the lock on EVERY row
  in the batch — not just the one just processed — while the loop still held the remaining rows
  as plain Python objects with no lock at all, and would dispatch them regardless of what a
  second, concurrently-running dispatcher did with them in the meantime: redundant provider
  operations, a stale write clobbering the other worker's, or both. Refactored into
  `_claim_and_dispatch_one`: the batch SELECT is now an unlocked snapshot of candidate ids only;
  each id is re-claimed fresh (`FOR UPDATE SKIP LOCKED`, re-checking the same eligibility) right
  before it's processed and committed. A row already claimed or resolved by a concurrent worker by
  the time this worker reaches it is silently skipped (not double-processed, not double-counted in
  the return value) via the same `SKIP LOCKED` semantics, now scoped to one row's own short-lived
  lock instead of the whole batch's. Verified with a genuine two-session test
  (`test_two_workers_interleaved_after_first_commit_never_double_dispatch`) that pauses worker 1
  right after its first row commits — the exact window the bug lived in — lets worker 2 run a full
  dispatch in that window, then resumes worker 1: exactly one `create_event` call per mapping,
  never two.

- fix(GitHub #72, DF-71): on reassignment-away or cancellation, the old professional's mapping
  was marked `skipped` after deleting its external event, but `external_event_id`/
  `synced_calendar_id` were never cleared. A→B→A left A's mapping reopened to `pending` still
  carrying the now-deleted id, so the next dispatch fell into the `update` branch against an id
  the provider had already discarded — permanently `failed`, never falling back to `create`. The
  appointment was never restored on A's calendar. Both fields are now cleared in the same branch
  that performs the delete, so a later reopen goes through `create_event` fresh. Verified with a
  same-session A→B→A test (fails on the old code, passes after the fix) and made the shared
  `FakeAdapter` test double free a deleted event's id from its lookup table — it previously let a
  deleted id's data linger, masking this class of bug for any test exercising delete-then-recreate.

- fix(GitHub #70, DF-69): `appointment.updated`/`appointment.status_changed` were handled
  own-session, reasoned as safe since "the appointment row already exists from an earlier,
  already-committed request" — true for existence, not for the specific edit the event describes.
  `agenda.update_appointment`/`transition` flush a field change (e.g. a professional reassignment)
  into their own session but publish before committing; an own-session handler opened an
  independent connection and, under READ COMMITTED, read the PREVIOUS committed `professional_id`
  — it could delete the old professional's external event without ever creating the new
  professional's, leaving the reassignment unsynced. Both handlers now declare `db=` and reuse the
  publisher's session (same shape as `on_appointment_scheduled`/`on_appointment_cancelled`), and
  `agenda/service.py`'s two publish call sites now pass `db=db`. Verified with a same-session test
  that drives the real publisher with no intervening commit — the exact window the bug lived in —
  and confirmed it fails with a hard `RuntimeError` (not a silent stale read) if either side of the
  fix is reverted alone, proving the two are load-bearing together.

- fix(GitHub #71, DF-70): a request submitting a new `start_time` together with a status change
  (e.g. a reschedule bundled with confirmation) made `agenda`'s `update_appointment` take the
  `transition()` branch exclusively — `appointment.updated` (what this module relied on for a
  reschedule) was never published for that request, only the generic `appointment.status_changed`
  plus the specific status event, which this module didn't subscribe to. The provider kept
  showing the old slot indefinitely. Added `CalendarSyncHandlers.on_appointment_status_changed`,
  subscribed to the generic event (always carries the fresh `start_time`, published on every
  transition) — unconditional reconciliation, same always-safe-to-requeue shape as
  `on_appointment_updated`. No duplicate-message risk: `notifications` doesn't subscribe to this
  event, and re-marking an already-`pending` mapping is a no-op. Cancellation precedence is
  unaffected — the dispatcher still decides create/update/delete from the appointment's live
  `status`.

- fix(GitHub #69, DF-68): `attempts` only ever incremented, never reset — a creation plus four
  successful updates consumed the default `max_attempts=5` budget permanently, so a later,
  genuinely new change (an edit or cancellation) could stay `pending` forever (`dispatch_pending`
  filters on `attempts < max_attempts`), leaving a stale external event. Reset to 0 on every
  success in `_dispatch_one` (both the create and update branches) and when
  `mark_pending_for_appointment` reopens a mapping for a new change — a fresh retry budget per
  genuinely new change, not a lifetime cap on how many times a row can ever sync successfully.
  Repeated provider *failures* are unaffected: nothing resets the counter on failure, so a
  mapping that genuinely keeps failing still stops being retried at `max_attempts`.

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
