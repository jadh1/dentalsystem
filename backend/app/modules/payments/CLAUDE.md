# Payments module

Patient-centric collections, allocations to budgets / on-account,
refunds, patient ledger, and dental payment reports.

Issue #53. ADR 0010 documents the architectural inversion: billing
depends on payments, the reverse is forbidden. The link
``invoice ↔ payment`` lives in the billing module's own
``invoice_payments`` table; payments does not import billing.

## Public API

Routes mounted at `/api/v1/payments/`.

| Path | Method | Permission |
|---|---|---|
| `/` | GET | `payments.record.read` |
| `/` | POST | `payments.record.write` |
| `/{id}` | GET | `payments.record.read` |
| `/{id}/receipt` | GET | `payments.record.read` |
| `/{id}/reallocate` | POST | `payments.record.write` |
| `/{id}/refunds` | GET | `payments.record.read` |
| `/{id}/refunds` | POST | `payments.record.refund` |
| `/staged-collections` | GET | `payments.record.read` |
| `/staged-collections` | POST | `payments.record.write` |
| `/staged-collections/{id}/cancel` | POST | `payments.record.write` |
| `/patients/{patient_id}/ledger` | GET | `payments.record.read` |
| `/patients/{patient_id}/pending-charges` | GET | `payments.record.read` |
| `/budgets/{budget_id}/allocations` | GET | `payments.record.read` |
| `/reports/summary` | GET | `payments.reports.read` |
| `/reports/trends` | GET | `payments.reports.read` |
| `/reports/by-method` | GET | `payments.reports.read` |
| `/reports/by-professional` | GET | `payments.reports.read` |
| `/reports/aging-receivables` | GET | `payments.reports.read` |
| `/reports/refunds` | GET | `payments.reports.read` |

## Dependencies

`manifest.depends = ["patients", "budget"]`. **Never add billing** —
that would create a cycle (billing.depends includes payments). Read
ADR 0010 before touching the dependency list.

## Permissions

`payments.record.{read,write,refund}`, `payments.reports.read`.

Refund is admin/dentist by default. Clinic admins may grant
`payments.record.refund` to receptionists via the roles UI — no code
change required.

## Tools exposed

Agent tools in `tools.py` (wrap `PaymentReportsService`, no logic duplicated).

| Tool | Category | Wraps | Permission |
|---|---|---|---|
| `payments_summary` | READ | `PaymentReportsService.summary` | `payments.reports.read` |
| `collections_by_method` | READ | `PaymentReportsService.by_method` | `payments.reports.read` |
| `record_payment` | WRITE | `workflow.record_payment` | `payments.record.write` |
| `patient_payment_history` | READ | `LedgerService.get_patient_ledger` (filtered) | `payments.record.read` |

**Off-books boundary.** These expose the **collection axis only** (gross
collected / refunded). They drop `clinic_receivable_total` /
`patient_credit_total` — "what's owed" is the invoiced-minus-collected
diff this module must never surface (see the gotcha below). Aging /
ledger-**balance** tools are deliberately NOT exposed to the agent:
`patient_payment_history` strips the ledger down to payments + refunds
(+ on-account balance, which is a subset of what was paid) and drops
`total_earned` / `patient_credit` / `clinic_receivable` before
returning. Enforced by tests in `tests/test_module_tools.py`.

## Events emitted

- `payment.recorded` — payload `{clinic_id, payment_id, patient_id, amount, currency, method, payment_date, occurred_at}` (`workflow.py:336-363`). **Published transactionally since F6 Task 14** (`db=db`, ADR 0019) — `treasury`'s own subscriber posts the matching `TreasuryEntry` inside this same session, so a posting failure rolls back the whole payment. Both of this event's subscribers are transactional now: `notifications.on_payment_recorded` was converted from own-session to `begin_nested()` on 2026-12-23 (the second B34-TX-class fix — registered before `treasury`, so its old own-session commit could durably queue a "payment received" notification for a payment a later treasury-posting failure then rolled back) — see that module's CLAUDE.md gotchas and `treasury/CLAUDE.md`'s "Event subscriptions" section.
- `payment.allocated` — payload `{clinic_id, payment_id, patient_id, actor_id, allocation_id, target_type, target_id, amount, previous_target_type, previous_target_id, context, occurred_at}`. Fired once per allocation row on create and on reallocate. **Published transactionally** (`db=db`, ADR 0019): billing's `payment_bridge` runs inside the same session and mirrors budget allocations onto the budget's invoices — a failure there rolls the payment back. `context` is an opaque dict echoed from `record_payment(context=...)`; this module never reads it.
- `payment.refunded` — payload `{clinic_id, payment_id, refund_id, amount, currency, reason_code, refunded_by, occurred_at}`. **Published transactionally** (billing recomputes invoice status in-tx). `currency` is the refunded `Payment`'s own currency (added F6 Task 3, 2026-12-23) — a later consumer (treasury journal entry) needs it without re-querying the payment.

## Events consumed

| Event | Handler | Effect |
|---|---|---|
| `odontogram.treatment.performed` | `on_treatment_performed` | Upsert `PatientEarnedEntry` (single-session row, `source_session_id=NULL`) |
| `treatment_plan.item_session_completed` | `on_session_completed` | Upsert per-session `PatientEarnedEntry` keyed on `(treatment_id, source_session_id)`. Replaces the legacy `treatment_plan.treatment_completed` subscription since the multi-session feature — see ADR/changelog. |
| `odontogram.treatment.reversed` | `on_treatment_reversed` | FIN-13 (financial architecture program F3/§4). Finds **every** un-reversed original entry for the treatment (`reverses_entry_id IS NULL`) — one for a direct completion, one *per completed session* for a staged/plan-linked treatment — and inserts a compensating negative entry for each, preserving its `source_session_id` (never forced to `NULL`). Generalized 2026-12-17 after finding the original single-entry-only version silently left a multi-session treatment's revenue untouched while still reporting the reversal as successful — see `test_treatment_reversal.py::test_reverse_multi_session_staged_treatment_compensates_every_entry` (confirmed to fail against the narrow version). No-op if the treatment never earned anything. Idempotent against event redelivery via `uq_earned_entry_reverses` (`on_conflict_do_nothing`, one compensating row per original). |
| `budget.rejected`, `budget.cancelled` | `on_budget_rejected_or_cancelled` | GitHub #187. Transactional (`db=db`). Clears `reserved_for_budget_id` on every on-account allocation reserved for the budget — it became terminal without being billed, so there's no invoice to apply the reservation to. |
| `budget.expired` | `on_budget_expired` | GitHub #187. Same release as above, but own-session — the automatic expiry sweep batches many budgets and doesn't publish transactionally. |

Both handlers require `unit_price`/`price_snapshot` in the payload. If
the publisher omits it, the entry is skipped with a warning — see
gotchas below. **A null price is deliberate, not an error**: when
treatment_plan finalizes a sessioned item it publishes
`odontogram.treatment.performed` with `unit_price: null` because the
sessions already booked the money per-session. Exclusivity between the
two earned paths is the publishers' responsibility
(`docs/technical/payments/events.md`); this module stays a dumb ledger.
Idempotency is DB-level: `uq_earned_treatment_session` (session rows) +
partial index `uq_earned_treatment_null_session` (NULL rows, `pay_0004`
— plain unique constraints treat NULLs as distinct).

## Frontend slots rendered

Entry points for payment-*gateway* modules (#365 / #263, ADR 0010).
`payments` registers nothing into them; on a clean install they render
nothing. Country gating is the gateway's `condition` (same as
`verifactu` / `india_gst`), never ours.

| Slot | Where | `ctx` |
|---|---|---|
| `payments.collect.actions` | next to "New payment" (payments page), "Cobrar" (`PatientPaymentsPanel`, both buttons), "Collect" (`BudgetPaymentsCard`) | `{ patient?, budget?, prefer_invoice_id? }` — each host passes what it has |
| `payments.create.methods` | inside `PaymentCreateModal`'s own "Collect now" group, below the manual method chips (the group and its heading render only when `resolve()` returns an entry for the modal's ctx, #506) — the module component renders its own `.method-chip` buttons (the style is unscoped for that) and calls `ctx.select({ id, label, panel, panelProps? })`; on submit the modal validates patient/amount/allocations as usual and swaps its body for `panel` (props `form = { patient_id, patient_name, amount, allocations }` + `panelProps`), which emits `created(payment)` or `back`. Waiting/expiry/retries belong to the panel, never to the modal | `{ clinic, selectedId, select }` |
| `payments.list.row.meta` | payments list row, under the date · method line | `{ payment, clinic }` |
| `payments.ledger.row.meta` | patient ledger row, under the meta line | `{ entry }` |
| `payments.detail.sections` | payments list row, above the refund action (there is no dedicated detail view yet — this is its stand-in) | `{ payment }` |

## Frontend slots consumed

| Slot | Component | Permission |
|---|---|---|
| `budget.detail.sidebar` | `BudgetPaymentsCard` (cobrado / pendiente / allocations + "Cobrar" CTA) | `payments.record.read` |
| `reports.categories` | `PaymentsReportEntry` — **dormant**: the `/reports` dashboard stopped rendering this slot when it moved to native drill-down chips, and hardcodes the "Cobros" chip instead (`payments` is in its `manifest.depends`). The registration stays for backwards compatibility; see reports/CLAUDE.md. New entry points should target `reports.dashboard.widgets`. | `payments.reports.read` |
| `patient.detail.administracion.payments` | `PatientPaymentsPanel` (patient ledger inside the Administración tab — KPIs + timeline + row menu with refund / "Asignar a presupuesto…" (`PaymentReallocateModal` → `/reallocate`) + "Pendiente de cobrar" card) | `payments.record.read` |

Registered in `frontend/plugins/slots.client.ts`. Cards receive `ctx`
from the host page (`{ budget }`, `{ patient, patientId }`) and never
import anything from the host module's code — only the slot name and
the public endpoints.

## Lifecycle

- `installable=True`, `auto_install=True`, `removable=False`.
- Fiscal/contable retention forbids data deletion; uninstall is
  blocked by manifest.

## Staged collections (F6 Task 16)

`bank_transfer`/`direct_debit` are not recorded immediately like cash/card — the money is only
*initiated*, not yet in hand. `staged_collection.py` gives these two methods a real two-step
lifecycle, enforced by `record_payment` itself (the one chokepoint):

1. **Claim** — `POST /staged-collections` (`staged_collection.claim()`) inserts a
   `StagedCollection` row with `status='pending'`. Validates `method` is one of
   `STAGED_COLLECTION_METHODS = frozenset({"bank_transfer", "direct_debit"})`. `allocations` is
   stored (JSONB) in the same `{target_type, target_id?, amount, reserved_for_budget_id?}` shape
   `record_payment`'s own `allocations` parameter takes, but it is informational only — the
   confirming `PaymentCreate` call still passes its own `allocations`, validated independently;
   nothing auto-applies the staged row's stored allocations.
2. **Confirm** — once the transfer is actually verified received, `POST /` (`PaymentCreate
   .pending_collection_id`) threads the staged row's id into `record_payment`. That function
   loads+locks the row `FOR UPDATE`, rejects a missing id (for a staged method) or a stray one
   (for any other method), rejects a nonexistent/wrong-clinic/wrong-patient/wrong-status/
   mismatched-amount/mismatched-currency row, and on success flips it to `confirmed`
   (`confirmed_payment_id`, `confirmed_at`) **in the same transaction** as the real `Payment`
   insert — before the transactional `payment.recorded`/`payment.allocated` publishes. A later
   failure in either (e.g. a forced treasury-posting error, `treasury`'s own subscriber) rolls
   the flip back along with the `Payment` row, leaving the staged row exactly `pending` again.
3. **Cancel** — `POST /staged-collections/{id}/cancel` (`staged_collection.cancel()`) loads+locks
   the same way, requires `status='pending'`, flips to `cancelled` (`cancelled_by`/
   `cancelled_at` — added beyond the task's own minimal column list for the same audit-trail
   reason `claimed_at`/`claimed_by` and `confirmed_at`/`confirmed_payment_id` exist: every status
   transition this row can make has a "when" and a "who").

**`PaymentWorkflowError` now lives in `exceptions.py`**, not `workflow.py` — moved there so
`staged_collection.py` can raise the same type `record_payment` does without an import cycle
(`workflow.py` imports `StagedCollection`/`STAGED_COLLECTION_METHODS` from
`staged_collection.py`, so the reverse import would cycle). `workflow.py` re-exports it
(`from .exceptions import PaymentWorkflowError`) — every pre-existing `from
app.modules.payments.workflow import PaymentWorkflowError` call site (billing, `payment_gateways`,
this module's own `tools.py`) is unaffected.

**`claim()`'s idempotency replay is deliberately stricter than `record_payment`'s own precedent.**
`record_payment` returns the existing `Payment` on any `idempotency_key` match, with no content
check at all — fine there, since a `Payment` is a single, already-fully-specified terminal fact.
A staged collection is mid-lifecycle: a mismatched replay (same key, different amount/currency)
is far more likely a genuine caller bug about to confirm against the *wrong* staged row, which is
a materially worse failure mode — `claim()` raises instead of silently handing back the mismatched
row.

**No automated webhook-driven confirmation** — claim/confirm/cancel are manual-only by design
(the task's own scope). **`REFUND_REASON_CODES`'s `"payment_returned"` stays unwired** here — see
the Gotchas entry below; it's reserved for a later, separate automated direct-debit-bounce task.

**Claiming from the UI (F6 Task 31)**: `usePayments().claimStagedCollection`/
`cancelStagedCollection` wrap the two endpoints above — thin, no logic duplicated.
`CollectAmountModal`/`BudgetCollectModal`/billing's `InvoiceCollectModal` all call `claim()` on
submit for a staged method instead of recording directly.

**Confirming from the UI (F6 Task 32)**: `/payments/staged-collections` (linked from the main
`/payments` list page) lists every `StagedCollection` for the clinic via the new `GET
/staged-collections` endpoint (`staged_collection.list_staged_collections` — clinic-scoped,
paginated, filterable by `status`/`method`/`patient_id`, defaults to `pending` in the UI since
that's the actionable state). A pending row's "Confirm" action opens
`ConfirmStagedCollectionModal.vue`, which calls the exact same chokepoint any other confirmation
does — `usePayments().create(..., pending_collection_id)` — never a parallel mechanism;
patient/method/amount/currency are shown read-only (already fixed by the claim), only
destination/payment-date/reference/notes are genuinely editable at confirmation time. "Cancel"
calls `cancelStagedCollection` directly (with a `useConfirm()` guard dialog). **`claim()`/
`cancel()`'s own responses never populate `StagedCollectionResponse.patient`** (they don't
eager-load the relationship) — only the list endpoint does
(`StagedCollectionResponse.from_model(row, include_patient=True)`); don't call the bare
`StagedCollectionResponse.model_validate(staged)` constructor directly anywhere in this module,
always go through `.from_model(...)`, or a future caller that happens to touch `.patient` on an
un-eager-loaded row will crash with `MissingGreenlet` under `AsyncSession`.

## Gotchas

- **Static-prefix routes (`/reports/*`, `/summary/*`, `/filters/*`) must stay registered *before*
  the dynamic `/{payment_id}/...` routes in `router.py` (fixed 2026-12-22, incidental finding
  while closing GitHub #164).** Starlette matches routes in registration order; a bare
  `{payment_id}` segment greedily matches any literal first segment too, so a static route with
  the same second-segment literal as one of the `/{payment_id}/...` routes (e.g. `/reports/
  refunds` vs. `/{payment_id}/refunds`) silently never gets reached if it's declared later — the
  request matches the dynamic route first, with `payment_id` set to the literal string, then
  fails UUID parsing with a 422. `GET /reports/refunds` was broken this way since it was added;
  caught by writing a *live* HTTP test for it, not by inspection — no `/{payment_id}/refunds`
  test exercises the collision, and the dynamic route's own UUID-typed parameter makes the
  failure look like a client validation error, not a routing bug.
- **Methods are a closed list** — `PAYMENT_METHODS` (models) and the
  `PaymentMethod` Literal (schemas) must stay in sync; `upi` /
  `netbanking` (#365) exist for India gateway modules; the create modal
  and the list's method filter show them only when the clinic's
  server-side country is `IN` (`useClinicCountry`). The refund modal
  always offers the source payment's method, whatever the country.
- **Reason codes are a closed list too** — `REFUND_REASON_CODES` (models) and the `RefundReason`
  Literal (schemas) must stay in sync, same convention as `PAYMENT_METHODS`/`PaymentMethod` above
  (and the frontend `RefundReason` TS type in `frontend/app/types/index.ts`, plus an English label
  under `payments.refund.reasonCodes.<code>` — `tests/test_i18n_vocabulary_labels.py` enforces the
  label). `"payment_returned"` (added F6 Task 3) is reachable via the API today but intentionally
  not offered in `RefundConfirmModal.vue`'s manual-refund dropdown — it's for Task 16's automated
  direct-debit-bounce path, not a reason staff should pick by hand yet.
- **`idempotency_key` short-circuits `record_payment`** (#365): a key
  hit returns the existing payment *before* any validation — the
  caller's retry gets the original row, allocations untouched. Unique
  per clinic via a partial index (`NOT NULL` only); `None`/empty never
  collides. Two *concurrent* calls both miss that pre-check — the INSERT
  runs in a savepoint and the `IntegrityError` loser re-reads and returns
  the winner's row, so a gateway webhook retry storm is always safe.
- **`useClinicCountry()` lives in the host** (`frontend/app/composables`),
  not this layer: the shared `CollectAmountModal` needs the same IN gate
  and host components can't import from a layer.

- **No `is_voided` flag.** Total reverso is `Refund(amount=Payment.amount)`.
  Don't reintroduce the legacy flag — the report stack relies on
  Refund rows being the only adjustment vector.
- **No paid-vs-invoiced metrics.** Reports must not subtract `paid` from
  `invoiced` or `earned` from `invoiced`. Dental clinics legitimately
  leave some treatments off the invoice; exposing that diff documents
  the operative and is a stopper for adoption. See ADR 0010.
- **`patient_credit`/`clinic_receivable` compare against `total_earned_gross`, never
  `total_earned` (FIN-01, closed 2026-12-17).** `total_earned` is net clinical production
  (ex-tax) — a real, separate number, never a stand-in for what the patient actually owes.
  `total_earned_gross` applies each entry's own frozen `vat_rate` (zeroed when
  `taxation_enabled_for_clinic` is false), computed the same way `InvoiceService
  .calculate_item_totals` already treats a fresh invoice line — comparing gross payments against
  net production manufactured a phantom credit equal to the tax on every taxed treatment. This
  still doesn't solve FIN-15 (a manual invoice charge with no earned entry at all) — that needs
  billing-side visibility this module structurally cannot have (ADR 0010); a correct
  invoice-aware Bucket A/B receivable split belongs in billing, not here.
- **No imports from odontogram or treatment_plan.** Earned data enters
  through event payloads only. Add fields to the publisher when needed —
  the snapshot pattern is the contract.
- **`on_treatment_performed` books the remainder, not the full price
  (FIN-16, closed 2026-12-16).** A direct odontogram completion can land
  after one or more of the same treatment's sessions already booked their
  own share via `on_session_completed` (the plan item stays `pending`
  until every session is terminal). The handler sums existing
  `PatientEarnedEntry` rows for the treatment and books only
  `total − already_booked`, skipping entirely if that's ≤0. This
  module declares **no lock of its own** for the read-then-book — it
  relies entirely on `treatment_plan` serializing the two completion paths
  on the same `PlannedTreatmentItem`/`Treatment` row locks (see that
  module's CLAUDE.md gotcha). Don't add a second, independent lock here;
  two separate locks for the same invariant can drift out of sync.
  **`total` is never just `unit_price`/`price_snapshot` (GitHub #21,
  DF-20, closed 2026-12-18).** That field is the treatment's raw,
  undiscounted catalog snapshot — sessions book the *discounted*
  accepted total instead (`treatment_plan._reprice_sessions` scales
  them to it at acceptance), so comparing against the undiscounted
  price here overbooked revenue by the discount amount whenever a
  direct completion landed on a budget-linked, discounted item.
  `_accepted_budget_item_total` recomputes the real accepted total
  from `budget`'s own pricing primitives when a `BudgetItem` exists
  for the treatment (looked up by `BudgetItem.treatment_id` — the
  event's own `budget_item_id` field is only ever populated for a
  treatment created *directly from* a budget line, never one added to
  a plan, which is the common real path); falls back to the event's
  own price otherwise.
- **`PatientEarnedEntry.reverses_entry_id` (FIN-13, closed 2026-12-17) narrows both idempotency
  guards to original entries only.** A compensating entry deliberately shares its original's
  `treatment_id`/`source_session_id` — `uq_earned_treatment_session` and
  `uq_earned_treatment_null_session` are both now partial indexes gated
  `WHERE reverses_entry_id IS NULL`, so the compensating row never collides with the entry it's
  reversing. `uq_earned_entry_reverses` (a plain, non-partial unique index on `reverses_entry_id`
  itself — every `NULL` is distinct, so it only constrains the rare non-null case) caps it at
  exactly one compensating entry per original. Any future query filtering "real" earned activity
  must add `reverses_entry_id IS NULL` where it matters — `_sum_existing_earned` (FIN-16, above)
  deliberately does **not**, since a compensating entry's negative amount is exactly what's
  supposed to net out of that sum.
- **Allocations sum invariant** is enforced in the service, not the DB.
  Schemas validate at the boundary so 4xx never reach the workflow.
- **Cross-clinic budgets** are rejected by the workflow. UI must filter
  budget pickers to current clinic — `AllocationTargetSelect` lists the
  patient's accepted/completed budgets from `/api/v1/budget/budgets`
  (issue #178: never ask reception for a UUID).
- **`on_account` is unlinked by design.** An anticipo touches neither
  invoices nor budgets until reassigned; the create modal says so
  under "Destino" and the ledger offers "Asignar a presupuesto…". Money
  allocated to a **budget** *is* mirrored onto that budget's invoices by
  billing (transactional `payment.allocated` subscriber) — that is
  billing's concern, this module only publishes.
- **`Clinic.currency` snapshot.** Payments capture the clinic currency
  at write time. If a clinic ever switches currency, historical
  payments stay in the old one (correct behaviour).
- **`PaymentAllocation.reserved_for_budget_id` (SET-01) is a reservation, not an allocation
  target.** The row still reads `target_type='on_account'` — `is_reserved`/
  `reserved_for_budget_id` only narrow how much of that on-account money billing's receivable
  summary treats as spendable; they never make the FIFO sweep (`payment_bridge
  .reconcile_payment`) touch the row. Converting it to a real `target_type='budget'` row is
  billing's job, done once (via `workflow.release_reserved_advances_for_budget`), at the
  moment its named budget's first invoice is issued — never here. Only ever set alongside
  `target_type='on_account'` (CHECK `ck_alloc_reserved_on_account_only`); validated in
  `_validate_allocations_for_clinic` same as a `budget` target's `target_id`.
- **`PaymentAllocation.amount` sums to `Payment.base_currency_equivalent`, never
  `Payment.amount` (CUR-04).** The two are identical for every payment before CUR-04 and the
  overwhelming majority after it (currency already the organization's base currency,
  `fx_rate_applied` null) — but once a clinic actually collects in the secondary currency,
  `Payment.amount`/`.currency` are the native collected figures and `base_currency_equivalent`
  is the one safe-to-sum value. **Any new aggregate across more than one `Payment` row must
  sum `base_currency_equivalent`, never `amount` directly.** **Closed, 2026-12-22 (GitHub
  #158/#159/#160/#164)** — every `PaymentReadService`/`PaymentReportsService` cross-patient
  aggregate (`summaries_by_patients`, `patient_ids_with_debt`, `compute_pending_charges`,
  `summary`/`_patient_totals`, `by_method`, `aging_receivables`, `refunds_report`, `trends`) now
  goes through the shared `_net_paid_by_patient`/`_earned_gross_by_patient`/
  `_fifo_unpaid_entries` helpers — the previous entry here calling this a "scoped, documented
  limitation" was accurate at the time but is now stale; don't reopen the gap in new code.
- **`receipt.py` is deliberately a non-fiscal document (GAP-01).** No sequential numbering, no
  legal-retention guarantee, no immutability — unlike `billing/pdf.py`'s invoices/credit
  notes. `GET /{id}/receipt` regenerates it from the live `Payment` row on every call; the
  `Payment` row itself is the only record this module treats as authoritative. The PDF
  attached to the `payment.recorded` email (via `notifications`' `_receipt_attachment` context
  key) is generated in the **handler**, not inside `record_payment` itself — kept off the
  payment-recording request's hot path, same reasoning as why sending itself is queued (see
  `notifications/CLAUDE.md`'s "No outbound network calls during a request").
- **`record_mixed_currency_checkout` checks D7's tolerance twice — per portion *and* in
  aggregate (fixed 2026-12-18, GitHub #3/DF-02).** The prior revision of this note claimed
  per-portion allocations had to match `base_currency_equivalent` *exactly*, with only the
  aggregate carrying D7's one-minor-unit slack — but the code never actually enforced that
  per-portion exactness (`record_payment` itself skips its own equality check whenever a
  pre-resolved `base_currency_equivalent` is passed in). The real defect this hid: an
  arbitrarily large excess on one portion and an equally large shortfall on another could
  cancel out in the aggregate and sail through with zero complaint, silently attributing the
  wrong amount to each individual payment. Fixed by bounding *each portion* to D7's own
  minor-unit tolerance against its own `base_currency_equivalent`, **in addition to** (not
  instead of) the existing aggregate check — a single portion's own legitimate one-cent
  rounding remainder is still accepted, but two portions can no longer offset arbitrarily large
  errors against each other. See `tests/modules/payments/test_currency_selection.py`'s
  zero/one/two-minor-unit boundary tests.

## Related ADRs

- `docs/adr/0001-modular-plugin-architecture.md`
- `docs/adr/0003-event-bus-over-direct-imports.md`
- `docs/adr/0010-payments-as-primitive-module.md`
- `docs/adr/0019-transactional-event-handlers.md`

## CHANGELOG

See `./CHANGELOG.md`.
