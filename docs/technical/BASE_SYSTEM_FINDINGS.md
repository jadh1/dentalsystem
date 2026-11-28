# Base System Findings Register

Status: investigation only, as of this writing. Nothing in this register has
been implemented, repaired, activated, committed, or deployed. This is the
single, permanent, cumulative home for every finding from the base-system
audit — it replaces, not supplements, all earlier partial lists. The SaaS
owner dashboard's scope is now deliberately narrow — see
`FUTURE_SAAS_OWNER_DASHBOARD.md` — because organization/location/department/
tenant-isolation/location-switching/custom-permission work has been
reclassified as **base-system** scope per explicit correction, below.

Every finding carries a **Disposition** (Implement / Deferred — approved /
Verify / Resolved) and a **Phase** (1–8, `BASE_SYSTEM_REPAIR_PLAN.md`), so
nothing here is left floating without a plan to either build it, defer it on
the record, verify it, or close it out.

**Roadmap restructuring overlay (added, nothing below removed or
renumbered):** per the "existing system first, new functionality last"
execution policy, every finding below now also carries a **Policy
Classification (A–F)** and a **Revised Phase (1–12)** — the full per-finding
table, dependency list, and current-status column is
`BASE_SYSTEM_ROADMAP_RESTRUCTURE_REPORT.md`; this document's own Disposition/
Phase columns below are unchanged and still authoritative for the original
investigation record. Headline corrections from that overlay: **B1–B7**
(organization/location foundation) move to **Revised Phase 4**; **B15, B16,
B35a** (architectural weaknesses) move to **Revised Phase 3**; **B34**
(notification events for already-existing workflows) moves out of old Phase
4 into **Revised Phase 2** (it completes existing workflows, it is not new
functionality); **B12, B19/C3** (backend-complete, frontend-missing items)
move to **Revised Phase 6**; **B21** (Resend/SES/Brevo) is **reclassified
from B to E** and moves to **Revised Phase 10** — it is an additional
external email integration beyond the one approved decision ("unified SMTP
infrastructure with Mailpit"), which the restructuring mandate's integration
policy explicitly disallows introducing before the existing-system
completion gate passes. B36–B45 (Smart Patient Arrival) and B8 (online
booking) stay at Revised Phase 10 as genuinely new functionality, per the
mandate's own list — B36 (manual check-in, already production) is the one
exception and continues to be verified/repaired as existing functionality.

**Phase 2 progress** (organization/location/department/tenant-isolation
work reclassified into base-system scope above) is tracked live in
`BASE_SYSTEM_PHASE2_FOUNDATION.md`, not duplicated here — this register
stays the historical findings record.

**Correction carried over from the prior pass:** "before/after clinical
image pairing" was wrongly flagged missing earlier in this investigation. It
is fully built (`Document.paired_document_id`, mirrored pairing,
`pair_status` gallery filter, `media.pair_created`/`pair_removed` events).
Not re-listed here.

---

## A. Confirmed defects (bugs in currently-shipped code)

**Status: Phase 1 implemented and verified, closure pass complete.** All
seven, plus one same-family sub-finding (A1c), are fixed in the working
tree (not committed — authorization covered implementation, not
commit/push) with passing regression tests and zero regressions across
the full affected cross-module suite (342 tests after the closure pass).
**A2 and A4 are conditionally closed, not unconditionally closed**: both
have a verified-complete fix for the cases a real, checked provider
capability supports (notifications' own ambiguous-sending recovery; A4's
reconciliation; Google Calendar's client-chosen-id reconciliation), and an
explicitly registered, not-yet-built Phase 2 dependency for the cases no
verified capability covers (Outlook/Microsoft Graph's ambiguous-creation
window; the calendar-selection-change gap) — see `BASE_SYSTEM_ROOT_CAUSE_
ANALYSIS.md` Part 6 §2 for the exact acceptance criteria. A3's fix is
complete for the patient/staff-facing duplicate (real, atomic, DB-
constraint-backed); its audit-record duplicate-prevention is best-effort,
not atomic (Part 6 §3). Full root-cause tracing, shared-cause analysis,
runtime evidence, and the implementation record: `BASE_SYSTEM_
ROOT_CAUSE_ANALYSIS.md`, Parts 1, 4, 5, and 6.

| # | Defect | Evidence | Disposition |
|---|---|---|---|
| A1 | Clinic-level email "disabled" setting is not respected | `core/email/service.py: EmailService.send()` — when `create_provider_for_clinic()` returns `None` for `settings.provider == "disabled"`, the caller's `if clinic_provider:` guard is false, so `provider` stays `self.provider` (the **global** provider) and the email sends anyway. **Shares its root cause with A7** — see root-cause doc. Fix has two parts: `EmailAdapter.supports()` corrected (closes this for every gateway-routed send) *and* `EmailService.send()` itself refusing the global fallback for clinics with `provider="disabled"` (closes this for the four direct, non-gateway callers: password reset, verifactu cert-expiry alerts, the copilot digest, and `/test` below). | **Resolved — implemented and verified** (see `BASE_SYSTEM_ROOT_CAUSE_ANALYSIS.md` Part 5 for the full implementation record) |
| A1c | `POST /test` email-verification endpoint silently tests the global provider, never the clinic's own settings | `notifications/router.py: test_email_connection` takes a `ClinicContext` and a clinic-scoped permission, but never passes `clinic_id` to `NotificationService.test_email_connection()` / `email_service.send()`. A clinic admin verifying "is email working for my clinic" gets a misleading success from the global/console provider while their own broken per-clinic SMTP goes untested. Found while tracing A1's defect family — same underlying class (per-clinic email configuration not correctly threaded through every path), filed as a sub-finding rather than a new top-level bug to avoid double-counting the same underlying requirement. Distinct from the already-correct `POST /smtp-settings/test`, which is unaffected. | **Resolved — implemented and verified** (see `BASE_SYSTEM_ROOT_CAUSE_ANALYSIS.md` Part 5 for the full implementation record) |
| A2 | Messages can get permanently stuck in `sending`, and a naive fix risks duplicate delivery | `notifications/gateway.py:393-399` — status flips to `sending` and commits *before* the network call, then a crash leaves the row stuck forever (the code's own comment names the gap: "sweep 'sending' rows... back to 'failed'"). **Correction incorporated:** a blind timeout-based sweep is not safe on its own — if the provider actually accepted the send before the crash, retrying produces a genuine duplicate message to the patient. The repair must distinguish "never reached the provider" from "provider accepted, status update lost" before resubmitting — e.g. by recording a provider-side idempotency/request token at commit time (SMTP has none natively; WhatsApp/SMS providers that return a message id can be checked for an existing send before retry) or by treating ambiguous cases as `needs_manual_review` rather than silently auto-resending, and never by switching channels automatically on an ambiguous outcome. **Same defect class confirmed present in `calendar_sync`'s own dispatch loop** (a crash between a successful `create_event` and the commit that records `external_event_id` would duplicate-create on retry) — same fix shape, applied in each module's own dispatcher, not a new shared service. | **Resolved — implemented and verified** (see `BASE_SYSTEM_ROOT_CAUSE_ANALYSIS.md` Part 5 for the full implementation record) |
| A3 | Copilot morning digest bypasses the outbox entirely | `copilot/tasks.py:173` calls `EmailService().send_templated()` **directly** — never `NotificationGateway.enqueue`. No consent check, no `dedup_key`, no retry/backoff, no audit row. **Compounds with the scheduler-safety gap** (see C5/architectural weaknesses): `copilot_morning_digests` also has zero row-locking, so under multiple replicas the digest can be sent twice to every recipient at every clinic — one fix (route through the gateway) closes both exposures at once. **Regression risk confirmed by runtime evidence:** 11 existing tests in `test_copilot_digest.py` currently pass while asserting the *old*, bypassing call path — they require deliberate rewriting as part of this fix, not just supplementing. | **Resolved — implemented and verified** (see `BASE_SYSTEM_ROOT_CAUSE_ANALYSIS.md` Part 5 for the full implementation record) |
| A4 | Calendar event mapping is never cleaned up on professional reassignment | **Root cause corrected, per explicit instruction not to assume the originally-proposed fix was sufficient.** `calendar_sync/service.py: _dispatch_one()` branches only on `appointment.status`; it has no condition comparing the mapping's owning professional (`connection.user_id`) against the appointment's *current* `professional_id`. Carrying the appointment's previous `professional_id` through the event payload (the originally proposed fix) is not enough on its own — on direct inspection, the dispatcher's existing `else` branch would **update** the old professional's external event with the new professional's patient data, rather than leaving it merely stale, which is worse (an active information-disclosure exposure, not just an orphaned row). **Corrected fix needs no payload change at all**: add one condition to `_dispatch_one`, symmetric with its existing cancellation branch — `connection.user_id != appointment.professional_id` → delete the external event, same as the cancelled case. Full reasoning: `BASE_SYSTEM_ROOT_CAUSE_ANALYSIS.md` Part 1. | **Resolved — implemented and verified** (see `BASE_SYSTEM_ROOT_CAUSE_ANALYSIS.md` Part 5 for the full implementation record) |
| A5 | Notification settings are never initialized automatically | No code seeds `ClinicNotificationSettings`/`ClinicSmtpSettings`/`ClinicChannelSettings` at clinic creation. `_clinic_channels()`'s own comment: `# ponytail: missing row ⇒ email-only` — until an admin happens to visit the settings page once, every other configured channel (WhatsApp, SMS, Push) is silently suppressed clinic-wide. Reclassified from "missing functionality" to a **defect**: a new clinic is in a silently degraded state by default, not merely missing an optional feature. **Runtime-confirmed**: `test_clinic_channels_missing_settings_row_is_email_only` passes today, encoding the bug as the current expected contract — repair requires updating this test's expectation, not only adding a new one. **Explicit correction incorporated:** the fix auto-creates the row with the same inert defaults a clinic has today — it must not "activate" any channel the clinic never configured. | **Resolved — implemented and verified** (see `BASE_SYSTEM_ROOT_CAUSE_ANALYSIS.md` Part 5 for the full implementation record) |
| A6 | SMS delivery reports false success | `sms_gateway/providers.py`: the only registered provider, `LogSmsProvider`, logs the message and returns success — "Sends nothing." **Runtime-confirmed as a deliberate, by-design dev/test affordance** (its own docstring states the purpose; `test_adapter_log_provider_sends` passes). The actual defect is narrower than "the placeholder lies": nothing distinguishes intentional dev/test use from an operator leaving it running in production by omission. Fix: a loud, explicit "provider: log (not a real carrier)" state in the unified integration-health view (Phase 5), not a behavior change to the placeholder itself, which would break its legitimate purpose. | **Resolved — implemented and verified** (see `BASE_SYSTEM_ROOT_CAUSE_ANALYSIS.md` Part 5 for the full implementation record) |
| A7 | Unavailable/disabled email prevents eligible alternative-channel selection | **Restored — previously omitted from this register; same root cause as A1.** `notifications/channels/email_adapter.py: EmailAdapter.supports()` unconditionally `return True`, unlike every sibling adapter (`sms_gateway`, `whatsapp_kapso`, `whatsapp_webhook`, `push`, and payments' `razorpay`), each of which correctly checks real per-clinic configuration state. Because the channel resolver believes email is always viable, it never advances to a correctly-configured WhatsApp/SMS/Push channel when email is actually disabled or unconfigured for a clinic — the message is enqueued as `channel="email"`, reaches dispatch, and dies there. **Runtime-confirmed by an asymmetry in existing coverage, not merely by source inspection**: `test_clinic_channels_fallback_skips_unavailable_whatsapp` passes (the WhatsApp-unavailable direction works, because `KapsoAdapter.supports()` is correct); no equivalent email-unavailable test exists, and none could pass today without first fixing `EmailAdapter.supports()`. Fixing `EmailAdapter.supports()` to check real availability resolves this bug directly, and resolves A1's exposure through the gateway path as a side effect. | **Resolved — implemented and verified** (see `BASE_SYSTEM_ROOT_CAUSE_ANALYSIS.md` Part 5 for the full implementation record) |

---

## B. Missing functionality

### B.1 — Base-system architecture: organization, locations, departments, tenant isolation

**Correction:** these belong to the base system, not the future SaaS
dashboard. Only platform administration, commercial provisioning,
subscriptions, licensing, trials, hosting billing, and centralized
customer management stay out-of-scope here — see
`FUTURE_SAAS_OWNER_DASHBOARD.md`.

Current state, confirmed by direct inspection: `Clinic` (`core/auth/models.py:20`)
is a single flat entity — no `Organization` model groups multiple clinics
under one business owner; `Cabinet` is a room within one clinic, not a
location; there is no `Department` concept anywhere. `ClinicMembership`
(`core/auth/models.py:190`) already permits one user to hold memberships at
more than one clinic (unique on `clinic_id, user_id`, not on `user_id`
alone) — the data model has a seed for multi-location membership already,
just nothing built on top of it. The frontend never uses that capacity:
`useClinic.ts: fetchClinic()` — comment, verbatim: *"Get user's clinics (for
MVP, we just use the first one)"* — `currentClinic.value = response.data[0]`.
There is no clinic/location switcher UI anywhere in the frontend.

| # | Item | Disposition |
|---|---|---|
| B1 | `Organization` model — the business entity that owns one or more clinic locations | Implement — Phase 2 |
| B2 | Multiple clinic locations as a first-class concept under one organization (today "clinic" conflates "business" and "location" into one row) | Implement — Phase 2 |
| B3 | Optional custom departments within a location | Implement — Phase 2 |
| B4 | Employee assignment to specific locations/departments | Implement — Phase 2 |
| B5 | Tenant isolation enforcement across organization/location boundaries — new data-model surface, so isolation must be verified, not assumed (see E-series) | Implement — Phase 2, Verify — Phase 8 |
| B6 | Location-switching UI (frontend currently hardcodes "first clinic") | Implement — Phase 2 |
| B7 | Custom permissions scoped to a location/department (distinct from, and layered on top of, the existing clinic-wide custom-role work in B19) | Implement — Phase 2 |

### B.2 — Reliability/automation gaps carried from the prior pass (non-defect)

| # | Item | Evidence | Disposition |
|---|---|---|---|
| B8 | Online booking widget (patient self-service scheduling) | Only a public **check-in** endpoint exists (`agenda/router.py` `/public/check-in/{token}`); no patient-initiated booking. | Implement — Phase 4 |
| B9 | Multiple catalog nomenclatures (RCOE / CCAM / CDT-ADA) | `docs/technical/todos.md:295` still marks this unbuilt; zero code hits. | Implement — Phase 3 |
| B10 | Catalog packages/bundles | Zero hits anywhere in `catalog`. | Implement — Phase 3 |
| B11 | Catalog CSV import/export (standalone feature) | Zero hits in `catalog`; `migration_import`'s catalog *mapping* is a different-purpose, one-time legacy import. | Implement — Phase 3 |
| B12 | Agent-approval frontend UI | Backend `/agents/approvals` is real; zero consuming page in the copilot frontend. | Implement — Phase 3 |
| B13 | Backup & DR — point-in-time/WAL recovery, cross-region replication, one-click restore, automatic encryption-at-rest | Confirmed absent; only manual, operator-driven `age` encryption is documented. | Implement — Phase 7 |
| B14 | Scheduled/cron trigger for AI agent execution | No scheduler job calls `POST /agents/{id}/run`. **Explicitly resolved per correction:** not pursued as base-system work. No confirmed business requirement exists for unattended, scheduled agent runs; building a trigger for it speculatively would be the same mistake as the AI reminder agent below. Revisit only if a concrete workflow names a specific need. | **Deferred — approved, not pursued (see D4)** |
| B15 | Event bus has no durability/replay | `core/events/bus.py`: handlers "run inline," no persisted event log. **Full inventory now complete** (`BASE_SYSTEM_ROOT_CAUSE_ANALYSIS.md` Part 2): 87 handler registrations across 23 modules, 54 own-session, 42 of those concentrated in `patient_timeline` alone — the dominant, concrete risk (a permanently incomplete patient record on failure), not evenly spread. Design: reuse the outbox pattern already proven twice (`notifications`, `calendar_sync`), applied as an opt-in mode at the event-bus level, built once and targeted first at `patient_timeline`. | Implement — Phase 2 (after E4) |
| B16 | Multi-replica scheduler has no distributed coordination | `core/scheduler.py` uses a single in-process `AsyncIOScheduler()`, no leader election/distributed lock. **Full inventory now complete** (root-cause doc Part 2): of 14 scheduled jobs across 9 modules, 5 already use the proven `FOR UPDATE SKIP LOCKED` pattern (safe), `verifactu`'s job uses plain `with_for_update()` (correctness-safe, not throughput-optimal), `treatment_plan`'s job is safe because its action is idempotent by construction, `budget`'s 3 jobs and `copilot`'s digest have **no row-claim and no confirmed idempotency** (real duplicate-processing risk under multiple replicas), and `imaging_viewer`'s filesystem-watch job has no DB row to claim at all (its own file-claim atomicity is E10, below). **Explicit correction incorporated:** a single advisory lock does not resolve every case — design is per-job, built primarily by extending the already-proven row-claim pattern to the unprotected jobs, not one generic mechanism. | Implement — Phase 2 (after E3) |
| B17 | No logo *image* in notification emails | `Clinic.logo` reaches PDF letterheads only; `base.html`'s header renders `clinic_name` as text, no `<img>`. | Implement — Phase 6 (folded into B18) |
| B18 | No centralized, reusable branding configuration | Logo, colors, sender identity, reply-to, footer, patient-facing links are scattered or absent; nothing is "configure once, applies everywhere." | Implement — Phase 6 |
| B19 | Custom-role management frontend UI | Backend 100% complete and tested (`core/auth/router_roles.py`, `/api/v1/roles`, 24/24 tests pass); zero frontend consumer; `admin.rolesRead`/`rolesWrite` constants defined, never used. **Correction incorporated:** completing this UI is necessary but not sufficient to activate `RBAC_FROM_DB` — see D1 and E5. | Implement — Phase 3 |
| B20 | Accessibility testing | No axe-core, no a11y-specific test files. Folded into the broader UI-quality item, B29. | Implement — Phase 6 |

### B.3 — Communications & integrations automation (Phase 5, expanded scope)

**Correction incorporated:** Phase 5 is not email-only. All items below reuse
the existing gateway, event bus, provider abstractions, and each
integration's own domain-specific outbox/staging table (the WhatsApp staged-
events table, the calendar sync mapping table, the SMS/telephony adapters) —
repairing and extending in place, never a parallel system.

| # | Item | Evidence / scope | Disposition |
|---|---|---|---|
| B21 | Resend / Amazon SES / Brevo native API providers | Zero code (`boto3` already a dependency for S3; no new dependency needed for SES). Custom SMTP already fully works — this item is additive, not a replacement. | Implement — Phase 5 |
| B22 | Plain-text (`.txt`) email alternatives | Only 3 of 13 template keys have any `.txt` file, in a subset of locales. | Implement — Phase 5 |
| B23 | Bounce/complaint webhook for email | No inbound delivery/bounce webhook exists for any email provider (unlike WhatsApp's own `/webhook`). | Implement — Phase 5 |
| B24 | **Unified** integration health view — all channels, not email alone | Today: a binary `ClinicSmtpSettings.is_verified` flag for email, no equivalent surfaced view for WhatsApp/SMS/Telephony/Calendar/Copilot's OpenRouter connection. | Implement — Phase 5 |
| B25 | General-purpose scheduled/future-dated notification delivery | Only the hardcoded appointment-reminder sweep exists. | Implement — Phase 5 |
| B26 | Template preview + explicit "restore defaults" action | No `preview` route; `DELETE /templates/{id}` implicitly restores the default with no named action/UI. | Implement — Phase 5 |
| B27 | WhatsApp/Kapso onboarding and template automation | Template sync (`KapsoService.sync_templates`) is **manual-click-only** — confirmed via `get_scheduled_jobs()`, which schedules the staged-event processor and the retention purge but never a periodic template sync. A clinic that gets a new HSM template approved in Meta Business Manager is invisible to Dentisflow until someone clicks "sync." Onboarding itself (connect credentials, verify, first sync) is a manual multi-step settings flow with no guided/one-time wizard, unlike the email onboarding this plan builds in Phase 5. | Implement — Phase 5 |
| B28 | Real SMS delivery + dynamic templates | Closes the gap A6 defines as a defect (false success) by wiring a real production SMS provider via the module's own existing `register_provider()` extension point, and letting SMS use per-type templates the same way email does today. **Correction incorporated:** the module's own code comment names Twilio only as an illustrative example of the extension point — production provider selection (coverage, pricing, deliverability by region) is an open business decision requiring its own evaluation, exactly as Resend/SES/Brevo are treated for email, not a foregone conclusion. | Implement — Phase 5 |
| B29 | Telephony connectors + missed-call automation | `call.missed` is a real `EventType` (`telephony/service.py`) with zero notification handler consuming it — no auto-notification to staff, no auto-queued callback task. **Depends on B35a below** — see correction. | Implement — Phase 5 |
| B35a | Staff-recipient notification channel model does not exist | **New finding, per explicit correction not to force staff notifications through the patient-oriented gateway without verifying recipient semantics.** `NotificationGateway.enqueue()`'s entire consent/preference/address-resolution path is patient-shaped (`patient_id`, `NotificationPreference`, `patient.email`/`patient.phone`); confirmed on inspection of `_resolve_channel` that WhatsApp/SMS/Push all hard-require a `Patient` and cannot resolve a staff recipient at all. **Email-only staff alerts can reuse the gateway safely today** (via `to_address` with `patient_id=None`); WhatsApp/SMS/Push staff alerts (needed by B29's missed-call automation and B34's `staff_task.created` notification) require a staff contact-channel/preference model that does not exist and must be designed, not assumed into existence by routing through patient-shaped code. | Implement — Phase 4 (prerequisite for B29, B34's staff_task item) |
| B30 | OpenRouter automatic usage monitoring | `CopilotSettingsService.refresh_provider_usage()` exists but is **on-demand only** (`POST /provider-usage/refresh`) — confirmed via `get_scheduled_jobs()`/`tasks.py`, no scheduled job calls it. No proactive "approaching your key limit" signal exists; a clinic finds out it's rate-limited only when a send already fails. | Implement — Phase 5 |
| B31 | Quiet hours | Notification sends (reminders, digests) have no clinic-local "do not send between X and Y" setting — a reminder can fire at 2am local time today. | Implement — Phase 5 |
| B32 | Multiple reminder offsets | Only one fixed pre-appointment offset exists; clinics commonly want e.g. a 48h + a 2h reminder, not one. | Implement — Phase 5 |
| B33 | Per-event channel routing + explicit provider selection | Channel resolution today is clinic-wide (`preferred_channel` + `fallback_enabled`), not configurable per `NotificationType` — a clinic cannot say "reminders via SMS, invoices via email" without changing the clinic-wide default. | Implement — Phase 5 |
| B34 | Missing notification events for existing business workflows | Cross-referencing the ~70-event `EventType` vocabulary against the 8 events `notifications` subscribes to: **`prescription.issued`** (patient never told a prescription is ready), **`lab_order.status_changed`** (patient/staff never told lab work arrived), **`payment.recorded`**/**`credit_note.issued`** (no receipt notification, unlike `invoice.sent`), **`staff_task.created`** (assignee never notified). A post-visit "treatment completed, thank you" `NotificationType` doesn't exist at all. **Correction incorporated:** `inventory.low_stock` → automatic staff notification was removed from this list — see D5; inventory automation beyond the existing reorder-suggestion review workflow (`inventory_reorder` module, which already exists and computes suggestions + draft POs from consumption/lead-time data) is explicitly excluded per prior product decision, not a gap to close. | Implement — Phase 4/5 |
| B35 | Copilot `#332` sub-items | Already deferred in source (`copilot/CHANGELOG.md`): redaction relaxation, tool-use-incapable 422, per-clinic `base_url`. **Explicitly resolved per correction:** see D6. | **Deferred — approved (see D6)** |

### B.4 — New product requirement: Smart Patient Arrival, Check-in & Queue Management

**Existing foundation, confirmed by direct inspection** (reuse, extend — do
not replace):

- `agenda/router.py`: `POST /public/check-in/{token}` — unauthenticated,
  rate-limited (20/min per IP + 5/15min per token), token rides the URL path
  (never a query string, so proxies/Referer can't leak it), 15-minute expiry
  for counter QRs / end-of-clinic-day for reminder links, idempotent replay
  (re-scanning an already-checked-in appointment returns 200 with current
  status, never an error), time-window validated (2h before start to 1h
  after end, ADR 0037), and — critically — `mint_checkin_token(appointment.id,
  clinic_id, source="counter")` **already carries a `source` parameter**.
  This is the exact seam a multi-method check-in design needs; it already
  exists.
- Status machine: `scheduled → confirmed → checked_in → in_treatment →
  completed` (plus `cancelled`/`no_show`) is real and event-driven
  (`EventType.APPOINTMENT_CHECKED_IN`, etc.) — the "patient journey through
  treatment completion" the new requirement asks for is largely this
  existing machine, not a new one.
- **Confirmed absent:** any queue/waiting-room/waiting-time concept. Zero
  hits anywhere in `agenda` for "queue," "waiting room," or "waiting time."

**Design requirement (not implementation):** one centralized,
authoritative check-in service — extending `mint_checkin_token`'s existing
`source` parameter to `"qr" | "nfc" | "kiosk" | "wifi" | "mobile"` alongside
today's `"counter"` — so every arrival method produces the exact same
`CheckinResultResponse`, goes through the exact same status-machine
transition, and is auditable identically regardless of method. Each method
layers on top of the one service, never forking its own logic:

| # | Method | Design note |
|---|---|---|
| B36 | Manual (existing) | Already production — no change to this path. |
| B37 | QR code | Already has the rendering primitive (`render_checkin_qr`) for the counter case; extend to patient-facing reminder-link QRs if not already covered. |
| B38 | NFC | New `source="nfc"` — same token-mint/verify path, different physical trigger (tap vs scan). |
| B39 | Self-service reception kiosk | New `source="kiosk"` — a shared, authenticated-by-location device; needs its own identity-verification step (e.g. patient confirms name/DOB on-screen) since the device itself isn't the patient's. |
| B40 | Optional authenticated Wi-Fi arrival detection | New `source="wifi"`. **Explicit design constraint, per correction: Wi-Fi connection alone must never be treated as proof of identity or arrival.** It is at most a *signal* that something on the clinic's authenticated network associated with a patient's session exists — it still requires the same identity-verification and appointment-matching step as every other method before a status transition fires, and must be clearly distinguishable in the audit trail as a lower-confidence signal pending confirmation, not an automatic check-in. |
| B41 | Future: consent-based mobile arrival detection | Explicitly future/out-of-build-now — flagged so the design above (source-parameterized, one service) doesn't foreclose it, not scoped further here. |

Cross-cutting requirements for the one service, all methods: identity
verification, appointment matching, tenant/location isolation (ties to B5),
explicit patient consent (required before any location/geofence-based
signal is used, never assumed), deduplication (a patient scanning twice, or
two methods both firing, must resolve to one check-in — the existing
idempotent-replay behavior is the right pattern to extend), and manual
staff correction (a wrong/failed auto-detection must be correctable without
a workaround outside the service).

Automation requirements: notify assigned staff on check-in (new — ties to
B34's notification-event gap), track waiting time (new — first "queue"
concept in the system, built on the `checked_in_at` timestamp the status
machine already records), request outstanding forms if any are pending
(new — ties to whatever the patient-intake/consent-forms capability already
tracks), and carry the patient through to treatment completion using the
existing status machine (no new states needed beyond what already exists).

| # | Item | Disposition |
|---|---|---|
| B42 | Centralized multi-method check-in service (B36–B41 above) | Implement — Phase 4 |
| B43 | Queue/waiting-time tracking | Implement — Phase 4 |
| B44 | Staff auto-notification on check-in | Implement — Phase 4 (reuses B34's notification path) |
| B45 | Outstanding-forms request on arrival | Implement — Phase 4 |

### B.5 — UI quality

| # | Item | Disposition |
|---|---|---|
| B46 | Professional UI consistency, mobile responsiveness, English/French/Arabic coverage (RTL included), accessibility | New, broad finding — folds in B20 (a11y testing). **Preserve existing translations** — this is an audit-and-close-gaps pass across the existing i18n files, never a rewrite of already-correct `en`/`fr`/`ar` content. | Implement — Phase 6 |

---

## C. Architectural gaps (narrowed — organization/location work moved to B.1 above)

| # | Item | Disposition |
|---|---|---|
| C1 | Platform-admin / cross-clinic super-admin role | Absent entirely. Stays future-dashboard scope — this is about operating the *platform*, not a clinic's own multi-location structure. | Deferred — future dashboard |
| C2 | Commercial multi-tenant SaaS layer: control-plane/data-plane split, provisioning, billing, metering | Confirmed absent; acknowledged in the project's own `saas-readiness-investigation.md`/ADR 0012. **Narrowed scope, per correction:** this item is now specifically the *commercial/platform* layer only — the organization/location/department data model itself is B.1, base-system work. | Deferred — future dashboard |
| C3 | `admin.rolesRead`/`rolesWrite` frontend permission constants are dead scaffolding | Tied to B19's missing UI. | Implement — Phase 3 (closes with B19) |
| C4 | Multilingual notification template *content* vs. UI chrome | File-based templates exist for 13 locales for the 9 patient-facing types, but plain-text alternatives (B22) and brand-color config (B18) are incomplete. | Implement — Phase 5/6 |

---

## D. Deferred functionality (explicit, approved deferrals — each with a reason and a revisit condition)

| # | Item | Reason | Revisit condition |
|---|---|---|---|
| D1 | `RBAC_FROM_DB` custom-role database backing | Fully built and tested; default `False` (ADR 0024, staged rollout). **Correction incorporated:** activation gate is not "UI complete" alone — see E5. | After B19 (UI) **and** E5 (security + migration verification) both close. |
| D2 | Catalog multiple price lists | Explicitly "Phase 2" in the code's own comment (`catalog/models.py:134`). | No change — already a deliberate, approved phasing decision predating this audit. |
| D3 | Consent-based mobile arrival detection (B41) | Explicitly future-scope per the Smart Arrival requirement itself. | When a concrete deployment needs it. |
| D4 | **Scheduled/cron AI agent execution trigger (B14) — explicitly resolved** | No confirmed business requirement for unattended scheduled agent runs exists today. | Only if a specific workflow names a concrete need — not speculative. |
| D5 | **Dedicated AI reminder agent — explicitly resolved, not pursued** | Per correction: do not build this merely because an old roadmap mentions it. The existing deterministic reminder mechanism (`notifications/tasks.py: process_appointment_reminders`) remains authoritative. `CopilotNudge`/`NudgeService` (in-app proactive suggestions) is a separate, already-existing, unrelated capability and is not a substitute discussion. | Only if an actual business requirement specifically justifies AI-driven reminder logic over the deterministic sweep — not "it appears on `todos.md`." |
| D6 | **Copilot `#332` sub-items (B35) — explicitly resolved** | Already and correctly marked `deferred` in source; no base-system functionality depends on them. | Only if a specific feature request names redaction relaxation, tool-use-incapable 422 handling, or per-clinic `base_url` as a concrete need. |
| D7 | **Automatic `inventory.low_stock` staff notification — explicitly resolved, not pursued** | Per correction: do not reintroduce excluded inventory functionality. The existing `inventory_reorder` module (reorder suggestions + draft-PO creation from consumption/lead-time data) is the deliberate, human-reviewed automation boundary for inventory; adding an automatic alert on top of it was proposed in an earlier pass of this investigation and is withdrawn here. | Only if a future, explicit product decision reopens inventory automation scope — not as a side effect of the notifications-gap audit. |

---

## E. Verification requirements (not yet confirmed either way — needs targeted investigation/testing, not assumption)

| # | Item | What's needed |
|---|---|---|
| E1 | `/health/detailed` endpoint | Decide: rename the doc reference, or build the named endpoint as a thin aggregation over the existing `/health`/`/health/ready` checks. |
| E2 | `#828` (PDF filename quote, Windows) | A live Windows-download test before marking either resolved or still-open. |
| E3 | Scheduler multi-replica exposure in current/planned deployment | **Job-level inventory now complete** (14 jobs classified, `BASE_SYSTEM_ROOT_CAUSE_ANALYSIS.md` Part 2). What remains open: confirm actual/planned backend replica count, which determines how urgently B16's fixes for the unprotected jobs (`budget` ×3, `copilot` digest) need to land relative to other Phase 2 work. |
| E4 | Full extent of event-bus durability exposure | **Now substantially complete**: 87 handler registrations inventoried and classified transactional vs. own-session (`BASE_SYSTEM_ROOT_CAUSE_ANALYSIS.md` Part 2); risk confirmed concentrated in `patient_timeline` (42 of 54 own-session handlers). What remains open: a per-handler idempotency/re-derivability confirmation for the lower-risk own-session handlers outside `patient_timeline`, deferred to implementation time rather than re-verified speculatively now. |
| E10 | `imaging_viewer`'s `rvg_watch_tick` file-claim atomicity | Filesystem-based scheduled job (scans a per-clinic watch directory), not a DB-row claim — found during the scheduler inventory (B16). Whether two replicas could both import the same new sensor file depends on whether `RvgService.scan_watch_dir`'s file-claim (move/rename/delete after import) is atomic; not traced to its conclusion this pass. |
| E5 | **RBAC security and migration verification** | Per correction: activating `RBAC_FROM_DB` (D1) requires more than UI completeness — a security review of the DB-backed permission-resolution path (`has_permission_in_clinic`/`has_permission_for`) under real custom-role data, and a migration-safety check (`tests/test_rbac_database_parity.py`, already named in ADR 0024 as "the gate") run and passed against production-shaped data, not just the existing unit tests. |
| E6 | **Tenant isolation verification for the new Organization/Location/Department model (B1–B7)** | New data-model surface; isolation must be verified with real cross-location/cross-organization test cases before it ships, not assumed from the design. |
| E7 | **Calendar sync production verification** | `calendar_sync` (Google/Outlook OAuth, one-way sync) was built and unit-tested this engagement but never exercised against a real Google/Outlook account in a live OAuth flow. Needs a live verification pass before being counted as production-ready. |
| E8 | **Commercial licensing verification** | Confirm the BSL 1.1 license terms permit the intended white-label resale model; confirm the "Powered by Dentisflow" footer-branding decision flagged in the repair plan is a deliberate, approved product/licensing choice and not left implicit; confirm each third-party provider's terms of service (Resend, SES, Brevo, Twilio, Kapso) permit the white-label use this plan assumes. |
| E9 | **Live integration testing** | Before Phase 5 sign-off: real test-account sends through Resend, SES, Brevo, Twilio (SMS), Kapso (WhatsApp), Google Calendar, Microsoft Outlook, and OpenRouter — not unit tests against mocks. |

---

## Historical numeric-reference corpus (577 unique, reconciled — unchanged, restated for completeness)

- 428 covered by root `CHANGELOG.md` — unverified individually (document-structure confidence only, not proof).
- 149 "elsewhere" (module CHANGELOG 75, ADR 20, other docs 20, Python comment 21, frontend comment 9, CLAUDE.md 3, mixed 1) — unverified individually (bucket-sampled only, not proof).
- 4 false positives removed (`#000`, `#111`, `#666`, `#999` — CSS hex colors misread as issue numbers).
- 5 numbers individually verified against code: `#190`, `#867`, `#444`, `#555`, plus the already-committed fixes from earlier in this engagement.
- **577 = 428 + 149 exactly.** No further reconciliation changes this pass — restated here because the prior pass's arithmetic had drifted once already; this confirms it still holds.

---

## Totals

| Category | Count |
|---|---|
| A. Confirmed defects | 7, plus one same-family sub-finding (A1c) tracked under A1 rather than counted as a separate top-level item |
| B. Missing functionality | 47 (B1–B46 plus B35a, the staff-notification-channel-model finding surfaced while resolving a premature repair decision) |
| C. Architectural gaps (narrowed) | 4 |
| D. Deferred functionality (each with an explicit reason + revisit condition) | 7 |
| E. Verification requirements | 10 (E1–E9 plus E10, `imaging_viewer` file-claim atomicity) |
| **Total distinct outstanding items** | **75** |

Change from the prior pass's 72: **+1 bug restored** (A7 — unavailable email
blocking alternative-channel selection — was omitted from that pass and is
reinstated here with its shared root cause traced against A1), **+1 same-
family sub-finding** (A1c, found while tracing A1/A7's defect family, not
previously registered), **+1 missing-functionality item** (B35a, the
staff-notification-channel-model gap surfaced while resolving a premature
repair decision — see `BASE_SYSTEM_ROOT_CAUSE_ANALYSIS.md` Part 3), and
**+1 verification item** (E10). No item was double-counted: A1c is
explicitly tracked as a sub-finding of A1's defect family, not a new top-
level bug, specifically to avoid inflating the count for the same
underlying requirement. This register's count is now cumulative and
reconciled against the prior pass, not restarted.

Carried forward from the prior pass's rationale (still accurate): the jump
from 37 to 72 reflected (a) reclassifying organization/location/department/
tenant-isolation/switching/custom-permissions from "deferred architectural
gap" into 7 concrete base-system build items, (b) adding the 10-item Smart
Patient Arrival requirement as new product scope, (c) expanding Phase 5 automation
from email-only to 14 items across WhatsApp, SMS, Telephony, Calendar, and
Copilot usage monitoring, and (d) added 5 new verification requirements
(RBAC security/migration, tenant isolation for the new model, calendar
production verification, licensing, live integration testing) that did not
exist as tracked items before. It is not inflation for its own sake — every
new item traces to a specific correction in this message.
