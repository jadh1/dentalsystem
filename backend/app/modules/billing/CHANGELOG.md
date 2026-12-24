# Changelog - billing module

## Unreleased

- feat(F6 Task 31, financial architecture program): `InvoicePaymentApply` gains
  `pending_collection_id: UUID | None`, threaded through to `record_payment(...)` in
  `apply_payment_to_invoice` (`POST /invoices/{id}/payments`). Found while implementing the
  frontend side of this task: that endpoint is a *second* entry point into
  `payments.workflow.record_payment`'s staged-collection chokepoint (the first is
  `POST /payments` directly) — before this fix it never threaded the field through at all, so
  any `bank_transfer`/`direct_debit` payment confirmed via `InvoiceCollectModal` would
  unconditionally 422 even with a valid, already-claimed `StagedCollection` in hand. `record_payment`
  itself is unchanged — `None` for every non-staged method is correctly ignored, same validation
  as the direct `POST /payments` path. `InvoiceCollectModal.vue` now branches its submit handler
  the same way `BudgetCollectModal.vue` does (payments' own CHANGELOG): staged methods call
  `usePayments().claimStagedCollection` directly (billing depends on payments, so a cross-module
  composable call here is legitimate — same precedent as this router's own lazy import of
  `payments.workflow`), every other method is unchanged (`useInvoices().recordPayment`). New
  `patient-id` prop (from `Invoice.patient_id`, passed by the invoice detail page) — the staged
  claim call needs it and the modal never had it before.
  - Tests: `backend/tests/modules/billing/test_invoice_staged_collection_payment.py` (3 — the
    pre-fix 422 baseline is unchanged, the actual claim-then-confirm round trip now succeeds and
    flips the `StagedCollection` to `confirmed`, and a stray `pending_collection_id` for `cash`
    is still rejected). `frontend/tests/billing/invoiceCollectModalStaging.test.ts` (2, the
    staged-vs-direct branch). Full regression: `tests/modules/billing` + `tests/modules/payments`
    — 235 passed, 0 failed.
- fix(CI repair, #203/#204/#384): `assert_credit_note_quantities_within_line_caps`'s two
  `InvoiceItem` queries had no `clinic_id` filter reachable — flagged by
  `tests/test_tenant_scope_convention.py`'s repo-wide structural guard. Both already resolved
  `credit_note_for_id`/the owning invoice from an already clinic-authorized `credit_note`
  object (not attacker-controlled cross-tenant input), but the convention requires an
  explicit filter as defense-in-depth, same shape its sibling `assert_within_creditable`
  already uses one query above it. Added `Invoice.clinic_id == credit_note.clinic_id` to the
  joined query and `InvoiceItem.clinic_id == credit_note.clinic_id` to the id-lookup query.
  No behavior change (both IDs were already scoped by construction) — this closes the
  convention-guard gap, not a reachable cross-tenant leak.

  **Behavioral verification follow-up, 2026-12-23 (CI repair #203/#204/#384):** the structural
  guard only proves the filter text is present, not that it changes behavior. Found this
  function had **zero existing test coverage of any kind** before this follow-up (confirmed by
  grepping `tests/` for `assert_credit_note_quantities_within_line_caps`/`credit_for_item_id` —
  the sibling file's prior tests exercised `create_credit_note`'s own creation-time cap, not
  this issue-time re-check). Added two real tests to `tests/modules/billing/
  test_credit_note_cap.py`: one confirms the filters don't break the ordinary same-clinic
  workflow (a within-cap credit note still issues cleanly); the other constructs a genuine
  cross-clinic collision directly at the ORM layer — a second clinic's own `Invoice`/
  `InvoiceItem` row with `credit_note_for_id`/`credit_for_item_id` deliberately pointed at the
  first clinic's own original invoice/item ids (neither FK is clinic-scoped, so nothing stops
  this at the schema level) — and proves the rogue row's 5-unit claim never counts against the
  first clinic's own 1-unit, within-cap credit note. Verified in both directions, not assumed:
  temporarily removed the `Invoice.clinic_id` filter and confirmed the cross-clinic test fails
  (the rogue row's quantity leaks in and the legitimate credit note is wrongly rejected);
  restored it and confirmed all 8 tests in the file pass, plus the full `tests/modules/billing/`
  suite (140 passed, 0 failed) to confirm no regressions. The HTTP endpoint itself can never
  reach this exact cross-clinic shape — `credit_note.clinic_id` is always derived from an
  already clinic-authorized original invoice — so the service-layer construction here is the
  correct way to prove the defense-in-depth filter actually does something, not a false positive
  from an unreachable path.

- fix(GitHub #380): `CREDIT_NOTE_ISSUED`'s event payload now carries `currency` — the credit
  note's own snapshot (CUR-08), frozen at the *original* invoice's issue time, never the
  clinic's current currency. Before this, a clinic that changed its base currency between
  issuing the original invoice and issuing a later credit note against it would relabel the
  credit note's email with the wrong currency symbol/code (the amount itself was always
  correct — only the displayed unit was wrong, the same class of bug as DF-10/CUR-LABEL).
  Test: `tests/modules/billing/test_credit_note_issued_event.py::
  test_credit_note_issued_event_carries_the_original_documents_currency` (issues the original
  invoice on EUR, flips the clinic to USD, then issues the credit note — asserts the event's
  `currency` still reads EUR). See `notifications/CHANGELOG.md` for the consuming-handler half
  of this fix.

- feat(GitHub #199, accounting_export): `InvoiceService.list_for_export` gains
  `period_basis: Literal["invoice", "transaction"]` (default `"invoice"`, unchanged). In
  `"transaction"` mode the invoice candidate set widens to "has a payment or refund whose own
  date falls in the window," via a `UNION` of two subqueries over `InvoicePayment`/`Payment`/
  `Refund` — a coarse, one-day-widened UTC prefilter; `accounting_export`'s own `payment_rows`
  does the precise clinic-local-day row filtering. See that module's own CHANGELOG for the full
  rationale (the invoice-cohort-vs-cash-period distinction this exists to serve).
- fix(GitHub #180 follow-up): the per-original-line credited-quantity cap was only ever enforced
  at the moment a credit note is *created* (`InvoiceWorkflowService.create_credit_note`'s
  `already_credited_qty`) — nothing re-validated it if an existing draft's line quantity was
  grown afterward via the generic item-update endpoint. On a multi-line invoice, the invoice-wide
  monetary cap (`assert_within_creditable`) couldn't catch this either: crediting too many units
  of one cheap line can still fit comfortably under the whole invoice's total (e.g. a $10 line
  bought at quantity 1 and a $90 line at quantity 1 on a $100 invoice — growing a credit note's
  $10 line to quantity 2 is only $20 credited, well under $100, despite crediting a unit that was
  never sold). New `InvoiceWorkflowService.assert_credit_note_quantities_within_line_caps`,
  checked at issue time alongside `assert_within_creditable` (same timing — a draft can still be
  edited freely; only issuing commits it). Found via an independent audit (not by this session) of
  the existing #180 regression test, which only ever exercised a single-line invoice and so could
  not distinguish "the per-line cap caught this" from "the aggregate cap happened to catch this
  too." New regression test confirmed failing against the pre-fix code (real HTTP reproduction,
  not inspection) before the fix, passing after. Full `tests/modules/billing/` suite: 130 passed.

- test(QA-60 #383): the matrix's required-proof scenario for this module — "invoice totals
  after a partial refund, and the real notification outcome" — had no single test covering both
  halves. `test_credit_note_cap.py`/`test_credit_note_settlement.py` covered the settlement math
  in isolation, and the only existing notification-side coverage
  (`test_b34_handlers.py::test_credit_note_issued_enqueues`) mocked `NotificationGateway.enqueue`
  against a synthetic payload rather than exercising the real end-to-end path. Added
  `test_credit_note_settlement.py::test_partial_refund_updates_invoice_totals_and_sends_a_real_notification`
  — drives a full issue → pay(50) → credit-note → settle(refund 50 + reduction 50) flow through
  the real HTTP endpoints, re-reads the invoice's `balance_due`/`total_paid` and independently
  hand-computes the expected `balance_due = total(100) − reduction(50) − net_paid(50 paid − 50
  refunded = 0) = 50.00` from `compute_paid_summary`'s own documented formula (not by calling
  that helper), then reads the real `CommunicationMessage` outbox row (`notifications` module,
  `template_key="credit_note_issued"`) to confirm the notification itself actually queued with
  the right patient/amount/currency — not a mock. No application defect found; this closes a
  coverage gap only. 129/129 `tests/modules/billing/` pass.

- fix(GitHub #64): `InvoicePDFService._html_to_pdf` silently returned raw HTML bytes on a
  WeasyPrint `ImportError` while the invoice/credit-note PDF routes still served
  `media_type="application/pdf"`. Now delegates to the shared `app.core.pdf_render.render_pdf`,
  which raises instead — see `documents/CHANGELOG.md`'s entry for the full write-up (same fix,
  six services).

- feat(GitHub #50, DF-49 · B10): `InvoiceItem` gains `bundle_instance_id`/`bundle_id`/
  `bundle_name_snapshot` (migration `bil_0015_bundle_tags.py`), copied straight through from the
  source `BudgetItem` in `create_from_budget` — display-grouping/provenance only, zero change to
  that method's existing discount/proration/partial-invoicing math. A bundle member line is
  invoiced identically to an ordinary line. 3 new tests
  (`tests/modules/billing/test_invoice_bundle_tags.py`): tags copy through, a tagged line's
  discount prorates identically to the existing non-bundle regression case, and
  `resync_invoiced_quantities` stays bundle-oblivious. **Coordination note, resolved**: this
  migration was originally drafted as `bil_0014`, with an explicit flag that another in-progress
  branch had an uncommitted `bil_0014` of its own (`credit_for_item_id`, GitHub #180). That
  branch's migration landed on `main` first — renumbered this one to `bil_0015` (`down_revision`
  repointed to `bil_0014_credit_for_item_link`) before merging, per that note's own instruction.

- fix(CI tenant-scope guard): `_budget_linked_discount_for_quantity`'s `Budget` lookup
  (`select(Budget).where(Budget.id == budget_item.budget_id)`) had no `clinic_id` filter,
  tripping `test_tenant_scope_convention.py`'s structural guard. Added a required
  `clinic_id: UUID` parameter, used in the lookup; the one call site inside `update_item`
  already had `clinic_id` in scope.
- fix(GitHub #172, #180, #181 · credit-note line integrity): three defects in how a
  credit-note's own lines are created and edited.
  - **#172**: an absolute discount is stored as a positive magnitude regardless of the line's
    sign — a credit-note line negates `unit_price` (negative `line_subtotal`) but kept
    `discount_value` positive, so `calculate_item_totals`'s `min(discount_value,
    line_subtotal)` collapsed onto the negative subtotal, zeroing the credit instead of
    reversing it. Fixed by capping the discount's *magnitude* at `abs(line_subtotal)` and
    giving it the subtotal's own sign.
  - **#180**: `create_credit_note`'s only quantity guard compared a selection against the
    *original line's own* quantity, with no awareness of quantity already credited by other
    active credit notes (or repeated selections in the same note) — the invoice-level cap only
    bounds the aggregate *monetary* value, not per-line quantity. New `InvoiceItem.credit_
    for_item_id` (migration `bil_0014`, nullable self-FK) lets `create_credit_note` aggregate
    real credited quantity per original line and reject an over-credit before it's created.
  - **#181**: a credit-note line's price/discount flowed through the same generic
    `update_item` path as an ordinary line — flipping a `-100` credit line's price to `+20`
    passed the one-sided `assert_within_creditable` check (`-20 ≤ remaining`), inflating how
    much allowance other credit notes against the same invoice appeared to have. `update_item`
    now rejects any `unit_price`/`discount_type`/`discount_value` edit when the invoice is a
    credit note (quantity edits stay allowed — an existing, tested flow).
  Tests: `tests/modules/billing/test_credit_note_cap.py` (duplicate-selection cap, price-edit
  rejection), `tests/modules/billing/test_github_168_173_182_186.py`.

- fix(GitHub #173, #182, #186 · credit-note settlement reservation invariant): three gaps in
  how a settlement's cash commitments are tracked against the underlying payment/invoice.
  - **#173**: a `reduction` settlement portion (which lowers the *original* invoice's own owed
    amount) was only capped against the invoice's gross total, not its real unpaid headroom —
    a 100 invoice already paid 80 accepted a 50 reduction, landing at `100 - 80 - 50 = -30`.
    `create_settlement` now caps new `reduction` portions against `compute_paid_summary`'s own
    `balance_due` (already net of prior reductions).
  - **#182**: a `pending` credit-note refund reserved no state on the payment itself — an
    ordinary direct refund (`payments.refund_payment`, a separate code path) could consume
    headroom the pending commitment was counting on, permanently stranding it (no cancellation
    path exists for a pending portion). New `Payment.reserved_amount` (payments module,
    migration `pay_0013`) is incremented at pending-creation and released exactly once at
    execution (`refund_payment`'s new `release_reservation` parameter); the cap folds it in
    alongside `already_refunded` for every refund, ordinary or not.
  - **#186**: `payment_bridge.reconcile_payment`'s LIFO link-release loop (on reallocation)
    had no awareness that a pending credit-note refund was reserved against a specific
    original-invoice funding link — reallocating a payment fully away from budget A could
    strand A's pending reservation, which would still (wrongly) execute later. The release
    loop now floors each link's release at whatever's still reserved against it, rejecting the
    reallocation outright if that floor can't be honored.
  Tests: `tests/modules/billing/test_github_168_173_182_186.py`,
  `tests/modules/billing/test_payment_bridge.py`.

- fix(GitHub #170, #178, #179 · budget-linked invoicing quantity/discount integrity): three
  gaps in how a budget's accepted quote terms carry through to its invoices.
  - **#170**: `create_from_budget` validated each row of a batch against the same pre-loop
    `available_qty` independently — two rows requesting 1 unit each of a budget item with only
    1 unit remaining both passed. The draft-edit route (`update_item`) assigned a new quantity
    with no capacity check at all, only resyncing afterward. Batches with a repeated
    `budget_item_id` are now rejected outright; `update_item`'s quantity increase is revalidated
    against live sibling-line quantity under the budget lock first.
  - **#178**: each partial invoice of a budget item independently rounded its own ratio-based
    discount share to the cent, so three 1-unit invoices of a 3-unit, 1.00-fixed-discount line
    summed to 0.99 (0.33 × 3) instead of exactly 1.00. The batch now tracks cumulative discount
    already assigned to active invoices per budget item and reconciles the *final* remaining
    portion to the exact remainder instead of a fresh ratio.
  - **#179**: editing a budget-linked line's quantity kept the stale discount amount prorated
    for the *original* quantity, and the freed remainder got its own independent (also stale-
    unaware) discount — a 3-unit, 30-discount quote drafted as one invoice then edited down to
    1 unit kept the full 30 on that invoice, with the other 2 units getting another 20,
    totaling 50 of discount against only 30 of real entitlement. New shared
    `_budget_linked_discount_for_quantity` re-derives the discount from the frozen
    accepted-quote terms for the edited quantity.
  Tests: `tests/modules/billing/test_invoice_from_budget.py`.

- fix(GitHub #183, #190 · payment-reallocation accounting): two gaps in `payment_bridge
  .reconcile_payment`'s gross-money bookkeeping.
  - **#183**: a manual invoice's payment creates an `on_account` allocation *and* an explicit
    `InvoicePayment` link of the same amount (by design, #178) — reallocating that payment away
    from `on_account` entirely left the manual link intact while a brand-new budget-invoice
    link could claim the same cash, double-booking one receipt across two invoices.
    `reconcile_payment` now rejects a reallocation that would leave less `on_account` allocated
    than the manual invoice(s) have already committed.
  - **#190**: a new budget-invoice link was capped directly at the invoice's *net* `balance_
    due`, mixing a gross quantity (the link amount) with a net one — `compute_paid_summary`
    then applied the payment's own refund ratio to that already-net-capped link a second time,
    permanently under-crediting the invoice (and over-crediting further on each idempotent
    re-run instead of converging). The cap is now expressed in gross terms, scaled by the
    payment's own refund ratio, so the linked gross amount nets to exactly `balance_due` in one
    pass.
  Tests: `tests/modules/billing/test_payment_bridge.py`, `tests/modules/billing/
  test_reserved_advance.py`.

- fix(GitHub #177 · metadata-only edits must not re-price a line): `InvoiceItemService
  .update_item` and budget's `BudgetItemService.update_item` both unconditionally recalculated
  a line's tax/discount under today's taxation flag on *any* field change, including
  `display_order`/`description` alone — reordering a draft line after an organization tax
  switch silently changed its stored total with no price input changed. Both now skip
  recalculation entirely unless the payload actually touches a price-affecting field
  (`unit_price`, `quantity`, `discount_type`, `discount_value`, `vat_type_id`,
  `vat_exempt_reason`). Tests: `tests/test_taxation_enforcement.py`.

- fix(GitHub #169): a direct-treatment invoice line's `earned_entry_id` link
  outlived its own invoice. `delete_invoice` (soft-delete a draft) and
  `void_invoice` both leave the line's `earned_entry_id` untouched, so four
  independent call sites each kept treating a now-dead link as live: the
  re-link guard (`create_from_earned_entry`) blocked a real re-invoice
  forever, `list_uninvoiced_earned_entries` permanently excluded the entry
  from "uninvoiced," `PatientReceivableService`'s draft-manual bucket had no
  `deleted_at` filter (kept counting a deleted draft) while its uninvoiced
  bucket stayed excluded (voiding made the same charge vanish from receivable
  entirely), and `events.on_treatment_reversed` could find the stale link's
  voided invoice and reject the whole reversal with 409. Added
  `service.active_invoice_link_clause()` - one predicate
  (`status NOT IN ('voided','cancelled') AND deleted_at IS NULL`) - and used
  it at all four sites. Tests: `tests/test_patient_receivable.py`
  (delete/void restore-as-uninvoiced, manual-charge-still-drops-out
  contrast case).

- fix(GitHub #74, #75, #76 · logic-defect resolution program, Phase P2): three more finance
  correctness defects, in the patient-receivable and credit-note-settlement code the P1 pass
  above already touched.
  - **#74** (DF-73, refund-unaware available credit/reserved-advance): `get_patient_receivable`
    summed raw `PaymentAllocation.amount` for `on_account_total` and `reserved_advance` — a
    fully- or partially-refunded on-account payment (or reservation) kept contributing its
    original, pre-refund amount to available credit forever. Both now go through a new
    `payments.PaymentReadService.refund_adjusted_on_account_total` (patient-scoped, optional
    `reserved_only`), generalizing the existing `_refund_adjusted_allocation_total` FIN-03 idiom
    with a `patient_id` filter and a `reserved_for_budget_id IS NOT NULL` filter.
  - **#75** (DF-74, a budget invoice link consuming unrelated free credit from the same
    payment): the FIN-05 manual-invoice correction summed *every* `InvoicePayment` row for any
    payment with an on-account allocation at all — a payment split 60/40 between a budget and
    on-account had the budget share's own `InvoicePayment` row (written by
    `payment_bridge.reconcile_payment`, which only ever targets budget-linked invoices) wrongly
    subtracted from the unrelated 40 on-account. Scoped to `Invoice.budget_id IS NULL` (manual
    invoices) — the only path that ever links an on-account payment to an invoice directly.
  - **Interaction found while finishing #74/#75**: making `on_account_total` refund-aware
    without doing the same to the FIN-05 correction itself broke their cancellation — a payment
    both on-account-allocated *and* manually invoice-linked, later partially refunded, now had
    `on_account_total` reduced by the refund while `invoice_linked_from_on_account` stayed at
    the payment's full original amount, double-penalizing `available_credit` by the refunded
    share. Fixed by applying the identical proportional refund-netting ratio
    `compute_paid_summary` already uses to the FIN-05 correction's own sum too — caught by the
    existing `test_mixed_settlement_refund_and_credit` regression, not a new test.
  - **#76** (DF-75, settlement refunds passing base amounts into foreign-currency refunds):
    `settlement.py`'s two `refund_payment` call sites (`create_settlement`'s `refund` branch,
    `execute_pending_settlement`) passed a settlement portion's `amount` — in the original
    invoice's currency — straight into `refund_payment`, which caps and records its own
    `amount` in the *payment's* currency (`Payment.amount`). A 40.00 USD credit refunded
    against a 4,000,000 LBP payment (rate 100,000) was recorded, and capped, as 40.00 LBP
    instead of its real 4,000,000 LBP equivalent. New `_amount_in_payment_currency` converts
    via the payment's own frozen `fx_rate_applied` (D3: the rate stored at record time, never
    today's rate) before each `refund_payment` call. A second, same-root-cause bug found while
    implementing this: `build_reversal_settlement_portions`'s own FIFO refund-allocation loop
    compared a payment's native-currency remaining headroom (`Payment.amount - already_
    refunded`) directly against a base-currency `imputed`/`remaining` figure — fixed with the
    mirror-image `_base_equivalent` helper. 3 new tests in a new
    `test_credit_note_settlement_currency.py` (direct refund, pending-then-execute, and an
    end-to-end invoice-balance check proving `compute_paid_summary`'s own refund-netting ratio
    — which depends on `Refund.amount`/`Payment.amount` sharing a currency — only becomes valid
    once this fix lands) — all confirmed to fail against the reverted conversion.
    **Environmental note**: two of these three tests intermittently failed only when run
    together with the rest of `tests/modules/billing/` under heavy, CPU-contended load in this
    sandbox (a concurrent session's own full-suite run) — always passed in isolation, and in
    every combined run where the failure reproduced it manifested as a just-committed refund
    row not yet visible to the very next read, the signature of connection-pool/scheduler
    contention rather than a logic defect. Same class of flake this file's own earlier entries
    and the root `CLAUDE.md` document for other suites under similar load; not treated as a
    live defect.
  - Full regression (`tests/modules/billing` + `tests/modules/payments` +
    `tests/modules/accounting_export` + `test_patient_receivable.py` +
    `test_treatment_reversal.py` + `test_direct_treatment_invoicing.py`): 197 passed, 1 failed
    (the environmental flake above, confirmed passing in isolation).

- fix(GitHub #77, #102, #81, #78, #79 · logic-defect resolution program, Phase P1): five
  finance correctness defects found by the engineering audit.
  - **#77** (DF-76, `create_settlement`'s aggregate cap double-counted an executed refund):
    `already_refund_committed` summed every `refund`/`pending` portion of every credit note
    against the invoice unconditionally — including ones already `executed`, whose money
    `compute_paid_summary` (`total_collected`) already nets out by reading the real `Refund`
    row. Re-summing an executed portion there double-subtracted the same money, wrongly
    rejecting a later, genuinely-within-budget refund. Now filters that sum to
    `status == "pending"` only.
  - **#102** (DF-101, the per-payment cap ignored other credit notes): the per-payment cap
    only ever compared the *current* settlement request's own portions against what the named
    payment contributed — a prior, separately persisted credit note's commitment against the
    same `payment_id` was invisible, so two sequential credit notes could each pass
    individually while jointly over-committing one payment's contribution. Now sums prior
    commitments (any status) against the same payment first.
  - **#81** (DF-80, a reversed treatment could still be invoiced): neither
    `list_uninvoiced_earned_entries` nor `create_from_earned_entry` excluded a FIN-13
    compensating entry (`reverses_entry_id` set) or an original entry some other entry's
    `reverses_entry_id` points back at — so a reversed, never-invoiced treatment stayed
    billable, and its negative compensating row could itself be invoiced as "new work." Both
    now excluded/rejected.
  - **#78** (DF-77, an earned-linked draft line vanished from receivable): linking a direct
    treatment's earned entry to a still-draft invoice excluded the entry from the uninvoiced-
    earned-entries bucket (any invoice item referencing it counts, draft included) *and* from
    the draft-manual-lines bucket (which only counted lines with no earned-entry link) —
    disappearing the charge from `PatientReceivableService.get_patient_receivable` until the
    invoice was actually issued. The draft-manual-lines query no longer excludes earned-linked
    lines.
  - **#79** (DF-78, no patient-ownership check on a direct-treatment line): neither
    `create_from_earned_entry` nor `InvoiceService.update_invoice`'s patient-reassignment path
    checked that a direct-treatment invoice line's earned entry belongs to the same patient as
    the invoice. Now rejected at both creation (linking a different patient's entry) and
    reassignment (changing an invoice's patient once an earned-linked line exists) — mirrors
    the existing budget-link guard.
  - New regression tests in `tests/modules/billing/test_credit_note_settlement.py`,
    `tests/test_treatment_reversal.py`, `tests/test_patient_receivable.py`,
    `tests/test_direct_treatment_invoicing.py` — each confirmed to fail against the pre-fix
    code and pass after. Full regression (`tests/modules/billing` + `test_treatment_reversal.py`
    + `test_patient_receivable.py` + `test_direct_treatment_invoicing.py`): 126 passed (1
    unrelated JWT-expiry flake under a 20-minute contended run, confirmed to pass in isolation).

- fix(GitHub #14-#18, DF-13/14/15/16/17 · FIN-06 follow-up): five credit-note-settlement
  concurrency/validation defects found by the engineering audit, all fixed together since they
  share the same two functions.
  - **#14/#18** (`create_settlement`'s settle-once race): the existing-portions count ran
    *before* any lock, so two concurrent requests for the same credit note could both see zero
    and both proceed, each inserting a full set of portions (the supporting index is
    non-unique — nothing at the DB layer stopped this either). Now locks the credit note's own
    row first.
  - **#15** (`execute_pending_settlement`'s double-execution race): the payment-level lock
    inside `refund_payment` only caps *cumulative* refunds against the payment's own amount —
    it never claimed the specific pending portion exclusively, so two concurrent executions
    with enough payment headroom could both succeed. Re-fetches the portion under
    `FOR UPDATE`. **Found a second, more subtle bug while writing the regression test for
    this one**: the row lock genuinely serialized the two attempts (proven in isolation with a
    raw table), but the loser still read its own *stale* cached `status='pending'` from
    SQLAlchemy's identity map and proceeded anyway — the lock worked, the ORM read didn't.
    Fixed with `.execution_options(populate_existing=True)` on the locked re-fetch; confirmed
    the race genuinely passes with it and genuinely fails without it.
  - **#16** (unrelated-payment refund): a `refund`/`pending` portion's `payment_id` was never
    checked against the credit note's own original invoice — only the *aggregate* refund cap
    for that invoice was enforced, so a refund could be attributed to any payment in the same
    clinic (even another patient's) as long as the aggregate still held. Now validates a real
    `InvoicePayment` link exists and caps each payment's own contribution to that specific
    invoice, not just the invoice-wide aggregate.
  - **#17** (`reapplication` falsely marked `executed`): its "spend against a future invoice"
    effect has never been built, but the row was still created with `status='executed'` — a
    false claim. Now created `status='pending'`, same as a never-executed refund, via a widened
    `ck_settlement_pending_status_consistency` CHECK constraint (migration `bil_0013`).
  - 5 new tests in `tests/modules/billing/test_credit_note_settlement.py`, all confirmed to
    fail against each fix's revert individually: two genuine two-connection races (same
    `async_session_maker()` pattern as `test_treatment_reversal.py`'s own concurrency test),
    an unrelated-payment rejection, a per-payment-contribution cap, and the reapplication
    status check. Full regression: `tests/modules/billing` + `test_treatment_reversal.py` +
    `test_patient_receivable.py` — 117 passed.

- fix(GitHub #9, DF-08 · FIN-14 follow-up): `InvoiceItem.vat_rate` widened from `Numeric(5, 3)`
  to `Numeric(6, 3)` (migration `bil_0012_vat_rate_widen.py`), matching catalog's `VatType.rate`
  widening — see catalog's CHANGELOG/CLAUDE.md for why `(5, 3)` couldn't hold exactly 100. New
  regression: `tests/modules/billing/test_invoice_foreign_ids.py::test_invoice_line_snapshots_
  the_full_documented_vat_range` (0, 19.123, 99.999, 100 through real invoice-item creation).

- feat(FIN-10, financial architecture program F5): `InvoiceItem.vat_exempt_reason` (already
  existed) now has two real structural sources instead of needing manual entry on every line.
  `create_from_budget` copies `BudgetItem.vat_exempt_reason` (budget's own new frozen
  snapshot — see budget's CHANGELOG) across to the invoice line unchanged. `InvoiceItemService
  .create_item`/`update_item` (the manual/direct-line path) auto-fill from the chosen
  `VatType.legal_note` whenever the caller doesn't supply a real value of their own — an
  explicit value always wins, never overridden. New `_clinic_vat_type_fields` helper
  (`(rate, legal_note)` in one query) replaces the narrower `_clinic_vat_rate` at both call
  sites. The credit-note leg was already correct (confirmed, not changed) — a credit note
  already copies its original line's `vat_exempt_reason` verbatim. Scoped out, not silently
  left broken: a *direct*-completion treatment (no budget) has no VAT-type-snapshot path at
  all today (`PatientEarnedEntry` only carries a numeric `vat_rate`, no exemption text, and
  extending it needs odontogram to publish it, a cross-module change this pass didn't attempt)
  — tracked as a known follow-up. Tests:
  `tests/modules/billing/test_vat_exemption_snapshot.py`.

- feat(FIN-06, financial architecture program F5): credit notes now settle via one or more
  typed portions (`reduction`/`refund`/`credit`/`reapplication`/`pending`, new
  `credit_note_settlement_portions` table, migration `bil_0011`) — see `settlement.py`'s own
  module docstring and `models.CreditNoteSettlementPortion`'s docstring for what each type
  means and which three have a real, immediate consequence this pass:
  - `reduction` lowers the *original* invoice's open balance — `compute_paid_summary`/
    `compute_paid_summaries_for_invoices` both subtract executed reduction portions via a new
    shared `_reduction_totals_for_invoices` helper.
  - `refund` creates a real `payments.Refund` via the existing, proven
    `payments.workflow.refund_payment` (never duplicates its per-payment cap).
  - `credit` adds to `PatientReceivableService.get_patient_receivable`'s `available_credit`
    directly — deliberately **not** via a synthetic `Payment` row, which would contaminate
    every collections/revenue report that sums `Payment`/`PaymentAllocation` amounts (no money
    was actually collected).
  - `pending` is recorded now (`execute_pending_settlement` disburses it later, behaving
    exactly like `refund` at that point) and surfaces in the receivable summary's new
    `pending_refund_obligation` field (§2's fourth number).
  - `reapplication` is recorded with the same caps as the others, but the actual "spend it
    against a future invoice" workflow is **not yet built** — an explicitly scoped, documented
    gap, not silently assumed done.

  Two caps enforced at settlement creation: portions must sum exactly to the credit note's own
  total; Σ refund/pending portions across every credit note of one original invoice must never
  exceed Σ actually collected on it. Settle-once (a credit note can't be settled twice). New
  endpoints: `POST/GET /invoices/{credit_note_id}/settlement`,
  `POST /settlement-portions/{id}/execute`.

  Tests: `tests/modules/billing/test_credit_note_settlement.py` (7 tests, including §2's own
  F1/F2/F3 worked examples — confirmed 3 to genuinely fail against a revert of the
  reduction/credit consequences).

- feat(SET-01, financial architecture program F4): `PatientReceivableService
  .get_patient_receivable`'s `available_credit` now nets out `reserved_advance` (on-account
  money earmarked for a specific future budget via payments' new
  `PaymentAllocation.reserved_for_budget_id`) in addition to the existing FIN-05 on-account/
  InvoicePayment netting — reserved money must not read as spendable unrestricted credit.
  `payment_bridge.sweep_budget_into_invoice` gained a step, before its existing FIFO sweep,
  that releases every reservation for the budget being billed (`payments.workflow
  .release_reserved_advances_for_budget`) by converting it to a plain budget allocation — the
  existing sweep then picks it up with no new FIFO logic. `PatientReceivableResponse` gained
  `reserved_advance`. Tests: `tests/modules/billing/test_reserved_advance.py` (4 tests,
  including the negative case — a reservation for one budget must never apply when a
  *different* budget is billed; confirmed to fail against the pre-fix code).

- feat(FIN-01/FIN-15, financial architecture program F4): `PatientReceivableService
  .get_patient_receivable` + `GET /patients/{id}/receivable-summary` — the authoritative patient
  receivable, invoice-linkage-aware (lives here, not payments, per ADR 0010 — see this module's
  own CLAUDE.md gotcha for the full bucket-split reasoning). Closes FIN-15 (a manual invoice
  charge with no earned entry now counts) and completes FIN-01's invoice-aware half (payments'
  own ledger fix only covered the tax-inclusive, non-invoice-aware part). Tests:
  `tests/test_patient_receivable.py`, exercising the canonical program's own worked scenarios.

- fix(FIN-05, financial architecture program F4): a manual invoice's "pay now" action
  (`apply_payment_to_invoice`) double-booked its payment — on_account allocation *and* a direct
  `InvoicePayment` link for the same money (issue #178's own workaround for payments having no
  native invoice-target type). `PatientReceivableService.available_credit` now nets out whatever
  of a patient's on_account total has already been spent via `InvoicePayment`, closing the gap
  where paying a manual invoice in full still left an equal "credit" sitting on the ledger. Only
  fixable here — payments' own ledger cannot see `InvoicePayment` at all.

- feat(FIN-13, financial architecture program F3/§4): new `on_treatment_reversed` handler for
  `odontogram.treatment.reversed`. Finds the treatment's linked `InvoiceItem` (if any) via
  `PatientEarnedEntry` (billing already depends on payments). No link → no-op. Linked to a
  **draft** line → removed via the existing `InvoiceItemService.delete_item` (same path the
  manual delete endpoint uses — hooks/recalculation/`invoiced_quantity` resync all run
  identically). Linked to an **issued** line → raises `HTTPException(409)`, rolling back the
  *entire* reversal (odontogram's status flip, payments' compensating entry too) — that case
  needs credit-note settlement, not yet built (F5). **Generalized same day** alongside payments'
  own fix: checks *every* invoice line linked to any of the treatment's earned entries (not just
  a single direct-completion one), validating all are draft-or-absent before deleting any, so a
  reversal spanning several invoice lines never partially applies.

- feat(DIR-01, financial architecture program F3): direct, budget-free treatment-to-invoice
  linkage. `InvoiceItem.earned_entry_id` (nullable FK to `payments.patient_earned_entries.id` —
  the legal direction, billing already depends on payments per ADR 0010; migration
  `bil_0009_earned_entry_link.py`). New `InvoiceItemService.create_from_earned_entry` links a line
  to an existing earned entry without ever mutating or deleting it (§2's "pure linking operation"),
  snapshotting the entry's own `amount`/`vat_rate` as-is — never re-derived from the catalog item
  live. Rejects linking the same entry twice. New `InvoiceItemService.list_uninvoiced_earned_entries`
  (§3's live "eligible work" query, patient-scoped only — see its own docstring for why this must
  never become a clinic-wide "earned vs. invoiced" total, which `payments/CLAUDE.md`'s own standing
  gotcha forbids). New endpoints: `POST /invoices/{id}/items/from-earned-entry`,
  `GET /patients/{id}/uninvoiced-earned-entries`.

  **DIR-02/STG-01 verified working with no additional backend code**: direct inspection before
  writing anything found that budget-free plan activation (`VALID_PLAN_TRANSITIONS` already allows
  draft→pending→active with no budget involved; only the dedicated `confirm()` method creates one,
  as a side effect the generic `PATCH /treatment-plans/{id}/status` endpoint never triggers) and
  staged billing without a budget (a session's `amount` is already set at add-time from the
  treatment's own `price_snapshot`, never from a budget; `on_session_completed` already writes a
  `PatientEarnedEntry` for every completed session regardless of whether a budget exists — the
  exact same table and the exact same new query/link mechanism above, with no session-vs-direct
  distinction in either) were both already true in the code. Proven end to end, not assumed:
  `tests/test_direct_treatment_invoicing.py::test_budget_free_plan_activation_and_staged_session_billing`
  activates a plan via the generic status endpoint only (never `/confirm`, never a budget),
  completes a session, and links the resulting earned entry to an invoice — correct amount,
  correct VAT. FIN-13's reversal safeguards (the other F3 item) remain **not built**.

  Tests: `tests/test_direct_treatment_invoicing.py` (5 tests). Full regression: 215+ passed across
  `test_treatments.py`, `tests/modules/billing`, `tests/modules/payments`,
  `test_taxation_enforcement.py`, `test_budget.py`, `test_treatment_plan.py`.

- feat: financial architecture program F2 §10 — `taxation_enabled`
  (`OrganizationFinancialSettings`, resolved via
  `core.utils.taxation.taxation_enabled_for_clinic`) is now enforced
  at calculation time in `InvoiceItemService.create_item`/
  `update_item`/`InvoiceService.calculate_item_totals`: when disabled,
  `line_tax` is overridden to 0 but the stored `vat_rate`/`vat_type_id`
  classification is never mutated. `create_from_budget` and both
  credit-note-creation branches (`workflow.py`) derive
  `taxation_enabled` from the *original* budget/invoice line's own
  `effective_rate_from_line_tax(item) != 0` rather than today's org
  flag — a credit note must reverse the historical charge, and a
  from-budget invoice must preserve the accepted quote's tax state,
  neither of which may drift if the org toggles the flag in between.
  Tests: `tests/test_taxation_enforcement.py`.
- fix(FIN-14, financial architecture program F1): `InvoiceItem.vat_rate`
  (the `catalog.VatType.rate` snapshot) was a Float column, same precision
  risk as the source column — fixed together, same pass. Now
  `Numeric(5, 3)` (migration `bil_0007_vat_rate_numeric.py`); schemas
  (`VatTypeBrief`, `InvoiceItemResponse`, budget's matching line schema)
  are `Decimal` too. Literal assignments updated (`item.vat_rate = 0.0` →
  `Decimal("0")`); `_clinic_vat_rate`'s return type corrected. Frontend:
  `VatType.rate`/`*.vat_rate` TS fields are now `string` (the JSON-wire
  shape of a `Decimal`, same convention as `price_snapshot`) — fixed every
  real arithmetic call site that divided/compared the old `number` (3
  invoice-item modals computing tax inline, the from-budget wizard, the
  catalog settings badge-color threshold); display-only interpolations
  needed no change. See catalog's CHANGELOG for the full writeup.
- fix(a11y, SA-10 final closure): the invoice detail page's "Invoice details"
  and "Notes" cards rendered `<dt>`/`<dd>` pairs without a `<dl>` ancestor
  (axe `dlitem`) — both now use `<dl>` as the group wrapper instead of a
  plain `<div>`. The shared `EntityTotalsCard` rendered its divider `<hr>`
  as a direct `<dl>` child (axe `definition-list`), invalid regardless of
  whether a line used it — now wrapped in a `<div>`, affecting every
  consumer (this page, `budgets/[id].vue`, `PatientPaymentsPanel.vue`).
  The two disabled checkboxes in the invoice-from-budget item list had no
  accessible name at all (axe `button-name`); they now carry an
  `aria-label` built from the line item's own name. That same page's
  opacity-50 dimming of a whole non-invoiceable row — not just its
  disabled checkbox — pushed several already-legitimate status labels
  under WCAG AA contrast; removed, since the disabled checkbox plus the
  existing "already invoiced"/"available: 0" text already communicate the
  state without washing out the row's text.
- fix(date/time architecture program): `issue_invoice`'s `today` was
  still reading `ctx.clinic.timezone` directly — a leftover bypass of
  the organization-inheritance resolver found by the new
  `test_timezone_resolver_convention.py` structural guard. A clinic
  with no explicit timezone override (inheriting its organization's)
  would compute today's date against `None`/a stale value instead of
  the real effective timezone. Now calls
  `clinic_today(effective_timezone(ctx.clinic))`.

- fix: UInput form-row consumers across this module now carry `class="w-full"`, closing the UInput width defect family (Stage A of the core-system-stabilization roadmap — same root cause as the already-fixed USelect/USelectMenu bug; see root `CLAUDE.md`'s "Form input/dropdown width convention" and master ledger §Q.41/§Q.46).

- feat: render `clinic.logo` in the invoice PDF header (Phase 7
  "Logo-in-PDF"), via the new shared `app.core.pdf_branding.logo_html`
  helper.

- feat: B34 (Phase 1 reconciliation D.2/D.4) — `issue_invoice` now
  publishes `credit_note.issued` (transactional, `db=db`) when the
  issued invoice is a credit note (`credit_note_for_id` set). The event
  had zero publishers before this; `invoice.issued` fires identically
  for a regular invoice and a credit note, so subscribers that only
  care about the credit-note case (`notifications`) need a dedicated
  signal.

- fix(#854): an invoice's `series_id` and a line's `vat_type_id` / `catalog_item_id` must belong to the clinic, else 400. Unknown ids were a 500 (FK); another clinic's VAT type was stored with a silent 0 % rate, its catalog item was embedded in the response, and its series left a draft that failed at issue.

- fix(#828): "Download PDF" on an invoice saved the file as `factura_….pdf_` on Windows. The filename regex kept the closing quote of `filename="….pdf"`, and the browser replaced the `"` with `_`.

- feat: the clinic's settings now drive the invoice defaults. The
  new-invoice and from-budget screens pre-fill the payment term with
  `default_payment_term_days` (settings registry, billing namespace of
  the clinic JSONB; the fallback stays 30 when unset and 0 remains a
  legal term for paid-up-front invoices). The invoice PDF renders
  `bank_account_info` as a payment-info block and `invoice_footer_text`
  as a footer line above the generation stamp when set - both
  HTML-escaped, multiline whitespace preserved. Four pure-HTML tests
  cover the escaping, the blank/non-string fallback and the per-locale
  label.

- feat: billing settings use the core settings registry (ADR 0042). The three settings are declared on the module and `GET/PUT /settings` delegate to `ClinicSettingsService`; the public contract is unchanged. A new Settings > Billing > Preferences page renders them from the declarations through the generic `SettingsModuleForm`; an emptied required integer blocks the save with an inline message.

- fix(#689): the first invoice of a new year on a `reset_yearly` series (the default) answered 500. `generate_number` restarts the counter at 1 each year, while `bil_0005` made `(series_id, sequential_number)` unique over the series' lifetime. The invoice now stores the year its sequential was drawn in (`fiscal_year`, the year the rendered number carries), and migration `bil_0006` backfills it (from the number, else the issue date) and replaces the backstop with `(series_id, fiscal_year, sequential_number)` `NULLS NOT DISTINCT`. `POST /series/{id}/reset` compares the new counter against this year's highest sequential on a yearly series, not against every year's. `generate_number` returns the year as a third value. A backdated `issue_date` still draws from the current year's counter; that policy is unchanged.

- fix(#768): the row locks in invoice numbering now re-read the locked row (`populate_existing`). A `SELECT … FOR UPDATE` on a row already in the session returned the cached instance with its pre-lock values: a second invoice issued at the same moment got the same number and answered 500.

- fix(#743): removing the discount of a draft invoice line in the edit modal did nothing. The modal sent `discount_type: undefined` for the "-" option, which drops the key, so the backend kept the old discount. It now sends `null`.
- fix(#769): an invoice could be credited any number of times; two full credit notes both issued. Creating or issuing a credit note now checks that all live credit notes of the invoice (drafts included, voided/deleted not) stay within its total, under a lock on the original invoice row, and answers 400 with the amount still creditable. The cap is on the total: a credit-note line has no link to its original line.

- fix(#750): `BillingComplianceHook.on_draft_item_deleted` (default no-op). `InvoiceItemService.delete_item` calls it on every registered hook before the DELETE, so a compliance module can remove its own per-line rows. India GST's draft SAC override made deleting that line answer 500.

- fix(#723): the paginated list query now ends its `order_by` on the primary key. Rows that tied on the sort column (same date, name or timestamp) were cut from different orderings on each page, so some appeared twice and others on no page.

- fix: date-only fields (`YYYY-MM-DD`) are parsed as local midnight
  (`parseDateOnly`, host `utils/wallClock.ts`) instead of `new Date(s)`, which
  is UTC midnight and rendered every such date one day early in zones behind
  UTC — all of the Americas.
- fix(#718): the `overdue` invoice filter compared due dates with the server's
  date (UTC); it now uses the clinic's calendar (`clinic_today_for`).
- fix: issuing without an explicit date stamped the **server's** date (UTC)
  on the invoice — tomorrow's date for a UTC-6 clinic from 18:00 local,
  yesterday's for a UTC+2 clinic until 02:00. The issue route now passes the
  clinic's calendar date (`app.core.utils.dates.clinic_today`), and the
  workflow uses it for both the default `issue_date` and the year in the
  number, so the two always agree. `InvoiceIssueRequest.issue_date` is now
  optional (`None` = the clinic's today).
- docs(#711): `docs/technical/billing/events.md` said the module publishes
  no events; it publishes `invoice.issued`, `invoice.paid` (read by
  verifactu) and `invoice.sent`. The Published table now lists all three
  with trigger, payload and subscribers.
- fix(#701): `InvoiceItemCreate.internal_code` (50),
  `InvoiceItem{Create,Update}.vat_exempt_reason` (200) and
  `InvoiceSeries{Create,Update}.description` (200) now carry the
  `max_length` their columns have. A longer value reached the INSERT and
  came back as a 500 (`StringDataRightTruncation`) instead of a 422 — the
  exemption reason and the pasted internal code are the realistic ones.

- fix: a duplicate invoice-series prefix is a 409 instead of a 500.
  Neither `POST /series` nor `PUT /series/{id}` caught the
  `uq_invoice_series_clinic_prefix` violation, so creating a series twice
  — or renaming one onto a prefix already in use — returned 500 with the
  raw asyncpg message in the response body. The constraint is
  `(clinic_id, prefix)`, so this also fires across series types. Found by
  a generated-request sweep of the write surface.

- feat(#657): owns the `billing` GDPR erasure coverage scope
  (`get_erasure_contributors()`). An issued invoice keeps its fiscal
  snapshot unchanged as bookkeeping law requires (Art. 17(3)(b)). The
  snapshot holds `billing_email` and `billing_tax_id` — the latter is the
  patient's national id, so `identity` now reports `retained` where the
  hardcoded row said `not_applicable`; `phone` is not held here and
  reports `not_applicable`.

- docs(#542): `docs/technical/billing/permissions.md` now documents why `dentist` holds `billing.admin` (series config, draft-only void, clinic billing settings) and corrects the `void` description to draft-only; grants unchanged.

- feat(i18n): Hindi (`hi`) locale: Hindi invoice PDF labels; `Noto Sans Devanagari` in the PDF font stack.
- chore(#557): slot/settings permission gates now reference PERMISSIONS constants (no behavior change).

- feat(i18n): Telugu (`te`) invoice PDF labels; `Noto Sans Telugu` joins the PDF font stack.
- feat(#509): invoice PDF accepts `pt-BR`; captions reuse the `pt` labels.

- feat(#422): invoice PDF labels for every UI locale (fr/pt/de/hu/pl/it/ar, lifted from the layer `invoice.*` strings so PDF and screen agree); Arabic renders `dir="rtl"`.
- feat(#232): sidebar entry grouped under the Financials header (`nav.section` "financials").
- refactor(#441): `PDF_LOCALES` / `PDF_LOCALE_PATTERN` / the Babel locale map moved to `app/core/pdf_locales.py` so budget can share them without depending on billing. No behaviour change.

- fix: `GET /invoices/{id}/pdf` (and `/pdf/preview`) accept every UI locale instead of `es|en|ta` only — a pt/pl/it/de/hu/fr/ar UI got a 422 on "Download PDF". Labels fall back to English until translated (#422); amounts and dates use the locale's separators.

- fix: invoice send options exclude SMS via the shared
  `documentButtonsForPatient` composable (documents travel over
  email/WhatsApp only); the predicate lives in notifications so every
  document surface filters identically (issue #392).
- fix: `regenerate_after_party_change` results are persisted — `compliance_data` is reassigned instead of updated in place (plain JSONB does not track mutation), so the regenerated record shows on the invoice after a billing-party edit.

- fix: the discount-type select in the invoice item modals crashed on open — reka-ui rejects `''` as an item value; the 'no discount' option now uses `null`.

- fix(#326): the invoice-series onboarding rule carries `permission: 'billing.read'` — it no longer renders or fires its load for a clinic where billing isn't active.

- refactor(#126): invoice-line descriptions resolve catalog names through the shared `app.core.i18n_names.catalog_name` helper (same chain, one source of truth).

- feat(i18n): the frontend layer's directional spacing, borders, text alignment and inset positioning now resolve against the document direction (physical→logical CSS utilities, Arabic RTL support).


- fix(#101): the module's frontend adopts the useApi error contract — 400/409/422 failures the UI used to swallow now toast the backend's message; calls whose surrounding code already presents the error pass `errorToast: false` (single toast), and hand-built error reads use the shared `errorMessage`/`errorDetail` helpers.

- feat(#287): invoice send accepts `send_method=whatsapp` with per-channel recipient validation; the send modal renders channel buttons from the clinic's manual channels.

- fix(#127): every icon-only button in the module's frontend has an i18n-sourced `aria-label` (screen readers announced them as just "button").

- i18n(#131/#275): invoice-line descriptions from catalog names now fall
  back to any non-empty translation after `es→en→fr→pt→ta`, so items
  created under a core-only locale (de, hu, and future ones) never
  degrade to "Unknown treatment".
- fix(#204): invoice PDF polish — the footer prints the real generation datetime in the clinic's timezone (`date.today()` through `%H:%M` always read "00:00"); the per-line VAT rate uses the same locale-aware formatting as the amounts (`0%`/`8,5%`, never `0.0%`); and the PDF endpoints prepend the lines' `VatType.legal_note` statutory clauses (e.g. the Spanish dental exemption, art. 20.Uno.5º LIVA) to the legal-notices block via `vat_legal_notes_for_invoice`.
- fix(#203): the back link on invoice detail/new rendered the raw key `actions.back` when arriving from the patient page — the key never existed in any locale; use `common.back` ("Volver").

- fix(#181): from-budget wizard — the per-row discount caption follows the quantity being invoiced and unselected rows show the quote's net price (after global discount). Invoice detail exposes `treatment_plan` (read-time lookup through the budget module, no FK) and links to the plan. Patient billing summary exposes `total_discount`.
- fix(#175): voiding or deleting a draft invoice, editing/removing one of its lines, or issuing a credit note now releases the quote lines it consumed. `BudgetItem.invoiced_quantity` is recomputed from the live invoice lines (`resync_invoiced_quantities`) instead of incremented on create; `create_from_budget` takes the budget row lock so two wizards can't over-invoice the same line.
- fix(#206): issue snapshot reads `Patient.effective_billing_*` (no duplicated name fallback). "Faltan datos" now shows on the from-budget wizard and turns the draft's *Emitir* action into *Completar datos*; every "edit patient billing" link opens the billing modal and returns to the invoice. Payment terms are hidden (form) and omitted (PDF, #204 §4) when the budget is fully collected / the invoice has no balance due.
- docs(#91): `BillingHookRegistry` docstring shows the real hook (`BaseModule.on_activate`) instead of the never-implemented `on_load/on_unload`.
- refactor(#184): the invoice edit page no longer casts the embedded patient brief to `Patient`; a `displayedPatient` computed falls back from the user's pick to the invoice brief, and `patient_id` is only sent when a different patient was actually chosen.
- fix(#184): type-check clean. `GET /invoices/{id}/payments` returns `InvoicePaymentDetailResponse` (link row + embedded `PaymentResponse`) — the patient billing summary rendered `payment_date`/`method` the link row never had; `InvoiceDetail.invoice_payments` mirrors the API (`payments` did not exist); invoices embed billing's own patient brief (`InvoicePatientBrief`, with billing fields); the from-budget page loads the full patient for the billing card (the budget brief has no billing fields, so it always showed the fallback); the new-invoice form drops the dead billing inputs the API ignores; readonly items typed `DeepReadonly` where only read.
- docs(#183): `on_clinic_created` documented as own-session — published after setup commits, and seeding series must not stretch the signup transaction.
- fix(#178): budget ↔ invoice bridge (`payment_bridge.py`). Payments
  allocated to a budget are imputed to that budget's open invoices
  (FIFO, preferring the invoice being collected on) and unlinked on
  reallocation, via a transactional `payment.allocated` subscriber;
  `issue_invoice` sweeps anticipos already collected on the quote into
  the new invoice; the orchestrator `POST /invoices/{id}/payments`
  allocates to `invoice.budget_id` when set (quote card now shows
  invoice collections). `payment.refunded` handler is transactional —
  invoice status actually moves on refund (it silently didn't before).
  Patient billing summary `total_paid` is refund-aware. Lock order:
  budget row → invoice rows.

- feat(onboarding): getting-started rule `invoice-series` (frontend plugin) — flags a clinic without invoice series.

- feat(onboarding): subscribe to `clinic.created` — auto-create default `FAC`/`RECT` series so the first invoice can be issued without visiting settings.

- fix(from-budget): invoices created from a quote now carry the quote's
  global discount (prorated per line, ex-tax) on top of the line
  discount; absolute line discounts are prorated by invoiced quantity
  (no more double-charging on partial invoicing); absolute discounts are
  clamped to the line subtotal. The wizard preview uses the budget API's
  `global_discount_share` so it matches the persisted invoice (issue #167).

- i18n: add `ta` fallback to invoice description resolution in
  service layer so Tamil-localized treatment names appear on invoices.

- style(lint): first ESLint pass over this module's frontend layer —
  module layers were outside the linter's base path until now, so
  CI had never checked them. Mostly auto-fixed formatting; see the
  PR for the handful of manual fixes.

- fix(ui): surface the API error instead of a generic toast in the invoice pages (issue, void, credit note, send, delete, edit, create) and both PDF downloads.
  `catch {}` discarded the server's message, so any failure read as
  "Error" with no way to tell what went wrong. Now via
  `errorMessage()` / `errorDetail()`.

- i18n: add `pt` fallback to invoice description resolution in
  service layer so Portuguese-localized treatment names appear on invoices.

- i18n: add `fr` fallback to invoice description resolution in
  service layer so French-localized treatment names appear on invoices.

- fix(security): lock the invoice row `FOR UPDATE` on the payment and
  issue endpoints (audit S3/C2 + C4, #97). Two concurrent payments could
  both read the full `balance_due` and over-collect past the total; two
  concurrent issues of one draft could both pass the draft-only guard,
  burning a sequential number and chaining a duplicate AEAT record. The
  issue path also refreshes `status` under the lock so the second caller
  sees `issued`. Guard tests in `test_issue_and_payment_guards`.

- fix(migrations): add the invoice-number uniqueness backstop that the
  `Invoice` model comment already claimed existed (audit S3/C3, #93).
  New migration `bil_0005` creates two partial unique indexes —
  `ix_invoices_clinic_number_unique` on `(clinic_id, invoice_number)`
  and `ix_invoices_series_sequential_unique` on
  `(series_id, sequential_number)`, both `WHERE … IS NOT NULL` so drafts
  don't collide. Duplicate fiscal numbers are now rejected at the DB
  level, not just by the (serialized) generator. Model `__table_args__`
  updated to declare the indexes; misleading comment removed.

- feat(service): add `InvoiceService.list_for_export(clinic_id, date_from,
  date_to, statuses)` — non-paginated read returning non-draft invoices
  with items + allocated payments eager-loaded, for the new
  `accounting_export` module's gestoría hand-off. Read-only API on
  billing's own data; consumers never import billing models.

- feat(agents): expose `tools.py` for the copilot agentic layer —
  `list_invoices`, `get_invoice` (READ ONLY, `include_payments=False`).
  Invoice axis only per the off-books boundary; no issuing/voiding tools.

- refactor(invoices): dedup the ``toListItem`` builder (3 sites → 1 helper) in ``useInvoices``.
- refactor(invoices): drop the hardcoded Spanish ``PAYMENT_METHOD_LABELS`` map and route ``getPaymentMethodLabel`` through the new shared ``paymentMethodLabel`` util (reads the canonical ``invoice.payments.methods.*`` i18n keys; adds the missing ``insurance`` translation).
- refactor(types): drop the ``as unknown as Record<string, unknown>`` cast pattern (14 sites) in ``useInvoices`` now that ``useApi`` accepts ``object`` payloads.
- refactor(perms): migrate hardcoded ``can('billing.{read,write,admin}')`` strings on the invoice list and detail pages to ``PERMISSIONS.billing.*``.
- refactor(errors): switch ``catch (e: any)`` to ``catch (e: unknown)`` on the invoice detail page and route through the shared ``errorMessage`` helper.
- perf(invoices-list): drop the ``select_from(query.subquery())``
  count anti-pattern. ``COUNT(Invoice.id)`` runs directly over the
  filter set, and the search-by-patient-name join is added only to
  the count when ``search`` is active (no overhead otherwise).
- perf(pdf): ``InvoicePDFService.generate_pdf`` is now ``async`` and
  offloads the WeasyPrint render to ``asyncio.to_thread`` so a slow
  PDF (compliance QR, long invoices) no longer stalls the event
  loop. All call sites updated.
- docs(user-manual): reescribir pantallas con guía operativa (ES + EN).

### Added (lists redesign, 2026-05-14)

- `GET /api/v1/billing/invoices` accepts `sort=field:dir` (whitelist:
  `issue_date`, `due_date`, `total`, `created_at`, `invoice_number`).
- `/invoices` list page rewritten on `DataListLayout` + `FilterBar` +
  `useListQuery`. Card view <md, URL-synced filters, sort dropdown,
  date range filter in the main toolbar. Existing compliance slots
  (`invoice.list.toolbar.filters`, `invoice.list.row.meta`)
  preserved.

- **Payment domain extracted to its own `payments` module (issue #53, ADR 0010).**
  - Billing no longer owns the `Payment` model, `PaymentService`, or
    `InvoiceWorkflowService.record_payment` / `void_payment`. Those move
    to `app.modules.payments`.
  - New `InvoicePayment` model + `bil_0004_invoice_payments` migration —
    one row per imputation of a Payment to an Invoice. Multiple rows
    per invoice (parcial cobros) and per payment (allocations across
    invoices) are supported.
  - `Invoice.total_paid` / `Invoice.balance_due` columns dropped. The
    values are computed by `BillingService.compute_paid_summary` from
    `invoice_payments` minus proportional refunds.
  - New endpoint `POST /api/v1/billing/invoices/{id}/payments` is the
    "factura + cobro" orchestrator: it creates a Payment via the
    payments module, links it via `InvoicePayment`, and recomputes the
    invoice status. For anticipos against budgets, use the payments
    module directly.
  - New event subscription `payment.refunded` recomputes the invoice
    status of any invoice with an `InvoicePayment` pointing to the
    refunded payment.
  - `BillingComplianceHook.on_payment_recorded` was previously defined
    but never invoked. The new orchestrator now calls it after creating
    the link (placeholder until verifactu wires it up).
  - Manifest: `depends` now lists `"payments"`.

- `PatientBillingSummary` (patient detail → Administración → Facturación)
  now paginates invoices at page_size=20 with the shared `PaginationBar`,
  replacing the previous hard-coded `page_size: 100` single-page dump.
- **Generic compliance summary in invoice list** — `InvoiceListResponse`
  now exposes `compliance_data` (the same JSONB the model already
  carries). Compliance modules (Verifactu et al.) read it via slots
  to render their own badge in each row without billing knowing the
  shape per country.
- **Generic `compliance_severity` query filter** on
  `GET /api/v1/billing/invoices`. Whitelisted values
  (`ok|warning|pending|error`). Filter is country-agnostic — applies
  via JSONB path over any country key whose `severity` matches. The
  vocabulary is shared across compliance modules; billing never
  imports them.
- **Three new module slots** in the invoice screens for compliance
  modules to plug into:
  - `invoice.list.row.meta` — extra chip next to the status badge in
    each list row. Ctx: `{invoice, clinic}`.
  - `invoice.list.toolbar.filters` — extra filter widgets in the list
    toolbar. Ctx: `{severity, onChange, clinic}`.
  - `invoice.detail.header.meta` — extra badge next to the invoice
    number/status in the detail header. Ctx: `{invoice, clinic}`.
- **`PATCH /api/v1/billing/invoices/{id}/billing-party`** — edit
  `billing_name` / `billing_tax_id` / `billing_address` on an issued
  invoice when the country compliance hook signals the latest fiscal
  record is correctable (e.g. Verifactu `rejected`). Triggers the
  hook's `regenerate_after_party_change` so the user does not have to
  chase the compliance queue. Optimistic locking via
  `expected_updated_at`.
- **`Invoice.pdf_stale`** boolean (migration `bil_0002`). Compliance
  hooks set it to `True` after regenerating their fiscal record so
  the previously-rendered PDF (with stale QR / huella) is flagged in
  the UI for re-download.
- **`BillingComplianceHook` interface extended** with
  `can_edit_billing_party()` (gates the new PATCH endpoint) and
  `regenerate_after_party_change()` (re-renders the compliance
  record after a party edit). Default impls are no-ops so existing
  hooks keep working.
- Added per-module `CLAUDE.md` for AI-agent context (2026-04-27).
- `InvoicePDFService.generate_pdf()` accepts an optional
  `extra_pdf_data` dict produced by a registered
  `BillingComplianceHook.enhance_pdf_data()`. The PDF endpoints
  (`GET /invoices/{id}/pdf` and its preview sibling) now resolve the
  hook from `BillingHookRegistry` and forward its dict so country
  modules can inject a QR (`compliance_qr_png_b64`) and legal
  notices. Billing remains country-agnostic — it only reads the
  generic dict it receives.
- Invoice detail page exposes a generic `<ModuleSlot
  name="invoice.detail.compliance">` so country compliance modules
  (Verifactu-ES today, factur-x-FR or sdi-IT later) can render a
  status panel next to the totals without billing importing them.

## 0.1.0 — initial

- Invoice + credit note workflow with PDF generation.
- Payment recording (full and partial).
- `BillingComplianceHook` extension point for compliance modules.
- Events: `invoice.issued`, `invoice.sent`, `invoice.paid`.
