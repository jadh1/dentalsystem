---
module: notifications
last_verified_commit: 0000000
---

# Notifications — events

> _Scaffolded stub — replace with proper documentation when this module is next touched._

Per-module slice of [`docs/events-catalog.md`](../../events-catalog.md)
(auto-generated). Update both files when adding or removing events.

## Published

Published by the gateway (`gateway.py`) across the outbox lifecycle:

| Event | When |
|-------|------|
| `notification.queued` | A message is enqueued for delivery. |
| `notification.sent` | An adapter delivered the message. |
| `notification.failed` | A send attempt failed (will retry until `max_attempts`). |
| `notification.delivered` | Vendor webhook reports delivered/read. |
| `notification.reply_received` | Inbound reply logged (vendor webhook, Phase 2). |
| `email.sent` / `email.failed` | **Legacy, dual-published** for `channel=email` only, one release, so `patient_timeline` keeps working. |
| `credit_note.issued` | **B34**: `billing/workflow.py`'s `issue_invoice` now publishes this (transactional, `db=db`) when the issued invoice is a credit note (`credit_note_for_id` set) — the pre-existing `invoice.issued` fires identically for a regular invoice and a credit note, so this is a dedicated signal for subscribers that only care about the credit-note case. Had zero publishers before this pass (Phase 1 reconciliation D.2/D.4). |

## Subscribed

Eleven are **transactional** (ADR 0019): they queue a `CommunicationMessage`
on the publisher's session inside a savepoint, and the outbox tick does the
sending. A rolled-back request queues nothing (issue #183). Four more
(`clinic.created`, `copilot.digest.requested`, `payment.recorded`,
`treatment_plan.treatment_completed`) are **own-session** — their publisher
does not pass `db=`, so each opens its own session instead.

GDPR erasure is not an event subscription: the module exposes a
`NotificationsErasureContributor` (`erasure.py`), pulled by `gdpr` inside
the erasure transaction (ADR 0038, #546).

| Event | Handler | Effect |
|-------|---------|--------|
| `appointment.scheduled` | `handlers.on_appointment_scheduled` | Enqueue `appointment_confirmation`. |
| `appointment.updated` | `handlers.on_appointment_updated` | Any plain field edit (no status change). Always retracts any reminder already queued for the OLD slot (`NotificationGateway.retract_appointment_reminders`); the normal 5-min sweep enqueues a fresh one for the new slot on its own, now unblocked by the slot-aware `dedup_key`. When the payload carries `rescheduled: true` (a genuine `start_time` change, not e.g. a `treatment_type` edit), additionally enqueues `appointment_reschedule`. |
| `appointment.cancelled` | `handlers.on_appointment_cancelled` | Enqueue `appointment_cancelled`, and retract any reminder already queued for this appointment. |
| `patient.created` | `handlers.on_patient_created` | Enqueue `welcome`. |
| `budget.sent` | `handlers.on_budget_sent` | Enqueue `budget_sent` (only when `send_method` is `email` or `whatsapp`; staff pick is honoured exactly). |
| `budget.accepted` | `handlers.on_budget_accepted` | Enqueue `budget_accepted`. |
| `budget.reminder_sent` | `handlers.on_budget_reminder_sent` | Enqueue `budget_reminder` with the public quote link (#287 bug 7). |
| `invoice.sent` | `handlers.on_invoice_sent` | Enqueue `invoice_sent` (only when `send_method` is `email` or `whatsapp`). |
| `clinic.created` | `handlers.on_clinic_created` | Bug A5: eagerly create the clinic's `ClinicNotificationSettings` row (same safe, email-only defaults as the fallback it replaces) — own-session, matching every other module's `clinic.created` seeder. Not the only safety net: `_clinic_channels` also self-heals via `get_or_create_clinic_settings`. |
| `copilot.digest.requested` | `handlers.on_copilot_digest_requested` | Bug A3: `copilot` (which keeps `manifest.depends = []`, ADR 0003) publishes the fully-resolved digest send request instead of importing `NotificationGateway` directly. Enqueues as a staff recipient (`patient_id` never set — the patient consent path does not run), `force_send=True` (copilot's own `digest_enabled` + recipient list already gated this upstream), `channels=["email"]` (WhatsApp/SMS/Push all require a `Patient` today — not attempted), with the carried `dedup_key` collapsing a scheduler double-fire to one queued message. |
| `prescription.issued` | `handlers.on_prescription_issued` | **B34**. Enqueue `prescription_issued` with the issued medications (re-queries `PrescriptionItem` — the event payload only carries IDs). |
| `payment.recorded` | `handlers.on_payment_recorded` | **B34**. Own-session (`payments/workflow.py` publishes without `db=`). Enqueue `payment_recorded`. |
| `credit_note.issued` | `handlers.on_credit_note_issued` | **B34**. Enqueue `credit_note_issued`. |
| `treatment_plan.treatment_completed` | `handlers.on_treatment_plan_treatment_completed` | **B34**. Own-session (`treatment_plan/service.py` publishes without `db=`). Enqueue `treatment_completed`. This is the event that actually fires for a completed plan item — the bare `EventType.TREATMENT_COMPLETED` the original B34 roadmap doc named has zero publishers anywhere in the codebase (Phase 1 reconciliation D.2); subscribing to it would be dead code. |
| `staff_task.created` | `handlers.on_staff_task_created` | **B34**. Staff recipient, not a patient: resolves the task's `assignee_id` to a `User` and sends with `to_address` + `force_send=True` + `channels=["email"]`, same shape as the copilot digest. Skipped when the task is unassigned. |
| `lab_order.status_changed` | `handlers.on_lab_order_status_changed` | **B34**. Staff recipient, not a patient (Phase 1 reconciliation D.2): resolves the order's `created_by` to a `User` and sends the same way as `staff_task.created`. Skipped when the order has no recorded creator. |

## Adding a new event

1. Add the constant to `backend/app/core/events/types.py` (`EventType`).
2. Publish from a service method after `flush()` — the bus runs handlers
   inline, *before* the request commits. Pass `db=db` so transactional
   subscribers can join the transaction (ADR 0019, issue #183).
3. Add the row to the table(s) above.
4. Run `python backend/scripts/generate_catalogs.py` to refresh the
   global catalog.
