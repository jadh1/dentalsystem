# Billing module

Invoices, payments, credit notes, PDF generation.

## Public API

Routes mounted at `/api/v1/billing/`.

## Dependencies

`manifest.depends = ["patients", "catalog", "budget", "payments"]`
(billing → payments only; see ADR 0010).

## Permissions

`billing.read`, `billing.write`, `billing.admin`.

## Tools exposed

Agent tools in `tools.py` — **READ ONLY** (no issuing/voiding: invoice
emission stays manual; Veri*Factu chaining is irreversible).

| Tool | Category | Wraps | Permission |
|---|---|---|---|
| `list_invoices` | READ | `InvoiceService.list_invoices` | `billing.read` |
| `get_invoice` | READ | `InvoiceService.get_invoice(include_payments=False)` | `billing.read` |

**Off-books boundary.** Invoice axis only: no paid/pending amounts, no
payments join — `get_invoice` is hard-wired to
`include_payments=False` so the two axes can't be juxtaposed. Enforced
by tests in `tests/test_module_tools.py`.

## Events emitted

- `invoice.issued`
- `invoice.sent`
- `invoice.paid`

## Events consumed

| Event | Handler | Mode | Effect |
|---|---|---|---|
| `payment.allocated` | `events.py:on_payment_allocated` | transactional (ADR 0019) | `payment_bridge.reconcile_payment` — mirror the payment's budget allocations onto `invoice_payments` of that budget's open invoices (FIFO, preferred invoice first via `context.prefer_invoice_id`), unlink LIFO on reallocation, recompute status. Issue #178. |
| `payment.refunded` | `events.py:on_payment_refunded` | transactional | Recompute status of invoices linked to the refunded payment. |
| `clinic.created` | `events.py:on_clinic_created` | own session (published after setup commits) | Default `FAC` / `RECT` series. |
| `odontogram.treatment.reversed` | `events.py:on_treatment_reversed` | transactional | FIN-13 (financial architecture program F3/F5/§4). Finds **every** un-reversed earned entry for the treatment (via `payments.PatientEarnedEntry`, which billing already depends on — one for a direct completion, one per completed session for a staged treatment), then each one's **active** linked `InvoiceItem` (if any — `service.active_invoice_link_clause()`, GitHub #169: a link whose invoice was voided or soft-deleted is ignored here, same as everywhere else that predicate applies — see that function's own docstring), grouped by invoice (one credit note per original invoice touched, never one per line — §4's corrected design). No entries or no active linked items → no-op. Checks **every** affected invoice before mutating any of them: a **draft** line is removed via `InvoiceItemService.delete_item`; an **issued/partial/paid** invoice gets a credit note covering exactly its reversed lines, issued immediately and settled automatically via `settlement.build_reversal_settlement_portions` + `create_settlement` (the unpaid share as a `reduction`, the paid share as `credit`/`refund` per the event payload's `settlement_preference`); anything else (voided/cancelled) still **raises `HTTPException(409)`** — deliberately, not this module's usual `ValueError` — rolling back the *entire* reversal (odontogram's status flip, payments' compensating entries too), so a multi-invoice reversal never partially applies. Since the query now only ever selects active links, this 409 branch is effectively unreachable in practice — kept as a defensive catch-all. |

The legacy ``budget.completed`` subscription was removed in 2026-04 —
that event was never published.

## Lifecycle

- `removable=False`. Fiscal data has legal retention (see verifactu
  module for AEAT specifics).

## Gotchas

- **`POST /invoices/{id}/payments` (`apply_payment_to_invoice`) is a second entry point into
  `payments.workflow.record_payment`'s staged-collection chokepoint, not a parallel one (F6 Task
  31).** `InvoicePaymentApply.pending_collection_id` threads straight into `record_payment(...)` —
  any new field this endpoint's payload needs to pass through to that function must be added to
  both the schema and the call site together; they drifted apart once already (this field existed
  nowhere on this side until Task 31, so every `bank_transfer`/`direct_debit` payment confirmed via
  `InvoiceCollectModal` 422ed unconditionally until fixed).
- **`on_treatment_reversed` is the one event handler in this module that raises `HTTPException`
  directly, not `ValueError` (FIN-13, closed 2026-12-17).** Every other handler in this file
  raises `ValueError` on a malformed payload, which a global handler would turn into a 500 if
  ever uncaught at the API boundary — fine for "this should never happen" cases. The issued-
  invoice rejection here is a genuine, expected business-rule outcome that needs a real 4xx, and
  there's no existing domain-exception-to-HTTP mapping convention in this codebase to reuse —
  `HTTPException` propagates correctly through FastAPI's own registered handler regardless of
  call depth, so this was the pragmatic choice over inventing new cross-cutting exception
  infrastructure for one case. Don't follow this as the general pattern for new handlers; it's
  deliberate and narrow.
- **A series prefix is unique per clinic, not per series type.**
  `uq_invoice_series_clinic_prefix` covers `(clinic_id, prefix)`, so a
  credit-note series cannot borrow an invoice series' prefix. Both
  `POST /series` and `PUT /series/{id}` catch the `IntegrityError` and
  return **409** rather than pre-checking with a SELECT — a
  select-then-insert leaves a window where two concurrent creates both
  pass. It is the table's only unique constraint, which is what makes
  labelling the violation safe.

- **GDPR erasure retains the invoice's fiscal snapshot.**
  `erasure.BillingErasureContributor` owns the `billing` coverage scope
  (ADR 0038, #657) and writes nothing: an issued document must stay as
  issued, and an e-invoice already registered with the tax authority
  cannot be altered at all (Art. 17(3)(b)). It declares `email`
  (`billing_email`) and `identity` (`billing_tax_id`, the patient's
  NIF/CIF); `phone` is not held here. Adding a patient contact column to
  the snapshot means updating that declaration.

- **Treatment bundle tags** (GitHub #50, DF-49 · B10): `InvoiceItem.bundle_instance_id`/
  `bundle_id`/`bundle_name_snapshot` are copied verbatim from the source `BudgetItem` in
  `create_from_budget` — display-grouping/provenance only. **Never read by any discount,
  proration or partial-invoicing logic in this module** — a bundle member line is
  indistinguishable from an ordinary line to `calculate_item_totals`, `resync_invoiced_
  quantities`, credit notes, or anything else here. The actual discount a bundle implies is
  already baked into the source `BudgetItem.discount_value` by `budget`'s own
  `_distribute_bundle_discount` before `create_from_budget` ever runs — nothing bundle-specific
  needed on this side beyond the 3-column copy.
- **`BudgetItem.invoiced_quantity` is a derived cache, never a
  counter.** `service.resync_invoiced_quantities` recomputes it from the
  live `invoice_items` (credit-note lines subtract, deleted/voided
  documents don't count). Call it after any mutation of a line carrying
  `budget_item_id` — `create_from_budget`, void/delete, item edits and
  credit notes already do. Never `+=`/`-=` it by hand (issue #175).
- **"Today" is the clinic's, never the server's.** The server runs on
  UTC; an invoice's default `issue_date` and the year in its number come
  from `clinic_today(effective_timezone(ctx.clinic))`
  (`app/core/utils/dates.py` — the organization-inherited-or-overridden
  resolver, not the raw `Clinic.timezone` column, since 2026-12-08),
  passed into `issue_invoice(today=…)` and on to `generate_number`. Keep
  the two on the same value — the number embeds the year.
- **The sequential is unique per (series, fiscal year), not per
  series.** A `reset_yearly` series (the default) restarts at 1 each
  year; `generate_number` returns the year it drew in and the workflow
  stores it on `Invoice.fiscal_year`. The backstop index is
  `(series_id, fiscal_year, sequential_number)` `NULLS NOT DISTINCT`
  (`bil_0006`, #689). Anything that writes `sequential_number` must write
  `fiscal_year` with it; anything that groups sequentials by year
  (the gap report) reads `fiscal_year`.
- **Compliance hooks live in compliance modules**, not here. The
  `verifactu` module attaches via `BillingComplianceHook` on
  `invoice.issued` to chain into AEAT. Don't import verifactu from
  billing — the relation is via hooks + events.
- **PDF generation uses WeasyPrint** (`pdf.py`). Requires the system
  fonts present in the production image.
- **Quote discounts are always folded into invoice lines.**
  `create_from_budget` stores the line discount + the prorated global
  discount share (`budget.pricing.allocate_global_discount`) on each
  `InvoiceItem` — absolute (prorated by invoiced quantity) unless a
  percentage line discount is the only discount. Never add an
  invoice-level discount: Verifactu derives `BaseImponible` per line
  from `line_subtotal - line_discount` and `ImporteTotal` from
  `invoice.total`; a header discount would desync the AEAT record
  (issue #167). The from-budget wizard mirrors this via
  `items[].global_discount_share` from the budget API.
- **Credit notes** are issued via the same workflow as invoices,
  flagged via the document type. Don't introduce a parallel pipeline.
- **Budget ↔ invoice bridge (`payment_bridge.py`, issue #178).** One
  rule: money allocated to a budget is money for that budget's
  invoices. Three entry points, all in-tx: the `payment.allocated`
  subscriber, `issue_invoice` (sweeps anticipos already collected on
  the quote into the fresh invoice — it may be born `paid`), and the
  orchestrator `POST /invoices/{id}/payments` (allocates to
  `invoice.budget_id` when set, `on_account` + explicit link for manual
  invoices). `reconcile_payment` is idempotent (objective − current);
  never write `invoice_payments` for a from-budget invoice anywhere
  else. Lock order is **budget row → invoice rows** (`lock_budget`).
- **SET-01 reserved advances release inside `sweep_budget_into_invoice`, before the FIFO
  sweep itself.** It calls `payments.workflow.release_reserved_advances_for_budget` first —
  converts every on-account allocation reserved for `invoice.budget_id` into a plain
  `target_type='budget'` row, which is what makes the existing FIFO sweep immediately below
  pick it up. This is the only place a reservation's "applies only when its named target is
  actually billed" rule is enforced; don't duplicate it elsewhere — a reservation for budget A
  must never be touched while issuing an invoice for budget B.
- **FIN-06's `credit` settlement type deliberately never creates a `Payment` row.** Every
  other source of patient credit in this codebase (`on_account` allocations, SET-01 reserved
  advances) is tied to real money collected via a `Payment`. A credit note's `credit` portion
  is new credit created by a correction, with no originating payment — `settlement.py`'s own
  module docstring explains why a synthetic `Payment` was rejected (it would contaminate every
  collections/revenue report summing `Payment`/`PaymentAllocation` amounts). It lives in its
  own table (`credit_note_settlement_portions`) and is summed directly into `available_credit`
  — never touch `Payment`/`PaymentAllocation` to represent it, no matter how tempting it looks
  to reuse the existing on-account machinery.
- **`compute_paid_summary`'s `reduction` subtraction is keyed off the *original* invoice, not
  the credit note.** `_reduction_totals_for_invoices` joins through
  `CreditNoteSettlementPortion.credit_note_id -> Invoice.credit_note_for_id` — querying by
  `credit_note_id` directly would return the credit note's own (always-zero-balance) summary,
  not the original invoice's reduced one. Both `compute_paid_summary` and
  `compute_paid_summaries_for_invoices` must stay in sync on this join shape — they're the only
  two places that read it.
- **FIN-13's automatic reversal settlement (`settlement.build_reversal_settlement_portions`)
  splits the credit note's own value by the *whole original invoice's* paid fraction, not a
  per-line one.** A line being reversed may share its invoice with other, untouched lines —
  computing "how much of this specific reversed line was paid" would need a per-line payment
  attribution this codebase doesn't track (payments are linked to invoices, not individual
  lines). The proportional-whole-invoice approximation is the same idiom `compute_paid_summary`
  already uses for refund netting, just applied one level up; it is exact when the reversed
  line is the invoice's only line (the common case for a direct-completion treatment).
- **`on_treatment_reversed`'s eager-load (`selectinload(Invoice.items)`) is required, not
  optional.** `InvoiceWorkflowService.create_credit_note` reads `original_invoice.items`
  synchronously; without eager-loading it here, SQLAlchemy's lazy-load mid-transactional-event
  crashes with `MissingGreenlet` instead of a normal query — caught directly by running the new
  Case 3/4 tests, not by inspection.
- **`compute_paid_summary` is the only paid arithmetic.** Refunds are
  subtracted proportionally there; any other surface (reports' patient
  summary, lists) must reuse it / `compute_paid_summaries_for_invoices`
  instead of summing `invoice_payments.amount` raw.
- **`InvoiceItem.vat_rate` is `Numeric(6, 3)`, not Float (FIN-14, closed
  2026-12-16; widened from `Numeric(5, 3)` — GitHub #9, DF-08, closed
  2026-12-18)** — the snapshot of `catalog.VatType.rate` at the moment
  this line was priced, same precision reasoning and same widening as
  that column (see catalog's CLAUDE.md for why `(5, 3)` couldn't hold
  exactly 100). Migrations `bil_0007_vat_rate_numeric.py`,
  `bil_0012_vat_rate_widen.py`. The `VatTypeBrief`/`InvoiceItemResponse`
  schemas are `Decimal` too; don't reintroduce a `float` annotation
  anywhere on this field — that would put the drift back one layer
  earlier, before the DB write.

- **`GET /patients/{id}/receivable-summary` (FIN-01/FIN-15, financial architecture program F4)
  is the authoritative "what does this patient actually owe right now" figure — lives here, not
  in payments, specifically because it needs invoice-linkage awareness (an issued invoice's own
  open balance, whether a draft line has ever been earned-linked) alongside earned entries;
  payments must never import billing (ADR 0010), so this is the legal direction.
  `PatientReceivableService.get_patient_receivable` sums two buckets — Σ open balance of every
  **issued** invoice (credit notes excluded; netting them in needs FIN-06 settlement, F5, not yet
  built) + Σ gross of uninvoiced earned entries and **draft** invoices' manual lines
  (`earned_entry_id IS NULL AND budget_item_id IS NULL` — the FIN-15 case: a charge billing
  itself created that payments' own ledger structurally cannot see) — both tax-inclusive, same
  `taxation_enabled_for_clinic` convention as everywhere else. `net_due` subtracts the patient's
  unreserved on-account credit; `credit_surplus` is the reverse when credit exceeds receivable.
  Tests: `tests/test_patient_receivable.py` (the canonical program's own §2/§7 worked scenarios —
  A0 prepayment, overpayment credit surplus, manual draft charge, tax-inclusive full settlement).
  **FIN-05, found and fixed in the same pass**: `apply_payment_to_invoice`'s manual-invoice path
  (no `budget_id`) allocates the payment `on_account` *and* links it to that one invoice directly
  via `InvoicePayment` (issue #178 — payments has no native "allocated to a specific billing
  invoice" target, since that would need billing-dependent types on the payments side, forbidden
  by ADR 0010). Left alone, that money was double-booked: reducing the invoice's own open balance
  *and* still counting as unassigned on-account credit. `available_credit` now nets out whatever
  of the on_account total has already been linked to an invoice via `InvoicePayment` — this
  correction can only live here (billing), never in payments' own ledger, since payments cannot
  see `InvoicePayment` at all. Confirmed via `test_manual_invoice_payment_does_not_double_book_as_
  available_credit` (fails against the naive sum, passes after netting).

- **`create_settlement`/`execute_pending_settlement` both re-fetch their own caller-loaded row
  under `FOR UPDATE` before checking a settle-once/already-executed flag (GitHub #14/#15,
  closed 2026-12-18) — the router loads the row once, unlocked, before either function runs.**
  `execute_pending_settlement`'s re-fetch additionally needs `.execution_options(
  populate_existing=True)` — found the hard way, not by inspection. The row lock genuinely
  serializes two concurrent calls (proven directly with a raw table + real timestamps in
  isolation), but without `populate_existing`, the *loser's* re-fetch — once unblocked — still
  returns its own session's already-identity-mapped Python object with its original, now-stale
  attributes, silently ignoring that the underlying row changed underneath it. A plain
  `select(Model).where(pk == x)` against a primary key already loaded earlier in the *same*
  session does not refresh that object's attributes by default; only `populate_existing()` (or
  `Session.refresh()`) forces it. Any future "claim this row exclusively" lock in this codebase
  that re-fetches a row the caller already loaded needs the same option — a lock that doesn't
  actually change what the loser reads back is not a lock, from the caller's point of view.

## Related ADRs

- `docs/adr/0001-modular-plugin-architecture.md`
- `docs/adr/0003-event-bus-over-direct-imports.md`
- `docs/adr/0010-payments-as-primitive-module.md`
- `docs/adr/0019-transactional-event-handlers.md`

## CHANGELOG

See `./CHANGELOG.md`.

## Billing party on drafts

Drafts store no billing data. `InvoiceWorkflowService.issue` snapshots `Patient.effective_billing_name` / `effective_billing_tax_id` (explicit billing fields, else patient name and DNI/NIE — never a passport). `has_complete_billing_info` is the same rule, so the UI warning and the issue gate agree (modulo the country hook waiver). The from-budget wizard reads `POST /api/v1/payments/summary/by-budgets` to hide payment terms on fully collected budgets (`payments` is in `depends`).
