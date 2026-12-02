# Email Workflow Coverage Completion Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Close the 36 missing / upgrade the 4 partial email-trigger rows from the coordinator's reconciliation matrix, each workflow dispositioned Mandatory or Optional getting its own handler + template (ar/en/fr) + settings row + tests, organized as independently-shippable per-category batches (A–I; category J stays out of scope, no module exists).

**Architecture:** Every new handler uses the exact same path as the 25 already-implemented workflows — `event_bus.publish()` → a subscriber in `notifications/handlers.py` → `NotificationGateway.enqueue()` → the existing outbox/scheduler/retry machinery → `email_service.send_templated()`. No new delivery mechanism. New handlers automatically inherit SUB-C's header-sanitizer (`EmailMessage.__post_init__`, `EmailHeaderInjectionError`, `backend/app/core/email/providers/base.py`) and rate limit (`ClinicNotificationSettings.email_daily_limit`) for free, by construction — this plan executes only after SUB-C lands.

**Tech Stack:** FastAPI event bus, SQLAlchemy 2.0, APScheduler (for new cron sweeps, matching `notifications/tasks.py`'s existing `process_appointment_reminders` pattern), Jinja2 templates.

**Spec:** Email Integration Plan (coordinator artifact, Dec 2 2026), section on SUB-E.

## Global Constraints

- No push, deploy, release tag, or production activation.
- No credential exposure.
- No commit without separate explicit authorization beyond this plan's approval.
- **Do not build a new business feature solely to manufacture an email trigger.** Where a workflow needs a feature that doesn't exist (confirmed below for "lead assignment"), defer it explicitly instead of inventing the feature.
- Every new template ships in at minimum `ar`/`en`/`fr`.
- New `EventType` constants go in `backend/app/core/events/types.py` with a matching row in the owning module's `docs/technical/<module>/events.md`; re-run `python backend/scripts/generate_catalogs.py` after. Per-module `CHANGELOG.md` updated under `## Unreleased`.
- This plan executes LAST in the approved subsystem order, after SUB-C.

## Investigation evidence (read before any task below)

- **`RECALL_DUE` is well-specified, just unpublished**: `core/events/types.py:270-271` — `"Reserved for a future cron tick at month start. Not published in V1."` The design intent is explicit: a monthly cron publishes it for recalls past due. Batch E's task is to build that cron (mirroring `notifications/tasks.py`'s `process_appointment_reminders` shape) and subscribe a handler — not a guess, the comment names the exact missing piece.
- **Leads module publishes zero events "by design" (D7)** — confirmed, `leads/CLAUDE.md:104`: *"This module publishes and consumes no events of its own (D7)."* Adding a `lead.created` event publish call to the existing intake action is in-scope wiring (the action already exists); this is the correct read of "wiring, not a new feature."
- **"Lead assignment" is NOT a confirmed existing feature — re-investigated past the audit's assumption.** Grepped the entire `leads` module for `def.*assign`, `/assign` routes, and any assignment endpoint: **zero hits**. The only occurrence of "assign" anywhere in the module is `recall_routing.py:215`'s `"assigned_professional_id": None` — a data field inside recall *routing* logic (assigning a follow-up recall to a professional), not a lead-assignment business action in the CRM sense. **Correction to the coordinator's plan: "lead assignment" is reclassified from Mandatory to Deferred — dependency: no lead-assignment action exists as a feature.** Building the task anyway would violate this plan's own Global Constraint against manufacturing a feature for an email trigger.
- **Treatment plan events available**: `core/events/types.py:190-225` lists ~13 events. The highest-value subset for "availability/approval/rejection" without wiring all of them: `TREATMENT_PLAN_CREATED` (availability — the plan now exists for the patient), `TREATMENT_PLAN_STATUS_CHANGED` (filtered to the approved/rejected-equivalent status transitions — confirm the exact status string values on the `TreatmentPlan` model at implementation time), `TREATMENT_PLAN_CONFIRMED` (explicit patient approval). `TREATMENT_PLAN_CLOSED`/`REACTIVATED` and the item-level events (`TREATMENT_ADDED`/`REMOVED`/item-session events) are lower-value for a patient-facing notification and excluded from this plan's scope — noted, not silently dropped.
- **No existing "integration failure" event type for WhatsApp/Kapso or calendar_sync** — grepped both modules for a published `*_FAILED` event; found none (only `WHATSAPP_KAPSO_FAILED_EVENT_RETENTION_DAYS`, a *retention setting* for already-stored failed webhook events, not a bus event). Batch I's integration-failure task is therefore the one genuinely green-field item in this plan — scoped narrowly below, not as generic monitoring infrastructure.
- **`schedules` module confirmed to publish no events** — only `get_event_handlers()` exists (a consumer hook), no `event_bus.publish` call anywhere in `backend/app/modules/schedules/*.py`. Batch B's schedule-change task is genuinely two steps: add the publish call to the existing schedule-change action, then subscribe.

## Review Focus

1. **A new handler double-fires** on an event already handled by an existing subscriber for the same `EventType` (e.g. two handlers both subscribed to `TREATMENT_PLAN_STATUS_CHANGED` for different purposes) — must not produce two emails per status change. Each batch's task below names the exact filter condition to avoid this.
2. **Tenant isolation regression** on every new handler — `clinic_id` must come from the event payload, never defaulted, exactly like the 25 existing workflows. Test per task.
3. **Cron-based triggers (overdue recall, overdue balance, staff task reminders) double-sending** across consecutive ticks for the same underlying record — each new cron task needs its own `dedup_key` scoped to the record + the trigger's natural period (e.g. one calendar month for recall, one day for balance reminders), mirroring `appointment_reminder`'s existing slot-aware key.
4. **A locale-incomplete template silently falling back to `en`** for a new workflow where `ar`/`fr` were forgotten — template-parity test per task, matching `test_email_template_parity.py`'s existing enforcement.
5. **The leads-assignment deferral being silently "implemented" anyway** by a future executor who doesn't re-read this plan's own evidence section — Task H.2 is written as an explicit no-op/deferral record, not an empty task that looks skippable.

---

### Batch A — Auth-adjacent (non-verification)

**Files:** Modify `backend/app/core/auth/router.py`, `backend/app/modules/notifications/handlers.py`, `backend/app/core/events/types.py`; create templates under `backend/templates/email/{ar,en,fr}/`.

- [ ] **A.1 Staff/admin welcome email** — publish a new `STAFF_CREATED` event from the existing admin-creates-staff action (`router.py`'s `create_user`); subscribe a handler sending template `staff_welcome`. Test: handler fires exactly once per staff creation, correct `clinic_id`, ar/en/fr render.
- [ ] **A.2 Password change confirmation** — publish `PASSWORD_CHANGED` from `reset_password` and the authenticated change-password endpoint (both paths); subscribe a handler sending template `password_changed`. Test: fires from both paths, not just one.
- [ ] **A.3 Account invitation — automate the send** — the invite-issuance endpoint (`router.py` ~line 663) currently returns the link for manual admin copy-paste; add a handler subscribed to the existing invite-created action (publish a new `STAFF_INVITED` event if none exists) that also emails the link via template `staff_invitation`, without removing the existing manual-copy response (both paths coexist). Test: email contains the same link the API response returns.
- [ ] **A.4 Account activation confirmation (Optional)** — publish `STAFF_ACTIVATED` from `set_password_from_invite`; subscribe, template `staff_activated`.
- [ ] **A.5 Account suspension notice (Optional)** — publish `STAFF_SUSPENDED` from the deactivate-user action; subscribe, template `staff_suspended`.

### Batch B — Clinic & staff management

- [ ] **B.1 Clinic welcome/onboarding (Mandatory)** — subscribe to the existing `CLINIC_CREATED` event (already published, currently consumed only for settings-seed, per `notifications/handlers.py`'s `on_clinic_created`) — add a second effect on the same event: send template `clinic_welcome` to the creating admin. Test: settings-seed behavior unchanged, email now also sent.
- [ ] **B.2 Role/permission change notice (Optional)** — publish `STAFF_ROLE_CHANGED` from `router.py`'s role-change endpoint (~line 1082); subscribe, template `staff_role_changed`.
- [ ] **B.3 Staff task reminders — overdue (Mandatory)** — new cron job `process_staff_task_reminders` in `notifications/tasks.py`, same shape as `process_appointment_reminders`, sweeping `StaffTask` rows past `due_date` with status not completed; publish `STAFF_TASK_OVERDUE`; subscribe, template `staff_task_overdue`. `dedup_key` scoped per task per day (no re-send more than once/day for the same overdue task).
- [ ] **B.4 Schedule changes (Optional, two-step)** — Step 1: add `event_bus.publish("schedule.changed", ...)` to `schedules`' own change-schedule service method (currently publishes nothing). Step 2: subscribe in `notifications/handlers.py`, template `schedule_changed`.

### Batch C — Patient management

- [ ] **C.1 Info-update confirmation (Optional)** — subscribe to existing `PATIENT_UPDATED`; template `patient_info_updated`; gate behind a settings toggle default-off (noisy if sent on every minor edit) — confirm this default with the coordinator before implementation, flagged as an open UX question, not assumed.
- [ ] **C.2 Consent notices (Optional)** — subscribe to existing `GDPR_CONSENT_GRANTED`/`GDPR_CONSENT_WITHDRAWN`; template `consent_recorded`.
- [ ] **C.3 Clinical document availability (Mandatory)** — subscribe to existing `DOCUMENT_GENERATED` (`core/events/types.py:153`); template `document_available`; body must link to the existing authenticated document-access screen, never attach the document itself (consistent with the coordinator's privacy framing — no PHI in the email body).
- [ ] **C.4 Patient follow-up communications (Optional)** — deferred within this batch to a later pass; no single existing event cleanly maps to "generic follow-up" — flagged as needing its own small design task before a handler can be written, not implemented speculatively here.

### Batch D — Appointments & agenda

- [ ] **D.1 Post-appointment follow-up (Optional)** — new cron sweep, 24h after `Appointment.end_time` for completed appointments with no existing follow-up sent; template `appointment_followup`.
- [ ] **D.2 Missed/no-show (Mandatory)** — subscribe to existing `APPOINTMENT_NO_SHOW` (`types.py:35`); template `appointment_no_show`.
- [ ] **D.3 Doctor/location reassignment (Mandatory)** — subscribe to existing `APPOINTMENT_CABINET_CHANGED` (`types.py:50`); template `appointment_reassigned`; must carry both the old and new doctor/location in the context, mirroring `appointment_reschedule`'s existing old/new pattern.

### Batch E — Recalls & reminders

- [ ] **E.1 Overdue recall (Mandatory)** — new monthly cron (per `RECALL_DUE`'s own code-comment design intent) in `recall_reminders/tasks.py`, sweeping recalls past due, publishing `RECALL_DUE`; subscribe, template `recall_due`. `dedup_key` scoped per recall per month.
- [ ] **E.2 Reactivation — consent-gated (Optional)** — subscribe to existing `RECALL_SNOOZED`/`RECALL_CANCELLED`; template `recall_reactivation`; must check the patient's `do_not_contact`/marketing-consent flag before sending (reuse the existing gateway consent check, do not add a second one).

### Batch F — Treatment & clinical workflows

- [ ] **F.1 Treatment plan availability/approval/rejection (Mandatory)** — subscribe to `TREATMENT_PLAN_CREATED` (availability, template `treatment_plan_available`) and `TREATMENT_PLAN_STATUS_CHANGED` filtered to approved/rejected-equivalent transitions (template `treatment_plan_decision` — confirm exact status string values on the model at implementation time, don't guess them here). `TREATMENT_PLAN_CONFIRMED` folds into the same handler as an explicit-approval alias if it's a distinct terminal state from `STATUS_CHANGED`.
- [ ] **F.2 Post-treatment instructions — content fix (Mandatory)** — NOT a new trigger; `treatment_completed` template already fires (existing handler) but has no care-instructions content. Add real localized content to `backend/templates/email/{ar,en,fr}/treatment_completed.html`. Test: template renders non-empty instructions block.
- [ ] **F.3 Prescription cancelled notice (Optional)** — subscribe to existing `PRESCRIPTION_CANCELLED`; template `prescription_cancelled`.
- [ ] **F.4 Orthodontic follow-up (Optional)** — subscribe to the ortho module's existing status-changed event; template `ortho_followup`.

### Batch G — Billing & financial workflows

- [ ] **G.1 Quotation rejected/expired/cancelled/superseded (Mandatory)** — subscribe to all four existing events (`BUDGET_REJECTED`/`EXPIRED`/`CANCELLED`/`SUPERSEDED`, `types.py:59,64,76,84`); one handler, template keyed by which event fired (`budget_rejected`/`budget_expired`/`budget_cancelled`/`budget_superseded` — or one shared template with a `reason` context variable, implementer's choice, document whichever is picked).
- [ ] **G.2 Outstanding/overdue balance reminder (Mandatory)** — new cron sweep over `billing`'s existing overdue query filter (confirmed to exist as a filter, not a trigger, per the audit); publish a new `INVOICE_OVERDUE` event; subscribe, template `invoice_overdue`. `dedup_key` scoped per invoice per week (avoid daily spam).
- [ ] **G.3 Refund confirmation (Mandatory)** — subscribe to existing `PAYMENT_REFUNDED` (`types.py:128`); template `payment_refunded`.

### Batch H — Leads & patient communication

- [ ] **H.1 Lead inquiry confirmation (Mandatory, two-step)** — Step 1: add `event_bus.publish("lead.created", ...)` to the leads public-intake service (new `EventType.LEAD_CREATED`) — this is wiring an existing action, not a new feature, per the D7 investigation above. Step 2: subscribe in `notifications/handlers.py`, template `lead_inquiry_confirmation`, respecting the leads module's existing daily-cap/consent gates (do not bypass them).
- [ ] **H.2 Lead assignment — DEFERRED, not implemented.** Re-investigated past the original audit's framing: no lead-assignment action exists anywhere in the `leads` module (confirmed by grep, see Investigation evidence above). This task is an explicit record that the workflow is deferred pending a real assignment feature, per this plan's own Global Constraint against building a feature solely to manufacture a trigger. Do not mark this "Implemented" by building an assignment feature as a side effect.
- [ ] **H.3 Lead follow-up (Optional)** — deferred alongside C.4 for the same reason (no single existing event cleanly maps); needs its own small design pass first.
- [ ] **H.4 Contact-form acknowledgment — add email leg (Mandatory)** — the existing public intake endpoint's synchronous JSON ack stays unchanged; add `event_bus.publish("lead.created", ...)` (same event as H.1, same handler) sending template `lead_inquiry_confirmation` as the email leg alongside the existing sync ack, not replacing it.
- [ ] **H.5 Conversion comms (Optional)** — deferred; rides on the generic `welcome` template today, a distinct message is a content decision, not an architecture one — flag for a future content-only pass.

### Batch I — Administrative & operational notifications

- [ ] **I.1 Integration connect/disconnect/failure alerts (Mandatory, narrowly scoped)** — confirmed no existing `*_FAILED` event exists for WhatsApp/Kapso or calendar_sync (only a retention *setting* for already-stored failures). Scope: add `WHATSAPP_KAPSO_CONNECTION_FAILED` and `CALENDAR_SYNC_CONNECTION_FAILED` events published from each module's own already-existing failure-handling code path (where a failure is already detected and logged today — wire a publish call there, do not build new failure-detection logic), subscribe one shared admin-alert handler, debounced the same way as SUB-C's `NOTIFICATION_FAILED` alert (reuse that debounce helper, don't write a second one).
- [ ] **I.2 Data export availability (Optional)** — subscribe to the GDPR export-completed point in `gdpr/service.py`; template `data_export_ready`; link to the authenticated download screen, never attach the export file itself.
- [ ] **I.3 GDPR request notices (Mandatory)** — subscribe to existing `GDPR_REQUEST_CREATED`/`GDPR_REQUEST_STATUS_CHANGED` (`types.py:364,367`); template `gdpr_request_update`.

---

**Category J (subscription/SaaS lifecycle): explicitly excluded, not even as a stub task** — no module exists; building one is out of scope per the coordinator's plan and the product owner's own instruction.

## Self-review notes

- **Spec coverage**: every Mandatory/Optional row from the coordinator's matrix has a task above except C.4/H.3/H.5, which are explicitly deferred with a stated reason (no clean event mapping) rather than silently dropped — consistent with "no workflow may disappear from the register."
- **Type/signature consistency**: every task reuses `email_service.send_templated()` / `NotificationGateway.enqueue()` / `event_bus.publish()` exactly as named in the existing codebase — no new delivery primitive introduced anywhere in this plan.
- **Proportion**: kept to signature + event name + template key + one test sentence per task rather than full TDD step expansion for all ~30 items — at this subsystem's scale, full per-task step expansion belongs in per-batch execution, not this planning document (flagged here rather than silently padding to match the skill's literal template, per its own proportion-check guidance).
