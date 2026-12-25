# Changelog — notifications module

## Unreleased

- feat(staff-push-infra, GitHub #59 follow-up): production-ready staff notification
  infrastructure, completing the Web Push channel end to end.
  - **Persistent in-app alert inbox**: `GET /notifications/my-alerts` + `POST /notifications/
    my-alerts/{id}/read`, backed by `CommunicationMessage` (no new table) — survives a closed
    Agenda tab, a denied browser permission, or a failed push delivery, since every
    staff-targeted alert now persists full content regardless of delivery outcome (see the
    `_skip()` fix below). Ownership-scoped; no permission gate beyond clinic membership.
  - **`_skip()` now persists `recipient_user_id`/`body_text`/`subject`/`context_data`/
    `dedup_key`** instead of dropping them on every one of its 6 call sites inside `enqueue()`.
    Two real bugs this exposed, both fixed: (1) a staff-targeted skip (the common case without
    VAPID/a subscription) was content-free, useless as the inbox's backing row; (2) `dedup_key`
    was never persisted on skip, so a second `enqueue()` call sharing the same key could never
    find the prior row via the module's own top-of-function idempotency check and created an
    unbounded duplicate skip row per repeat call — a latent correctness gap in the gateway
    itself, not specific to staff push.
  - **`PushSubscriptionService.active_for_user`** (the one function every delivery path shares)
    now also requires `User.is_active` and a live `ClinicMembership` for the target clinic — a
    disabled/terminated staff member or a revoked clinic membership stops being used for real
    delivery immediately, even if the subscription row itself was never explicitly removed.
    `list_for_user` (the self-service "my subscriptions" listing) is intentionally unchanged —
    showing a caller their own rows is harmless regardless of their own flag.
  - **Push payload contract extended, backward-compatibly**: `{"title","body"}` gains a `"data"`
    object (`id`, `notification_type`, `destination_path`) for the service worker's
    `notificationclick` handler to navigate with. `safe_internal_destination()`
    (`service.py`) guards that a destination can only ever be a genuine internal path
    (`/...`, never `//...` or a scheme-qualified URL) — an open-redirect guard, not just
    validation, since this value rides inside an encrypted push payload the handler trusts by
    construction.
  - **New `POST /notifications/push/test`**: the settings card's "send a test notification"
    button, via a new `NotificationGateway.enqueue_staff_push_test` (same shape as the existing
    `enqueue_test_send` for email — no consent gate, but through the real `dispatch_outbox` ->
    `PushAdapter` path, so a successful test is genuine proof the pipeline works, not a parallel
    send).
  - **Known, explicitly scoped-in**: this closes the "no frontend subscriber anywhere" gap the
    original #59 entry above flagged — `useStaffPush.ts`/`useStaffAlerts.ts`/`NotificationBell.vue`
    (agenda/host layers) are the frontend half. See `agenda/CHANGELOG.md`'s matching entry and
    `docs/technical/staff-push-vapid-runbook.md` for production activation requirements.

- feat(GitHub #59): staff arrival alert. New `on_appointment_checked_in` handler subscribes to
  `EventType.APPOINTMENT_CHECKED_IN` (transactional, ADR 0019 — fires for every check-in method:
  manual, QR, reminder, all three converging on `AppointmentService.transition`). Alerts the
  appointment's assigned professional plus every active `receptionist`/`admin` member of the
  clinic, excluding whoever actually performed the check-in (no redundant alert for your own
  action). New `notification_type` `"appointment_checked_in"` (added to `STAFF_NOTIFICATION_TYPES`
  — never a patient-facing type). Delivery is the existing staff PUSH channel
  (`recipient_user_id` → `notification_push_subscriptions`, B35a-dep.multichannel) — this is its
  **first real caller**: the channel, the self-service `POST /push/staff-subscriptions`
  endpoint, and the VAPID key endpoints all already existed with zero consumers before this.
  Still always produces a persisted, deduplicated `CommunicationMessage` audit row even with no
  VAPID key configured or no staff subscription yet (an honest `skipped`/`no_viable_channel`
  row, not a bug). Push `body_text` is composed directly in the handler (en/ar/fr, picked by the
  clinic's communication locale) rather than through a stored `NotificationTemplate` — the push
  adapter never renders Jinja on `body_text` regardless of source (`notif_0008`'s own "literal
  text, no placeholders" contract), so a per-arrival dynamic message (patient name, time, clinic)
  cannot come from a template the way email copy does.

  **Known, explicitly scoped-out gap**: no frontend anywhere in this app registers a staff push
  subscription yet (no service worker, no subscribe-prompt UI) — confirmed before building this,
  not discovered after. Building that is a materially larger, cross-cutting frontend capability
  (service worker + permission UX + an "ack"/read-state callback) than "wire an existing
  handler," and VAPID isn't configured in this environment either, so it couldn't be verified
  live here. Until it's built, every alert this handler enqueues resolves through the same
  honest `skipped` path. The right-now, zero-new-infra substitute is `agenda`'s own
  poll-driven arrival toast (see that module's CHANGELOG, same ticket) — not a replacement for
  real push, but the "smallest compatible solution" available today. See
  `tests/modules/notifications/test_appointment_checked_in_alert.py`.

- docs(GitHub #384, Schemathesis QA gate): `GET /push/vapid-public-key` and
  `GET /push/staff-vapid-public-key` now document their existing 503 response
  (`responses={503: ...}`) — both already correctly return 503 when
  `DENTISFLOW_VAPID_PRIVATE_KEY` is unset; the OpenAPI schema just never said so, which
  Schemathesis's contract check (correctly) flagged as an undocumented status code. No
  behavior change.

- fix(2026-12-23, second B34-TX-class fix — GitHub #29's sibling): `on_payment_recorded` was
  still genuinely own-session (opened its own `async_session_maker()` connection, called
  `await db.commit()` directly) even after `payments/workflow.py`'s `record_payment` gained a
  second, transactional subscriber to the same event (`treasury.events.on_payment_recorded`,
  F6 Task 14, registered to run *after* this handler since module-mount order registers
  `notifications` before `treasury`). That combination reproduced the exact bug class
  `on_treatment_plan_treatment_completed` was fixed for (GitHub #29, DF-28): this handler ran
  first, queued and durably committed a "payment received" notification on its own independent
  connection; `treasury`'s handler then ran second, on the publisher's own session, and — being
  transactional and raise-not-swallow — a posting failure there (unmapped method, routing
  failure, idempotency conflict) propagated out through `record_payment` and rolled back the
  *entire* payment transaction, `Payment` row included. The already-committed notification
  survived regardless: a patient could receive a "you paid $X" confirmation for a payment that
  never actually existed. Fixed by converting `on_payment_recorded` to the `on_credit_note_issued`
  shape: it now declares `db: AsyncSession`, runs its real work inside `async with
  db.begin_nested():` on the publisher's own session, and no longer calls `db.commit()` anywhere
  — its fate is now tied to whatever the publisher's own outer transaction does. The outer
  `try/except Exception: logger.error(...)` is unchanged, so a notification-side failure still
  can't block the payment itself. Regression:
  `tests/modules/treasury/test_events.py::test_posting_failure_rolls_back_the_whole_payment_
  including_the_notification` — forces the same treasury-posting failure the existing
  `test_posting_failure_rolls_back_the_whole_payment` test does, and additionally asserts zero
  `CommunicationMessage` rows exist afterward (the existing test only ever checked `Payment`/
  `TreasuryEntry` counts, which is why this gap shipped unnoticed). Updated every direct-call
  test site that invoked `on_payment_recorded` without `db=` (`test_b34_handlers.py`,
  `test_b34_handler_delivery.py`, `test_gap01_payment_receipt.py`, `test_e4_handler_dedup.py`) —
  the signature change makes `db` a required keyword-only parameter, same as every other
  transactional handler in this file. See `payments/CHANGELOG.md`, `payments/CLAUDE.md`,
  `treasury/CLAUDE.md`, and `treasury/CHANGELOG.md` for the cross-module documentation that was
  also corrected (each previously said this handler was own-session "by deliberate choice,"
  which the F6 Task 14 entries below are now stale on — kept for history, not rewritten).
- docs(F6 Task 14, financial-architecture program — no behavior change): `handlers
  .NotificationHandlers.on_payment_recorded`'s docstring corrected. It used to claim
  `payments/workflow.py` published `PAYMENT_RECORDED` with no `db=` *because* a transactional
  handler would make the event bus raise `RuntimeError` — true at the time, now stale: that
  publish call gained `db=db` as a prerequisite for `treasury`'s own new transactional subscriber
  (see `payments/CHANGELOG.md` and `treasury/CLAUDE.md`'s "Event subscriptions" section). This
  handler itself is unchanged — still no `db` parameter, still own-session — the docstring now
  says so is a **deliberate choice** (a notification send shouldn't hold a payment's transaction
  open) rather than a hard constraint that no longer exists.
- feat(GitHub #389, 2026-12-23): `NotificationPreference.whatsapp_shared_sender_opt_in` (+
  `_opt_in_at`) — new column, migration `notif_0027`, for `whatsapp_kapso`'s shared
  Dentisflow-owned WhatsApp sender. Deliberately **opt-in** (default `False`), unlike the
  existing opt-**out** `whatsapp_enabled` (default `True`): a number shared across multiple
  clinics is materially more privacy-sensitive than a clinic's own dedicated number. Wired
  through the existing generic `NotificationPreferenceUpdate`/`update_patient_preferences`
  path (no new endpoint) — `update_patient_preferences` now also stamps the companion
  `_opt_in_at` timestamp the moment this specific flag flips `True`, the compliance-relevant
  evidence of *when* a patient consented. See `whatsapp_kapso/CLAUDE.md`'s "Shared
  Dentisflow-owned WhatsApp sender" section for the full consumer-side design.

- fix(CI repair #203/#204/#384, database-migration-integrity item, 2026-12-23): the shared
  dev database's `alembic_version` was stamped at `notif_0023`, one revision behind
  `notif_0024` — whose own DDL (`email_suppressions.active`/`last_event_at`) had already been
  physically applied to that database at some earlier point, by some mechanism that cannot be
  forensically reconstructed from available logs. Every subsequent `alembic upgrade`/
  `db upgrade` correctly tried to re-run `notif_0024` and hit a `DuplicateColumnError` on the
  column that already existed, which blocked `notif_0025`/`notif_0026` behind it too (neither
  had ever actually applied) — the root cause of the empty-templates-list/500 symptom Task #7's
  `EmailTemplatesPage` `readonly()` verification hit earlier in this session. Verified,
  column-by-column, that the live schema for `notif_0024`'s two added columns exactly matches
  what that migration's own `upgrade()` produces (nullability, defaults) before repairing —
  not a blind stamp. Repair: `alembic stamp notif_0024` (informed, not blind) followed by a
  normal `db upgrade`, which cleanly applied the genuinely-pending `notif_0025`/`notif_0026`.
  Took a `pg_dump` safety snapshot of the affected tables before touching anything. Re-ran the
  original failing endpoint (`GET /notifications/templates?locale=en`) directly afterward —
  real template data, no error. Completed the previously-blocked `EmailTemplatesPage`
  `readonly()` live verification immediately after: zero Vue `readonly` warnings captured
  (confirming the earlier static analysis), though getting there also surfaced and fixed two
  unrelated test-script issues (a stale UI-copy assumption — the button reads "Customize" now,
  not "Override" — and a genuine SSR/hydration-mismatch-driven permission-gate race on first
  paint of that page, worked around with an explicit reload matching this suite's own
  established pattern for the same race class).

  **Regression prevention**: this exact class of drift (a persistent database's
  `alembic_version` disagreeing with its own physical schema) can never be caught by the
  existing `test_alembic_model_parity.py` — it always starts from an empty scratch database,
  with no out-of-band state to drift from by construction. Added `python -m app.cli db
  check-drift`, a new CLI subcommand that runs the identical `compare_metadata` comparison
  against whatever `DATABASE_URL` actually points at (factored the shared comparison logic out
  of the parity test into `app/core/utils/schema_drift.py` so the CLI command and that test can
  never silently diverge on what counts as drift). Tests:
  `tests/test_cli_db_check_drift.py` — deliberately reproduces the exact shape of this incident
  (drop a column from an otherwise fully-migrated database) and confirms the command reports it
  (exit 1) instead of passing silently; confirmed clean (exit 0) right after a real
  `alembic upgrade heads` first, as the baseline claim.

- fix(CI repair, #203/#204/#384): `NotificationGateway.cancel_scheduled`'s `SELECT … FOR
  UPDATE` had no `.execution_options(populate_existing=True)` — flagged by
  `tests/test_row_lock_populate_existing.py`'s repo-wide structural guard (the same #122-class
  identity-map-staleness bug documented elsewhere in this module and in `billing`'s own
  CLAUDE.md). If a caller's session had already loaded this `CommunicationMessage` earlier,
  the lock would hand back the stale pre-lock instance instead of the just-locked row's real
  values. Added the missing option, matching the existing convention
  (`prescriptions/service.py`).

  **Verification follow-up, 2026-12-23 (CI repair #203/#204/#384):** the structural guard
  proves the line is present; it says nothing about whether it actually changes `cancel_scheduled`'s
  observed behavior under a genuine race. Added
  `tests/test_notifications_gateway.py::test_cancel_scheduled_sees_a_concurrent_dispatch_not_a_stale_cached_row`,
  using two real, independent `AsyncSession`s (`async_session_maker()`, same pattern as
  `test_concurrent_settings_creation_never_rolls_back_the_callers_earlier_work`): `db_session`
  pre-loads a `queued` message (populating its identity map), a second session concurrently
  flips it to `sent` and commits, then `cancel_scheduled` is called on the first session.
  Verified both directions, not assumed: with the fix removed (`.execution_options
  (populate_existing=True)` deleted locally, never committed), the test fails with `DID NOT
  RAISE ValueError` — the stale cached `queued` row let the cancel silently proceed exactly as
  the bug describes; restored, it passes. A same-test counterfactual query (same row, same
  session, deliberately omitting `populate_existing`) is asserted to still read the stale
  `queued` value side-by-side with the real call correctly reading `sent`, so the test
  demonstrates the actual mechanism rather than only its absence of a symptom.

- fix(CI repair, #203/#204/#384): `EmailTemplatesPage.vue`'s `sorted` computed spread
  `templates.value` (a `readonly(...)`-wrapped `Ref<EmailTemplate[]>`), so every row handed to
  `openEdit`/`openDuplicate`/`doPublish`/etc. was deeply readonly — `frontend-typecheck` failed
  with 9 `TS2345` errors assigning a readonly row into a plain `ref<EmailTemplate | null>`. Cast
  once at the `sorted` computed (`as EmailTemplate[]`), the standard pattern for unwrapping a
  Vue `readonly()` source back to its mutable shape, rather than loosening every handler's
  parameter type individually.

- test(GitHub #47, DF-46 · B34-T): the six B34 event handlers' tests stopped at a mocked
  `NotificationGateway.enqueue` — pinning the enqueue-call shape but never proving a row
  actually persisted or that a channel ever attempted delivery. New
  `tests/modules/notifications/test_b34_handler_delivery.py` closes both gaps for all six
  (`prescription_issued`, `credit_note_issued`, `payment_recorded`,
  `treatment_plan_treatment_completed`, `staff_task_created`, `lab_order_status_changed`):
  each test exercises the real `enqueue` (no monkeypatch) and asserts the real
  `CommunicationMessage` row's channel/recipient/context content, then registers a
  `_TrackingEmailAdapter` (same shape as `test_dispatch_revalidation.py`'s
  `_TrackingWhatsApp`) and drives the real `NotificationGateway.dispatch_outbox`, asserting
  the adapter was actually invoked with the right `OutboundMessage` and the row transitioned
  to `sent` — proving a channel was asked to deliver, not just that an outbox row exists. Two
  of the six (`payment_recorded`, `treatment_plan_treatment_completed`) already had real
  persistence coverage as a side effect of other tickets (#29/DF-28,
  `test_e4_handler_dedup.py`'s E4 sweep); the other four had none until now. The pre-existing
  mocked tests in `test_b34_handlers.py` are kept — they're the fast unit-level pin on exact
  enqueue-call shape, a different, complementary layer, not redundant with this one. Full
  module regression after adding: 214/214 passed.

- fix(GitHub #382): two related defects in the budget-send path, both from the same root
  cause — `on_budget_sent` ignored `NotificationGateway.enqueue`'s return value entirely, so
  a skip (consent block, no viable channel, a rate limit) or a missing-contact case looked
  identical to a real queue from the publisher's point of view. Fixed:
  1. `on_budget_sent` now raises `NotificationNotQueuedError` (new, local to this module) when
     `enqueue` returns `None` or a `"skipped"` row, or when the patient has no contact at all —
     instead of the previous blanket `except Exception: logger.error(...)`, which silently
     absorbed exactly this case. Transactional (ADR 0019): the raise propagates to
     `budget.workflow.send_budget`, which now wraps its own status-flip + history + publish in
     one savepoint — see `budget/CHANGELOG.md` for the full writeup of why the budget must not
     end up `"sent"` after a skip. No longer wrapped in a blanket try/except, same ADR 0019
     reasoning GitHub #381 already applied to `on_invoice_sent`.
  2. `gateway._skip()` always labelled a skip with `ClinicNotificationSettings
     .preferred_channel` ("email" by default) regardless of what the caller actually
     requested — so an explicit `channels=["whatsapp"]` send that got skipped was logged as an
     email attempt ("It was labeled email, the clinic preference, despite the explicit
     WhatsApp selection"). `_skip()` now takes an optional `requested_channel`; `enqueue`
     passes the caller's first explicitly-requested channel into every pre-resolution skip
     call, and the specific attempted channel into the SMS/email rate-limit skips. A
     caller-less, auto-routed send (no explicit `channels`) has no single "the" channel, so it
     still falls back to the clinic-preference heuristic in that case only.
  Tests: `tests/test_notifications_gateway.py::
  test_skip_labels_the_explicitly_requested_channel_not_the_clinic_preference` (direct
  gateway-level proof of fix 2); the budget-side end-to-end tests in `tests/test_budget.py`
  (see `budget/CHANGELOG.md`) cover fix 1 integrated through the real event-bus path.

- fix(GitHub #380): `on_credit_note_issued` now reads `data.get("currency")` (the issued
  document's own snapshot, newly added to the publisher's payload — see `billing/CHANGELOG.md`)
  and falls back to a direct `Invoice.currency` lookup by `credit_note_id` for any legacy event
  payload that predates the new field, instead of implicitly letting the email template fall
  back to whatever `money()`'s own default resolves to. `core/email/service.py` had a stale
  comment claiming "Neither Invoice nor Budget has its own currency column," which was already
  false as of CUR-08 — corrected to explain the real state: `Invoice.currency` exists and this
  event now uses it; `invoice_sent`/`budget_sent` remain out of scope for this fix (not an
  oversight — those are tracked separately). Tests:
  `tests/modules/notifications/test_b34_handlers.py::
  test_credit_note_issued_uses_the_events_own_currency_not_the_clinics_current_one` and
  `::test_credit_note_issued_falls_back_to_the_live_invoice_currency_when_payload_omits_it`.
- **security fix, found while implementing GitHub #155**: `EmailService`'s one shared Jinja2
  `Environment` — used for both trusted file-based system templates AND clinic-authored
  overrides/custom templates via `from_string()` — had no sandboxing against a malicious
  *template author*, only `autoescape` against malicious interpolated *data* (a completely
  different concern). Any account already holding `notifications.templates.write` could plant a
  classic Jinja2 SSTI payload (confirmed live: `''.__class__.__mro__[1].__subclasses__()` under
  a plain `Environment` returns the real, full list of loaded Python subclasses) that executes
  arbitrary code the next time that template renders, server-side. Switched to
  `jinja2.sandbox.SandboxedEnvironment` — confirmed the same payload now raises `SecurityError`,
  and that ordinary template usage (variable interpolation, loops, every registered filter) is
  unaffected: full module regression (`test_email_template_parity.py`,
  `test_email_template_preview.py`, `test_email_template_test_send.py`,
  `test_email_smtp_mailpit_integration.py`, `test_email_provider_production.py`) 64/64 passed.
  New `tests/test_email_template_sandboxing.py` (5 tests) locks this in directly against
  `EmailService._jinja_env`, not just indirectly through one exploit string.

- feat(GitHub #155): custom email templates — new/duplicate/publish/archive, draft/published/
  archived lifecycle with recoverable version history, a declared+validated variable schema for
  custom (non-catalog) keys, and an explicit manual-use send path.
  - `NotificationTemplate` gains `status` (migration `notif_0026`, default `"published"` —
    every pre-#155 row and caller keeps behaving exactly as before: overriding a system template
    stays live immediately), `required_variables` (JSONB), and `trigger_event` (informational
    only — a custom key can never be a real `NotificationType`, so this never auto-wires a new
    trigger by itself). New `NotificationTemplateVersion` table: one append-only snapshot per
    content-changing save, written with the *pre-change* content so a past version is actually
    recoverable, not a re-recording of what the row is about to become.
  - `NotificationService.get_template` (the send-time lookup) now also requires
    `status == "published"` — a draft is never resolved for a real send, even a brand-new custom
    key with zero file-based fallback.
  - New `validate_custom_variable_schema` — the typed, AST-based check the issue's own
    acceptance criteria asked for ("not substring checks alone"), via a new
    `EmailService.required_variables_from_source` (parses arbitrary, not-yet-saved Jinja source
    using the same `Assign`/`AssignBlock`/`Import` false-positive correction
    `required_variables` already uses for a real file). Catalog keys keep the existing
    file-derived substring check unchanged — the two are mutually exclusive by construction.
  - New service methods: `duplicate_template` (always starts as a draft, regardless of the
    source's own status; requires a different key and/or locale, since the unique constraint
    forbids an exact in-place copy), `publish_template` (the one place a draft's content is
    actually validated — authoring a draft deliberately skips that check), `archive_template`
    (warns — raises unless `force=True` — when archiving would leave a custom key with no
    other published row and no file fallback), `list_versions`/`restore_version`.
  - New endpoints: `POST /templates/{id}/duplicate`, `.../publish`, `.../archive`,
    `GET .../versions`, `POST .../versions/{version_id}/restore`.
  - New `POST /templates/{id}/send-to-patient` — the only way to reach a *custom* template at
    all: the existing `POST /notifications/send`'s `notification_type` is a closed
    `PatientNotificationType` enum a custom key can never belong to. Clinic-scoped, requires
    `status == "published"` (never auto-sends a draft), goes through the real
    `NotificationGateway.enqueue` (same consent/suppression/quota/dedup path as every other
    send — never a parallel, unaudited wire).
  - Frontend (`EmailTemplatesPage.vue` + `useEmailTemplates.ts`): New/Duplicate/Publish/
    Archive/Versions/Send-to-patient actions, a declared-variables + intended-use field pair
    shown only for a custom (non-catalog) key, status badges. Strings shipped en/ar/fr only
    (root CLAUDE.md "Code style"); `tests/i18n/locale-parity.test.ts`'s existing named-exception
    mechanism (`EMAIL_TEMPLATE_LIFECYCLE_155_KEYS`) widened for the 9 secondary host locales,
    same shape as every prior entry in that map.
  - Tests: `tests/test_email_template_lifecycle.py` (new, 24 tests) — draft lifecycle,
    activation validation (both catalog-file and custom-schema paths), duplicate, publish,
    archive (with/without `force`), version snapshot/restore semantics (snapshots the
    *pre-change* state, a no-op edit snapshots nothing), tenant isolation on every new
    endpoint, and the send-to-patient path end-to-end through the real gateway.
  - **Real regression caught by the full module suite, fixed before closing out**:
    `create_template`'s own activation-validation gate (`data.get("status", "published") ==
    "published"`) silently evaluated false — skipping validation entirely — for the ordinary
    "override a system template" HTTP flow that never mentions `status` at all.
    `EmailTemplateCreate.model_dump()` includes every field, so an unspecified `status` arrives
    as an explicit `None`, not an absent key — `.get(key, default)`'s fallback only fires on a
    genuinely missing key, never on a present `None`. Confirmed broken by the pre-existing
    `test_activating_an_override_missing_a_required_variable_is_rejected` (expected 400, got
    201) before fixing; fixed by normalizing `data["status"]` to `"published"` immediately when
    `None`, before either the validation check or the ORM constructor call (which would
    otherwise have received an explicit `status=None`, itself overriding the column's own
    default the same way). Re-ran the exact failing test plus the full notifications +
    email-template suite (614 tests total across both full passes) clean afterward.

- feat(GitHub #54, DF-53 · B33): a clinic can now set a per-notification-type channel order
  (e.g. invoices via email, reminders via WhatsApp) instead of one `preferred_channel`/
  `fallback_enabled` pair for everything. `NotificationGateway._clinic_channels` checks
  `settings[notification_type].channel_order` — the same existing, generic `settings` JSONB
  #53 also extends, no new table — before falling back to the clinic-wide pair; `_resolve_channel`
  itself needed no change, since it already accepts an arbitrary ordered channel list. Restricted
  to `email`/`whatsapp` (SMS stays out of this override — a paid, rate-limited channel, filtered
  both at the `PUT /notifications/settings` write (422 on `sms`/an unavailable channel) and
  defensively at read time). An explicit manual `channels=` param (an existing caller's own
  channel choice) always short-circuits this entirely, unchanged — never silently overridden.
  Incidental fix found while testing end-to-end through the real `POST /notifications/send`
  endpoint, not the gateway directly: that endpoint's own upfront recipient validation assumed
  "no explicit `channels` ⇒ email is the only possible wire, require an email" — true before this
  feature, but wrong once a clinic's resolved routing (per-type override or clinic-wide
  preference) can automatically pick WhatsApp first. Generalized to check against whichever
  channels will *actually* be tried (`effective_channels = data.channels or
  NotificationGateway._clinic_channels(...)`), removing a now-redundant, narrower duplicate of
  the same check that ran earlier in the function. Tests: `tests/test_notifications_gateway.py`
  (7 new — override priority, per-type isolation, SMS filtering both at read time and when it's
  the only entry, end-to-end `enqueue` routing, and explicit `channels` never silently overridden),
  `tests/test_notifications.py` (4 new — settings validation + the full HTTP contract through a
  real phone-only patient with no email, which only succeeds because of the recipient-check fix
  above).

- feat(GitHub #53, DF-52 · B32): a clinic can now configure more than one appointment-reminder
  offset (e.g. 48h and 2h before) via a new `offsets_hours_before: list[int]` key inside the
  existing `settings.appointment_reminder` JSONB — no migration, no schema change, since that
  dict was already generic and deep-merged per type. `process_appointment_reminders` (`tasks.py`)
  now checks every configured offset per appointment per sweep and appends the offset itself to
  the dedup_key (`appointment_reminder:{id}:{revision}:{hours}`) only when more than one offset
  is configured — **a clinic that never touches the new field keeps the exact legacy dedup_key
  (no suffix)**, so a row already queued by a pre-#53 sweep still reads as "already queued"
  instead of getting duplicated the first time this code runs against it. `NotificationGateway
  .retract_appointment_reminders`'s existing `LIKE 'appointment_reminder:{id}%'` match needed no
  change — the id-only prefix already retracts every offset's pending row on a genuine
  reschedule/cancellation, confirmed by test, not assumed. Tests (6 new, in
  `test_appointment_reminder_reschedule_cancel.py`): two offsets each produce their own reminder,
  the legacy single-offset format is preserved exactly (both via the old scalar and a
  single-element new list), re-running the sweep fires each offset exactly once, and both
  reschedule and cancellation retract every pending offset for the appointment.

- feat(GitHub #52, DF-51 · B25): `NotificationGateway.enqueue` now accepts an optional
  `scheduled_at` — an explicit future delivery time, instead of only quiet-hours deferral.
  Reuses the existing outbox/`next_attempt_at`/dispatch machinery unchanged: a naive input is
  treated as UTC, a past/present value clamps to "now" rather than looking overdue, and quiet
  hours are evaluated against the *scheduled* instant (not enqueue-time "now"), so a message
  scheduled for inside a future quiet-hours window still defers to that window's end. Wired
  into `POST /notifications/send` (`ManualSendRequest.scheduled_at`); the response echoes the
  resolved time when it's actually in the future. New `NotificationGateway.cancel_scheduled`
  (`POST /notifications/logs/{message_id}/cancel-scheduled`) cancels a not-yet-dispatched
  message — a plain row lock (not `skip_locked`, deliberately, see that method's own
  docstring) makes it race-safe against a concurrent dispatch tick. No early/duplicate
  delivery, no new polling path, and consent/eligibility revalidation at dispatch time already
  covers every scheduled message for free — it goes through the exact same
  `_dispatch_one`/`_revalidate_before_dispatch` path as an unscheduled one. Tests:
  `tests/test_quiet_hours.py` (5 new — future/past/naive `scheduled_at`, inside/outside quiet
  hours), `tests/test_notifications_gateway.py` (5 new — `cancel_scheduled` lifecycle +
  tenant isolation), `tests/test_notifications.py` (5 new — the full HTTP contract).

- fix(GitHub #38, DF-37): `EmailUsageSummary.provider_reported` (feeding `GET /email-usage`)
  was unconditionally hardcoded to `None` in `usage.get_local_email_usage` — the design
  described in `usage.py`'s own docstring (Resend response headers captured on
  `EmailResult.provider_metadata`) was never actually wired up; nothing in the codebase wrote
  to it. New `PlatformEmailProviderUsage` (migration `notif_0025`) is a persistent,
  multi-worker-safe **singleton** row (fixed `id=1`) — this deployment shares exactly one
  `RESEND_API_KEY` across every clinic, so the figure is deliberately platform-wide, never
  per-clinic (same leak class CLAUDE.md already documents being fixed for copilot's shared
  OpenRouter key). `ResendProvider.send()` (`core/email/providers/resend.py`) now captures
  Resend's documented `x-resend-daily-quota`/`x-resend-monthly-quota`/`ratelimit-*` headers on
  every response — success included, previously captured nowhere — and `EmailService.send()`
  persists them via the new `PlatformEmailProviderUsageService.record` (best-effort, never
  fails the send it's piggybacking on). `GET /email-usage`'s `provider_reported` is real and
  `synced_at`-stamped now instead of always `None`. Tests: `tests/test_resend_provider.py`
  (header capture on success/429), `tests/modules/notifications/
  test_platform_email_provider_usage.py` (including a genuine two-independent-session proof
  that a write survives past the session that made it — the exact property the old
  process-local design lacked).

- fix(GitHub #381): `on_invoice_sent` read `invoice.balance_due` directly off the ORM
  object — removed as a stored column (it's computed via `billing.compute_paid_summary` now,
  only present on the response schema) — and wrapped its whole body in a blanket
  `except Exception: logger.error(...)`, silently swallowing the resulting `AttributeError`
  before it ever reached the event bus. Since this is a *transactional* handler, `EventBus
  .publish` is contractually supposed to re-raise a handler's failure to the publisher so the
  whole request rolls back (ADR 0019) — the local catch defeated that, so `POST .../send-email`
  recorded a "sent" history entry and returned 200 even though nothing was queued. Fixed by
  calling `compute_paid_summary` for the real balance and removing the blanket catch so a
  genuine failure now propagates (`get_db` rolls back, the route returns 500 instead of a false
  success). Tests: `tests/modules/notifications/test_invoice_sent.py` (issued and
  partially-paid invoices, asserting a real outbox row with the correct computed balance).

- fix(GitHub #150): this module is `auto_install=True` but three of its `manifest.depends`
  (`prescriptions`, `staff_tasks`, `lab_orders`) are optional, admin-activated modules
  (`auto_install=False` "by repo policy for new non-core modules") — on a genuinely fresh module
  registry, this module got recorded `INSTALLED` while `core.plugins.loader.mount_modules`
  silently skipped actually mounting it (no router, no event handlers, no tools), since its
  mount-skip condition treated *any* inactive dependency as blocking. Resolved per this issue's
  own stated preference ("keep core notifications usable when optional producers are absent"):
  the loader's skip condition now only blocks on a dependency that's either missing entirely or
  itself a hard (`auto_install=True`) requirement — `_dependency_blocks_mount` in
  `core/plugins/loader.py`. Safe specifically because the three events this module subscribes
  to from those dependencies (`prescription.issued`/`staff_task.created`/
  `lab_order.status_changed`) can only ever be published by each source module's own active
  code — the handler is simply never invoked while that module is inactive, not a latent crash
  waiting to happen. `core.plugins.service.ModuleService.doctor()`'s `missing_dependencies` check
  reuses the same helper so it never disagrees with what the loader actually does. Confirmed via
  a real `mount_modules` call in `tests/test_module_activation.py::test_mount_does_not_skip_
  module_for_an_inactive_optional_dependency` (and the matching `doctor()` cases in
  `tests/test_module_service.py`) — this is the only `auto_install=True` → `auto_install=False`
  dependency pair in the codebase today (checked directly), so the blast radius of this loader
  change is exactly this module.

- fix(GitHub #29, DF-28 · B34-TX): `on_treatment_plan_treatment_completed` was own-session — it
  opened its own connection and committed the queued "treatment completed" message immediately,
  independent of whatever transaction the publisher (`treatment_plan`) was still running. A later
  failure in the same request (the plan's own auto-complete check, or the route's final commit)
  rolled the clinical completion back while the notification had already durably landed. Converted
  to transactional (declares `db`, runs inside the publisher's session via `begin_nested()` — same
  shape as the sibling `on_credit_note_issued`): a notification-enqueue failure still can't block
  the real clinical completion, but a rollback of the outer transaction now correctly takes this
  queued message down with it too. `treatment_plan/service.py`'s `_finalize_item` (the one
  publisher of this event that didn't already pass `db=db`) now does. Regression:
  `tests/modules/notifications/test_b34_handlers.py::test_treatment_plan_treatment_completed_
  notification_never_survives_a_rollback` — exercises the real `NotificationGateway.enqueue` (no
  monkeypatch) and asserts zero `CommunicationMessage` row survives an outer rollback; confirmed to
  fail against the pre-fix own-session signature (`TypeError`, since it couldn't even accept `db=`).

- fix(#119, DF-116) + feat: `NotificationGateway.resolve_patient_by_phone` could
  misattribute an inbound reply two ways: its exact-match lookup used
  `scalar_one_or_none()`, which raises `MultipleResultsFound` (crashing the
  whole processing tick) when a shared household/family phone number
  genuinely maps to more than one patient — `Patient.phone` has no
  uniqueness constraint, by design; and its suffix-fallback lookup used
  `.first()` with no deterministic ordering, silently picking an arbitrary
  patient on a formatting-only collision (e.g. `+34 600 11 22 33` vs
  `0034600112233` colliding with an unrelated third number). Either bug
  could land a reply on the wrong chart, flip the wrong patient's
  `do_not_contact`, or open a 24h reply window for the wrong person.
  Fixed: the resolver now always returns a list (`[]` / one match /
  ambiguous), never guesses, and the exact tier is never combined with the
  suffix tier (an exact match — even an ambiguous one — is strictly more
  precise evidence). Both real callers (`whatsapp_kapso`'s staged-event
  processor and its retired synchronous rollback path) updated to route an
  ambiguous or unknown sender to a new **unassigned inbox** instead of
  guessing: `record_inbound_reply` gained `ambiguous_candidate_ids`, and a
  new `is_opt_out_keyword` column records a STOP/opt-out keyword at
  ingestion *regardless* of resolution — never guessed onto a patient, but
  never lost either; it's applied via the new
  `NotificationService.assign_unassigned_message` once a human (or a future
  resolution) identifies the real sender. New
  `list_unassigned_messages`/`assign_unassigned_message`/
  `dismiss_unassigned_message` service methods, `GET /unassigned` +
  `POST /unassigned/{id}/assign` + `POST /unassigned/{id}/dismiss` endpoints
  (new `unassigned.read`/`unassigned.resolve` permissions, admin-only via
  `role_permissions` — same treatment as the existing `logs.resolve`), and
  a new clinic-communications settings page
  (`UnassignedInboxPage.vue`/`useUnassignedInbox.ts`) to review and resolve
  them. Migration `notif_0023` (additive, nullable columns — zero behavior
  change for every existing row). Regression:
  `tests/test_notifications_gateway.py` (resolver ambiguity/no-match/
  cross-clinic-isolation unit tests, opt-out-without-guessing, the three
  new service methods) and
  `tests/modules/whatsapp_kapso/test_identity_resolution.py` (full
  staged-event integration: shared exact numbers, differently-formatted
  suffix collisions, STOP from a shared number, cross-clinic isolation) —
  every new test confirmed to genuinely fail against the pre-fix code.

- fix(#127): `resolve_manual_review`'s `confirmed_not_sent_requeued` action set
  `status="queued"` but left `attempts` untouched. A row only ever reaches
  `needs_manual_review` via `recover_stuck_sending`, which only fires after
  `_dispatch_one` already committed `attempts += 1` for the crashed attempt —
  if that was the row's last allowed attempt (`attempts == max_attempts`),
  the requeue left it stuck: `dispatch_outbox`'s own `attempts < max_attempts`
  selection guard excluded it forever, so it sat `queued` in the UI while
  never actually being retried. Fixed by clamping `attempts` down to
  `max_attempts - 1` only when it was already at or past the cap — a row
  resolved with room still left (e.g. attempt 4 of 5) is untouched, and the
  clamp never grants more than exactly one additional attempt. The human
  resolution itself (`resolved_by_user_id`/`resolved_at`/`resolution_action`,
  already recorded) is the audit trail justifying that one attempt.
  Regression: `tests/test_notifications_gateway.py` (attempts preserved with
  room left, clamped at the cap, and a full dispatch-cycle proof that the
  requeued row is genuinely sent exactly once and never twice).

- fix(#105): `on_budget_reminder_sent` returned early with zero trace
  (`if not _has_contact(patient): return`) for a patient with neither an
  email nor a phone — no `CommunicationMessage` row, no event, nothing an
  operator could ever see, even though `patient_timeline` still recorded a
  "reminder sent" entry for the same attempt (see that module's own
  changelog). `enqueue()` already resolves a contactless patient to its own
  `_skip(..., "no_viable_channel", ...)` — every channel in
  `_resolve_channel` requires a non-empty address — so the premature guard
  is gone and the case now falls through to the same reason-carrying
  `skipped` row every other skip reason (opted out, channel disabled,
  rate-limited) already produces.

- fix(#120): `NotificationGateway.record_inbound_reply(..., commit=False)` — used by
  `whatsapp_kapso.service.process_staged_events`, which runs it inside its own per-item
  `SAVEPOINT` — unconditionally published `NOTIFICATION_REPLY_RECEIVED` regardless of `commit`.
  `patient_timeline`'s subscriber for that event is own-session (ADR 0019): it opens its own
  session and durably commits a `patient_timeline_outbox` row immediately, independent of the
  caller. A crash or a later sibling item's failure rolling back the SAVEPOINT (or the whole
  tick, before `process_staged_events`' own final `db.commit()`) could therefore leave a
  durably-recorded timeline entry pointing at a `CommunicationMessage` row that was never
  actually committed — an orphaned history item with no matching source message. Fixed by
  deferring the publish: `record_inbound_reply` only publishes inline when `commit=True`; a new
  `NotificationGateway.publish_reply_received(msg)` lets a `commit=False` caller publish once it
  knows its own outer transaction has actually committed.
  `whatsapp_kapso.service.process_staged_events`/`_process_item`/`_process_inbound_message` now
  thread the newly-recorded message back up through each per-item `SAVEPOINT`, collecting it into
  `pending_reply_events` and publishing every one of them only after the tick's whole transaction
  commits — correctly idempotent on replay, since a duplicate delivery's `record_inbound_reply`
  call returns `None` (caught by the existing `dedup_key` check) and is never added to the list.
  Regression: `tests/modules/whatsapp_kapso/test_inbound_reply_durable_publish.py` (rollback
  leaves zero timeline footprint, a successful tick still publishes exactly once, and a
  replayed/duplicated delivery publishes exactly once, not twice).

- fix(#122): the appointment-reminder sweep (`tasks.py`) could enqueue a reminder for an
  appointment that a *concurrent* cancellation/reschedule committed between the sweep's own
  candidate query and its provider-facing `enqueue()` call — `on_appointment_cancelled`'s own
  retraction only catches an *already-queued* reminder, not one that doesn't exist yet to
  retract. Fixed with two independent layers: (1) `tasks.py` re-reads the appointment fresh
  (`populate_existing=True` — otherwise SQLAlchemy's identity map silently returns the same
  already-loaded, stale object) immediately before `enqueue()`, skipping if its status is now
  terminal or its revision changed; (2) `gateway.py`'s `_revalidate_before_dispatch` (the shared
  #86/#114/#117/#123/#124/#126 guard) gained the same terminal-status check as a second line of
  defense at actual dispatch time, for any reminder that slips through some other path. Both
  checks use `TERMINAL_APPOINTMENT_STATUSES` (cancelled/completed/no_show) — `confirmed`/
  `checked_in` are real, non-terminal transitions that still deserve their reminder.

- fix(#128): `GET /conversations/{patient_id}` (`NotificationService.list_conversation`)
  unconditionally returned the oldest 200 messages, ordered ascending — for a thread past that
  size, the same oldest 200 came back on every request with no way to reach anything newer. Now
  cursor-paginated: no `before_id` returns the latest `limit` messages (so recent activity is
  reachable by default), and `before_id` (the oldest message id already seen) walks further back
  into history. The cursor is `(created_at, id)` — `id` breaks ties between messages sharing a
  timestamp, which a plain `created_at` cursor alone could skip or double-return. Response shape
  changed from a bare list to `{messages, has_more}` (new `ConversationPageResponse`) — no
  existing frontend consumer, confirmed before changing it.

- fix(#129): the appointment-reminder sweep (`tasks.py::process_appointment_reminders`) logged
  the patient's raw recipient address (`f"... to {msg.to_address}"`) at info level, and counted
  a message as `reminders_sent` the moment it was enqueued — before the outbox had dispatched it
  or any provider had accepted it. Now logs only an opaque `message_id` + `channel` (same
  convention as `core/email/providers/smtp.py`'s own logging), and the counter/summary line are
  renamed `reminders_queued` throughout to describe what this function actually observes.

- fix(GitHub #108, #104, #95 · logic-defect resolution program, Phase P6): three email-path
  defects sharing one evidence trail through `core/email/service.py` and this module's
  `integration_health.py`/`handlers.py`.
  - **#108**: `email_integration_health` classified "configured"/"verified" straight off the
    clinic's own `ClinicSmtpSettings` row — ignoring the organization/global resolution tiers
    `resolve_email_availability` actually applies at send time. An organization with its own
    working SMTP and no clinic override reported `not_configured` (a real send would go through
    fine via the org tier); a verified-looking clinic row sitting behind an organization policy
    that disallows the override (`allow_clinic_smtp_override=False`) reported "ok"/verified even
    though a real send never touches that row at all. Now delegates to the same side-effect-free
    `resolve_email_availability` `send()`/`supports()` already use (never `describe_availability`
    — that one health-checks the live provider over the network on every call, which this view
    must not do), and gates `verified` on a new `EmailService.clinic_smtp_override_in_effect`
    helper so a clinic row's own flag is only ever surfaced when that row is the one actually
    governing delivery. New tests:
    `tests/modules/notifications/test_email_integration_health_resolution.py` (5 tests covering
    org-only SMTP, policy-blocked override, the policy-allowed control case, explicit disable,
    and incomplete config). Two pre-existing tests in `tests/test_integration_health.py` asserted
    the old buggy "bare clinic → not_configured" framing — corrected to the now-correct
    `GLOBAL_FALLBACK → ok`, since the deployment's own default provider is a genuinely authorized,
    working choice for a clinic with no override at all, not a bug (the ticket's own motivating
    example, generalized).
  - **#104**: `EmailService.send()` applied the platform's own default From address/name
    whenever the caller left `message.from_email` unset — the ordinary case for every templated
    send — regardless of whether the resolved provider was a validated custom SMTP connection
    (the clinic's own, or the organization's own). Since `SMTPProvider` only falls back to its
    own configured `default_from_email`/`default_from_name` when `message.from_email` is still
    empty, the platform default silently won every time, transmitting the wrong identity (and
    risking the relay rejecting the message, or recipients seeing the wrong branding). Fixed by
    tracking `used_validated_custom_provider` and skipping the platform-default fill whenever
    it's true, letting the provider's own identity apply as designed. Also fixed the organization's
    own `reply_to` being applied only in the `GLOBAL_FALLBACK` (identity-only) branch — silently
    dropped whenever either SMTP tier (clinic's own or the org's own) actually sent; now applied
    whenever an organization exists and the message doesn't already carry one, independent of
    which tier transmits. New tests in `tests/test_email_organization_resolution.py` (2 tests,
    monkeypatching `SMTPProvider.send` to capture the provider instance and message without a
    real network call — confirmed red against the pre-fix code, showing the platform's purpose-
    routed `billing@...` address winning over the clinic's/org's own configured identity).
  - **#95**: `NotificationHandlers.on_notification_failed`'s debounce throttle had two bugs
    sharing one root cause — nothing distinguished a diagnostic failure from an operational one,
    and nothing confirmed the alert itself actually reached anyone before trusting it had. (1)
    `NotificationGateway._publish`'s event payload never carried `is_test_send`, so a failed
    template test-send (an admin actively testing a template/provider config) looked identical to
    a real production failure to this subscriber — it fired the "action required" admin alert and
    advanced `last_failure_alert_at`, silencing the *next genuine* production failure for the rest
    of the 30-minute throttle window, with zero admins ever notified about the real outage. Fixed
    by adding `is_test_send` to the payload and returning early on it, same early-return shape as
    the existing `channel != "email"` guard. (2) `settings_row.last_failure_alert_at = now` was set
    unconditionally after the admin-alert loop, regardless of whether `send_templated` actually
    returned `EmailStatus.SUCCESS` for any admin — if the alert itself failed or was skipped
    (plausible exactly when this fires, since the deployment's own email path is what's broken),
    the throttle still advanced as if an admin had been notified. Fixed by tracking `delivered`
    across the loop and only advancing the timestamp when at least one admin alert actually
    succeeded. New tests in `tests/modules/notifications/test_delivery_failure_alert.py` (2 new,
    1 existing fixture updated to return a real `EmailResult` instead of `None` — the old fake
    never exercised what the handler does with the return value at all).

- fix(GitHub #86, #114, #117, #123, #124, #126 · logic-defect resolution program, Phase P5):
  `NotificationGateway._dispatch_one` built the outbound provider request entirely from
  `CommunicationMessage` fields frozen at **enqueue** time — `enqueue` resolves consent, channel,
  address, session eligibility, and template approval exactly once, and a `queued`/`failed` row
  can then sit for hours (retry backoff, an outbox outage) before a dispatch tick ever reaches it.
  Any of six things can change in that window with zero revalidation before this fix: the patient
  is GDPR-erased (#126), revokes consent or sets `do_not_contact` (#86), changes their email/phone
  (#123), the WhatsApp 24h free-form session window closes (#114), a WhatsApp Meta template loses
  its `approved` status (#117), or — for a reminder — the appointment itself starts/passes before
  the reminder ever goes out (#124). New `NotificationGateway._revalidate_before_dispatch`, called
  at the top of `_dispatch_one` before the adapter is ever invoked: erasure check (`to_address ==
  erasure.ERASED_PLACEHOLDER` → skip `recipient_erased`) → fresh `patient.do_not_contact`/
  `opted_out_of_type` check (skip `do_not_contact` / `patient_opted_out_of_<type>`) → appointment
  deadline check when `context_data["appointment_id"]` is present and that appointment's
  `start_time` has passed (skip `appointment_deadline_passed`) → one call to the same
  `_resolve_channel` `enqueue` itself uses, scoped to the message's own channel, which folds in a
  fresh address resolution, the WhatsApp session-window re-check, and the WhatsApp template-
  approval re-check in that order (skip `no_longer_eligible` on any of the three). A fresh,
  *different* resolved address (#123) is adopted (`msg.to_address` is updated) rather than
  blocked — sending to the patient's current contact is strictly more correct than sending to a
  stale one captured at enqueue time. Any skip here sets `status="skipped"` with the reason as
  `error_message` and `next_attempt_at=None` — no provider call, no retry. Incidentally also
  closes the `resolve_manual_review`/`confirmed_not_sent_requeued` half of #126 the ticket itself
  flagged (a `needs_manual_review` row for an erased patient being requeued and resent to
  `[erased]`) without touching that function at all — the same `to_address == ERASED_PLACEHOLDER`
  check in `_dispatch_one` now catches it however the row got back to `queued`. New regression
  suite: `tests/modules/notifications/test_dispatch_revalidation.py` (6 tests, one per issue, all
  confirmed to fail against the pre-fix code and pass after).

- fix(GitHub #88, #89 · logic-defect resolution program, Phase P4): the appointment-reminder
  `dedup_key` and the calendar-invite ICS `SEQUENCE` shared the same two root causes.
  - **#88** (DF-87, a same-time edit could permanently suppress the pending reminder):
    `on_appointment_updated` called `retract_appointment_reminders` unconditionally on *every*
    field edit, not just a genuine reschedule — marking the still-current slot's queued row
    `skipped`, which permanently occupied its `dedup_key` since `enqueue`'s own dedup check is
    status-agnostic (a skipped row still "counts" as existing). Separately, the `dedup_key`
    itself was keyed on raw `start_time`, so rescheduling A -> B -> back to A reused the exact
    key slot A already had from before the first move. Both fixed together via a new
    `Appointment.revision` counter (agenda module, migration `ag_0008`) — the `dedup_key` is now
    `appointment_reminder:{id}:{revision}` (every distinct scheduling decision gets its own key,
    even returning to a previously-used slot), and retraction only fires when the event payload
    carries `rescheduled: true`.
  - **#89** (DF-88, calendar invites reused revision 1 across successive reschedules): the
    reschedule-notification's ICS `SEQUENCE` was hardcoded to `1` (RFC 5545 §3.8.7.4 requires it
    to strictly increase on every real change — a repeated value lets a calendar client ignore
    the later update), and the reminder email's own ICS never passed a sequence at all
    (defaulting to 0 regardless of how many reschedules had already happened). Both now pass
    `sequence=appointment.revision` — the same counter #88 introduced.
  - 4 new/rewritten tests in `test_appointment_reminder_reschedule_cancel.py` — the two testing
    the actual defects (a field-only edit preserving the reminder; A -> B -> A not colliding)
    confirmed to fail against the pre-fix code, pass after; the SEQUENCE test confirmed 1 then 2
    across two real reschedules via `AppointmentService.update_appointment`.

- fix(GitHub #97, #101 · logic-defect resolution program, Phase P3): two conflations in
  `OrganizationEmailDomain`'s state machine, both in territory the Communications Repair
  Program's SUB-K already built.
  - **#97** (DF-96, domain refresh can cancel a pending deletion): `status == "deleting"` is a
    committed local intent (Task 3's recoverable delete flow), never a Resend-reported state —
    but `refresh_domains`'s polling query (`status != "verified"`), `handle_domain_webhook_event`'s
    status-update branch, and `verify_email_domain`'s manual "verify now" endpoint could all
    overwrite it with whatever Resend still reports (stale, if the delete hasn't landed there yet,
    or simply hasn't been retried after a failure) — resurrecting a domain the organization already
    asked to remove. New `domain_refresh.is_pending_removal` guards all three call sites; only the
    `domain.deleted` webhook event itself may still touch a `deleting` row (it's the expected
    confirmation).
  - **#101** (DF-100, sender freshness can be renewed without a new verification result):
    `last_checked_at` was the one field both the send-time freshness gate and the monitoring sweep
    read — but every writer bumped it on *any* contact, including a status-free provider response
    or a metadata-only webhook event that proved nothing, letting a stale `verified` status pass the
    gate on the strength of a contact that confirmed nothing. New `OrganizationEmailDomain
    .last_verified_at` column (migration `notif_0022`, backfilled from `last_checked_at` for every
    currently-`verified` row) is only ever advanced by the new shared
    `domain_refresh.apply_domain_status_evidence` when a write genuinely observes
    `status == "verified"` — `last_checked_at` still advances on any contact, but
    `core/email/service.py`'s freshness check and the monitoring sweep's own "needs recheck"
    query now both read `last_verified_at` instead.
  - 9 new/updated tests across `test_domain_status_refresh.py`, `test_domain_webhook_events.py`,
    `test_organization_email_domains_router.py`, and `test_email_domain_enforcement.py` — the
    5 directly targeting these two bugs confirmed to fail against the pre-fix code, pass after.

- fix(GitHub #85, DF-84 · severity escalated to high): a delivery-status webhook's own
  "failed" (the provider's post-submission outcome, e.g. WhatsApp reporting a message
  undeliverable after Meta already accepted it) was stored as `msg.status = "failed"` —
  the exact literal `dispatch_outbox`'s retry-eligible `WHERE` clause selects
  (`status.in_(("queued", "failed"))`). The next outbox tick would resubmit a message the
  provider already has, sending a genuine duplicate to the patient — same risk class as the
  already-closed #90. Added a distinct, never-retried `delivery_failed` terminal status;
  `record_delivery_status` still accepts the provider's own "failed" vocabulary, remapping it
  internally before comparing against `_ALLOWED_TRANSITIONS` or writing `msg.status`. Frontend
  delivery-log filter/status-color and `en`/`fr`/`ar` labels updated; secondary locales
  registered in the locale-parity test's partial-translation exception list pending translator
  review, same mechanism as every other such batch.

- fix(GitHub #121, DF-118): `record_delivery_status` published `NOTIFICATION_DELIVERED` on
  every transition into `"delivered"` or `"read"` — a normal sent → delivered → read sequence
  fired the event twice for one message, both stamped with the current time rather than the
  real delivery/read moment (`_publish` always picked `sent_at` ahead of `delivered_at` and
  never selected `read_at` at all). A subscriber counting deliveries from events, or computing
  latency from them, could overcount or misreport. Now publishes only on the *first* transition
  into a delivered-or-read state (`previous_status not in ("delivered", "read")`) — a read
  received first (`sent` → `read` directly, a real allowed transition) still publishes exactly
  once. `_publish`'s timestamp selection is now status-aware (same pattern as
  `whatsapp_kapso/readiness.py`'s own `_ts` fix for the identical defect class): `read_at` for a
  `"read"` message, `delivered_at` for `"delivered"`, falling back as before otherwise.

- fix(GitHub #115, DF-114): `record_inbound_reply` assigned `prefs.last_inbound_at = occurred`
  unconditionally — a delayed/out-of-order delivery of an older, distinct message (a different
  `dedup_key`/`provider_message_id`, so never caught by the existing de-dup check) processed
  after a newer one shortened the 24h reply-eligibility window back, blocking staff from
  replying despite genuinely recent patient contact. A plain Python-level
  `if occurred > prefs.last_inbound_at` read-then-write would itself still be racy under real
  concurrency (two inbound messages landing at once could both read the same stale value, and
  the later *commit* — not the later timestamp — would win). Now a single atomic
  `UPDATE ... SET last_inbound_at = GREATEST(last_inbound_at, :occurred)`, evaluated against the
  row's live value at write time regardless of read timing or commit order;
  `GREATEST(NULL, occurred) = occurred` in Postgres handles a never-before-opened window with
  the same statement.

- fix(GitHub #99, DF-98): `reconcile_stuck_domain_operations` treated a failed Resend `list()`
  call (timeout, 5xx) as an empty inventory — every stuck "creating" row then failed to match
  and was marked `failed` permanently, even though the real reason was "couldn't check", not
  "confirmed this domain was never created at Resend". Since a `failed` row is never selected by
  this sweep's own query again, a transient outage during reconciliation permanently stranded
  every row it touched, with no second chance even after the provider recovered. `list()` failure
  now leaves every affected row in `creating` (counted under `still_stuck`) instead; only a
  genuinely successful response with no matching hostname is authoritative absence.

- fix(GitHub #96, DF-95): `dispatch_outbox`'s `OutboundMessage` construction picked
  `template.subject` whenever an active DB template override existed for the message's
  `template_key`, discarding an explicit caller-supplied `subject` entirely — breaking
  `enqueue()`'s own documented precedence promise ("subject overrides the template-derived
  subject when given") for exactly the callers that need it (the copilot digest's per-locale,
  per-clinic-name subject). `CommunicationMessage.subject` (set once at enqueue, read by the logs
  view) was never wrong — only the subject actually handed to the email adapter was, so the
  regression test intercepts `email_service.send_templated` rather than asserting the DB column.
  `msg.subject` now wins when set; `template.subject` is only the derived default for ordinary
  template-driven sends that never set one.

- fix(GitHub #94, DF-93): `channels/email_adapter.py`'s `_STATUS_MAP` mapped
  `EmailStatus.SUCCESS` to `SendStatus.SENT` unconditionally, regardless of which provider
  produced it — the console provider's "success" is only a local log render (dev/misconfigured
  prod), never a real transmission, so a console send could look identical to a genuinely
  delivered message in the outbox/audit trail. Console success now maps to `SendStatus.SIMULATED`
  instead (same distinction `sms_gateway`'s own simulated backend already gets, bug A6) — gateway
  already refuses to publish `NOTIFICATION_SENT` for that status. Real SMTP/Resend acceptance and
  the production console failure guard (#614) are unaffected. Updated the three tests that
  asserted `status == "sent"` after a real dispatch through the test environment's console
  provider; the quota-bypass test now asserts the bypass independently of which terminal status
  console happens to report.

- fix(GitHub #92, DF-91, core `app/core/email/providers/resend.py`): the non-allowlisted-recipient
  rejection set `provider_metadata={"retryable": False}` but never the top-level
  `failure_classification="permanent"` field — `gateway.py` only reads that field to stop
  retries, never `provider_metadata["retryable"]` alone (same convention the auth-failure branch
  already follows). A definitively blocked non-production recipient was retried as if transient,
  burning worker capacity on a request that can never reach provider submission.

- fix(GitHub #91, DF-90): `usage.get_local_email_usage` (feeding `GET /email-usage`) didn't
  exclude `is_test_send=True` rows, while `NotificationService.message_counts_by_status` (the
  exact same table, feeding integration health) already does — the same template test-send
  inflated the usage endpoint's sent/failed counts without moving the integration-health picture
  at all. Same exclusion now applied in both places.

- fix(GitHub #90, DF-89, core `app/core/email/providers/smtp.py`): `SMTPProvider._send_sync`'s
  `server.quit()` ran inside the same `finally` attached to the `try` that built the SUCCESS
  result — a QUIT-time exception (e.g. the server already dropped the connection) replaced the
  pending return, reporting FAILED even though `sendmail()` had already succeeded. This outbox
  then retried, resending mail the server already accepted. Teardown failures are now caught and
  logged separately from the outcome; see `backend/tests/test_smtp_provider_quit_teardown.py`.

- fix(GitHub #31, DF-30 · A1c-L): `test_email_connection`'s subject/HTML/text were hardcoded in
  Spanish regardless of the clinic's configured `communication_language`, so an admin verifying
  the connection couldn't use it to check the actual patient-facing language. Now resolves the
  clinic's locale via `resolve_clinic_communication_locale` and renders from a new
  `_TEST_CONNECTION_COPY` per-locale dict (es/en/fr/ar), same shape as
  `payments.receipt._LABELS`.

- fix(GitHub #33, DF-32 · A5-T): `get_or_create_clinic_settings`'s SAVEPOINT recovery was
  silently discarding the caller's earlier work in the same ambient transaction on a genuine
  concurrent-insert race — `db.add(settings)` happened before `begin_nested()` (so the
  conflicting insert could land during the SAVEPOINT's own pre-establishment auto-flush,
  meaning no SAVEPOINT ever formed) and the except handler's explicit `db.rollback()`
  unconditionally rolls back to the root transaction regardless. Fixed by moving `db.add()`
  inside the nested block and removing the extra rollback call. See root CLAUDE.md's Backend
  patterns section for the general SQLAlchemy lesson. New regression test forces a real
  two-session race instead of a same-session simulation that never reached this code path at
  all — see `test_concurrent_settings_creation_never_rolls_back_the_callers_earlier_work`.

- feat(GAP-01, financial architecture program F5): `on_payment_recorded` now attaches a real
  PDF receipt to the email it sends. `manifest.depends` gains `payments` (same "heavy
  subscriber reads the publisher's own model directly" shape already used for
  prescriptions/staff_tasks/lab_orders, B34) — the handler loads the real `Payment` row for
  the event's `payment_id`, resolves the clinic communication locale, and calls
  `payments.receipt.PaymentReceiptService.generate_pdf`, setting the result on a new
  `_receipt_attachment` context key (same established convention as the existing
  `_ics_attachment` key — see `channels/email_adapter.py`). Wrapped in a try/except: a missing
  or malformed `payment_id` (should never happen, but the event payload is not DB-validated at
  this boundary) logs a warning and the notification still sends without the attachment —
  never blocks the send itself. `email_adapter.py`'s `send()` now checks both attachment keys
  and combines whichever are present into one `attachments` list.

- fix(date/time architecture program, SA-1): `DeliveryLogPage.vue` and
  `EmailTemplatesPage.vue` both still formatted their date half via
  `toLocaleDateString(locale.value)` (UI language) while already using
  `useOrgDateTime().formatTime` for the time half — re-pointed both to
  `formatDateTime()` so both halves follow the organization's configured
  `date_format`/`time_format` consistently.

- feat: Communications Repair Program Stage 2 — email template preview and
  test-send. New `POST /templates/preview` renders a template's real content
  (override, file default, or an unsaved draft's own in-progress subject/
  html/text) through a new shared `EmailService.render_templated` rendering
  seam — nothing written, activated, or enqueued — and reports which
  required variables the context doesn't cover. New
  `POST /templates/test-send` queues a real copy via a new
  `NotificationGateway.enqueue_test_send`, through the real outbox/dispatch
  path, rate-limited at 10/hour; the new `communication_messages
  .is_test_send` flag (migration `notif_0021`) excludes these rows from
  clinic/org email quota and from `NotificationService`'s delivery-health
  stats. Both endpoints default to a new per-template sample-data catalog
  (`email_sample_data.py`, en/fr/ar, all 22 `EMAIL_TEMPLATE_KEYS`) when no
  explicit context is supplied. Frontend: Preview and Send test actions on
  `EmailTemplatesPage.vue`.
- fix: `NotificationGateway.record_delivery_status`'s `failed` branch had no
  protection against regressing a message that already reached `delivered`/
  `read` — unlike the `delivered` branch, which already refuses to undo
  `read`. A stale, delayed, or out-of-order `failed` webhook arriving after
  a message's real, later outcome was already recorded could silently flip
  its status backward. Found during `whatsapp_kapso`'s Phase 2 connection-
  readiness audit (payment-evidence ordering review); fixed by extending the
  same non-regression principle `delivered` already had to `failed`. 4 new
  regression tests in `tests/test_notifications_gateway.py`.
- perf: new composite index `idx_communication_messages_channel_direction`
  (`clinic_id`, `channel`, `direction`, `created_at`; migration `notif_0014`)
  — `whatsapp_kapso`'s readiness mechanism queries the most recent rows for
  one clinic+channel+direction, which previously only had `clinic_id` alone
  to narrow the scan.
- fix: UInput form-row consumers across this module now carry `class="w-full"`, closing the UInput width defect family (Stage A of the core-system-stabilization roadmap — same root cause as the already-fixed USelect/USelectMenu bug; see root `CLAUDE.md`'s "Form input/dropdown width convention" and master ledger §Q.41/§Q.46).

- feat: B24 unified cross-channel integration health view —
  `get_integration_health` owns the `email` entry (`ClinicSmtpSettings`
  configured/verified + `communication_messages` status counts over 7
  days); new shared `NotificationService.message_counts_by_status`/
  `last_message_at` helpers reused by `whatsapp_kapso`/`sms_gateway`'s
  own entries. See `app/core/integrations/` for the aggregator.
- feat: quiet hours — one shared window across every channel
  (`clinic_notification_settings.quiet_hours`, `notif_0013`), admin-
  configurable, disabled by default. A message due during the window
  is deferred (`next_attempt_at` pushed to when the window ends) rather
  than sent immediately or dropped — reuses `dispatch_outbox`'s
  existing poll, no new status/state machine. Overnight windows
  (`start > end`, e.g. "21:00"-"08:00") cross midnight correctly.
  Settings UI card on the existing notifications settings page.
- feat(SUB-G): frontend for the existing, backend-complete template-CRUD
  (`/templates`) and delivery-log (`/logs`) endpoints — two new settings
  pages (`EmailTemplatesPage.vue`, `DeliveryLogPage.vue`), registered
  under Settings → Communications. Editing a system template creates a
  clinic-specific override rather than mutating the shared default
  (matches the backend's own precedence at send time); the delivery log
  includes resolving a `needs_manual_review` row (bug A2 closure).
- feat(SUB-F): email header now renders `clinic_logo` as a real `<img>`
  (falling back to the existing text wordmark) and applies `brand_color`
  as an inline background override — both injected centrally in
  `EmailService.send_templated` from the clinic row (same "single
  authoritative source" shape as the existing `product_name`
  injection), not threaded through every handler call site. Templates
  with no hand-written `.txt` counterpart (12 in `es/` alone) now get a
  plain-text part derived from the HTML via a new stdlib-only
  `app.core.email.html_to_text` helper, instead of shipping with none.
- feat(SUB-H): two new staff-recipient `NotificationType` values,
  `verifactu_record_rejected` / `verifactu_cert_expiry` (added to
  `STAFF_NOTIFICATION_TYPES`) — verifactu's two admin-alert call sites
  now enqueue through the gateway instead of calling `email_service`
  directly.
- feat: inbound opt-out keywords (STOP/PARAR/BAJA/CANCELAR/UNSUBSCRIBE,
  whole-message match, case/punctuation-insensitive) now flip the same
  `do_not_contact` flag `enqueue` already treats as a hard block on every
  channel, from `NotificationGateway.record_inbound_reply` — not a
  WhatsApp-only toggle, since the check lives at the shared inbound
  chokepoint every channel's reply already passes through. No
  confirmation reply is sent back: `do_not_contact` is a hard block even
  under `force_send`, so sending one more message after setting it would
  contradict the rule this same code enforces for every other caller.

- fix: Email Integration Program, SUB-C — six confirmed email-system
  defects repaired. CRLF/header-injection protection centralized in
  `EmailMessage.__post_init__` (every caller, transparently).
  `TestEmailRequest`/`SmtpTestRequest` address fields now `EmailStr`,
  not bare `str`. New `on_notification_failed` handler (own-session,
  direct-send) alerts a clinic's admins when the email channel fails
  repeatedly, throttled to one alert per 30 min via new
  `last_failure_alert_at` column (`notif_0011` — renumbered from
  `notif_0010` at merge time; B35a-dep.multichannel's staff-push
  migration below claimed that slot independently and merged first).
  New per-clinic `email_daily_limit` column (`notif_0012`, renumbered
  from `notif_0011`, default 0 = unlimited) generalizes the existing
  SMS daily cap as a defense-in-depth measure, enforced in
  `NotificationGateway.enqueue` the same way as the SMS cap —
  confirmed provably unaffecting password reset (which bypasses the
  gateway entirely). 18 new tests across
  `test_email_header_injection.py`, `test_notifications.py`,
  `test_delivery_failure_alert.py`, `test_email_rate_limit.py`.

- feat: B35a-dep.multichannel, Push half (Revised Phase 3) — the
  genuinely-new-infrastructure half this module's own CLAUDE.md
  previously flagged as unbuilt is now built. Migration `notif_0010`:
  `notification_push_subscriptions.patient_id` is now nullable, a new
  nullable `user_id` (FK `users.id`) is added with a
  `(patient_id IS NOT NULL) != (user_id IS NOT NULL)` CHECK, plus
  `communication_messages.recipient_user_id` (push needs the actual
  subscriber to fan out to — unlike WhatsApp/SMS, `to_address` alone
  isn't enough). `PushSubscriptionService.subscribe_staff`/
  `list_for_user`/`active_for_user`/`unsubscribe_own`; `_resolve_channel`'s
  PUSH branch and `PushAdapter.send` both now resolve a staff recipient
  by `user_id` when `patient` is `None`. New self-service endpoints
  (`POST`/`GET /push/staff-subscriptions`, `DELETE
  /push/staff-subscriptions/{id}`, `GET /push/staff-vapid-public-key`)
  carry no permission gate beyond clinic membership — a staff member
  manages only their own subscription, every role can opt in for their
  own task/lab-order notifications, unlike the admin-only patient
  endpoints which reuse `notifications.push.*`. 2 new resolver tests
  (`test_staff_multichannel.py`) + 3 new endpoint tests
  (`test_push_channel.py`).

- feat: B35a-dep.multichannel, WhatsApp/SMS half (Phase 1
  reconciliation, Phase 3) — a staff recipient (`patient_id=None`) can
  resolve to WhatsApp or SMS, not only email. `_resolve_channel` falls
  back to the caller's `to_address` for both, mirroring email's
  existing `patient.email if patient else None) or to_address` shape.
  WhatsApp still requires an approved Meta template for a staff send
  (never a free-form fallback — same restriction a patient proactive
  send already has); the session-reply branch (patient-initiated-
  conversation concept) is skipped entirely for a staff send, which
  has no conversation state to open a window against. 3 new tests
  (`tests/modules/notifications/test_staff_multichannel.py`).

- feat: B34 (Phase 1 reconciliation D.2) — subscribed to the six
  candidate events confirmed by direct source read of
  `backend/app/core/events/types.py`. Four new patient-facing
  notification types: `prescription_issued`, `payment_recorded`,
  `credit_note_issued`, `treatment_completed` (added to
  `NotificationType`, the clinic settings default, the patient
  per-type preference vocabulary, `useNotificationSettings.ts`'s type
  list + i18n in en/ar/fr — other locales fall back to English pending
  translation). Two new staff-facing types: `staff_task_created`,
  `lab_order_status_changed` (added to `STAFF_NOTIFICATION_TYPES`;
  English-only email template, same as `copilot_morning_digest`'s
  internal-notification shape). `billing/workflow.py`'s `issue_invoice`
  now also publishes `credit_note.issued` (had zero publishers before
  this). Subscribed to `TREATMENT_PLAN_TREATMENT_COMPLETED`, not the
  bare `TREATMENT_COMPLETED` the original B34 roadmap doc named — the
  latter has zero publishers anywhere in the codebase; subscribing to
  it would be dead code. `manifest.depends` gained `prescriptions`,
  `staff_tasks`, `lab_orders` for the direct model reads these
  handlers need beyond the thin event payload (medication lines, task
  title, lab order detail).

- feat: new `appointment_reschedule` notification type. `agenda`'s
  `appointment.updated` now carries `rescheduled`/`old_start_time`/
  `new_start_time` when a genuine time change happened (not just any
  field edit); `on_appointment_updated` enqueues the new type in that
  case, in addition to its existing reminder-retraction behaviour.
  Added to the clinic settings default, the patient-preference
  vocabulary, `useNotificationSettings.ts`'s type list (+ i18n across
  all 12 locales), the manual-send appointment-types list, and the
  Kapso template-mapping type list. English, French and Arabic email
  templates shipped (`templates/email/{en,fr,ar}/appointment_reschedule.html`,
  by product decision — no Spanish for this type); other locales fall
  back to English pending translation. WhatsApp
  delivery for this type still needs an approved Meta template mapped
  per clinic — same requirement as every other proactive type.

- fix: `record_delivery_status`'s `SELECT ... FOR UPDATE` now carries
  `.execution_options(populate_existing=True)` (`gateway.py`). Without
  it, the lock was real at the DB level but a session already holding
  this `CommunicationMessage` in its identity map would read back its
  stale pre-lock `status` anyway — exactly defeating the idempotency the
  lock exists for (two concurrent delivery-status callbacks, e.g.
  "delivered" immediately followed by "read," could both see the old
  status and both publish). Caught by this repo's own
  `test_row_lock_populate_existing.py`, which had been red on CI.
- fix: appointment reminders now survive a reschedule and retract on
  cancellation. Three bugs, one root cause: the reminder sweep's
  `dedup_key` was keyed on `appointment.id` alone, so once a reminder had
  been sent for an appointment, that key permanently blocked any future
  reminder for the same id — even after a reschedule to a materially
  different time, and `notifications` never subscribed to
  `EventType.APPOINTMENT_UPDATED` in the first place, so a pure time-only
  reschedule triggered zero handler calls. The `dedup_key`
  (`tasks.py:process_appointment_reminders`, `tasks.py:send_single_reminder`)
  is now keyed on the slot (`appointment_reminder:{id}:{start_time.isoformat()}`),
  so a reschedule's new slot gets a fresh key and the normal 5-minute
  sweep picks it up on its own. `notifications` now subscribes to
  `appointment.updated` (`handlers.on_appointment_updated`, wired in
  `get_event_handlers()`); since the event payload carries no
  `start_time`, the handler re-reads the appointment and retracts any
  reminder already queued for the OLD slot via the new
  `NotificationGateway.retract_appointment_reminders` helper.
  `on_appointment_cancelled` now calls the same helper, so a cancellation
  retracts an already-queued reminder too — previously only future sweep
  runs stopped selecting the cancelled appointment, but a reminder queued
  *before* the cancellation would still go out on the next 45s
  `dispatch_outbox` tick. Retracted rows are marked `skipped` (existing
  terminal status), preserving the audit trail.
- fix: `record_delivery_status` now locks the row (`SELECT ... FOR
  UPDATE`) and compares status before/after, so two concurrent callers
  applying the identical delivery/read transition (e.g. whatsapp_kapso's
  legacy synchronous path and its staged-event processor racing on one
  webhook during its pre-cutover dual-write period) publish
  `NOTIFICATION_DELIVERED` exactly once, not once each. The row update
  itself was already idempotent; only the event-bus publish was not.
- fix(#838): the SMTP settings form declares `method="post"`, so a submit before the page has hydrated can't put the SMTP password in the URL.
- fix: the send side is keyed by the same closed vocabulary as the
  preferences (#683). `POST /send` and the `send_notification` agent tool
  type `notification_type` as `NotificationType`, so a misspelt type
  answers 422 (the tool's schema now lists the nine values). It used to
  queue, answer success, and fail only at dispatch with "Template not
  found", after the per-type opt-out had been checked against a key no
  patient could have set.

- fix: turning a patient's email off no longer blocks their WhatsApp,
  SMS and push notifications. The consent gate read `email_enabled` as
  a global opt-out (a leftover from when email was the only channel), so
  every unforced send (`appointment_confirmation`,
  `appointment_cancelled`, `welcome`, `budget_accepted`,
  `budget_reminder`, `recall_reminder`) was skipped as `patient_opted_out` for a patient who had only declined
  email. Each channel toggle now opts out of its own channel, as the
  patient card says. With no other channel left, the skip reads
  `no_viable_channel`, the same as a forced send.

- fix(#683): a patient's per-type opt-out now holds under `force_send`.
  The gateway checked it only inside the non-forced branch, and the
  appointment-reminder cron, the manual reminder and the staff budget and
  invoice sends all pass `force_send=True`, so an `appointment_reminder`,
  `budget_sent` or `invoice_sent` opt-out never applied. Like
  `do_not_contact` and the channel toggles, it now blocks every send;
  `force_send` still bypasses the clinic's `enabled` / `auto_send` gate.
- feat(#683): the patient card's notification preferences list one switch
  per notification type under the channel switches, from the same list
  the clinic settings page renders. A switch writes one key (the PUT
  merges). A backend test keeps that list equal to `NotificationType`.

- fix(#683): a patient's per-type opt-out is keyed by a closed
  vocabulary. `NotificationType` (`models.py`) lists the nine types the
  product enqueues; `PUT /preferences/patient/{id}` answers 422 for any
  other key, where a misspelt one used to return 200 and never block
  anything (an absent key reads as consent). The PUT merges
  `preferences` into the stored dict instead of replacing it, and the
  default record now carries all nine types (`budget_reminder`,
  `recall_reminder` and `invoice_sent` had no key). A test keeps every
  `notification_type="..."` call site and the clinic defaults inside the
  vocabulary.
- fix(#768): every `SELECT … FOR UPDATE` in this module now re-reads the locked row (`populate_existing`). A locking select on a row already in the session returned the cached instance with its pre-lock values. A guard test now enforces this across the tree.

- fix(#765): `GET`/`PUT /preferences/patient/{id}` and
  `POST /conversations/{id}/reply` answer 404 unless the patient is the
  caller's clinic's. An unknown id hit the patients FK
  (500), and another clinic's patient got a row here. Concurrent first
  reads no longer 500: the loser of the
  `uq_notification_pref_clinic_patient` race reads the winner's row.

- fix: notification handler row reads now scope their appointment, patient, budget and invoice lookups by the event payload's clinic. Defence in depth; a payload whose clinic did not own the row was still resolved by id alone and could enqueue for the wrong clinic.

- fix(#723): the paginated list query now ends its `order_by` on the primary key. Rows that tied on the sort column (same date, name or timestamp) were cut from different orderings on each page, so some appeared twice and others on no page.

- fix(#614): production with `EMAIL_PROVIDER=console` (or unknown)
  boots normally but delivers nothing loudly - resolving the provider
  logs an ERROR, the console provider writes metadata-only lines (masked
  recipient, no subject/body/names) and reports sends as failed so the UI
  stops claiming delivery. `EMAIL_ENABLED=false` is a real opt-out: the
  send path returns SKIPPED without resolving the per-clinic provider or
  touching the network, and the gateway records SKIPPED as a skip (no
  retry, no `notification.failed`) instead of collapsing it into a
  failure. The public demo runs production, so it reports those sends as
  failed too.
  `.env.prod.example` documents the SMTP section.
- feat(#480, ADR 0037): the appointment reminder sweep mints a
  `source=reminder` check-in token (valid until the end of the
  appointment's clinic-local day) and passes `checkin_url` into the
  reminder context; the email templates render it as a button when
  present (de/fr/it/pt/hu/pl translated; ar/hi/ta/te English fallback).
  A missing public origin degrades to a link-less reminder instead of
  failing the sweep. No new dependency: `notifications` already
  depends on `agenda`.
- feat(#546, ADR 0038): expose a `NotificationsErasureContributor` instead of
  subscribing to `gdpr.erasure.executed`; `gdpr` pulls it inside the
  erasure transaction. Same redaction (recipient, subject, body, template
  context, failure text; unsent rows cancelled) and the contributor
  reports its own coverage row. Transactional.
- feat(i18n): Hindi (`hi`) locale for the module's frontend layer; Hindi option in the clinic communication-language picker.
- chore(#557): slot/settings permission gates now reference PERMISSIONS constants (no behavior change).

- feat(i18n): Telugu (`te`) locale (`notifications-te.json`) and Telugu (తెలుగు) in the clinic communications-language picker.
- feat(#509): communication-language picker offers both Português (Portugal) `pt`
  and Português (Brasil) `pt-BR`.

- fix(#527): a manual `budget_sent` send no longer raises
  `AttributeError`. `router.py` read `catalog_item.name`; the model has
  no such attribute, only a per-locale `names` dict — and because
  `budget_items.catalog_item_id` is a non-nullable FK with no
  `ON DELETE`, the `else "Tratamiento"` branch that would have survived
  is unreachable, so *every* budget with lines hit it. #287 fixed the
  identical block in `handlers.py` and left this copy behind.
- perf(#527): both copies fetched one catalog row per budget line. The
  shared `budget_treatments_context()` they now call resolves every name
  in a single `IN` query — a treatment plan commonly carries 5-30 lines.

- feat: `العربية` in the clinic communication-language selector (templates
  from #426 by @dev-7aider).
- fix(#63 maintainer review): `notif_0008` seeds system push templates
  (title + body, es/en, one per notification type, `smg_0002` shape) —
  without a `channel='push'` row every template-kind push failed at
  dispatch with "empty body"; manual send (`POST /send`) accepts
  `channels: ["push"]` (the recipient pre-check knew only phone/email);
  `test_clinic_channels_sms_fallback_order` pins VAPID unset so a
  configured runner no longer appends `push` to the expected order.
- fix(#63 review round 3): dropped the `ImportError` fallback (plain
  top-level `webpush` import, no runtime branch); `_fit_payload`
  re-serialises with `ensure_ascii=False` (accented bodies stay under
  the 3990-byte cap) with a regression test; cross-clinic HTTP test
  now asserts B's row is invisible/untouchable from A; sign-path
  test runs the real `webpush_async` (only HTTP stubbed) to cover
  `Vapid.sign`; token minting documented as API-only (en+es);
  `push-sw.js` moved into the module layer `frontend/public/`.
- fix(#63 review round 2): cached `Vapid` instance (PEM strings fail
  deserialization); schema-level `https://` validators; hard
  `webpush` import; atomic single-use redeem returning
  `{subscribed: true}`; budget-mirror rate limits on the public
  router; 3990-byte wire cap; SW ready-gate + payload URL
  forwarding; HTTP cross-clinic + pruning-isolation tests.
- fix(#63 review): patient subscribe flow end to end — staff-minted
  single-use tokens (`notif_0007`, 24 h expiry) redeemed by the
  browser at `/p/push/<token>` (public page + `push-sw.js` service
  worker, auth middleware exemption); async `webpush_async` send
  (10 s timeout, 24 h TTL, 4 KB cap); `https://`-only endpoints;
  settings-backed VAPID; `push:<n>` log recipients; top-level
  `webpush` import with `status_code` pruning; model/migration index
  parity; unused TS permission mirror dropped; cross-clinic tests.
- fix: the "connect WhatsApp" / "configure SMS" hints on the settings page
  link to `/settings/integrations/<page>` (the registry route); the bare
  `/settings/<page>` form 404s.

- feat(#231 PR2): SMS in the UI. `sms` joins the `NotificationChannel`
  union, `CHANNEL_ORDER`, and the settings page (preferred select +
  manual checkbox + unconfigured hint, all gated by adapter
  availability); new `PatientNotificationPrefs` card on the patient
  summary (email/WhatsApp/SMS opt-out toggles over the preferences
  API). Host locale keys added in all 9 languages.

- feat(#231 PR1): SMS channel core support. `Channel.SMS` enum;
  `_resolve_channel` SMS branch (destination = patient E.164 phone,
  `sms_enabled` opt-out honoured even on force_send, text-only so both
  template and session kinds resolve); `sms` in the ordered
  preferred/fallback channel list (replaces the hardcoded
  email/whatsapp pair); per-clinic `sms_daily_limit` (default 100/day,
  skips with `sms_rate_limited`); `sms_enabled` + `sms_opt_in_at` on
  preferences and `preferred_channel` accepting `sms`
  (`notif_0005_sms_channel`). An exhausted cap falls through to the
  next channel in the order (fallback) and only skips with
  `sms_rate_limited` when nothing else is viable; inbound rows never
  consume the cap; `sms_daily_limit` is echoed back by `/settings`.
- feat: WebPush channel (T6) — `PushAdapter` + `notification_push_subscriptions`
  table (`notif_0006`, chained on the SMS `notif_0005`) + `push_enabled`
  preference + `push.read`/`push.write`
  permissions + subscription endpoints + VAPID public-key endpoint. One VAPID
  pair per deployment (`DENTISFLOW_VAPID_PRIVATE_KEY`, env only). Dead
  endpoints (410/404) prune on send. Browser service worker is a follow-up.
- fix(#326): the SMTP onboarding rule carries `permission: 'notifications.settings.read'`.

- refactor(#126): budget_sent treatment names resolve through the shared `app.core.i18n_names.catalog_name` helper (was es → en → first value).

- feat(#343): patient communications in German, Hungarian, Polish and Italian — full email-template sets under `backend/templates/email/{de,hu,pl,it}/`, the clinic communication-language gate and pickers extended to all 9 UI languages, and parity gaps in existing locales filled (`en` verifactu `.txt` bodies, `invoice_sent` for es/fr/pt). A parity test now pins every locale to the same template set.

- feat(#334): Hungarian (hu) locale for the module's frontend layer.

- fix(#325): the built-in EmailAdapter registers from `on_activate()` instead of at import in `channels/registry.py` (ADR 0020); activation order still guarantees email precedes vendor channels.

- feat(i18n): Arabic (ar) locale for the module's frontend layer.
- feat(i18n): the frontend layer's directional spacing, borders, text alignment and inset positioning now resolve against the document direction (physical→logical CSS utilities, Arabic RTL support).


- fix(#101): the module's frontend adopts the useApi error contract — 400/409/422 failures the UI used to swallow now toast the backend's message; calls whose surrounding code already presents the error pass `errorToast: false` (single toast), and hand-built error reads use the shared `errorMessage`/`errorDetail` helpers.

- feat(#287): clinic-wide channel configuration — `preferred_channel`, `fallback_enabled`, `manual_channels` on clinic_notification_settings (migration notif_0004) with `available_channels` computed from the adapter registry; the gateway resolves auto-sends as preferred→fallback instead of per-type channel lists; missing preference rows no longer block WhatsApp (opt-out, bug 11); manual `POST /send` accepts `channels` and no longer 400s phone-only WhatsApp sends; every contact guard is email-OR-phone; the broken 7/14-day budget reminder actually sends (new `budget_reminder` handler + templates); skip rows carry the real channel; Settings page grew a Channels card; the type table gained invoice_sent/budget_reminder/recall_reminder.

- fix(#287): an explicit `whatsapp_enabled=False` opt-out blocks WhatsApp even under `force_send` — same contract as `email_enabled` (the reminder cron and staff Send buttons pass `force_send` and must not override a recorded opt-out); missing rows still don't block.

- feat(#287): `settings.read` granted to dentist/assistant/receptionist so every manual-send surface can read the clinic channel config and render its channel buttons (write stays admin-only).


- feat(#207): `GET /notifications/channels` reports which channels are configured for the clinic (each adapter's `supports`); the patient-summary WhatsApp conversation card hides until the channel is actually available instead of offering a reply box that can only 409.

- feat(#131): German (de) locale for the module's frontend layer.

- feat(#144, #132): Polish (pl) and Italian (it) locales for the module's frontend layer.
- fix(#184): type-check clean — per-type settings read/written through typed helpers (`settingsFor()`, generic `updateLocalSetting`) instead of casts; `UModal :ui.width` is `content` in Nuxt UI v4.
- fix(#183): the six event handlers are transactional (ADR 0019) and no longer fire `asyncio.create_task` at a fresh session. That task raced the request's commit, and lost for `patient.created`: the patient row was invisible, so the **welcome message was never queued**. Each body runs in a savepoint — queueing must not be able to fail the appointment it announces.
- refactor: `NotificationGateway.enqueue` flushes instead of committing; the session's owner (`get_db`, or the scheduler job) commits.
- feat(onboarding): optional getting-started rule `smtp` — suggests configuring the email sender.

- i18n: add Tamil locale (`notifications-ta.json`) with full UI coverage.

- style(lint): first ESLint pass over this module's frontend layer —
  module layers were outside the linter's base path until now, so
  CI had never checked them. Mostly auto-fixed formatting; see the
  PR for the handful of manual fixes.

- fix(ui): surface the API error instead of a generic toast in the settings, SMTP and manual-send composables.
  `catch {}` discarded the server's message, so any failure read as
  "Error" with no way to tell what went wrong. Now via
  `errorMessage()` / `errorDetail()`.

- i18n: add Portuguese locale (`notifications-pt.json`) with full UI coverage.

- i18n: add French locale (`fr.json`) with full UI coverage.

- feat(conversation): inbound replies + bidirectional WhatsApp (Phase 2A,
  ADR 0017). ``communication_messages`` gains ``direction`` (outbound/inbound)
  and ``body_text``; it is now the full per-patient thread (Alembic
  ``notif_0003``). New gateway methods ``record_inbound_reply`` (idempotent,
  opens the 24h window via ``last_inbound_at``, publishes
  ``notification.reply_received``) and ``resolve_patient_by_phone``. The
  channel resolver allows free-form (``message_kind="session"``) WhatsApp only
  inside the 24h window. New conversation API (``GET /conversations/{patient_id}``,
  ``POST /conversations/{patient_id}/reply``) + ``ConversationThread`` card on
  the patient summary. New ``NotificationService.upsert_provider_template``
  public seam so vendor modules can register HSM template mappings.

- feat(multichannel): turn the email-only module into a channel-agnostic
  gateway. New ``channels/`` package (``ChannelAdapter`` protocol,
  ``OutboundMessage``/``AdapterResult``, idempotent ``channel_registry``,
  built-in ``EmailAdapter``). Vendor modules register adapters at import
  time. See ADR 0016.
- feat(outbox): ``gateway.NotificationGateway.enqueue`` persists a ``queued``
  row (no network in-request) and a ``dispatch_outbox`` scheduled job
  (every 45s) sends with ``FOR UPDATE SKIP LOCKED`` + exponential backoff.
  ``do_not_contact`` is now a hard block on every channel.
- refactor(models): ``email_logs`` → ``communication_messages`` (outbox +
  audit in one table, ``channel``/``attempts``/``next_attempt_at``/
  ``dedup_key``/delivery timestamps); ``email_templates`` →
  ``notification_templates`` (``channel`` + ``provider_template_name`` for
  WhatsApp HSM); per-channel WhatsApp opt-in on ``notification_preferences``;
  new generic ``clinic_channel_settings``. Alembic ``notif_0002`` (data
  preserved, ``channel`` backfilled to ``email``).
- refactor(send-path): handlers, the reminder cron, and the manual-send
  route now ``enqueue`` instead of sending synchronously; the reminder
  dedup moved from a ``context_data["appointment_id"]`` scan to a
  ``dedup_key`` unique index. Removed the dead ``send_notification``/
  ``create_log`` service methods.
- feat(events): ``notification.queued/sent/failed/delivered/reply_received``.
  ``EMAIL_SENT/FAILED`` are dual-published for ``channel=email`` for one
  release so ``patient_timeline`` keeps working unchanged.
- feat(agents): ``tools.py`` exposes ``send_notification`` (WRITE) wrapping
  the gateway; respects consent, never bypasses ``do_not_contact``.
- refactor(scheduler): declare the ``appointment_reminders`` interval job
  via ``get_scheduled_jobs()`` instead of being imported by name in
  ``app/core/scheduler.py``.
- refactor(types): drop the ``as unknown as Record<string, unknown>`` cast pattern (4 sites) in ``useNotificationSettings`` now that ``useApi`` accepts ``object`` payloads.
- fix(isolation): declare ``catalog`` in ``manifest.depends`` — the
  email-template handlers and the preview endpoint already imported
  catalog models to render line items. The dependency was real,
  just undeclared. ``KNOWN_VIOLATIONS`` allowlist trimmed
  accordingly.
- chore(events): subscribe via ``EventType.X`` constants instead of
  string literals — the events were already registered in the enum,
  the handler dict was the last drift site.
- Added per-module `CLAUDE.md` for AI-agent context (2026-04-27).

## 0.1.0 — initial

- Email templates, per-patient preferences, SMTP/console providers.
- APScheduler-backed sending queue (`tasks.py`).
- Subscribes to 6 events across patients, agenda, budget, billing.
