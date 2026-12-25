# Notifications module

Multi-channel notification **gateway**: our own communications logic
(channel resolution, consent, templates, outbox, logging) with pluggable
adapters that put a rendered message on the wire. Email ships built-in;
WhatsApp arrives via the `whatsapp_kapso` community module (Phase 2).
Heavy subscriber + now a publisher. See ADR 0016.

## Architecture

- `channels/` — the **public contract** vendor modules import:
  `ChannelAdapter` protocol, `OutboundMessage`/`AdapterResult`, `Channel`
  enum, and the idempotent `channel_registry` (pre-loads `EmailAdapter`).
- `channels/push_adapter.py` + `channels/vapid.py` — built-in WebPush
  channel (T6): VAPID-gated `supports`, fan-out to the patient's
  subscriptions, 410/404 prune. Registered from `on_activate` like email.
- `push.py` — `PushSubscriptionService`: subscription registry (upsert by
  endpoint).
  A vendor module `depends=["notifications"]` and calls
  `channel_registry.register(...)` from its `on_activate()` (ADR 0020 — never at import time, #325). The built-in EmailAdapter registers the same way from `NotificationsModule.on_activate`; the loader activates `notifications` before its vendors, so email is still always present first.
- `gateway.py` — `NotificationGateway.enqueue` (consent gate → channel
  resolution → persist `queued` row → publish) and `dispatch_outbox`
  (the scheduled sender, retry + backoff). **No network in a request.**
  SMS resolves like WhatsApp minus the Meta template gate (text-only,
  either message kind), gated by per-patient `sms_enabled` and a
  per-clinic `sms_daily_limit` (default 100/day, skips log
  `sms_rate_limited`).
- `service.py` — CRUD for templates/preferences/settings/SMTP + the
  `should_send_notification` consent check. No send path here anymore.
- Tables: `communication_messages` (outbox + audit), `notification_templates`,
  `notification_preferences`, `clinic_notification_settings`,
  `clinic_channel_settings`, `clinic_smtp_settings`.

## Public API

Routes mounted at `/api/v1/notifications/` (templates, preferences,
settings, logs).

## Dependencies

`manifest.depends = ["patients", "agenda", "budget", "billing", "catalog", "prescriptions", "staff_tasks", "lab_orders", "payments"]`.
This module is itself `auto_install=True`, but `prescriptions`/`staff_tasks`/`lab_orders` are
each `auto_install=False` (optional, admin-activated). **GitHub #150, closed:** that combination
no longer blocks mounting — `core/plugins/loader.py`'s `_dependency_blocks_mount` only treats a
missing-entirely or hard (`auto_install=True`) dependency as a real mount blocker, since the
three events this module reads those modules' models for (`prescription.issued`/
`staff_task.created`/`lab_order.status_changed`) can only ever be published by each source
module's own active code anyway. See that module's own docstring and this module's CHANGELOG.

## Permissions

`notifications.send`,
`notifications.templates.{read,write}`,
`notifications.preferences.{read,write}`,
`notifications.push.{read,write}`,
`notifications.settings.{read,write}`,
`notifications.logs.read`.

## Tools exposed

Agent tool in `tools.py` (wraps `NotificationGateway`, no logic duplicated).

| Tool | Category | Wraps | Permission |
|---|---|---|---|
| `send_notification` | WRITE | `NotificationGateway.enqueue` | `notifications.send` |

Structured params only (cloud-eligible under redaction). Enqueues through
the full consent path — never bypasses `do_not_contact`. `notification_type`
is the `NotificationType` Literal, so the model is shown the nine values.

## Events emitted

- `notification.queued` / `notification.sent` / `notification.failed` /
  `notification.delivered` / `notification.reply_received`.
- `email.sent` / `email.failed` — **legacy, dual-published** for
  `channel=email` only, for one release, so `patient_timeline` keeps
  recording email comms until it migrates to the generic events.

## Events consumed

- `patient.created`
- `appointment.scheduled` / `appointment.updated` / `appointment.cancelled` / `appointment.checked_in`
  (GitHub #59 — staff arrival alert via `on_appointment_checked_in`, see this file's own
  "Gotchas" section)
- `budget.sent` / `budget.accepted` / `budget.reminder_sent`
- `invoice.sent`
- `prescription.issued` / `payment.recorded` / `credit_note.issued` /
  `treatment_plan.treatment_completed` / `staff_task.created` /
  `lab_order.status_changed` — **B34** (Phase 1 reconciliation D.2).
  The first four enqueue a patient-facing type
  (`prescription_issued` / `payment_recorded` / `credit_note_issued` /
  `treatment_completed`); the last two are staff recipients (the task's
  `assignee_id` / the lab order's `created_by`, resolved to a `User`),
  sent via `to_address` + `force_send=True` + `channels=["email"]`, same
  shape as `copilot_morning_digest` below — `patient_id` stays `None` so
  the patient consent path never runs. All six of these events are now
  transactional (ADR 0019) — **`payment.recorded`'s publisher
  (`payments/workflow.py:336-363`) does pass `db=db`**, since F6 Task
  14 (that was *required* for `treasury`'s own new transactional
  subscriber to the same event, not optional — `EventBus.publish`
  raises `RuntimeError` for every delivery of an event the instant any
  one subscriber declares `db` while the publisher offers none).
  `on_payment_recorded` itself was still own-session for a while after
  that — closed 2026-12-23 as the **second** B34-TX-class fix (GitHub
  #29's sibling): this module is mounted, and so registered as a
  subscriber, before `treasury`, so the old own-session version queued
  and durably committed a "payment received" notification on its own
  independent connection *before* `treasury.events.on_payment_recorded`
  ran on the publisher's own session — a posting failure there then
  rolled back the whole payment, `Payment` row included, while the
  already-committed notification survived regardless. Converted to the
  same `begin_nested()` shape as `on_credit_note_issued`; see
  `on_payment_recorded`'s own docstring in `handlers.py` for the full
  writeup. `treatment_plan.treatment_completed` was the **first**
  instance of this same bug class, converted 2026-12-20 (GitHub #29,
  DF-28 · B34-TX) — the other four (`prescription.issued`,
  `credit_note.issued`, `staff_task.created`, `lab_order.status_changed`)
  were transactional from the start. `on_treatment_plan_treatment_completed`
  runs inside the publisher's session via `begin_nested()` (same shape
  as `on_credit_note_issued`): the prior own-session version could
  commit a "treatment completed" notification that durably survived a
  later rollback of the actual clinical completion in the same request
  — see that handler's own docstring and `tests/modules/notifications/
  test_b34_handlers.py::test_treatment_plan_treatment_completed_
  notification_never_survives_a_rollback` for the full writeup and
  regression coverage. All three publishers of this event
  (`treatment_plan/events.py`'s `on_appointment_completed`/
  `on_treatment_performed`, and `treatment_plan/service.py`'s
  `_finalize_item`) now pass `db=db`. Subscribing to the bare `EventType.TREATMENT_COMPLETED`
  the original B34 roadmap doc named would be dead code — it has zero
  publishers anywhere in the codebase; `TREATMENT_PLAN_TREATMENT_COMPLETED`
  is the event that actually fires for a completed plan item. This module's
  `manifest.depends` now includes `prescriptions`, `staff_tasks`, and
  `lab_orders` for the direct model reads these three handlers need
  (medication lines, task title, lab order detail) beyond what the thin
  event payload carries. **GAP-01** (financial architecture program F5) adds `payments` to the
  same list for the same reason: `on_payment_recorded` loads the real `Payment` row for the
  event's `payment_id` and calls `payments.receipt.PaymentReceiptService.generate_pdf`,
  attaching the result via a new `_receipt_attachment` context key (same convention as the
  existing `_ics_attachment` key — see `channels/email_adapter.py`). A missing/foreign
  `payment_id` is caught and logged as a warning; the notification still sends without the
  attachment rather than being blocked.
- `appointment.updated` fires on any plain field edit (no status change
  — a status change goes through `appointment.status_changed` instead,
  which this module does not subscribe to). `handlers.on_appointment_updated`
  always re-reads the appointment and calls `NotificationGateway
  .retract_appointment_reminders` to retract any reminder already queued
  for the OLD slot; it does not enqueue a new reminder itself — the
  slot-aware `dedup_key` below lets the normal 5-minute sweep
  (`tasks.process_appointment_reminders`) pick up the new `start_time`
  on its own. When `agenda/service.py` detects the edit actually changed
  `start_time` (a real reschedule, not e.g. a `treatment_type` edit), the
  payload additionally carries `rescheduled: true` +
  `old_start_time`/`new_start_time` (ISO) — in that case the handler also
  enqueues `appointment_reschedule`, same consent/settings gating as any
  other type. `on_appointment_cancelled` calls the same retraction helper
  so a cancellation retracts an already-queued reminder too, not just
  stops future sweeps from selecting the appointment (issue:
  `dispatch_outbox` ticks every 45s independently of either handler and
  would otherwise still send a stale queued reminder).
- `gdpr.erasure.executed` is **not** subscribed. The module exposes a
  `NotificationsErasureContributor` (`erasure.py`), pulled by `gdpr`
  inside the erasure transaction: it redacts recipient, subject, body,
  template context and failure text of the patient's messages whose
  channel matches an erased category, and cancels (`skipped`) any
  queued, sending or failed row; the dispatched row stays as the send
  audit (#546, ADR 0038). Transactional.

## Lifecycle

- `removable=False`. Even when SMTP is disabled, the queue/logs surface
  is depended on by the audit feed.

## Known gaps, pending authorization (Stage A, not yet built)

- **Bulk-send safety on `patient.created` — CLOSED.** `on_patient_created` (`handlers.py:446`)
  checks `data.get("suppress_triggered_notifications")` and returns before doing anything else —
  independent of the `welcome` type's own `auto_send` setting, so a clinic that has explicitly
  set `auto_send: true` still gets zero sends from a bulk path. Every bulk creation path
  (`patients/csv_import.py`'s `import_patients`, `migration_import/mappers/patient.py`) passes
  `suppress_triggered_notifications=True` into `PatientService.create_patient`, which threads it
  onto the published event payload. A manual, single-patient `POST /patients` passes no such
  flag, so `welcome`'s own `auto_send` setting governs that path exactly as before. Shared with
  `integrations` (see that module's own note) via the same payload key. See
  `DENTISFLOW_MASTER_SYSTEM_RECONCILIATION_REPORT.md` §Q.56/§Q.58.

## Gotchas

- **`_dispatch_one` revalidates eligibility fresh, immediately before the adapter call — it never
  trusts `enqueue`-time fields alone (fixed 2026-12-19, GitHub #86/#114/#117/#123/#124/#126).**
  `enqueue` resolves consent/channel/address/session/template eligibility exactly once; a row can
  then sit `queued`/`failed` for hours before a dispatch tick reaches it, during which any of
  those can change. `NotificationGateway._revalidate_before_dispatch` re-checks, in order: erasure
  (`to_address == erasure.ERASED_PLACEHOLDER`) → `patient.do_not_contact`/`opted_out_of_type` →
  an appointment reminder's own appointment deadline (`context_data["appointment_id"]`, skipped if
  already started) → one call to `_resolve_channel` for the message's own channel (folds in a
  fresh address, WhatsApp session-window, and WhatsApp template-approval re-check). A fresh,
  different resolved address is adopted onto `msg.to_address` rather than blocked — see
  `CHANGELOG.md` for the full writeup and why that's the correct call for #123. Adding a new
  per-message eligibility condition anywhere in this module? Put it in this function, not as a
  one-off check scattered elsewhere — it is the single place `_dispatch_one` trusts.

- **`get_or_create_clinic_settings`'s SAVEPOINT recovery was silently rolling back the
  caller's earlier work on a genuine race (fixed 2026-12-18, GitHub #33, DF-32).** The
  previous version called `db.add(settings)` *before* entering `async with
  db.begin_nested():` — but `begin_nested()` auto-flushes any already-pending objects as
  part of establishing the SAVEPOINT itself, *before* the SAVEPOINT SQL is even sent. On a
  real race, the conflicting INSERT happened during that pre-savepoint auto-flush, so no
  SAVEPOINT was ever created — confirmed directly via `echo=True` SQL logging (zero
  `SAVEPOINT`/`ROLLBACK TO SAVEPOINT` statements appeared). The function's own explicit
  `await db.rollback()` in the except block made it worse: `Session.rollback()` is
  documented to unconditionally roll back to the *root* transaction
  (`_to_root=True` in its own implementation), discarding any nested transaction
  regardless of whether one already resolved the error — so even on the rare case a
  SAVEPOINT *did* form, this call still wiped it. Fixed by moving `db.add()` to *inside*
  the nested block and removing the extra `rollback()` entirely — `begin_nested()`'s own
  `__aexit__` already leaves the Session immediately usable once the exception has
  propagated past it. `whatsapp_kapso/service.py`'s `_create_identity` already used the
  correct shape (`db.add()` inside the block, no extra rollback) — see that function's own
  docstring for the identical reasoning, independently arrived at. See root CLAUDE.md's
  Backend-patterns section for the general rule. Regression:
  `tests/test_notifications_gateway.py::test_concurrent_settings_creation_never_rolls_
  back_the_callers_earlier_work` — a prior version of this test flushed the competing row
  on the *same* session before calling the function, so the function's own first lookup
  found it and returned early, never reaching the recovery branch at all; now forces a
  real race via a second session + a one-shot lookup patch.

- **A staff recipient (`patient_id=None`) can reach every channel,
  including PUSH (B35a-dep.multichannel, notif_0010).** `_resolve_channel`
  (`gateway.py`) falls back to the caller-supplied `to_address` for
  email/WhatsApp/SMS when `patient` is `None`, same shape email already
  had. WhatsApp still requires an approved Meta template for a staff
  send — never a free-form fallback, same restriction a patient
  proactive send has. PUSH is different: `to_address` alone can't
  resolve which subscriptions to fan out to, so it resolves by
  `recipient_user_id` instead (`CommunicationMessage.recipient_user_id`
  → `OutboundMessage.user_id`) against `notification_push_subscriptions
  .user_id` — a nullable column added alongside the original
  `patient_id`, with a `(patient_id IS NOT NULL) != (user_id IS NOT
  NULL)` CHECK. Register via `PushSubscriptionService.subscribe_staff`
  (self-service endpoints: `POST`/`GET /push/staff-subscriptions`,
  needing only clinic membership — not `notifications.push.*`, which
  several roles don't hold and which would otherwise block exactly who
  this exists for). **Had zero real callers until GitHub #59** (confirmed
  before building on it, not assumed) — `on_appointment_checked_in` is
  the first handler to actually pass `recipient_user_id`/`channels=
  ["push"]` to `enqueue`. The channel/endpoints were correct and ready;
  nothing was broken, there was just no caller yet. Still has **zero
  frontend subscriber anywhere in this app** (no service worker, no
  subscribe-prompt UI, for any staff notification type) — wiring that is
  its own, larger, cross-cutting follow-up, not part of #59's scope.
- **No outbound network calls during a request.** Sending is queued via
  `tasks.py` (APScheduler) so the request transaction can commit
  before the SMTP attempt.
- **Provider abstraction** lives behind `EMAIL_PROVIDER`. `console`
  prints to stdout — use it in dev. In production it is metadata-only
  and reports FAILED (#614), so a missing provider is loud but never
  claims delivery.
- **Templates are i18n-aware** (Spanish UI strings). Never hardcode
  copy in handlers — use a template.
- **Template context that needs a query lives in `service.py`, once.**
  `budget_treatments_context(db, budget_id)` builds the `treatments`
  table `budget_sent.html` renders. It used to exist twice — in
  `handlers.py` for the event-driven enqueue and in `router.py` for the
  manual send — and the copies diverged: one read `catalog_item.name`,
  which the model does not have (#527). Call the helper; do not inline
  a second loop.
- **Locale resolution order**:
  1. Patient preference (``NotificationPreference.preferred_locale``).
  2. Clinic-wide default (``clinic.settings.communication_language``).
  3. ``DEFAULT_COMMUNICATION_LOCALE`` ("en", corrected 2026-12-19 — was
     "es") if neither is set.
  Encapsulated in ``service.resolve_clinic_communication_locale``.
  The clinic-wide setting is owned by this module — UI lives at
  ``/settings/communications/language`` (registered via
  ``frontend/plugins/settings.client.ts``). Every other module that
  independently duplicates this same "clinic setting, else default"
  fallback (``payments.router._resolve_receipt_locale``,
  ``budget.public_router``/``budget.workflow`` — all three forbidden by
  ADR 0010/0003 from importing this module's constant directly) must
  default to ``"en"`` too, for the same reason this constant does —
  otherwise the same payment/budget/email can render in different
  languages depending on which code path produced it, exactly the class
  of bug GitHub #63 (DF-62) was filed against.
- **Preferences are per-patient + per-event-type.** Honour them before
  enqueueing. The types are `NotificationType` in `models.py`: a new
  `notification_type` is added there (and to the clinic `settings`
  default) or `test_every_enqueued_type_is_in_the_vocabulary` fails. An
  absent key reads as consent, which is why the write is closed (#683).
  An explicit opt-out (a type, a channel, `do_not_contact`) holds under
  `force_send`; only the clinic's `enabled` / `auto_send` gate is
  bypassable. The patient card renders the types from
  `useNotificationSettings().notificationTypes`.
- **Appointment reminder `dedup_key` is keyed on the appointment's
  `revision`, not just the appointment id, and never on the raw
  `start_time` (corrected 2026-12-19, GitHub #88/DF-87).** `tasks.py`
  builds it as `appointment_reminder:{appointment_id}:{revision}`
  (`CommunicationMessage.dedup_key`, a free-form `String(200)` column —
  no migration needed for this shape; `Appointment.revision`, added by
  `ag_0008`, is the migration). Keying on the id alone would permanently
  block a fresh reminder after a reschedule, since one was already sent
  for the old slot under the same appointment id — but the original fix
  keyed on `start_time.isoformat()` directly, which has its own
  collision: rescheduling A -> B -> back to A reuses the exact key slot
  A already had from before the first move, permanently blocking a
  fresh reminder for the returned-to slot. `revision` (incremented
  exactly once per genuine reschedule, in `AppointmentService
  .update_appointment` — never for a field-only edit) gives every
  distinct scheduling decision its own key regardless of whether the
  destination slot was used before. `handlers.on_appointment_updated`
  only calls `retract_appointment_reminders` when the event actually
  carries `rescheduled: true` — retracting unconditionally on every
  field-only edit used to mark the still-current revision's row
  `skipped`, permanently occupying that key (`enqueue`'s dedup check is
  status-agnostic), so no reminder could ever go out for that
  appointment again. The id comes first in the key and is a fixed-length
  UUID string, so `retract_appointment_reminders`'s
  `LIKE 'appointment_reminder:{id}%'` match (gateway.py) is unambiguous
  — it can never spill onto a different appointment's row. The same
  `revision` is also the ICS `SEQUENCE` for calendar invites (GitHub
  #89/DF-88) — see `core/email/ics.py`'s module docstring and
  `appointment_calendar_context`'s callers (`handlers.py`, `tasks.py`),
  all of which now pass `sequence=appointment.revision` instead of a
  hardcoded `0`/`1`.

- **Explicit scheduled sends (GitHub #52, DF-51 · B25): `enqueue`'s `scheduled_at` composes with
  quiet hours, it doesn't bypass them.** The quiet-hours check (`_quiet_hours_resume_at`) is
  evaluated against the *scheduled* instant, not against "now" at enqueue time — a message
  scheduled for 2am during a clinic's quiet-hours window still defers to the window's end, not to
  2am sharp. A naive `scheduled_at` is treated as UTC; a past/present value clamps to "now" rather
  than looking like an overdue backlog item. `NotificationGateway.cancel_scheduled` deliberately
  uses a plain (blocking) row lock, not `dispatch_outbox`'s own `skip_locked` — see that method's
  own docstring for why that specific asymmetry is what makes the two race-safe against each
  other, not a copy-paste inconsistency.

- **Multiple reminder offsets (GitHub #53, DF-52 · B32): the dedup_key only gains an `:{offset}`
  suffix when more than one offset is configured.** `settings.appointment_reminder
  .offsets_hours_before` (list) takes priority over the scalar `hours_before` when present;
  `tasks.process_appointment_reminders` falls back to `[hours_before]` otherwise. A clinic that
  never sets the list field — the overwhelming majority — keeps the *exact* legacy
  `appointment_reminder:{id}:{revision}` key forever, specifically so a row already queued by a
  pre-#53 sweep still reads as "already queued" rather than getting duplicated. Only once a
  clinic configures 2+ offsets does the key become `appointment_reminder:{id}:{revision}:{hours}`
  for every one of its offsets. `retract_appointment_reminders`'s `LIKE 'appointment_reminder:
  {id}%'` match needed no change — the id-only prefix already retracts every offset's pending row
  on a genuine reschedule/cancellation.

- **Per-type channel routing (GitHub #54, DF-53 · B33): `_clinic_channels` takes an optional
  `notification_type` and checks `settings[type].channel_order` before the clinic-wide
  `preferred_channel`/`fallback_enabled` pair.** Restricted to `email`/`whatsapp` — SMS is
  deliberately excluded from this override (validated at the `PUT /settings` write, 422 on `sms`;
  also filtered defensively at read time). An explicit `channels=` param on `enqueue` always
  short-circuits `_clinic_channels` entirely (`channels or _clinic_channels(...)`), so a caller's
  own manual channel choice is never silently replaced by a per-type auto-routing rule. `POST
  /notifications/send`'s own upfront recipient check had to be generalized alongside this: it used
  to assume "no explicit `channels` field ⇒ email is the only possible wire," which stopped being
  true once the resolved routing (per-type or clinic-wide) can pick WhatsApp first with no
  `channels` param at all — it now checks against `effective_channels = data.channels or
  NotificationGateway._clinic_channels(db, ctx.clinic_id, data.notification_type)`.

- **Email template rendering is sandboxed (`jinja2.sandbox.SandboxedEnvironment`, found and
  fixed while implementing GitHub #155) — never revert this to a plain `Environment`.**
  `EmailService._jinja_env` renders both the trusted file-based system templates AND clinic-
  authored overrides/custom templates via `from_string()` on the exact same instance — any
  account holding `notifications.templates.write` can supply `body_html`/`body_text`/`subject`
  directly. A plain `Environment` only autoescapes *interpolated data*; it has no defense at all
  against a malicious *template author*, and a classic Jinja2 SSTI payload
  (`''.__class__.__mro__[1].__subclasses__()`) executes arbitrary Python the next time that
  template renders. Confirmed exploitable under a plain `Environment` directly (not assumed)
  before applying the fix. See `tests/test_email_template_sandboxing.py`.

- **Draft/published/archived lifecycle (GitHub #155): `get_template` (the send-time lookup)
  requires `status == "published"`, not just `is_active`.** The two flags are independent and
  both pre-date and post-date this change on purpose: `is_active` is the older, simple per-row
  on/off toggle (unchanged, still exposed in the edit form); `status` is the new 3-state
  lifecycle (`create_template`/`update_template` default it to `"published"` — every pre-#155
  caller and row keeps behaving exactly as before). A draft or archived row can still be read/
  edited/previewed by an admin (`get_template_by_id` has no status filter — it's for the admin
  CRUD surface, not the send path) but never resolves for a real send. `publish_template` is the
  one place a draft's content is actually validated against activation rules — authoring a draft
  deliberately skips that check, so an admin can save incomplete work-in-progress.

- **Custom (non-catalog) template variable validation is a *different* function from the
  catalog-key one, not an extended branch of it (GitHub #155).**
  `validate_required_variables` (existing, catalog keys only) introspects the real Jinja *file*
  on disk and does a substring check — there is no file for a custom key, so it silently
  validates nothing for one, by design (pre-#155 behavior, confirmed before touching anything).
  `validate_custom_variable_schema` (new) is the custom-key counterpart: a typed, AST-based check
  (`EmailService.required_variables_from_source`, parsing the template's own un-saved source
  directly) against the template's own declared `required_variables` column — the two never run
  on the same template (`_validate_for_activation` picks one or the other by
  `template_key in EMAIL_TEMPLATE_KEYS`).

- **`NotificationTemplateVersion` snapshots the *pre-change* content, not the post-change
  content (GitHub #155) — don't "simplify" this to snapshot after `setattr`.**
  `update_template` calls `_snapshot_version` *before* applying `data` onto the live row, so the
  version row captures what the template used to say. `create_template`/`duplicate_template`
  snapshot immediately after construction instead — there, the "pre-change" state and the
  initial content are the same thing (version 1). An update with no real content change (e.g.
  only toggling `is_active`) does not snapshot at all — `content_changed` compares each of
  `subject`/`body_html`/`body_text`/`description`/`required_variables` against the live row's
  current value first.

## Related ADRs

- `docs/adr/0001-modular-plugin-architecture.md`
- `docs/adr/0003-event-bus-over-direct-imports.md`

## CHANGELOG

See `./CHANGELOG.md`.
