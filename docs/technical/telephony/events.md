---
module: telephony
last_verified_commit: 0000000
---

# telephony — events

## Published

| Event | When | Payload |
|-------|------|---------|
| `call.ringing` | inbound/outbound call starts ringing | clinic_id, call_log_id, call_id, event, direction, from_number, to_number, patient_id (null when unmatched) |
| `call.answered` | call answered | same |
| `call.ended` | call ended (answered earlier) | same |
| `call.missed` | explicit missed event, or ended-without-answer on inbound | same |
| `call.unknown_caller` | alongside `call.ringing` when no patient matched | same |

All published with `db=` (transactional, ADR 0019). The published
event reflects the final status, not the incoming event name — an
ended-without-answer inbound call publishes `call.missed`, never
`call.ended`. `patient_timeline` / `integrations` may still subscribe
without importing this module.

## Subscribed

| Event | Handler | Mode | Effect |
|---|---|---|---|
| `call.missed` | `handlers.on_call_missed` | transactional (ADR 0019) | When the call matched a patient: creates an unassigned `StaffTask` ("Llamada perdida: `<patient>`"), assigned to the clinic's longest-standing admin so the existing `staff_task.created` email wiring also fires (Phase 5 missed-call follow-up). |
