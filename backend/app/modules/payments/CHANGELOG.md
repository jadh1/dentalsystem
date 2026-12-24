# payments — CHANGELOG

## Unreleased

- feat(F6 Task 32, financial architecture program): staged-collection list/confirm screen —
  closes out the staging lifecycle Task 16 (backend) and Task 31 (claim UI) started. New `GET
  /staged-collections` (`payments.record.read`) — `staged_collection.list_staged_collections`,
  clinic-scoped, paginated, filterable by `status`/`method`/`patient_id`; `StagedCollectionResponse`
  gains an optional `patient: PatientBrief | None` field, populated only by this endpoint (via a
  new `StagedCollectionResponse.from_model(row, include_patient=...)` classmethod replacing the
  two existing claim/cancel endpoints' bare `model_validate(staged)` calls) — `claim()`/`cancel()`
  don't eager-load the relationship, so touching `.patient` there would crash with
  `MissingGreenlet` under `AsyncSession`; `from_model` is the one place that decides whether it's
  ever read at all. Must stay registered before `GET /{payment_id}` in `router.py` — the same
  static-prefix-before-dynamic-route ordering gotcha this file's own CLAUDE.md already documents
  (#164).
  - Frontend: `/payments/staged-collections` (new page, linked from the main `/payments` list),
    `ConfirmStagedCollectionModal.vue` (patient/method/amount/currency shown read-only — already
    fixed by the claim — destination/date/reference/notes editable; confirms through the exact
    same `usePayments().create(..., pending_collection_id)` chokepoint any other confirmation
    uses, never a parallel mechanism), cancel wired to the existing cancel endpoint with a
    `useConfirm()` guard dialog. `usePayments()` gains `listStagedCollections`.
  - Tests: `backend/tests/modules/payments/test_staged_collection.py` (+3 — patient name in the
    list response, status/method filtering, clinic-scoped isolation via a real second-clinic
    row). `frontend/tests/payments/confirmStagedCollectionModal.test.ts` (4 — the confirm payload
    shape including `pending_collection_id`, the budget-vs-on_account destination default from
    the claim's own stored allocations, the create-returns-null error path).
  - Full regression: `tests/modules/payments tests/modules/billing tests/test_tenant_scope_
    convention.py tests/test_module_tools.py tests/test_manifest_validator.py` — 290 passed, 0
    failed. Frontend full `vitest run` — 838 passed (103 files), 0 failed. `npm run lint` — 0
    errors. `npx vue-tsc --noEmit` — clean.
  - **Live-browser verified against the real running app** (Chromium/Playwright, real demo data):
    claimed two fresh bank_transfer collections via the real claim endpoint, confirmed both
    through the actual UI (list → Confirm button → modal → Confirm collection), re-read via
    `GET /staged-collections` afterward and confirmed both flipped to `status=confirmed` with a
    real `confirmed_payment_id` each — the exact backend state change the feature is supposed to
    produce, not just a green unit test.
- feat(F6 Task 31, financial architecture program): `usePayments()` gains `claimStagedCollection`/
  `cancelStagedCollection` wrappers around the existing `POST /staged-collections` and
  `POST /staged-collections/{id}/cancel` endpoints (Task 16) — no new backend endpoints, no new
  business logic. `BudgetCollectModal.vue`'s submit handler now branches: `bank_transfer`/
  `direct_debit` call `claimStagedCollection` (stages the claim, never records a `Payment` —
  confirming it once the transfer actually clears is a separate action, Task 32's own screen,
  not this modal's submit); every other method is unchanged (`create()`).
  - The shared `CollectAmountModal.vue` (frontend/app, consumed by both this module's
    `BudgetCollectModal` and billing's `InvoiceCollectModal`) gained a read-only treasury-account
    preview — display-only by explicit product decision (master ledger F6 Task 31): never an
    override, never a duplicate of `treasury.routing.resolve_account`'s own logic. Mirrors that
    function's exact three-case contract against `GET /treasury/accounts/eligible`'s own data: 0
    eligible → "will be assigned automatically" (resolve_account's own just-in-time default
    creation); 1 eligible, or >1 with exactly one `is_default` → names that account; >1 with no
    default → a distinct "ambiguous routing, ask a treasury admin" warning, never the calm
    auto-assign copy — that case is `resolve_account`'s own data-integrity `ValueError`, not an
    auto-create, found and fixed before shipping (the first draft collapsed it into the 0-eligible
    case). Silently renders nothing when `treasury` isn't installed or the request fails — never a
    guessed account name. Tests:
    `frontend/tests/components/collectAmountModalAccountPreview.test.ts` (10 cases, all 4 routing
    branches + not-installed + request-failure + method-change re-resolution + submit-label
    precedence), `frontend/tests/payments/budgetCollectModalStaging.test.ts` (2, the staged-vs-
    direct branch itself).
- test(F6 Task 17, financial architecture program): verification-only — no production code
  changed. Confirmed that a `direct_debit` payment confirmed via Task 16's staged-collection
  mechanism, and later "returned" (bounced back by the patient's bank), is reversible through the
  existing, unmodified `workflow.refund_payment` using `reason_code="payment_returned"` (added
  Task 3) — exactly like any other refund, with zero method-specific branching anywhere in the
  refund path (confirmed by reading `refund_payment` in full before writing the test). New
  `tests/modules/payments/test_direct_debit_return.py` (2 tests, both passed first try): a full
  refund of a claimed+confirmed direct-debit payment, compared column-for-column against a
  same-amount cash payment+refund (identical `Refund` row shape, identical ledger result,
  identical treasury outflow-leg shape); and a partial-refund variant proving the per-payment
  refund cap (`Σ refund.amount ≤ payment.amount`) rejects an over-refund attempt identically for
  a direct-debit-originated payment as for any other method, then drains the exact remainder.
  Both tests go through the real `event_bus` (`record_payment`/`refund_payment`'s own
  transactional publishes), never calling `treasury.posting.post_payment_refunded` directly —
  same shape as Task 16's own atomicity test and `tests/modules/treasury/test_events.py`. Full
  regression after adding the test: `tests/modules/payments/` + `tests/modules/treasury/` — 249
  passed, 5 deselected, 0 failed.
- feat(F6 Task 16, financial architecture program): `bank_transfer`/`direct_debit` can no longer
  be recorded directly — a new `staged_collection.py` (`StagedCollection` model +
  `claim()`/`cancel()`) requires staff to `claim()` the collection as `pending` first, then
  confirm it later via `record_payment(pending_collection_id=...)` once the money is actually
  verified received, or `cancel()` it if the transfer never arrives.
  - `record_payment` is the one chokepoint: it loads+locks the named `StagedCollection` row
    `FOR UPDATE`, validates clinic/patient/amount/currency/status, and — on success — flips it to
    `confirmed` (`confirmed_payment_id`/`confirmed_at`) in the *same* transaction as the real
    `Payment` insert, before the transactional `payment.recorded`/`payment.allocated` publishes. A
    later failure (a forced treasury-posting error, proven directly) rolls the flip back along
    with the `Payment` row, leaving the staged row exactly `pending` again. A stray
    `pending_collection_id` for any non-staged method is rejected, not silently ignored — same
    "fail loud on nonsense input" posture as `_validate_allocations_for_clinic`'s
    `reserved_for_budget_id` check.
  - `PaymentWorkflowError` moved out of `workflow.py` into a new `exceptions.py` so
    `staged_collection.py` can raise the same type without an import cycle (`workflow.py` imports
    `StagedCollection`/`STAGED_COLLECTION_METHODS` from `staged_collection.py`). `workflow.py`
    re-exports it; every existing `from app.modules.payments.workflow import
    PaymentWorkflowError` call site (billing, `payment_gateways`, this module's own `tools.py`)
    is unaffected — confirmed via `workflow.PaymentWorkflowError is
    staged_collection.PaymentWorkflowError` and a full grep of every importer.
  - New endpoints `POST /staged-collections` (claim) and `POST /staged-collections/{id}/cancel`.
    `PaymentCreate` gains `pending_collection_id: UUID | None`.
  - `claim()`'s idempotency-replay is deliberately **stricter** than `record_payment`'s own
    precedent: a replay under the same key only returns the existing row when
    patient/method/amount/currency all match; a mismatch raises instead of silently handing back
    the wrong row to confirm against (a staged collection is mid-lifecycle, not yet a terminal
    fact — a wrong-row replay here is a materially worse failure mode than for an already-
    recorded `Payment`).
  - Migration `pay_0014_staged_collection.py` — new `staged_collections` table, no new
    cross-module `depends_on` (FKs to `clinics`/`patients`/`users`/`payments`, all already this
    module's own targets).
  - Deliberately NOT built (per the task's own scope): no automated webhook-driven confirmation
    (manual claim/confirm/cancel only), and `REFUND_REASON_CODES`'s `"payment_returned"` stays
    unwired — that's for a later, separate automated direct-debit-bounce task.
  - Tests: `tests/modules/payments/test_staged_collection.py` (17 tests) — both staged methods
    rejected independently at the direct `POST /` endpoint and through billing's real
    manual-invoice-payment call site; a forced treasury-posting failure rolls back the staged
    row's flip alongside the Payment/TreasuryEntry (plus a separate positive-path test proving
    the flip actually happens on success, since the rollback test alone would pass even if the
    flip were never implemented); a bogus `pending_collection_id` rejected; real two-connection
    concurrent confirmation serialized by the `FOR UPDATE` lock (exactly one winner); `claim()`/
    `cancel()` unit coverage (wrong method, empty allocations, idempotent replay, mismatched
    replay content, wrong clinic, double-cancel, cancel-after-confirm).
- docs(2026-12-23, follow-up to F6 Task 14): the entry below is stale in one respect, kept for
  history rather than rewritten — `notifications.on_payment_recorded` did **not** stay
  own-session forever. Registering `treasury` as a second, transactional (raise-not-swallow)
  subscriber to `payment.recorded`, running *after* notifications' own handler (registration
  order), turned out to make that handler's own-session shape unsafe: a treasury posting
  failure rolled back the whole `record_payment` transaction while notifications' already-
  independently-committed "payment received" message survived regardless — a false payment
  confirmation for a payment that doesn't exist. Fixed in `notifications/handlers.py` (converted
  to `begin_nested()` on the publisher's own session, the second instance of the B34-TX bug
  class); nothing in this module changed. See `notifications/CHANGELOG.md` and that handler's
  own docstring.
- fix(F6 Task 14, financial-architecture program — prerequisite found while wiring `treasury`):
  `record_payment`'s `EventType.PAYMENT_RECORDED` publish call (`workflow.py:336-363`) now passes
  `db=db`. It previously published with no `db=` at all, unlike `EventType.PAYMENT_REFUNDED`'s
  own publish call a few hundred lines later (`:598-613`), which already did. The asymmetry
  predates this fix and was never a bug on its own — this event's only subscriber until now,
  `notifications.on_payment_recorded`, is deliberately own-session and never needed `db=` — but
  it became a hard blocker for `treasury`'s own Task 14 work: `EventBus.publish`
  (`app/core/events/bus.py`) raises `RuntimeError` immediately, for every delivery of an event,
  the instant any one of its subscribers declares a `db` keyword parameter while the publisher
  offers none. Adding `db=db` is purely additive and backward-compatible — `_wants_db` inspects
  each handler's own signature at dispatch time, so `notifications.on_payment_recorded` (still no
  `db` parameter) is still invoked exactly as before (`handler(data)`, no `db` kwarg); only a
  handler that opts in by declaring `db` (treasury's new `on_payment_recorded`, see
  `treasury/CLAUDE.md`'s "Event subscriptions" section) now runs inside this transaction.
  Confirmed via `grep -rn "PAYMENT_RECORDED" app/modules/*/` that notifications was the only
  existing subscriber before this change, so no other handler could be affected. No test in this
  module pinned the old no-`db=` behavior (checked before changing it). See
  `notifications/CHANGELOG.md` for the matching docstring correction this made necessary.
- feat(F6 Task 3, financial-architecture program): `payment.refunded`'s payload gains `currency`
  (the refunded `Payment`'s own currency, set from the row already held by `refund_payment` — no
  extra query) — groundwork for a later F6 task that needs it to post a treasury-side journal
  entry without re-deriving the currency itself. Also adds `"payment_returned"` to
  `REFUND_REASON_CODES` (models) and the matching `RefundReason` Literal (schemas) for F6 Task
  16's direct-debit-bounce path; the frontend `RefundReason` TS type and
  `payments.refund.reasonCodes.payment_returned` i18n label (en/ar/fr) were updated in lockstep
  to keep the closed list consistent end-to-end (same convention as `PAYMENT_METHODS`/
  `PaymentMethod`) and to satisfy `tests/test_i18n_vocabulary_labels.py`'s label-coverage check.
  Deliberately **not** added to `RefundConfirmModal.vue`'s manual-refund reason dropdown — this
  code is for Task 16's automated flow, not a reason staff should pick by hand yet. Tests:
  `tests/modules/payments/test_payment_create.py::test_refund_event_payload_includes_currency_and_accepts_payment_returned_reason`.
- feat(GitHub #189): staff can now reserve, inspect, and release a patient advance from the
  collection UI — the capability existed end-to-end on the backend (SET-01, #185/#187/#188) with
  no UI at all. `PaymentCreateModal.vue`'s "a cuenta" destination gained an optional "reserve for
  a future budget" picker (reuses `AllocationTargetSelect`, feeds `reserved_for_budget_id` into
  the sole allocation); `LedgerEntry`/`PatientLedgerEntry` now surface `reserved_for_budget_id`/
  `reserved_amount` for a payment row so `PatientPaymentsPanel.vue` can show a "Reserved advance"
  badge and a confirm-gated "Release reservation" row-menu action (calls the existing
  `/reallocate` endpoint with the reservation cleared — no new backend endpoint needed). EN/FR/AR
  strings added. **Verification**: `vue-tsc --noEmit` and `eslint` both clean across the whole
  host + module-layer tree; no component-level unit test harness exists yet for this module's
  Vue files (none of its components have one), and live-browser verification was not run for
  this specific change — reported honestly rather than claimed. `BudgetCollectModal.vue` and
  `PaymentReallocateModal.vue` (direct-to-budget semantics) are deliberately unchanged, per the
  ticket's own distinction between "assign to a budget now" and "reserve for later."
- fix(GitHub #188): `PaymentHistory` snapshots at creation, reassignment, and automatic release
  all omitted `reserved_for_budget_id` (and, for the pre-flush "created"/"reallocated" cases,
  the allocation's own `id`) — a reservation moved from quote A to B could appear in the audit
  log as a plain `on_account`/`null`/amount row on both sides, with no way to reconstruct which
  quote previously held the funds. Every snapshot (`record_payment`'s "created",
  `reallocate_payment`'s "reallocated", both release paths) now records `id`, `amount`,
  `target_type`/`target_id`, and `reserved_for_budget_id` consistently; new allocations get an
  explicit `id=uuid4()` at construction so the pre-flush history entry can reference the real id
  rather than `None`. Tests: `tests/modules/billing/test_reserved_advance.py` (creation, A→B
  reassignment, unreserve, split, automatic release, and a rejected reallocation leaving no
  partial history row).
- fix(GitHub #187): the only existing reserved-advance release path
  (`release_reserved_advances_for_budget`) fires solely when its named budget's first invoice is
  issued — a reservation against a budget that instead becomes terminal without ever being
  billed (rejected, cancelled, or the automatic expiry sweep) had no disposition at all and
  stayed reserved forever. New `release_reservation_on_terminal_budget` clears
  `reserved_for_budget_id` back to a plain unrestricted on-account allocation, with full audit
  history, subscribed to `budget.rejected`/`budget.cancelled` (transactional, `db=db`) and
  `budget.expired` (own-session — that sweep batches many budgets and isn't published
  transactionally). **Known remaining gap, documented rather than silently left**: a *draft*
  budget soft-deleted via `delete_budget` publishes no event at all today, so a reservation
  against a draft (rare — drafts are rarely funded in practice, but not impossible) isn't covered
  by this fix; would need a new budget-module event, out of scope for this pass. Tests:
  `tests/modules/payments/test_reserved_advance_release.py`.
- fix(GitHub #185): `_validate_allocations_for_clinic` (shared by `record_payment` and
  `reallocate_payment`) checked a budget/reservation target's `clinic_id` but never its
  `patient_id` — a staff selection error or a stale form could credit one patient's invoice (or
  reserve an advance against an unrelated budget) using another patient's receipt, as long as
  both patients shared the same clinic. Now rejects any budget target (allocation or SET-01
  `reserved_for_budget_id`) whose `patient_id` doesn't match the payment's own, at the one place
  every such target already funnels through — before the mismatched allocation is ever created,
  so billing's downstream reconciliation never even sees it. Tests:
  `tests/modules/payments/test_payment_create.py` (allocate, reserve, reallocate — all three
  paths).
- fix(GitHub #184): the patient-ledger timeline never exposed a payment row's frozen
  `base_currency_equivalent` (CUR-04) — only the native collected `amount`. The frontend's
  "Asignar a presupuesto" reallocation action (`PatientPaymentsPanel.vue` →
  `PaymentReallocateModal.vue`) built its request from that same native `amount`, which
  `reallocate_payment` only accepts when it happens to equal the base-currency equivalent (the
  overwhelming majority of payments, which is why this went unnoticed) — any payment actually
  collected in the organization's secondary currency hit a 422 trying to reallocate its own full
  amount. `LedgerEntry.base_currency_equivalent` (payment rows only; `None` for refund/earned)
  closes the gap; the frontend now reads it instead of `amount`. Refunds are unaffected — they
  correctly keep using native tender. Tests:
  `tests/modules/payments/test_currency_selection.py::test_patient_ledger_payment_row_exposes_base_currency_equivalent`.
- fix(GitHub #176): `_fifo_unpaid_entries` walked every `PatientEarnedEntry` chronologically,
  consuming `net_paid` against each independently — it had no concept of a later negative
  compensating entry (FIN-13 reversal) cancelling an earlier positive original, so a fully
  reversed treatment stayed stuck in `pending-charges`/aging-receivables forever (and could mask
  a genuinely new, later charge behind its stale amount). Both sides of a matched reversal pair
  (`reverses_entry_id`) are now excluded from the FIFO walk entirely, before allocation, rather
  than trying to net them mid-loop. Shared by `compute_pending_charges` and `aging_receivables`
  — both fixed by the one change. Tests: `tests/modules/payments/test_pending_charges.py`.
- fix(GitHub #171): `record_mixed_currency_checkout` had no batch-level idempotency — only
  the single-payment `idempotency_key` (#365) existed, so a lost-response retry of a whole
  mixed-currency checkout (e.g. $50 cash + 4,000,000 LBP cash) could record the entire batch
  twice. `MixedCurrencyCheckoutCreate.idempotency_key` now derives one deterministic key per
  portion (`f"{key}:{i}"`), reusing `record_payment`'s existing per-payment dedup (including its
  concurrent-retry savepoint arbitration) for the actual write-path safety, plus an explicit
  upfront fingerprint check that rejects a reused key whose payload (patient/portions) changed
  instead of silently replaying the wrong amounts. Tests:
  `tests/modules/payments/test_currency_selection.py` (sequential retry, changed-payload
  rejection, distinct-key independence, simulated concurrent race).
- fix(GitHub #64): `PaymentReceiptService._html_to_pdf` silently returned raw HTML bytes on a
  WeasyPrint `ImportError` (previously marked "dev fallback, same as billing's pdf.py") while
  `GET /{id}/receipt` still served `media_type="application/pdf"`. Now delegates to the shared
  `app.core.pdf_render.render_pdf`, which raises instead — see `documents/CHANGELOG.md`'s entry
  for the full write-up (same fix, six services).

- fix(CI tenant-scope guard): `reserve_payment_amount`'s self-lock query
  (`select(Payment.id).where(Payment.id == payment.id).with_for_update()`) had no `clinic_id`
  filter, tripping `test_tenant_scope_convention.py`'s structural guard. Added a required
  `clinic_id: UUID` keyword-only parameter, used in the lock query — the same defense-in-depth
  shape `refund_payment` already uses for its own identical self-lock. Updated the one call
  site (`billing/settlement.py`'s `create_settlement`, `pending` branch).
- fix(GitHub #182): `refund_payment`'s cap only ever summed executed `Refund` rows against
  `payment.amount` — it had no way to know billing had already earmarked part of this same
  payment for a `pending` credit-note refund that hasn't executed yet. An ordinary direct
  refund could consume that headroom, after which the pending portion's own execution failed
  (no cancellation path exists for a pending settlement portion, so it stayed stuck forever).
  New `Payment.reserved_amount` (migration `pay_0013`) is a payments-owned column billing
  writes into (never imports — ADR 0010 stays intact) via the `Payment` row it already loads;
  `refund_payment`'s cap folds it in, and a new `reserve_payment_amount` helper lets a caller
  earmark it under the same lock. A caller *executing* its own already-reserved portion passes
  the new `release_reservation` parameter to release that exact amount as part of the same
  locked call, so it's never counted against itself. Tests:
  `tests/modules/billing/test_payment_bridge.py`.

- fix(GitHub #158, #159, #160, #164): closed the four confirmed defects in the cross-patient/
  clinic-wide report aggregates this module's own CLAUDE.md had flagged as a "scoped, documented
  limitation" — `PaymentReadService.summaries_by_patients`, `.patient_ids_with_debt`,
  `LedgerService.compute_pending_charges`, and every `PaymentReportsService` report
  (`summary`/`_patient_totals`, `by_method`, `aging_receivables`, `refunds_report`, `trends`,
  `by_professional`'s date window) were still summing the native, potentially currency-mixed
  `Payment.amount`/`Refund.amount` (#158), comparing *net* production against *gross* payments
  (#159), anchoring aging on the patient's oldest earned entry ever instead of the oldest still-
  open one (#160), and bucketing refunds/production by raw UTC midnight instead of the clinic's
  own local day (#164). Added two shared helpers (`_net_paid_by_patient`,
  `_earned_gross_by_patient`) so the currency- and tax-correct aggregation lives in one place, a
  shared `_fifo_unpaid_entries` helper (oldest-unpaid-first, consuming each entry's *gross*
  amount) used by both `compute_pending_charges` and `aging_receivables`, and a
  `_clinic_local_range_utc` helper for the half-open clinic-local day window. `PatientEarnedEntry`
  has no currency field (always base-currency by construction) — only `Payment`/`Refund` needed
  the CUR-04 conversion. Tests: `tests/modules/payments/test_currency_selection.py` (the ticket's
  own 50 USD + 4,000,000 LBP fixture, now 90 USD everywhere downstream),
  `tests/test_refund_aware_summaries.py` (tax-gross parity across debt filter/pending-charges/
  clinic summary), `tests/modules/payments/test_aging_receivables.py` (new — no prior coverage
  existed for this endpoint at all), `tests/modules/payments/test_clinic_local_day_reports.py`
  (new — same gap for refund/production date bucketing).

  **Incidental finding, fixed in the same pass**: `GET /reports/refunds` has never actually been
  reachable — `router.py` registered the dynamic `/{payment_id}/refunds` routes *before* the
  static `/reports/refunds` route, and Starlette matches routes in registration order; a bare
  `{payment_id}` segment greedily matched the literal `"reports"` segment too, failing UUID
  parsing with a 422 before ever reaching the real handler. Caught via a live HTTP call while
  writing the #164 regression test, not by inspection. Fixed by moving `/reports/refunds`'s
  registration above the `/{payment_id}/refunds` routes.

- fix(GitHub #10, DF-09 · CUR-DB): `payments.amount`/`base_currency_equivalent`,
  `payment_allocations.amount` and `refunds.amount` were all `Numeric(12, 2)` — a 3-decimal
  currency (KWD/BHD/OMR) couldn't be stored exactly, so a valid amount like 12.345 silently lost
  its third digit on write (Postgres rounds a `NUMERIC(p, 2)` insert without raising). Widened to
  `Numeric(13, 3)` (migration `pay_0012`, same widen pattern as `pay_0011`). Also fixed a second,
  independent bug in the same area: `_resolve_currency_conversion` hardcoded
  `.quantize(Decimal("0.01"))` when converting a secondary-currency payment to its base-currency
  equivalent, regardless of what the base currency's own precision actually is — now uses
  `minor_unit(base_currency)`, so a 3-decimal base currency's conversion keeps all 3 decimals
  instead of being silently rounded to 2. Tests:
  `test_currency_selection.py::test_payment_amount_round_trips_exactly_for_a_three_decimal_currency`
  / `test_secondary_currency_conversion_preserves_three_decimal_base_currency` — both verify the
  value actually persisted to Postgres (`expire_all()` + a raw-SQL re-read), not just the API
  response echo, since the response reflects the in-memory ORM value and would not have caught
  the storage-level truncation on its own.

- feat(GitHub #74, DF-73 · logic-defect resolution program, Phase P2): `_refund_adjusted_
  allocation_total` (the FIN-03 proportional refund-netting helper, previously budget-only via
  `total_collected_for_budget`) gained an optional `patient_id` filter and a `reserved_only`
  flag, exposed as a new public `PaymentReadService.refund_adjusted_on_account_total`. Billing's
  `get_patient_receivable` needed the identical refund-netting idiom applied to on-account
  allocations (never refund-aware before this) — this is the legal direction (billing already
  depends on payments) and avoids duplicating the ratio logic a second time.

- fix(GitHub #63, DF-62): `GET /{payment_id}/receipt` always defaulted to Spanish regardless of
  the clinic's own language, while the emailed copy of the same receipt
  (`notifications.handlers.on_payment_recorded`) already resolved the clinic's communication
  locale — the same payment rendered two different languages depending on which path produced
  it. `locale` is now optional; when omitted, a new `_resolve_receipt_locale` helper falls back
  to the clinic's own `communication_language` setting (the `Clinic` row is already loaded in
  the route, so no duplicate query — payments cannot import notifications' own resolver, ADR
  0010/0003). An explicit `?locale=` still overrides it. Filename prefix changed from the
  Spanish-only `recibo_` to the neutral `receipt_`.

- fix(GitHub #21, DF-20 · FIN-16 follow-up): `on_treatment_performed` subtracted what sessions
  already booked from the treatment event's own raw, undiscounted `price_snapshot` — but
  sessions book the *discounted* accepted total (`treatment_plan._reprice_sessions` scales them
  to it at acceptance), so a direct odontogram completion landing after a partially-sessioned,
  discounted item overbooked revenue by the discount amount (an 800 line discounted to 576,
  with 144 already earned via sessions, booked `800 - 144 = 656` instead of the correct
  `576 - 144 = 432`). New `_accepted_budget_item_total` recomputes the item's real accepted
  total from `budget`'s own exposed pricing primitives (`allocate_global_discount`/
  `net_line_amount`/`EffectiveRateView`, same formula `_reprice_sessions` uses, payments is
  already allowed to import from budget), looked up via `BudgetItem.treatment_id` — not the
  event's own `budget_item_id` field, which is only ever populated for a treatment created
  directly from a budget line, not one added to a plan (the far more common real path and
  exactly this finding's own scenario). Falls back to the event's own price when there is no
  budget item at all (a direct, no-budget completion — DIR-02, unaffected). New test
  `test_fin16_direct_perform_on_a_discounted_item_books_the_accepted_total` in
  `tests/test_treatment_plan.py` — confirmed to fail against the reverted fix (booked 800
  instead of 576). Regression: `tests/test_treatment_plan.py` + `test_treatment_reversal.py` +
  `test_direct_treatment_invoicing.py` + `tests/modules/billing/test_invoice_from_budget.py` +
  `tests/modules/payments` + `test_patient_receivable.py` — 110 passed.

- fix(GitHub #9, DF-08 · FIN-14 follow-up): `PatientEarnedEntry.vat_rate` widened from
  `Numeric(5, 3)` to `Numeric(6, 3)` (migration `pay_0011_earned_entry_vat_rate_widen.py`),
  matching catalog's `VatType.rate` widening — see catalog's CHANGELOG/CLAUDE.md for why
  `(5, 3)` couldn't hold exactly 100.

- fix(GitHub #3/#4, DF-02/DF-03 · D7): `record_mixed_currency_checkout` only ever checked the
  *aggregate* across every portion against D7's rounding tolerance — it never bounded any
  individual portion. `record_payment`'s own per-payment equality check is skipped whenever a
  pre-resolved `base_currency_equivalent` is passed in (exactly what the checkout does for every
  portion), so an arbitrarily large excess on one portion and an equally large shortfall on
  another could cancel out in the aggregate and pass with zero complaint — silently attributing
  the wrong amount to each individual payment. Fixed by also bounding each portion to the same
  D7 minor-unit tolerance against its own `base_currency_equivalent`, in addition to (not instead
  of) the existing aggregate check. The existing "tolerates a small aggregate rounding remainder"
  test only ever exercised the zero-net-difference case (two offsetting one-cent differences) and
  never checked stored allocations — replaced with explicit zero/one/two-minor-unit net-difference
  tests (the two-minor-unit case specifically targets the aggregate check, since each portion
  individually stays within its own tolerance there) plus a dedicated large-offsetting-portions
  test reproducing DF-02's own scenario, all verifying the actual stored `PaymentAllocation`
  rows. `payments/CLAUDE.md`'s own gotcha corrected — it previously (incorrectly) documented
  "no per-portion slack" as the deliberate design when the code never actually enforced that.

- fix(GitHub #2, DF-01 · CUR-04): `reallocate_payment` validated new allocations against
  `payment.amount` (the nominal figure in whatever currency the payment was collected in)
  instead of `payment.base_currency_equivalent` — the invariant `record_payment` itself already
  enforces. A payment collected in the organization's secondary currency (e.g. 4,000,000 LBP =
  USD 40 at a 100,000 rate) could not be reallocated for the same real value without the
  caller re-entering the foreign nominal total, and a rate change between collection and
  reallocation would have silently shifted what total was required. Fixed to compare against
  `base_currency_equivalent`, matching `record_payment`'s own check and this module's own
  documented invariant. New test:
  `tests/modules/payments/test_currency_selection.py::test_reallocate_a_secondary_currency_payment_uses_base_equivalent`
  (confirmed to fail against the reverted comparison).

- feat(GAP-01, financial architecture program F5): payment receipts. New
  `payments/receipt.py` (`PaymentReceiptService.generate_pdf`, WeasyPrint-via-HTML, same shape
  as billing's `InvoicePDFService`) renders a one-page, non-fiscal proof-of-payment PDF
  (patient, amount, currency, method, date, reference) in es/en/fr/ar. New
  `GET /payments/{payment_id}/receipt` returns it directly for manual download. The
  `notifications` module's existing `payment.recorded` handler now attaches a real receipt PDF
  to the email it sends — see that module's own changelog for the mechanism; `payments` itself
  does not publish anything new or change `record_payment`'s behavior. Deliberately not a
  fiscal document: no sequential numbering, no retention requirement — the `Payment` row
  remains the only authoritative record, and the PDF can be regenerated at any time.

- feat(CUR-04 + D7/§11, financial architecture program F4): a payment can now be collected
  in either the organization's base or secondary currency, independent of the clinic's own
  effective currency. `Payment` gains `fx_rate_applied` (nullable `Numeric(18,6)`),
  `base_currency_equivalent` (`Numeric(12,2)`, NOT NULL, backfilled as `amount` for every
  existing row), and `collection_batch_id` (migration `pay_0010`). New `core/utils/currency.py`
  entries: `organization_currency_pair`, `latest_exchange_rate` (reads
  `organization_exchange_rate_history`, CUR-06), `minor_unit` (D7's rounding-tolerance
  helper, via babel's `get_currency_precision`). `record_payment`'s invariant moves from
  `Σ allocation.amount == payment.amount` to `== payment.base_currency_equivalent` — identical
  in the overwhelming majority of cases (currency already base, equivalent == amount exactly).
  New `record_mixed_currency_checkout` + `POST /payments/checkout` (§11): one Collect Payment
  action creating multiple `Payment` rows sharing one `collection_batch_id`, with D7's
  tolerance (one minor unit of the base currency) checked against the *aggregate* across every
  portion, not each portion individually — a portion's own allocations must still sum exactly
  to its own equivalent.

  **Zero behavior change to the default path**: `PaymentCreate.currency` is optional;
  omitting it (every caller before this feature) resolves exactly as before — the router only
  passes `organization_id` into `record_payment` when `currency` is explicitly set, so an
  existing clinic whose currency override happens to be the organization's secondary currency
  (a real, if rare, pre-existing configuration) is completely unaffected unless it opts in.

  **A real latent bug found and fixed in the same pass**: `LedgerService.get_patient_ledger`'s
  `total_paid`/`net_paid` summed `Payment.amount`/`Refund.amount` directly, which this feature
  would have silently corrupted for any clinic that actually uses it (mixing base- and
  secondary-currency payments in one sum). Fixed to sum `base_currency_equivalent`, with each
  refund converted via its own payment's `amount`/`base_currency_equivalent` ratio — the same
  proportional idiom `compute_paid_summary` (billing) and `_refund_adjusted_allocation_total`
  (FIN-03, above) already use for refund netting, applied here to currency conversion instead.
  **Known, explicitly scoped limitation, not silently left out**: the dozen-odd report
  aggregates in `PaymentReadService`/`PaymentReportsService` (summary, trends, by-method,
  by-professional, aging-receivables, refunds report) still sum `Payment.amount` directly —
  informational analytics, not the authoritative obligation ledger FIN-01/SET-01 depend on. A
  clinic that actually mixes base/secondary-currency collections via this feature will see
  mixed-unit totals in those specific views until a dedicated follow-up converts them too;
  tracked, not fixed in this pass, given the size of that surface and the time available.

  Tests: `tests/modules/payments/test_currency_selection.py` (8 tests, including the §11
  worked example and both sides of D7's tolerance — confirmed 4 of 8 to genuinely fail against
  a no-conversion revert). Fixed 8 pre-existing test fixtures across the suite that constructed
  `Payment` directly without the new required column (raw-SQL and ORM alike) — found via a
  full-suite grep, not just the ones the initial regression run happened to touch.

- feat(SET-01, financial architecture program F4): `PaymentAllocation` gains
  `reserved_for_budget_id` (nullable FK to `budgets.id`, migration `pay_0009`) — an
  `on_account` allocation can now be earmarked for one specific future budget (a deposit
  collected against a quote with no invoice yet). `AllocationCreate`/`AllocationResponse`
  carry it (`is_reserved` derived property, no separate persisted boolean — a second column
  would only ever need to agree with the FK's own null-ness). `PatientLedger` exposes
  `reserved_advance` (informational; billing's receivable summary is the authoritative place
  it's actually excluded from spendable credit — see billing's own CHANGELOG). New
  `workflow.release_reserved_advances_for_budget`: converts every on-account row reserved for
  a given budget into a plain `target_type='budget'` row — called by billing's
  `payment_bridge.sweep_budget_into_invoice` immediately before its existing FIFO sweep, so a
  reservation "applies only when its named target is actually billed" with no second, parallel
  FIFO mechanism. Tests: `tests/modules/billing/test_reserved_advance.py` (4 tests, confirmed
  to fail against the pre-fix code).

- fix(FIN-03, financial architecture program F4): `PaymentReadService.summaries_by_budgets` /
  `total_collected_for_budget` now net each underlying payment's own refunds (new shared
  `_refund_adjusted_allocation_total` helper — the same proportional "imputed minus its share of
  the payment's refunds" idiom `compute_paid_summary` (billing) already uses for invoices, applied
  here to a plain `PaymentAllocation` sum). Previously, a budget's "cobrado" stayed at the full
  original amount forever even after the underlying payment was partially or fully refunded —
  refund-**un**aware, not merely incomplete. `summaries_by_patients`'s `debt` also gained the same
  tax-inclusive fix as `LedgerService.get_patient_ledger` below (a separate bulk code path with
  the identical FIN-01 defect — comparing gross net-paid against net `PatientEarnedEntry.amount`
  manufactured a phantom debt reduction equal to the tax). Tests:
  `tests/test_refund_aware_summaries.py` (both confirmed to fail against the prior formulas).

- fix(FIN-01, financial architecture program F4): `LedgerService.get_patient_ledger`'s
  `patient_credit`/`clinic_receivable` now compare net payments against a new
  `total_earned_gross` (each earned entry's own frozen `vat_rate` applied, zeroed when the org's
  `taxation_enabled` flag is off) instead of the existing `total_earned` (kept as its own,
  separate net-of-tax "clinical production" figure — the four-number receivable model never
  conflates the two). Previously, a €100 net + €21 VAT treatment paid in full for €121 read as
  "€21 overpaid" (comparing €121 paid against €100 net earned) — a phantom credit, not a real
  one. `PatientLedger` gains the new `total_earned_gross` field (additive; `payments/tools.py`'s
  agent-facing allowlist already excludes both old and new ledger totals, so the off-books
  boundary is unaffected). Test:
  `tests/modules/payments/test_payment_create.py::test_patient_ledger_receivable_is_tax_inclusive`
  (confirmed to fail against the old formula, pass after the fix). Does not yet address FIN-15
  (manual invoice charges with no earned entry) — that needs billing-side visibility payments
  structurally cannot have (ADR 0010); tracked as its own follow-up in this same phase.

- feat(FIN-13, financial architecture program F3/§4): `PatientEarnedEntry` gains
  `reverses_entry_id` (self-referencing FK, migration `pay_0008_earned_entry_reversal.py`) and a
  new `on_treatment_reversed` handler for `odontogram.treatment.reversed` — inserts a
  compensating negative entry pointing at the original it negates. Both existing idempotency
  guards (`uq_earned_treatment_session`, `uq_earned_treatment_null_session`) are narrowed to
  `WHERE reverses_entry_id IS NULL` so a compensating entry (which deliberately shares its
  original's `treatment_id`/`source_session_id`) isn't rejected as a duplicate; a new
  `uq_earned_entry_reverses` caps it at exactly one compensating entry per original. See
  odontogram's CHANGELOG for the full chain. **Generalized same day**: the handler initially
  compensated only the direct-completion entry (`source_session_id IS NULL`) — found during
  review that a staged/plan-linked treatment's session-keyed entries were silently left
  uncompensated while the reversal still reported success. Now iterates every un-reversed
  original entry for the treatment, preserving each one's `source_session_id` on its compensating
  row. Regression: `tests/test_treatment_reversal.py::test_reverse_multi_session_staged_treatment_compensates_every_entry`
  (confirmed to fail against the narrow version first).

- feat(DIR-01, financial architecture program F3): `PatientEarnedEntry` gains `vat_rate`
  (`Numeric(5, 3)`, migration `pay_0007_earned_entry_vat_rate.py`) — the tax rate frozen at the
  moment the underlying treatment was priced, carried through both `odontogram.treatment.performed`
  and `treatment_plan.item_session_completed`'s event payloads (both now include `vat_rate`) and
  persisted by `_upsert_earned_entry`. No FK, same "no FK on purpose" convention this table's own
  `treatment_id`/`catalog_item_id` already use. `NULL` for any entry recorded before this column
  existed — an eventual invoice line falls back to 0%, the same convention a manual invoice line
  with no VAT info already uses.

- fix(FIN-16, financial architecture program F1): `on_treatment_performed` (the
  odontogram-direct-completion handler) re-booked the *full* treatment price on
  top of whatever `treatment_plan`'s per-session completion had already
  booked for the same treatment — a direct completion landing after 1+
  sessions were already done over-booked by the sum already earned (e.g. an
  €800 treatment with €200 already booked via one session booked €1000, not
  €800). Fixed by summing existing `PatientEarnedEntry` rows for the
  treatment and booking only the remainder. The module declares no lock of
  its own for this — concurrency safety comes from `treatment_plan`'s shared
  `PlannedTreatmentItem`/`Treatment` row locks (see that module's CHANGELOG).
  An earlier design added a payments-local advisory lock instead; manual
  race-ordering analysis showed it insufficient (it couldn't stop
  `treatment_plan`'s own session-status check-then-update from racing a
  direct completion), so it was replaced before landing, in favor of one
  single authoritative lock rather than two that could drift out of sync.
  See `tests/test_treatment_plan.py::test_fin16_*`.
- fix(test infra): `refundConfirmModal.test.ts`'s 4 pre-existing failures
  (`$setup.t is not a function`) resolved at root cause, not worked
  around — bisected against a from-scratch minimal reproduction to
  confirm: the test let the real `usePayments()` run because
  `mockNuxtImport` genuinely cannot intercept a module-layer-only
  composable; `usePayments()`'s 4 `useState()` calls, invoked from
  inside a component whose template has two sibling blocks in a named
  slot under `mountSuspended`'s Suspense boundary, corrupted the render
  context for everything after the first sibling. Confirmed not
  reachable in the real app (manual click-through, zero errors) — a
  test-environment-only interaction. Fixed by `vi.stubGlobal
  ('usePayments', ...)` instead (composables are plain globals in this
  runtime, unlike `mockNuxtImport`'s static import scan), with the stub
  still calling through to the mocked `api.post` so the test keeps
  exercising the real request shape rather than a hand-rolled stand-in.
- fix: UInput form-row consumers across this module now carry `class="w-full"`, closing the UInput width defect family (Stage A of the core-system-stabilization roadmap — same root cause as the already-fixed USelect/USelectMenu bug; see root `CLAUDE.md`'s "Form input/dropdown width convention" and master ledger §Q.41/§Q.46).

- fix(#779): aging-receivable buckets count days from the clinic's day, not the server's UTC day.

- fix(#723): the paginated list query now ends its `order_by` on the primary key. Rows that tied on the sort column (same date, name or timestamp) were cut from different orderings on each page, so some appeared twice and others on no page.

- fix: date-only fields (`YYYY-MM-DD`) are parsed as local midnight
  (`parseDateOnly`, host `utils/wallClock.ts`) instead of `new Date(s)`, which
  is UTC midnight and rendered every such date one day early in zones behind
  UTC — all of the Americas.
- fix: the patient ledger's row menu offered **View detail**, a link to
  `/payments/{id}` — a page no layer has, so it opened the 404 screen. The
  item and its `rowMenu.detail` key are gone; the trigger's aria-label is
  now `common.actions`, and a row whose role can neither reassign nor
  refund no longer shows an empty menu.
- docs: the `reports.categories` row in CLAUDE.md said the card renders on `/reports`; it has not since the dashboard moved to native drill-down chips (reports/CHANGELOG.md). Marked dormant, with the successor slot named. No code change — the chip itself is hardcoded by `reports` and still appears.

- feat(i18n): Hindi (`hi`) locale for the module's frontend layer.
- chore(#557): slot/settings permission gates now reference PERMISSIONS constants (no behavior change).

- feat(i18n): Telugu (`te`) locale for the module's frontend layer.
- fix(#522): the payments report mixed two date frames. `new Date("YYYY-MM-DD")`
  is UTC midnight per spec while `setDate` and `toLocaleDateString` read local
  fields, so the previous-period range and the trend chart's bucket labels
  could land a day out. Date-only strings now parse through one local
  `parseDateOnly`, days are counted with `setDate` rather than millisecond
  arithmetic (DST-safe), and output goes through `toISODate`.

- fix(#506): the payment modal separates *recording* a payment that already
  happened from *collecting* one now. The manual methods and the gateway rails
  sat in one flat row under one label, so nothing said that picking `upi`
  writes a record while picking a gateway starts a collection. The second
  group does not render when no gateway module is installed.

- feat(#270): `/payments` honors `?patient_id=` on mount (preselects
  the patient filter) so sibling modules can deep-link collection
  (orthodontics "Collect installment").
- fix(#470 review): `PaymentCreateModal`'s default/"today" date now
  reads `clinicToday()` (clinic-local calendar date) instead of the
  browser's UTC date — matches the same clinic-local booking the
  gateway confirmation path now uses for `payment_date`.
- feat(#232): sidebar entry grouped under the Financials header (`nav.section` "financials").
- fix(#365): the two post-merge follow-ups from #370 — two *concurrent* `record_payment` calls with one `idempotency_key` no longer 500 on the unique index (savepoint + `IntegrityError` → the loser adopts the winner's row), and the shared `CollectAmountModal` (budget / invoice collect flows) offers `upi` / `netbanking` behind the same IN gate; `useClinicCountry()` moved to the host so host and layer components share one gate.

- feat(#365): payment-gateway prerequisites — `upi` + `netbanking` methods (IN-gated chip in the create modal, labels in all 9 locales); four `payments.*` extension slots (`collect.actions`, `list.row.meta`, `ledger.row.meta`, `detail.sections`) rendering nothing by default; `idempotency_key` on `record_payment` / `POST /payments` / the agent tool with a per-clinic partial unique index (`pay_0005`). The IN gate also covers the list's method filter (`useClinicCountry`), and the refund modal always offers the source payment's method.

- feat(#263): `payments.create.methods` slot — a gateway module (e.g. `razorpay`) adds its own method chips to `PaymentCreateModal` and, on submit, receives the validated form in its own hand-off panel (`created`/`back` contract). The modal itself never learns about provider waiting/expiry states. `payments.list.row.meta` `ctx` now also carries `clinic` for provider country gating, and the desktop row renders it too (it used to exist only in the mobile card).

- fix(#126): ledger treatment names had a bare es → en fallback — items named only in other locales degraded to nothing; now resolved through the shared `app.core.i18n_names.catalog_name` chain with an any-non-empty catch-all.

- feat(#334): Hungarian (hu) locale for the module's frontend layer.

- feat(i18n): Arabic (ar) locale for the module's frontend layer.
- feat(i18n): the frontend layer's directional spacing, borders, text alignment and inset positioning now resolve against the document direction (physical→logical CSS utilities, Arabic RTL support).


- fix(#101): the module's frontend adopts the useApi error contract — 400/409/422 failures the UI used to swallow now toast the backend's message; calls whose surrounding code already presents the error pass `errorToast: false` (single toast), and hand-built error reads use the shared `errorMessage`/`errorDetail` helpers.

- fix(#101): /reports/payments gets the same failed-fetch error banner; an error state is no longer mistakable for an empty period.

- feat(#207): "Collect payment" shortcut in the post-appointment follow-up dialog — opens the shared payment modal for the visit's patient.
- feat(#131): German (de) locale for the module's frontend layer.
- feat(#144, #132): Polish (pl) and Italian (it) locales for the module's frontend layer.

- fix(#180): payments recorded before #178 on a budget-linked invoice
  were labeled `on_account` instead of `budget`, so the quote's
  "Budget payments" total missed them even though the invoice was
  correctly paid. `backend/scripts/backfill_on_account_budget_target.py`
  relabels the affected rows — run once with `--apply` after
  upgrading (dry-run by default, safe to re-run).

- fix(#179): `/payments` → New payment's patient field was a plain
  text input bound to `patient_id` (a UUID) with a "Search patient…"
  placeholder that didn't actually search — typing a name posted an
  invalid `patient_id` and the modal showed a generic error.
  `PaymentCreateModal` now uses `PatientVisualSelector`, same as New
  quote/New invoice/New appointment. Switching the selected patient
  also resets the "Apply to" destination back to on-account, so a
  budget chosen for a previous patient can't silently carry over.
- fix(#183): the earned-ledger handlers are transactional (ADR 0019). Revenue is booked in the same transaction as the treatment; a failed request no longer leaves an orphan `PatientEarnedEntry` (there is no FK to `treatments` to catch one).
- fix(#178): `payment.allocated` and `payment.refunded` are published
  transactionally (`db=db`, ADR 0019) so billing mirrors budget
  allocations onto invoices and recomputes status inside the same
  transaction. `record_payment(context=...)` echoes an opaque dict into
  the allocated payload; payload also carries `patient_id`/`actor_id`
  (`refunded_by` on refund). Frontend: "Destino" select
  (`AllocationTargetSelect`) replaces the raw budget UUID field in
  `PaymentCreateModal` and explains that on-account money is unlinked;
  ledger row menu gains "Asignar a presupuesto…" (`PaymentReallocateModal`
  over `/reallocate`). `reallocate_payment` no longer double-deletes
  allocation rows (delete-orphan warning).

- i18n: add Tamil locale (`ta.json`) with full UI coverage.

- fix(earned): repair + guard against double-booked treatments
  (`pay_0004`). Deletes NULL-session earned rows duplicating
  per-session rows (the multi-session double charge), dedupes replayed
  NULL rows, and adds partial unique index
  `uq_earned_treatment_null_session` — plain unique constraints treat
  NULLs as distinct, so the NULL path was never idempotent. The upsert
  now uses bare `ON CONFLICT DO NOTHING` to cover both keys.

- style(lint): first ESLint pass over this module's frontend layer —
  module layers were outside the linter's base path until now, so
  CI had never checked them. Mostly auto-fixed formatting; see the
  PR for the handful of manual fixes.

- i18n: add Portuguese locale (`pt.json`) with full UI coverage.

- i18n: add French locale (`fr.json`) with full UI coverage.

- fix(security): lock the payment row `FOR UPDATE` before the refund
  cap check (audit S3/C1, #97). Two concurrent refunds could both read
  `already_refunded` before either inserted, letting Σrefund exceed
  `payment.amount` and driving `net_paid` negative. The row lock
  serializes them so the cap holds.

- feat(agents): two new copilot tools — `record_payment` (WRITE, wraps
  `workflow.record_payment`, allocation-sum errors surfaced structurally)
  and `patient_payment_history` (READ, collection axis only: drops
  `total_earned`/`patient_credit`/`clinic_receivable` from the ledger).

- feat(agents): expose `tools.py` — `payments_summary`,
  `collections_by_method` (READ). Off-books: **collection-axis only**
  (gross collected/refunded; never receivable/credit/pending). Issue #81
  P0 batch.

- chore(migration ``pay_0003``): drop the ``ck_earned_amount_nonneg``
  check on ``patient_earned_entries``. Migration imports need to land
  Gesdén's ``Nota Económica`` credit-note rows (negative
  ``TtosMed.Importe``) so the patient ledger reconciles with the
  source's running total. Event-driven publishers still emit
  non-negative amounts in normal operation.
- feat(earned-per-session): ``PatientEarnedEntry`` gains
  ``source_session_id`` + ``description`` and is now keyed on
  ``(treatment_id, source_session_id)`` so multi-session treatments
  produce one row per session. Replaced the ``treatment_plan
  .treatment_completed`` subscription with
  ``treatment_plan.item_session_completed`` (handler
  ``on_session_completed``). Migration ``pay_0002`` adds the column,
  best-effort backfills ``source_session_id`` from
  ``planned_treatment_item_sessions`` when the module is installed, and
  swaps the unique index.
- feat(pending-charges): new ``GET /payments/patients/{id}/pending-charges``
  returns the FIFO-virtual list of earned entries not yet covered by
  net payments. ``PatientPaymentsPanel`` renders a "Pendiente de
  cobrar" card at the top of the patient ``Pagos`` tab so reception
  can collect when the patient leaves the box, with the amount
  pre-filled in ``PaymentCreateModal``.
- refactor(perms): migrate hardcoded ``can('payments.record.{write,refund,read}')`` strings in the payments list, ``PatientPaymentsPanel`` and ``BudgetPaymentsCard`` to ``PERMISSIONS.payments.*`` (new entries in the host permissions config).
- docs(user-manual): reescribir pantalla /payments e index del módulo (ES + EN).

### Changed (reports dashboard redesign, 2026-05-17)

- `/reports/payments` reescrito con calm-design: hero KPIs (cobrado
  neto + sparkline + delta vs periodo anterior, pendiente con mini
  bars por bucket de antigüedad), KPIs secundarios con sparkline,
  tendencia full-width (consume por primera vez
  `GET /reports/trends`), donut por método, top profesionales,
  aging detail y devoluciones por motivo. Toda interacción dispara
  drill-down a `/payments` (o `/patients` para aging) con el rango
  preservado por query string. Sin dependencias nuevas: viz
  resuelta con SVG en `frontend/app/components/charts/*`
  (`Sparkline`, `BarRow`, `DonutChart`, `TrendAreaChart`), genéricos
  y reusables por cualquier módulo. Mantiene el invariante
  off-books (sin cruces paid↔invoiced).
- `FilterDateRange` con presets reemplaza los `UInput type=date`
  crudos; `useCurrency` reemplaza el `Intl.NumberFormat` inline y
  el fallback hardcoded a `'EUR'`.
- i18n del módulo: nuevas keys bajo `payments.reports.*`
  (granularity, hero, trend, empty, drilldown, bucket, refresh,
  hints) en ES y EN.

### Added (lists redesign, 2026-05-14)

- `POST /api/v1/payments/summary/by-budgets` — bulk per-budget
  collected/pending/payment_status (cap 100 ids). Off-books safe.
- `POST /api/v1/payments/summary/by-patients` — bulk per-patient
  total_paid/debt/on_account (cap 100 ids). Off-books safe.
- `GET  /api/v1/payments/filters/budgets-by-status` — clinic-wide
  budget id set by payment status (cap 1000 ids, `truncated` flag).
- `GET  /api/v1/payments/filters/patients-with-debt` — clinic-wide
  patient id set with debt ≥ min_debt (cap 1000 ids).
- New slot fillers registered: `patients.list.row.financial`,
  `patients.list.filter`, `budget.list.row.payments`,
  `budget.list.filter`. Enables /patients debt column + "Con deuda"
  filter and /budgets payment-progress column + "Cobro" filter
  without violating module isolation.
- `GET /api/v1/payments` accepts new params: `has_refunds`,
  `has_unallocated`, `amount_min`, `amount_max`, `sort=field:dir`
  (whitelist: `payment_date`, `amount`, `created_at`).
- `/payments` UI rewritten on top of `DataListLayout` + `FilterBar`
  + `useListQuery`. Chips for method, date range with presets,
  paciente como autocomplete (sustituye al campo UUID).
- Initial module skeleton (issue #53).
- Models: `Payment`, `PaymentAllocation`, `Refund`, `PatientEarnedEntry`, `PaymentHistory`.
- Workflow: `record_payment`, `reallocate_payment`, `refund_payment`.
- Read services: `PaymentService`, `PaymentReadService`, `LedgerService`, `PaymentReportsService`.
- Endpoints under `/api/v1/payments/` covering CRUD, refunds, ledger, per-budget allocations, and reports (summary, by-method, by-professional, aging-receivables, refunds, trends).
- Events emitted: `payment.recorded`, `payment.allocated`, `payment.refunded`.
- Events consumed: `odontogram.treatment.performed`, `treatment_plan.treatment_completed` → upsert into `patient_earned_entries`.
- Migration `pay_0001_initial` on the `payments` branch (chains after `bud_0003`).
- `BudgetPaymentsCard` redesign compacto: resumen `Cobrado / Total` con barra de progreso, estado de pendiente en una línea, historial con icono de método + fecha relativa, único CTA "Cobrar" en el header (oculto cuando saldado). Mueve la tarjeta al top del sidebar del detalle de presupuesto (antes caía al fondo del grid).
- `AllocationResponse` ahora expone `method` (del pago padre) — aditivo, sin queries nuevas (ya estaba joinedloaded).
- `BudgetCollectModal` usa `useCurrency().format` en lugar de un `Intl.NumberFormat` inline; prop `currency` retirado (era vestigial).
- `PatientPaymentsPanel` registrado en el slot `patient.detail.administracion.payments` (host: módulo `patients`). Surfacing del ledger del paciente (banner deuda/crédito, KPIs `total_paid` / `clinic_receivable` / `on_account_balance`, sidebar con saldo a favor y último pago, timeline cronológico con menú overflow por pago para reembolsar) dentro del tab Administración de la ficha. Consume `GET /payments/patients/{id}/ledger` ya existente; sin endpoints nuevos.
- `RefundConfirmModal` — formulario corto (importe, método, motivo, nota) usado desde el menú overflow del timeline para `POST /payments/{id}/refunds`.
