# Open GitHub issues — snapshot (2026-12-19)

**73 open issues** in `jadh1/dentalsystem`, all from the DF-01..DF-100 static-audit backlog (one, #10/DF-09, is the lowest-numbered still open). None of these have been independently verified except where noted in the Verified section below — `qa:needs-investigation` means exactly that: filed from a static code-reading audit, not yet reproduced against a running system.

| # | Title | Status |
|---|---|---|
| [#10](https://github.com/jadh1/dentalsystem/issues/10) | [DF-09 · CUR-DB] Payment storage is limited to two decimals | 🟡 needs investigation |
| [#25](https://github.com/jadh1/dentalsystem/issues/25) | [DF-24 · INV-226] Missing treatment IDs bypass replay protection | 🟡 needs investigation |
| [#26](https://github.com/jadh1/dentalsystem/issues/26) | [DF-25 · AUD-090] Budget reminders can repeat between milestones | 🟡 needs investigation |
| [#27](https://github.com/jadh1/dentalsystem/issues/27) | [DF-26 · A4] Cancellation can target the wrong calendar | 🟡 needs investigation |
| [#28](https://github.com/jadh1/dentalsystem/issues/28) | [DF-27 · CAL-02] Calendar titles can disclose treatment details | 🟡 needs investigation |
| [#29](https://github.com/jadh1/dentalsystem/issues/29) | [DF-28 · B34-TX] A completion message can survive a rollback | 🟡 needs investigation |
| [#30](https://github.com/jadh1/dentalsystem/issues/30) | [DF-29 · B34-DATA] Completion emails vary by clinical workflow | 🟡 needs investigation |
| [#31](https://github.com/jadh1/dentalsystem/issues/31) | [DF-30 · A1c-L] The connection-test email is Spanish-only | 🟡 needs investigation |
| [#32](https://github.com/jadh1/dentalsystem/issues/32) | [DF-31 · A5] Settings creation can roll back unrelated work | 🟡 needs investigation |
| [#34](https://github.com/jadh1/dentalsystem/issues/34) | [DF-33 · B24-A] One integration can interrupt the health report | 🟡 needs investigation |
| [#35](https://github.com/jadh1/dentalsystem/issues/35) | [DF-34 · B24-B] Failed refresh can leave stale health cards | 🟡 needs investigation |
| [#37](https://github.com/jadh1/dentalsystem/issues/37) | [DF-36 · AI-01] A spending limit alone may not restrict AI use | 🟡 needs investigation |
| [#38](https://github.com/jadh1/dentalsystem/issues/38) | [DF-37 · B30] Provider usage can become outdated | 🟡 needs investigation |
| [#39](https://github.com/jadh1/dentalsystem/issues/39) | [DF-38 · B35a] Assigned staff tasks select email only | 🟡 needs investigation |
| [#40](https://github.com/jadh1/dentalsystem/issues/40) | [DF-39 · B13-A] Storage backup errors can bypass failure reporting | 🟡 needs investigation |
| [#41](https://github.com/jadh1/dentalsystem/issues/41) | [DF-40 · B13-B] Large imaging objects are loaded into memory | 🟡 needs investigation |
| [#45](https://github.com/jadh1/dentalsystem/issues/45) | [DF-44 · B46-A] Automated scans can miss real page states | 🟡 needs investigation |
| [#46](https://github.com/jadh1/dentalsystem/issues/46) | [DF-45 · B46-L] Arabic and French translation keys were missing | 🟡 needs investigation |
| [#47](https://github.com/jadh1/dentalsystem/issues/47) | [DF-46 · B34-T] Notification handler tests stop at the gateway | 🟡 needs investigation |
| [#48](https://github.com/jadh1/dentalsystem/issues/48) | [DF-47 · B8] Patients cannot book through the reviewed QR flow | 🟡 needs investigation |
| [#49](https://github.com/jadh1/dentalsystem/issues/49) | [DF-48 · B9] Parallel treatment code systems lack a registry | 🟡 needs investigation |
| [#50](https://github.com/jadh1/dentalsystem/issues/50) | [DF-49 · B10] Treatment bundles lack a package definition | 🟡 needs investigation |
| [#51](https://github.com/jadh1/dentalsystem/issues/51) | [DF-50 · B11] Catalog updates lack a standalone CSV round trip | 🟡 needs investigation |
| [#52](https://github.com/jadh1/dentalsystem/issues/52) | [DF-51 · B25] Staff cannot select an arbitrary future send time | 🟡 needs investigation |
| [#53](https://github.com/jadh1/dentalsystem/issues/53) | [DF-52 · B32] A reminder schedule has only one offset | 🟡 needs investigation |
| [#54](https://github.com/jadh1/dentalsystem/issues/54) | [DF-53 · B33] Automatic channel choice is clinic-wide | 🟡 needs investigation |
| [#55](https://github.com/jadh1/dentalsystem/issues/55) | [DF-54 · B38] Check-in cannot identify an NFC arrival | 🟡 needs investigation |
| [#56](https://github.com/jadh1/dentalsystem/issues/56) | [DF-55 · B39] A kiosk identifier lacks a full shared-device flow | 🟡 needs investigation |
| [#57](https://github.com/jadh1/dentalsystem/issues/57) | [DF-56 · B40] Wi-Fi arrival detection is absent from check-in | 🟡 needs investigation |
| [#58](https://github.com/jadh1/dentalsystem/issues/58) | [DF-57 · B43] Historical wait times do not provide a live queue | 🟡 needs investigation |
| [#59](https://github.com/jadh1/dentalsystem/issues/59) | [DF-58 · B44] Arrival does not trigger a dedicated staff alert | 🟡 needs investigation |
| [#60](https://github.com/jadh1/dentalsystem/issues/60) | [DF-59 · B45] Arrival does not request outstanding forms | 🟡 needs investigation |
| [#61](https://github.com/jadh1/dentalsystem/issues/61) | [DF-60 · B28] Simulated SMS cannot establish delivery | 🟡 needs investigation |
| [#62](https://github.com/jadh1/dentalsystem/issues/62) | [DF-61 · GAP-01] Payment notification can commit before the payment and omit its receipt | 🟡 needs investigation |
| [#63](https://github.com/jadh1/dentalsystem/issues/63) | [DF-62 · GAP-01] Downloaded receipts default to Spanish regardless of clinic language | 🟡 needs investigation |
| [#64](https://github.com/jadh1/dentalsystem/issues/64) | [DF-63 · GAP-01] PDF fallback can return HTML bytes as a successful PDF | 🟡 needs investigation |
| [#65](https://github.com/jadh1/dentalsystem/issues/65) | [DF-64 · Clinical] Critical systemic disease omitted from alerts without a medical-context row | 🟡 needs investigation |
| [#66](https://github.com/jadh1/dentalsystem/issues/66) | [DF-65 · Records] Restoring a patient reactivates previously deleted documents | 🟡 needs investigation |
| [#67](https://github.com/jadh1/dentalsystem/issues/67) | [DF-66 · Clinical] A stale draft edit can change a prescription after issuance | 🟡 needs investigation |
| [#68](https://github.com/jadh1/dentalsystem/issues/68) | [DF-67 · Scheduling] Changing an appointment patient can retain another patient’s planned treatments | 🟡 needs investigation |
| [#69](https://github.com/jadh1/dentalsystem/issues/69) | [DF-68 · Scheduling] Successful calendar syncs exhaust the lifetime retry counter | 🟡 needs investigation |
| [#70](https://github.com/jadh1/dentalsystem/issues/70) | [DF-69 · Scheduling] Professional reassignment can queue the previous calendar owner | 🟡 needs investigation |
| [#71](https://github.com/jadh1/dentalsystem/issues/71) | [DF-70 · Scheduling] A reschedule combined with confirmation can skip sync | 🟡 needs investigation |
| [#72](https://github.com/jadh1/dentalsystem/issues/72) | [DF-71 · Scheduling] Returning to a previous professional reuses a deleted event ID | 🟡 needs investigation |
| [#73](https://github.com/jadh1/dentalsystem/issues/73) | [DF-72 · Scheduling] Per-row commit releases locks on the remaining calendar batch | 🟡 needs investigation |
| [#74](https://github.com/jadh1/dentalsystem/issues/74) | [DF-73 · Finance] Refunded on-account payments can remain available as patient credit | 🔴 **CONFIRMED BUG** |
| [#75](https://github.com/jadh1/dentalsystem/issues/75) | [DF-74 · Finance] A budget invoice link can consume unrelated free credit from the same payment | 🟡 needs investigation |
| [#76](https://github.com/jadh1/dentalsystem/issues/76) | [DF-75 · Finance] Credit-note settlement can pass base amounts directly into foreign-currency refunds | 🟡 needs investigation |
| [#77](https://github.com/jadh1/dentalsystem/issues/77) | [DF-76 · Finance] Prior refunds can reduce the credit-note refund cap twice | 🟡 needs investigation |
| [#78](https://github.com/jadh1/dentalsystem/issues/78) | [DF-77 · Finance] Draft invoice linkage can make a direct treatment disappear from receivables | 🟡 needs investigation |
| [#79](https://github.com/jadh1/dentalsystem/issues/79) | [DF-78 · Finance] Direct treatment invoice lines need consistent patient ownership | 🟡 needs investigation |
| [#80](https://github.com/jadh1/dentalsystem/issues/80) | [DF-79 · Finance] Concurrent direct invoicing can link one earned entry twice | 🟡 needs investigation |
| [#81](https://github.com/jadh1/dentalsystem/issues/81) | [DF-80 · Finance] Reversal entries can appear as new billable work | 🟡 needs investigation |
| [#82](https://github.com/jadh1/dentalsystem/issues/82) | [DF-81 · Scheduling] Rescheduling outside working hours can lose the audit reason | 🟡 needs investigation |
| [#83](https://github.com/jadh1/dentalsystem/issues/83) | [DF-82 · Communications] Notification workers lose locks on the rest of a claimed batch | 🟡 needs investigation |
| [#84](https://github.com/jadh1/dentalsystem/issues/84) | [DF-83 · Communications] Kapso transport uncertainty is retried as a definite rejection | 🟡 needs investigation |
| [#85](https://github.com/jadh1/dentalsystem/issues/85) | [DF-84 · Communications] Delivery failure callbacks can requeue an accepted message without retry classification | 🟡 needs investigation |
| [#86](https://github.com/jadh1/dentalsystem/issues/86) | [DF-85 · Communications] Patient opt-out does not stop previously queued WhatsApp messages | 🟡 needs investigation |
| [#87](https://github.com/jadh1/dentalsystem/issues/87) | [DF-86 · Communications] Patient reschedule emails and invitations can carry the old appointment time | 🟡 needs investigation |
| [#88](https://github.com/jadh1/dentalsystem/issues/88) | [DF-87 · Communications] A same-time appointment edit can permanently suppress its pending reminder | 🟡 needs investigation |
| [#89](https://github.com/jadh1/dentalsystem/issues/89) | [DF-88 · Communications] Calendar invitations reuse revision 1 across successive reschedules | 🟡 needs investigation |
| [#90](https://github.com/jadh1/dentalsystem/issues/90) | [DF-89 · Communications] SMTP cleanup failure can resend mail already accepted by the server | 🟡 needs investigation |
| [#91](https://github.com/jadh1/dentalsystem/issues/91) | [DF-90 · Communications] Template tests inflate local email usage while health statistics exclude them | 🟡 needs investigation |
| [#92](https://github.com/jadh1/dentalsystem/issues/92) | [DF-91 · Communications] Resend allowlist rejection is retried despite an explicit non-retryable result | 🟡 needs investigation |
| [#93](https://github.com/jadh1/dentalsystem/issues/93) | [DF-92 · Communications] Out-of-order suppression events can reverse a newer recipient decision | 🟡 needs investigation |
| [#94](https://github.com/jadh1/dentalsystem/issues/94) | [DF-93 · Communications] Console-only email can publish a real sent event in development | 🟡 needs investigation |
| [#95](https://github.com/jadh1/dentalsystem/issues/95) | [DF-94 · Communications] A failed template test can silence a subsequent operational email alert | 🟡 needs investigation |
| [#96](https://github.com/jadh1/dentalsystem/issues/96) | [DF-95 · Communications] Dispatch can replace an explicit digest subject while logs retain the original | 🟡 needs investigation |
| [#97](https://github.com/jadh1/dentalsystem/issues/97) | [DF-96 · Communications] Domain refresh can cancel a pending deletion | 🟡 needs investigation |
| [#98](https://github.com/jadh1/dentalsystem/issues/98) | [DF-97 · Communications] A lost domain creation response can strand a remote domain | 🟡 needs investigation |
| [#99](https://github.com/jadh1/dentalsystem/issues/99) | [DF-98 · Communications] Domain recovery treats a failed inventory lookup as proof of absence | 🟡 needs investigation |
| [#100](https://github.com/jadh1/dentalsystem/issues/100) | [DF-99 · Communications] Concurrent domain registrations can exceed organization and platform limits | 🟡 needs investigation |
| [#101](https://github.com/jadh1/dentalsystem/issues/101) | [DF-100 · Communications] Sender freshness can be renewed without a new verification result | 🟡 needs investigation |

---

## Verified (3 of 73)


### 🔴 Confirmed bug — [#74 · DF-73](https://github.com/jadh1/dentalsystem/issues/74) — Refunded on-account payments can remain available as patient credit

**Status:** `qa:confirmed`, `severity:high` — still open, not yet fixed.

Reproduced live against a real test database (not just read from code):
1. Created a $100.00 on-account payment for a patient with no invoices via `POST /api/v1/payments`.
2. Confirmed `available_credit` = `100.00` via `GET /api/v1/billing/patients/{id}/receivable-summary`.
3. Refunded the full $100.00 via `POST /api/v1/payments/{payment_id}/refunds`.
4. Re-checked the receivable summary: **`available_credit` was still `100.00`** — expected `0.00`.

**Root cause:** `PatientReceivableService.get_patient_receivable` (`backend/app/modules/billing/service.py`, ~L919-992) sums `PaymentAllocation.amount` for on-account payments, but a refund (`backend/app/modules/payments/workflow.py::refund_payment`) only ever writes a separate `Refund` row — it never adjusts `PaymentAllocation.amount`. Billing's only subscriber to the refund event (`on_payment_refunded`) re-evaluates invoices the payment was linked to, but has no effect on unassigned/on-account credit. No code path nets a refund out of on-account credit anywhere.

---

### ✅ Fixed, verified — [#21 · DF-20](https://github.com/jadh1/dentalsystem/issues/21) — Direct completion can ignore accepted discounts

**Status:** `qa:resolved`, closed.

Already fixed in commit `d7e1396c` before this check. Ran the project's own regression test live: `tests/test_treatment_plan.py::test_fin16_direct_perform_on_a_discounted_item_books_the_accepted_total` — **PASSED**. The test directly covers the issue's own numbers (an 800 line discounted to 576 with 144 already earned must book 432, not 656).

---

### ✅ Fixed, verified — [#22 · DF-21](https://github.com/jadh1/dentalsystem/issues/22) — Two users can close the same periodontal chart

**Status:** `qa:resolved`, closed (was already closed before this check).

`close_snapshot` (`backend/app/modules/periodontogram/service.py:355`) locks the row with `for_update=True` and re-checks status after acquiring the lock, with the code's own comment citing this exact issue. Ran the real concurrency regression test live: `tests/modules/periodontogram/test_snapshot_lifecycle.py::test_close_is_exactly_once_under_concurrency` — **PASSED**.
