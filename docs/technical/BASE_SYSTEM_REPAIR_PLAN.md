# Base System Repair Plan

Status: **plan only — not implemented, not activated, not committed, not
pushed, not deployed.** Awaiting approval. See `BASE_SYSTEM_FINDINGS.md` for
the full findings register (75 items: A1–A7 + A1c, B1–B46 + B35a, C1–C4,
D1–D7, E1–E10) and `BASE_SYSTEM_ROOT_CAUSE_ANALYSIS.md` for the full root-
cause tracing, shared-defect-family analysis, architecture designs, and
runtime evidence behind every Phase 1 and Phase 2 item below.
The SaaS owner dashboard (`FUTURE_SAAS_OWNER_DASHBOARD.md`) begins only after
Phase 8 of this plan is complete, and its scope is now narrow: platform
administration, commercial provisioning, subscriptions, licensing, trials,
hosting billing, and centralized customer management only. Organization,
multiple locations, departments, employee assignment, tenant isolation,
location switching, and location/department-scoped custom permissions are
base-system work and appear in Phase 2 below.
**Live Phase 2 implementation progress** (batch-by-batch status,
verification evidence) is tracked in `BASE_SYSTEM_PHASE2_FOUNDATION.md`,
not duplicated here — this document stays the approved plan, not the
execution log.

Architecture is preserved throughout: the existing notification gateway,
outbox, event bus, provider abstractions, each integration's own domain-
specific outbox/staging table, and the existing check-in token service are
repaired and extended in place. Nothing in this plan proposes a parallel
system anywhere.

---

## Mandatory roadmap restructuring — revised execution order

Per the "existing system first, new functionality last" execution policy,
the Phase numbers below (**Original Phase**, unchanged, still the
authoritative structure of this document) are resequenced into a **Revised
Phase** order that front-loads defect repair, completion, and verification
of everything that already exists, and pushes every genuinely-new-
functionality item to the end. Nothing below is deleted, renumbered, or
removed from its original Phase section — this table is an added overlay.
Full per-finding detail, dependencies, and current status:
`BASE_SYSTEM_ROADMAP_RESTRUCTURE_REPORT.md`.

| Revised Phase | Meaning | Draws from (Original Phase → items) |
|---|---|---|
| 1 | Repair existing defects | Original Phase 1 (unchanged — Tasks 1–10), plus `BASE_SYSTEM_FAILURE_REGISTER.md` Groups A–C |
| 2 | Complete partially implemented existing functionality | Original Phase 3 items 18 (catalog: B9–B11 only, not D2), Original Phase 4 item 22 (B34 only — notification events for *already-existing* workflows) |
| 3 | Repair architectural weaknesses affecting existing functionality | Original Phase 2 items 14–15 (B15, B16), plus B35a and the copilot-digest atomic-dedup dependency (Part 6 §3 of the root-cause doc) |
| 4 | Complete the existing organizational and multi-location foundation | Original Phase 2 items 7–13 (B1–B7) |
| 5 | Repair and verify existing integrations | Original Phase 5 items 24, 26–39 **except item 25 (B21)**, plus Original Phase 1's Tasks 8–10 (Google Calendar local wiring) and Part 6 §2's registered Outlook/calendar-selection-change dependencies |
| 6 | Complete existing frontend and backend integration | Original Phase 2 item 17 (B19/C3), Original Phase 3 item 19 (B12) |
| 7 | Complete existing branding, localization and responsive interfaces | Original Phase 6 (items 40–42) |
| 8 | Complete infrastructure, reliability, security and disaster recovery | Original Phase 7 (items 43–44) |
| 9 | Comprehensively verify the entire existing system | Original Phase 8 (items 45–47), run against the state after Revised Phases 1–8 |
| 10 | Introduce approved new functionality | Original Phase 4 items 20–21 (B8, B36–B45) **plus Original Phase 5 item 25 (B21 — reclassified: it is an additional external integration, which the mandate's integration policy disallows introducing before the gate passes)** |
| 11 | Final integrated system verification | Re-run of Revised Phase 9's regression + historical-reference reconciliation after Revised Phase 10 lands |
| 12 | SaaS owner dashboard | Original Phase 8 item 48 / `FUTURE_SAAS_OWNER_DASHBOARD.md`, unchanged |

**Why item 25 (B21: Resend/SES/Brevo) moves out of Phase 5's integration-
repair work and into Revised Phase 10:** the restructuring mandate's
preserved integration decisions name "unified SMTP infrastructure with
Mailpit" as the approved email integration, and explicitly prohibits
introducing additional external integrations before the existing-system
gate passes. Resend/SES/Brevo are additional external providers beyond
that approved decision — completing them now would violate that
restriction even though the original plan (written before this policy)
treated them as same-phase as the rest of Phase 5's email work. Custom SMTP
itself needs no further work and is unaffected.

**Why item 22 (B34) splits**, with only the notification-events leg moving
to Revised Phase 2: `prescription.issued`, `lab_order.status_changed`,
`payment.recorded`/`credit_note.issued`, and `staff_task.created` already
fire from already-existing business workflows — only the notification
*consumer* is missing. That is completing existing functionality, not
building new functionality, regardless of which original Phase it was
filed under.

---

## Phase 1 — Repair existing defects

**STATUS: IMPLEMENTED, VERIFIED, AND CLOSURE-PASSED.** All seven confirmed
defects (A1–A7) plus one same-family sub-finding (A1c) are fixed in the
working tree, each with regression tests executed against the existing
isolated `db_test` container — 342 tests passed, 0 failed, 3 deselected
(pre-existing, unrelated — see `BASE_SYSTEM_ROOT_CAUSE_ANALYSIS.md` Part 6
§8), across every directly touched and adjacent module. The closure pass
additionally built the `needs_manual_review` admin resolution lifecycle
(new migration `notif_0009`, not yet applied to any real database),
verified Google/Microsoft Graph's actual provider capabilities (not
assumed) and implemented a durable client-chosen-event-id for Google,
closed the copilot-digest audit-duplication at its source, fixed the SMS
daily-cap counting simulated sends, and added the missing verifactu-side
test for the email-availability policy. **A2 and A4 are conditionally
closed** — see Part 6 §2 for the registered Phase 2 dependencies (Outlook
reconciliation, calendar-selection-change gap) and their acceptance
criteria. Full before/after evidence, exact files changed, and the
explicit "no migration needed" verification (except `notif_0009`, above):
`BASE_SYSTEM_ROOT_CAUSE_ANALYSIS.md` Parts 5 and 6. **Not committed, not
pushed, not deployed, no production configuration activated.** Root
cause, defect-family tracing, and the premature-decision corrections
behind each task below are in `BASE_SYSTEM_ROOT_CAUSE_ANALYSIS.md` Parts 1
and 3.

**Task 1 — fix `EmailAdapter.supports()` (closes A7, and A1 for every
gateway-routed send).** Change it from an unconditional `return True` to
checking real per-clinic availability, mirroring the pattern already
correct in `sms_gateway`, `whatsapp_kapso`, `whatsapp_webhook`, and `push`.
This is the shared root cause of A1 and A7 — one change closes both for
every send that goes through `NotificationGateway`.
- *Acceptance criteria:* a clinic with email disabled resolves to the next
  configured channel in `_clinic_channels()`'s fallback order; a clinic
  with no other channel configured correctly skips (not silently retries)
  email.
- *Required tests:* a new `test_clinic_channels_fallback_skips_unavailable_email`,
  symmetric with the existing, passing `test_clinic_channels_fallback_skips_unavailable_whatsapp`
  (confirmed absent — `BASE_SYSTEM_ROOT_CAUSE_ANALYSIS.md` Part 4).

**Task 2 — harden `EmailService.send()` against the global fallback
(closes A1 for the four non-gateway callers).** Refuse the global-provider
fallback when a clinic has explicitly disabled email, for the direct
callers Task 1 does not protect: `core/auth/router.py` (password reset),
`verifactu/tasks.py` + `verifactu/services/cert_expiry.py` (compliance
alerts), and the copilot digest (until Task 5 lands; defense-in-depth
afterward).
- *Acceptance criteria:* a disabled clinic's password-reset/compliance/
  digest email attempts are skipped, not silently sent via the global
  provider.
- *Required tests:* no existing test covers this (confirmed absent).

**Task 3 — fix `/test`'s clinic-id drop (closes A1c).** Pass `ctx.clinic_id`
through `notifications/router.py: test_email_connection` → `NotificationService.
test_email_connection()` → `email_service.send()`, so the endpoint actually
exercises the calling clinic's own settings instead of the global provider.
- *Acceptance criteria:* a clinic with a broken per-clinic SMTP config gets
  a failing test result from this endpoint, not a misleading global-provider
  success.

**Task 4 — A5, auto-initialize notification settings, without activating
anything.** Call `NotificationService.get_or_create_clinic_settings()` (and
the SMTP/channel-settings equivalents) at `clinic.created` time, producing
the **same inert defaults** a clinic has today — per the explicit
correction, this is a data-completeness fix, not a feature-activation step.
- *Acceptance criteria:* a newly created clinic has a settings row from the
  moment of creation; its resolved channel behavior is unchanged from
  today's correct cases and only changes where today's behavior was the
  bug (silent email-only suppression of other configured channels).
- *Required tests:* `test_clinic_channels_missing_settings_row_is_email_only`
  (currently passing, encodes the bug) must be updated to its corrected
  expectation, not left as-is — confirmed via runtime execution, not
  assumed.

**Task 5 — A3, route the copilot digest through the gateway.** Replace
`copilot/tasks.py`'s direct `EmailService().send_templated()` call with
`NotificationGateway.enqueue`. This also closes the multi-replica
double-send compound risk identified in Phase 2's scheduler work
(`copilot_morning_digests` has no row-locking of its own) — one fix for
both.
- *Acceptance criteria:* the digest gains a `dedup_key`, an audit row, and
  survives a scheduler restart without resending.
- *Required tests:* the 11 existing, currently-passing tests in
  `test_copilot_digest.py` must be **rewritten** against the new call path
  (confirmed via runtime execution that they currently assert the old,
  bypassing path) — not merely supplemented, or the fix will show as a
  regression.

**Task 6 — A2, stuck `sending` recovery without duplicate delivery.** Add
the sweep the code's own comment names, gated by acceptance-ambiguity: if
the provider surfaces a checkable id (WhatsApp/SMS once a real provider is
wired), check for a prior effect before resubmitting; where it can't be
determined (plain SMTP), route to a new `needs_manual_review` status
instead of auto-resending, and never auto-switch channels on an ambiguous
outcome. **Apply the identical fix to `calendar_sync`'s own dispatch loop**
— the same ambiguous-acceptance class exists there (a crash between a
successful `create_event` and the commit recording `external_event_id`
would duplicate-create on retry), confirmed during this pass, not assumed
absent because it wasn't the originally reported location.
- *Acceptance criteria:* no scenario exists where a crash-then-restart
  produces two patient-facing messages, or two external calendar events,
  for the same logical send.
- *Required tests:* none exist today for either module (confirmed absent);
  new tests must simulate a crash between provider-accept and status-commit
  for both the ambiguous-signal and no-signal cases.

**Task 7 — A4, calendar reassignment cleanup — corrected design.** Add one
condition to `calendar_sync/service.py: _dispatch_one()`, checked before
its existing update branch: `connection.user_id != appointment.professional_id`
→ treat exactly like the existing cancellation branch (delete the external
event, mark the mapping `skipped`). **No payload change is needed** — the
originally proposed fix (carry the previous `professional_id` through
`appointment.updated`) is confirmed insufficient on inspection and is not
part of this task; the corrected fix is self-contained in the dispatcher
and symmetric with logic already proven correct there.
- *Acceptance criteria:* reassigning an appointment to a different
  professional results in the original professional's external event being
  deleted, never updated with the new patient's details, within one
  dispatch tick.
- *Required tests:* none exist today (confirmed absent — `test_service.py`
  never reassigns an appointment's `professional_id` mid-flow); new test
  must cover reassignment specifically, distinct from the existing
  cancellation-path tests.

**Queued Google Calendar local-integration repairs — confirmed defects; do
not pre-empt repair work already authorized above.** Complete these three
items before E7's first real Google Calendar OAuth test. They are limited to
the existing local-development flow; do not add production domains, publish
the OAuth application, deploy anything, or broaden calendar functionality.

**Task 8 — wire Google Calendar OAuth settings into development Compose.**
`docker-compose.yml` currently does not pass
`GOOGLE_CALENDAR_CLIENT_ID`, `GOOGLE_CALENDAR_CLIENT_SECRET`, or
`GOOGLE_CALENDAR_REDIRECT_URI` to the backend container, so values placed in
the repository's gitignored local environment cannot reach `app.config`.
Forward all three using the existing empty-default environment-variable
pattern. Keep the ID and secret out of tracked files, logs, documentation,
container images, and command history. For local integration testing the
redirect URI is exactly
`http://localhost:8000/api/v1/calendar_sync/google/callback`.
- *Acceptance criteria:* an operator can place the three values only in the
  gitignored local environment; the recreated backend reports Google Calendar
  configured and sees the exact redirect URI, while no credential value
  appears in `git diff`, Compose output, logs, or test artifacts.
- *Required tests:* Compose-config/environment-wiring regression coverage that
  asserts the variable names are forwarded without embedding real values, plus
  a runtime configuration check that prints only presence booleans and the
  non-secret redirect URI.

**Task 9 — request the Calendar List read scope required by the existing
verification call.** `GoogleCalendarAdapter` requests only
`https://www.googleapis.com/auth/calendar.events`, then
`complete_connect()` calls `list_calendars()` at
`/calendar/v3/users/me/calendarList`. Add the least-privilege companion scope
`https://www.googleapis.com/auth/calendar.calendarlist.readonly`; retain
`calendar.events` for create/update/delete. Both scopes are already registered
on the local Google Cloud test client.
- *Acceptance criteria:* the generated authorization URL contains both exact
  scopes once each, and a real test-user connection can list calendars before
  being marked `connected`.
- *Required tests:* extend the Google adapter authorization-URL test to assert
  the complete two-scope set and retain the mocked Calendar List request test.

**Task 10 — use the configured API origin for the OAuth Connect navigation.**
`useCalendarSync.connectUrl()` currently builds from `window.location.origin`,
which produces `http://localhost:3000/api/v1/calendar_sync/google/connect` in
development. The same-origin Nuxt proxy is disabled there, so that URL returns
404 while the backend endpoint is on `http://localhost:8000`. Build the
top-level navigation from the same public API base configuration used by
`useApi`, preserving same-origin proxy deployments when that mode is enabled.
- *Acceptance criteria:* local development navigates to
  `http://localhost:8000/api/v1/calendar_sync/google/connect`; configured
  same-origin proxy deployments continue to navigate through their own origin;
  no client secret is ever exposed to the frontend.
- *Required tests:* composable tests for a separate API origin and an enabled
  same-origin proxy configuration, plus a local route smoke test proving the
  Connect navigation reaches FastAPI rather than Nuxt's disabled proxy route.

## Phase 2 — Complete foundational architecture and security

**Base-system organization/location/department work (B1–B7), moved here
from the future dashboard per correction:**

7. `Organization` model — the business entity that owns one or more clinic
   locations.
8. Multiple clinic locations as a first-class concept under one
   organization (today "clinic" conflates business and location into one
   row — this is a data-model change, sequenced carefully against existing
   `clinic_id` filtering everywhere, not a rename).
9. Optional custom departments within a location.
10. Employee assignment to specific locations/departments.
11. Tenant isolation across the new organization/location boundaries —
    **verified incrementally as each piece lands in this phase** (cross-
    location/cross-organization test cases written alongside items 7–10,
    not deferred), with Phase 8's E6 providing the final, comprehensive
    confirmation across the whole model — not the first or only check.
    Per explicit correction: fundamental tenant-isolation verification is
    not postponed until Phase 8.
12. Location-switching UI — replaces `useClinic.ts`'s hardcoded "first
    clinic" with a real switcher, now that a user's existing
    multi-membership capacity (`ClinicMembership` already permits it) has
    something to switch between.
13. Location/department-scoped custom permissions — layered on top of the
    existing clinic-wide custom-role system (item 17 below), not a
    separate permission model.

**Other foundational items:**

14. **Event bus durability (B15).** Handler inventory (E4) is complete —
    87 registrations, 54 own-session, 42 of those concentrated in
    `patient_timeline`. Build the durable-dispatch mode (an outbox-shaped
    opt-in on the event bus, reusing the pattern already proven in
    `notifications` and `calendar_sync`, not a new mechanism) and apply it
    first to `patient_timeline`'s handlers, where the risk is real and
    concentrated — not as a blanket migration of all 54. Confirm the
    remaining, lower-volume own-session handlers' idempotency individually
    at implementation time rather than migrating them by default.
15. **Multi-replica scheduler safety (B16), corrected — not a single
    advisory lock.** Per-job inventory (E3's job-level portion) is
    complete: `budget`'s 3 cron jobs and `copilot`'s digest have no
    row-claim and no confirmed idempotency — extend the already-proven
    `FOR UPDATE SKIP LOCKED` pattern to each (the same fix already present
    in 5 other jobs, not a new idea); `verifactu`'s job gets `skip_locked=True`
    added to its existing `with_for_update()` (throughput, not
    correctness); `imaging_viewer`'s filesystem-based job needs its
    file-claim step confirmed atomic or given a DB-backed claim marker
    (E10) — not database row-locking, since it has no row to lock.
    `treatment_plan`'s job needs no change (idempotent by construction). A
    coarse advisory lock is reserved as a narrow stop-gap only, for a job
    that cannot yet be given row-level claiming in the same window — never
    the general-purpose answer. Confirming the actual/planned replica
    count (the remaining open part of E3) determines sequencing urgency,
    not whether the work is needed.
16. **RBAC activation gate, corrected.** `RBAC_FROM_DB` (D1) does not flip
    to default-on when the custom-role UI (item 17 / B19) is merely
    complete. It requires, in addition: a security review of the DB-backed
    permission-resolution path under real custom-role data, and
    `tests/test_rbac_database_parity.py` run and passed against
    production-shaped data (E5) — **performed here, in Phase 2, alongside
    the UI work, not postponed to Phase 8.** UI completion is necessary,
    not sufficient; Phase 8 re-confirms this gate as part of the final
    regression pass, it does not perform it for the first time there.
16a. **Commercial licensing verification, performed early (E8's first
    pass).** Before any Phase 5 provider work begins: confirm the BSL 1.1
    license terms permit the intended white-label resale model, and that
    each third-party provider's ToS this plan will touch (Resend, SES,
    Brevo, a selected SMS provider, Kapso) permits white-label use. Per
    explicit correction, this is not left until Phase 8 — building Phase
    5's provider integrations on an unverified licensing assumption is
    exactly the risk this sequencing avoids. Phase 8's E8 re-confirms
    against the final, as-built state; it is not the first time this is
    checked.
17. Custom-role management frontend UI (B19/C3) — thin UI over the
    existing, fully-tested `/api/v1/roles` backend; wires up the already-
    defined `admin.rolesRead`/`rolesWrite` constants. (Built here in Phase
    2 because it's a prerequisite for item 16; the RBAC *activation
    decision itself* still waits on Phase 8's E5 sign-off.)

## Phase 3 — Complete existing modules

18. Catalog: packages/bundles (B10), multiple nomenclatures (B9), CSV
    import/export (B11) — additive to the existing `catalog` module.
    Price lists (D2) stay on their already-approved "Phase 2" timeline and
    are not pulled forward here.
19. Agent-approval frontend UI (B12) — thin UI over the existing
    `/agents/approvals` endpoint.

## Phase 4 — Complete missing base-system functionality

20. Online booking widget (B8).
21. **Smart Patient Arrival, Check-in & Queue Management (B36–B45) — new
    product requirement.** Design, reusing the existing check-in
    foundation rather than replacing it:
    - Extend `mint_checkin_token`'s existing `source` parameter from
      `"counter"` to also accept `"qr" | "nfc" | "kiosk" | "wifi" |
      "mobile"` — every method produces the same `CheckinResultResponse`
      and drives the same status-machine transition
      (`scheduled → confirmed → checked_in → in_treatment → completed`),
      through one authoritative service.
    - Manual (existing), QR (extends the existing `render_checkin_qr`),
      NFC (new `source`, same verify path), kiosk (new `source`, plus an
      on-device identity-confirmation step since the device isn't the
      patient's own), Wi-Fi (new `source`; **explicit constraint: a Wi-Fi
      association is a signal, never proof of identity or arrival — it
      still requires the same identity-verification and appointment-
      matching step as every other method, and is recorded in the audit
      trail as a lower-confidence signal, not an automatic check-in**),
      and consent-based mobile detection (explicitly future-scope, D3 —
      the design above must not foreclose it, but it is not built now).
    - Cross-cutting, for every method through the one service: identity
      verification, appointment matching, tenant/location isolation (ties
      to item 11), explicit patient consent before any location/geofence
      signal is used, deduplication (extending the existing idempotent-
      replay behavior), and manual staff correction.
    - New automation: staff auto-notification on check-in (reuses the
      notification path extended in Phase 5), queue/waiting-time tracking
      (new — the first "queue" concept in the system, built on the
      existing `checked_in_at` timestamp), outstanding-forms request on
      arrival, and continuity through to `completed` using the existing
      status machine (no new terminal states needed).
22. Missing notification events for existing business workflows (B34):
    `prescription.issued`, `lab_order.status_changed`, `payment.recorded`/
    `credit_note.issued`, `staff_task.created`, plus a new post-visit
    "treatment completed" `NotificationType`. **`inventory.low_stock` is
    explicitly excluded (D7) — not built, per correction.**
23. **AI reminder agent and scheduled agent-execution trigger — explicitly
    not pursued (B14/D4, B35-adjacent decision D5).** The existing
    deterministic reminder sweep remains authoritative. No work item
    exists here; this phase entry exists only to record that the decision
    was made deliberately, not omitted.

## Phase 5 — Complete automation and integrations

**Scope correction: not email-only.** All of the following reuse the
existing gateway, event bus, provider abstractions, and each integration's
own domain-specific outbox/staging table — repaired and extended, never
paralleled.

*Email (reusing the file-based Jinja2 template engine, `base.html`, the
`EmailProvider` ABC, `ClinicSmtpSettings`, Fernet encryption, and the
`NotificationTemplate` override/restore primitive):*

24. Plain-text alternatives (B22) for the template keys/locales that lack
    them.
25. Resend/Brevo (via `httpx`, already a dependency) and SES (via `boto3`,
    already a dependency) native providers (B21); custom SMTP needs no
    work. Widen `ClinicSmtpSettings.provider` accordingly; generalize the
    existing `POST /smtp-settings/test` into a provider-agnostic
    onboarding/verification/test-send flow.
26. Bounce/complaint webhook (B23), staged-then-processed the same way
    `whatsapp_kapso`'s webhook already is.
27. Template preview + explicit "restore defaults" action (B26) — preview
    is new; restore-defaults exposes the existing `DELETE
    /templates/{id}` behavior under its correct name.

*WhatsApp (reusing `whatsapp_kapso`'s existing staged-event table, Meta HSM
governance, and `KapsoAdapter` — no changes to Meta template approval or
Kapso's branding restrictions):*

28. Automatic, scheduled template sync (B27) — today manual-click-only
    (`sync_templates` has no scheduled job); add a periodic sync job next
    to the module's existing `whatsapp_kapso_process_staged_events`/
    `whatsapp_kapso_purge_inbound_events` jobs.
29. Guided one-time onboarding flow (B27) — same pattern as the email
    onboarding wizard in item 25, applied to Kapso's existing connect/
    verify/test settings flow.

*SMS (reusing `sms_gateway`'s existing `SmsProvider` protocol and
`register_provider()` extension point):*

30. Real production SMS provider registration (B28) — provider selection
    is an open evaluation (coverage, pricing, deliverability by region),
    not assumed to be Twilio, which the module's own code only names as an
    illustrative example of its extension point. Registering whichever
    provider is selected via `register_provider()` closes out A6 (Phase 1)
    by replacing the placeholder with a real send path.
31. Dynamic, per-type templates for SMS (B28), mirroring email's template
    system rather than inventing a second one.

*Telephony (reusing the existing `call.missed`/`call.answered` event
vocabulary):*

32. Missed-call automation (B29) — new notification-event subscription
    (staff alert, optionally a queued callback task), no new telephony
    infrastructure.

*Calendar:*

33. Local-development verification (E7, first stage) — after Tasks 8–10,
    perform a live OAuth pass against the restricted Google test client and
    an authorized test user using the exact localhost callback. This is a
    verification task, not new functionality. Production domains, OAuth-app
    publication, deployment, and Outlook live testing remain out of scope
    until separately approved.

*Copilot / OpenRouter:*

34. Automatic usage monitoring (B30) — a scheduled job calling the
    existing `refresh_provider_usage()` instead of on-demand-only, plus a
    proactive "approaching your key limit" signal surfaced before a send
    actually fails.

*Cross-channel notification behavior (reusing `NotificationGateway`,
`NotificationPreference`, `CommunicationMessage`):*

35. Quiet hours (B31) — a clinic-local "do not send between X and Y"
    setting respected by the outbox dispatch, not a parallel scheduler.
36. Multiple reminder offsets (B32) — extends the existing reminder sweep
    to support more than one configured offset per appointment, reusing
    the same slot-aware `dedup_key` pattern already in place.
37. Per-event channel routing + explicit provider selection (B33) —
    extends `_clinic_channels()`'s resolution logic to accept a per-
    `NotificationType` override instead of only a clinic-wide default.
38. **Unified** integration health view (B24) — one read-only page
    aggregating email/WhatsApp/SMS/Telephony/Calendar/Copilot connection
    state from each integration's own existing status fields; no new
    source of truth, and formally verified with live sends in Phase 8
    (E9), not assumed from the UI alone.
39. General-purpose scheduled/future-dated delivery (B25) — a
    `scheduled_for` column on the existing outbox row, consumed by the
    existing `dispatch_outbox` tick.

## Phase 6 — Complete branding and UI

40. **Centralized, reusable branding configuration (B17/B18).** One
    organization/clinic-level config — logo, colors, sender identity,
    reply-to, footer text/links — configured once, consumed automatically
    everywhere: wired into the existing notification context-building
    (where `clinic_name`/`phone`/`address` already flow), `base.html`'s
    header (logo `<img>` with the current text as fallback, unchanged
    behavior for clinics with no logo), and the PDF letterhead
    (`documents/pdf.py`, switched to read the same centralized config
    instead of its own narrower lookup — one surface, not two).
    "Powered by Dentisflow" footer-branding stays as a flagged, licensing-
    adjacent decision (E8), not assumed away or kept by default.
41. **Professional UI consistency, mobile responsiveness, en/fr/ar + RTL,
    accessibility (B46).** An audit-and-close-gaps pass across the
    existing frontend — **preserving every already-correct translation in
    `en`/`fr`/`ar`**, never a rewrite. Folds in accessibility tooling/
    testing (B20).
42. UI layers for items already specified with backends elsewhere
    (custom-role UI, agent-approval UI, booking widget UI, template
    preview/editor UI, location switcher, integration health view) land
    here once their backends from earlier phases are ready.

## Phase 7 — Complete infrastructure and disaster recovery

43. Backup & DR (B13): point-in-time/WAL recovery, cross-region
    replication, one-click restore, automatic encryption-at-rest.
    Sequenced by operational risk: encryption-at-rest and one-click
    restore first, WAL/cross-region as a second pass.
44. `/health/detailed` (E1): resolve by renaming the doc reference or
    building the named endpoint as a thin aggregation over the existing
    liveness/readiness checks — decided during this phase.

## Phase 8 — Fully verify the base system

45. Resolve every Verification Requirement (E1–E10) with concrete evidence.
    **E5 (RBAC security/migration), E6 (tenant isolation), and E8
    (licensing) were already performed earlier — in Phase 2 and Phase 2's
    item 16a respectively, per explicit correction not to postpone
    fundamental security, tenant-isolation, or licensing verification until
    this phase.** What happens here for those three is final, comprehensive
    re-confirmation against the complete, as-built system — not their
    first check:
    - E1 `/health/detailed` naming
    - E2 `#828` PDF filename, live Windows test
    - E3 scheduler replica count (the job-level inventory itself closed in
      Phase 2)
    - E4 event-handler durability inventory (closed in Phase 2; here,
      confirm the applied fix against the full handler set)
    - E5 **RBAC security + migration — final re-confirmation** of the gate
      already satisfied in Phase 2 before D1 was flipped
    - E6 **tenant isolation — final re-confirmation** across the complete
      organization/location/department model, on top of the incremental
      verification already done alongside Phase 2's build-out
    - E7 **calendar sync local-integration verification** — live OAuth
      against the restricted Google test client and authorized test user on
      localhost after Tasks 8–10. Production domains, OAuth-app publication,
      deployment, and Outlook live testing require separate approval.
    - E8 **commercial licensing — final re-confirmation** against the
      complete set of providers actually integrated, on top of the early
      pass in Phase 2's item 16a
    - E9 **live integration testing** — real test-account sends through
      every provider this plan touches (Resend, SES, Brevo, the selected
      SMS provider, Kapso, Google Calendar, Microsoft Outlook, OpenRouter),
      not mocks
    - E10 **`imaging_viewer` file-claim atomicity** — resolved during
      Phase 2's scheduler work; confirmed here as part of the full pass
46. Full regression pass: existing `pytest` suite (~2900 tests) plus new
    tests for every repaired defect (A1–A7, A1c) and every new capability
    added in Phases 2–7.
47. Re-run the historical-reference reconciliation (577 numbers) against
    the final repaired state — confirming nothing this plan touches
    regresses a previously-working, already-verified behavior, not
    re-litigating the whole corpus.
48. Only after every item above signs off does `FUTURE_SAAS_OWNER_DASHBOARD.md`
    work begin.

---

## Traceability

Every finding in `BASE_SYSTEM_FINDINGS.md` carries its own Disposition and
Phase in its table row — implement (with a phase number), deferred
(approved, with a reason and revisit condition), verify (an E-numbered
item), or resolved (D4–D7, explicitly closed in this pass). Nothing in the
75-item register is left without one of those four outcomes.

## Investigation closure status

**Partially complete — not claimed as 100% closed, per the explicit
closure criteria.** What this pass closed with genuine depth (root cause,
defect-family tracing, and — where feasible without code changes —
runtime evidence): all 7 confirmed bugs plus A1c, both architectural
weaknesses (full handler and scheduled-job inventories, not samples), all
7 premature-repair-decision corrections, and the historical-reference
count's internal arithmetic. What remains open, honestly:

- **Runtime reproduction** is complete only where it could be done without
  writing new code (this pass's explicit scope was documentation-only):
  bugs 3, 5, 6, and 7 have direct execution evidence (passing tests that
  either encode the bug or expose the coverage asymmetry); bugs 1, 2, and
  4 have a confirmed *absence* of coverage, not an executed failing
  reproduction — the blocker is explicit, not silent (Part 4 of
  `BASE_SYSTEM_ROOT_CAUSE_ANALYSIS.md`).
- **E3**'s replica-count question and **E7**'s live OAuth pass remain
  genuinely open — they depend on information (deployment plans) or
  access (real provider accounts) outside this investigation's reach this
  pass.
- Sections B.5 (UI quality) and the 15-area reuse review in the original
  "close remaining investigation gaps" ask were **not re-investigated this
  pass** — they were already adequately evidenced in the prior pass and
  are carried forward unchanged, per the explicit instruction not to
  repeat investigations already supported by adequate evidence.
- Every deferral in section D is recorded as **approved** because each
  restates a decision already explicitly made by the user in this
  conversation (B14/D4, the AI reminder agent/D5, copilot `#332`/D6, the
  inventory alert/D7) — none is an unapproved assumption.

If the above gaps are acceptable to carry into implementation as open
E-items rather than closed before Phase 1 starts, the investigation is
ready for implementation approval on that basis. If not, the specific
remaining items (E3's answer, E7's access, and new test authorship for
bugs 1/2/4) are the exact next steps, not a restart.

Nothing above has been implemented, committed, pushed, or deployed. Awaiting
approval before Phase 1 begins.
