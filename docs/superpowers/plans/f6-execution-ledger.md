# F6 Execution Ledger

Persistent record of F6 (treasury posting & reconciliation) autonomous execution, per the
2026-12-23 autonomous mandate. Updated as work proceeds so a new session can resume without
re-deriving anything below. The plan itself (task definitions, worked examples, DB constraints)
lives in `docs/superpowers/plans/2026-12-23-f6-treasury-financial-architecture.md` (Revision 3,
corrected) — this ledger tracks *execution state against that plan*, not the design itself.

## Status: IN PROGRESS — Tasks 0-13 complete, Task 14 next

## Approved scope (do not re-litigate; D1–D8 plus two decisions from the second review round)

- D1–D8 as approved 2026-12-23.
- Hybrid account routing, currency-specific accounts, append-only ledger, unsettled-first refund
  funding with override precedence, explicit settlement selection, settlement correction vs.
  processor reversal with full/partial fee waivers, bank-transfer **and** direct-debit staging
  (reusing one mechanism), expense correction/reversal/receipts, historical reconciliation with
  typed resolutions and an activation-cutoff log, existing RBAC (no new role), en/fr/ar, no
  external bank integration, QA-00..QA-16 + E2E-01..17, Playwright Test CLI (not MCP), isolated
  k6 (new, minimal, to be built per Phase I of the mandate — not previously existing), subagent-
  driven development with independent review at every task boundary.
- Two decisions the product owner explicitly made (not assumed): fee-reversibility depends on
  reversal type (correction vs. processor reversal, with full/partial waiver support); only
  `direct_debit` joins `bank_transfer`'s staging — `insurance`/`upi`/`netbanking`/`other` stay
  confirmed-immediately, `other`'s ambiguity stated explicitly rather than silently handled.

## Verified pre-existing facts (do not re-investigate)

- `Payment.amount`/`Refund.amount`/`PaymentAllocation.amount` already `Numeric(13,3)` (pay_0012).
  `PatientEarnedEntry.amount`, all of `billing`/`budget`'s money columns still `Numeric(10,2)`/
  `Numeric(12,2)` — tracked as **GitHub #390**, explicitly out of F6's own migration scope.
- Widening an *existing* `Numeric` column is a full table rewrite under `ACCESS EXCLUSIVE`
  (empirically confirmed via a real `ALTER COLUMN TYPE` against the test DB) — acceptable for
  young `treasury`/`expenses` tables, not attempted on production-scale tables in F6.
- Every existing advisory lock in this codebase uses `func.hashtextextended(key, 0)` — never
  Python `hash()`. `TreasuryEntry.idempotency_key` already has a real unique partial index
  (`tre_0003`) — the actual race-closer; `TreasuryIdempotencyConflictError` already exists
  (GitHub #193) and must be reused, not reinvented.
- `treasury`/`expenses` are both `auto_install=False` — genuinely optional. `depends` only gates
  direct cross-module imports/FKs and install-time transitive closure, never event subscription
  by itself (confirmed via `notifications`'s own precedent and the loader's actual code).
  `PAYMENT_RECORDED`'s payload already carries everything treasury's posting needs;
  `PAYMENT_REFUNDED` needed one field added (`currency` — Task 3 of the plan).
- All four live payment-creation paths (`payments/router.py`, `payments/tools.py`,
  `billing/router.py:1113`, `payment_gateways/service.py:347`) funnel through one choke-point,
  `workflow.record_payment` — the one place the bank_transfer/direct_debit staging guard needs
  to live. `migration_import`'s direct `Payment()` construction is a pre-existing, unrelated
  bypass (historical-data import, not a live collection path) — out of scope, its rows surface
  correctly in reconciliation instead.
- Postgres NULL-distinctness means a plain partial unique index lets multiple NULL-currency
  "default" accounts coexist silently — needs `postgresql_nulls_not_distinct=True` (precedent:
  `bil_0006`) plus a `CHECK (NOT is_default OR currency IS NOT NULL)`.
- No load-testing tool (k6/locust/artillery/gatling) exists anywhere in this repo or in
  `~/dev/dentisflow-qa` (confirmed scaffold, execution explicitly disabled, empty test dirs) —
  genuine gap, Phase I of the mandate authorizes building a minimal isolated k6 capability.
- Schemathesis is real and already wired in CI (`.github/workflows/api-contract.yml`, pinned
  `3.39.16`) — executable with zero new setup, currently report-only for pre-existing endpoints.
- Live branch protection on `main`: **none configured** (confirmed via `gh api
  repos/.../branches/main/protection` → 404 "Branch not protected") as of 2026-12-23 — re-check
  before the final CI/CD task, state may change.
- `media.storage.get_storage_backend()` is genuinely standalone (zero import of
  `media.models`/`Document`/`AttachmentService`, all of which are patient-bound) — the correct
  and only reuse target for receipts; `expenses.manifest["depends"]` gains `["media"]` for this
  alone.

## Corrected defects (do not reintroduce)

1. Settlement fee must never be posted via a direct `ExpenseService` call from treasury — it's
   event-driven both directions (`TREASURY_FEE_RECORDED`/`_ADJUSTED`/`_REVERSED`, payload-only).
2. Settlement reversal requires an explicit `reversal_type` (`correction`|`processor_reversal`);
   a correction only reverses the fee when `fee_was_incurred=False`; a processor reversal retains
   the fee by default with an optional full/partial `fee_waived_amount` override.
3. Three settlement posting legs need three distinct idempotency keys
   (`{key}:clearing_net`/`:clearing_fee`/`:bank_net`), not two.
4. `outstanding_clearing_balance` must never carry a separate "+ reversed settlements" term —
   one uniform signed `fund_consumptions` sum, full stop (the double-counting fix).
5. **Marking a leg "fully consumed by a reversal" is a positive `FundConsumption` (same sign as
   an ordinary draw-down), never negative** — a negative entry here would let repeated reversal
   requests increase apparent availability without bound instead of being rejected. Found and
   fixed during final pre-execution verification, 2026-12-23 — re-derive from first principles
   if this area is ever touched again, don't trust the English description alone.
6. Refund funding is a three-tier cascade (unsettled clearing → this payment's settled bank
   leg(s) → ordinary bank balance) specifically so a fee-created shortfall can never make a full
   patient refund arithmetically impossible.
7. `record_payment(..., pending_collection_id: UUID | None)` validates a *real, locked* staged
   row — never a bare boolean standing in for validation.
8. `ExpenseCorrection` stores a posting *reference* (a key `expenses` itself generated), never
   a claimed "actual account" — `expenses` structurally cannot know the account without
   violating the zero-`depends` architecture.
9. Receipt upload gets inline compensating `storage.delete()` on a post-upload DB failure — the
   smallest correct fix, not a new subsystem; failure to clean up is logged, not swallowed.
10. `ReconciliationResolution`/`TreasuryModuleActivation` are real, constrained tables, not a
    documented concept — `marked_already_settled` creates zero `TreasuryEntry` rows by
    construction.

## Task progress (against Revision 3's Task 0–51)

| Task | Status | Evidence / notes |
|---|---|---|
| 0 | **COMPLETE** | #390 re-verified accurate; confirmed via direct read of the plan file that no F6 task touches `PatientEarnedEntry`/`InvoiceItem`/`BudgetItem`; confirmatory comment posted to #390. No commits (verification-only). |
| 1 (QA-00) | **COMPLETE** | Baseline report: 273/275 backend tests passed; Schemathesis (3.39.16, CI-wired); Playwright (chromium, dev+prod flows); branch protection: none configured; traceability matrix skeleton built. See `.superpowers/sdd/2026-12-23-f6-treasury-financial-architecture/task-1-report.md` |
| 2 | **COMPLETE** | 6 EventType constants added (815902d), 1 fix round for a container-mount path-corruption regression in the generated catalogs (9bb8002) — review clean after fix. |
| 3 | **COMPLETE** | `currency` added to `PAYMENT_REFUNDED` payload + `payment_returned` reason code, with schema/frontend-type/i18n kept in sync (f7a8fa4); module CLAUDE.md/CHANGELOG doc-sync fix (14c6398). Real regression test (cross-currency clinic, live HTTP + event payload assertion). Review approved. |
| 4 | **COMPLETE** | tre_0006: TreasuryEntry.status/source_type/source_id/origin_payment_id + Numeric(13,3) widening (20d57d9); CHANGELOG/CLAUDE.md doc fix (03e8ce8). Real alembic-roundtrip tests, upgrade/downgrade symmetry confirmed. Review approved. |
| 5 | **COMPLETE** | tre_0007: TreasuryAccount.currency/is_default/card_clearing kind, NULLS NOT DISTINCT partial unique index + CHECK (fbc9efd); added the missing reachable-collision test (b8fd99c). Review approved. |
| 6 | **COMPLETE** | tre_0008: CardSettlement + the general fund_consumptions ledger + fn_check_fund_consumption_bounds() trigger (ecd701c); added a real two-connection race test proving the FOR NO KEY UPDATE lock actually serializes (bcb7aec). Review approved, 8 minors deferred to final review. This is the structural mechanism every later settlement/refund task builds on. |
| 7 | **COMPLETE** | tre_0009: cross-currency transfer fields on TreasuryEntry (fx_rate/counter_amount/counter_currency) (fd5bed0d). Verified directly. |
| 8 | RETIRED | Merged into Task 6 (tre_0008) — see plan-reconciliation note above. No tre_0010 migration needed. |
| 9 | **COMPLETE** | AccountRoutingService: METHOD_TO_KIND, resolve_account (override/auto-route), _create_default_account with real two-connection lock proof (cbe87f7c). Review approved. |
| 10 | **COMPLETE** | treasury.confirm/treasury.reverse permissions, frontend config, permissions.md (23b6e1bb); doc wording fix (e5bb0668). Review approved. |
| 11 | **COMPLETE** | GET /accounts/eligible, PATCH /accounts/{id}/set-default (atomic, locked), card_clearing deactivation guard (interim formula, flagged for Task 14) (2cb55b50); permissions.md fix (5c0ad0ad). Review approved. |
| 12 | **COMPLETE** | TreasuryPostingService.post_payment_recorded — payload-only, idempotent via existing unique index, raise-not-swallow (e8b497fe, includes unplanned migration tre_0010 adding `payment_in` to the kind CHECK). Review approved. |
| 13 | **COMPLETE** | Refund funding (`post_payment_refunded`, `tre_0011` adding `payment_out`) — three-tier cascade (unsettled clearing → this payment's settled bank leg(s) FIFO → ordinary bank balance), `explicit_funding` override, single `FOR UPDATE ... ORDER BY id` lock across tier 1+2, whole-unit idempotency (acf26b27). **Fix round 1** (controller-found Critical bug, not the reviewer's): tier 1's original `status='pending'` filter excluded every non-card method, misrouting a cash/insurance/upi/netbanking/other refund to the generic bank account instead of its own origin account; fixing it surfaced a second issue the implementer found independently — a confirmed/non-settlement entry is correctly REJECTED by the Task 6 trigger, closed via new `_is_consumable_fund` mirroring the trigger's own rule exactly (55ed6f18). **Review round 1** (opus, highest-risk task): Approved, 0 Critical, `_is_consumable_fund` independently re-verified against the real trigger SQL; 2 Important findings (explicit-funding path had no lock, could double-fund concurrently with a cascade delivery; zero-tier-1-candidates silently fell through to tier 3 with no signal). **Fix round 2**: advisory lock keyed `(clinic_id, refund_id)` ahead of both resolution paths; warning (never raise) on the zero-candidate anomaly (589b850a + docs 47fda9f8). **Review round 2** (scoped, sonnet): Approved, both fixes independently re-run live, 136/136 full module suite. 8 minors deferred to final whole-branch triage (see `.superpowers/sdd/.../progress.md` for the full list). |
| 14–51 | not started | |

## Pre-existing defect found and fixed outside the numbered task list

- **Fixed in full, three commits.** The hardcoded-2-decimal bug turned out to span three layers, each fixed and reviewed in turn:
  1. `5b7cec37` — `TreasuryService.create_account`'s `opening_balance` quantize.
  2. `8017700f` — `TreasuryService.transfer`/`.correct`'s amount quantize (4 call sites), using shared helpers so the idempotency-replay comparison and the stored value can never drift apart.
  3. `dbafde7f` — the Pydantic schemas themselves (`AccountCreate`/`TransferRequest`/`CorrectionRequest`) still hardcoded `max_digits=12, decimal_places=2`, making the first two fixes unreachable from real HTTP traffic. Widened to `max_digits=13, decimal_places=3` with the `le` bound raised to match; the schema stays deliberately currency-unaware (no account loaded at validation time) — the service layer still does the real per-currency rounding. Proven end-to-end via real HTTP tests (3-decimal KWD accepted and preserved, equivalent USD accepted and correctly rounded to cents).
  All three reviewed and approved. `update_account` was checked separately and never had this bug (no rounding logic at all). `AccountCreate` has no `currency` field at all — pre-existing, documented, out of scope.

## Remaining genuinely open items (interrupt-worthy only)

- None identified yet at this point in execution. (k6: authorized to build minimal isolated
  capability per Phase I, not an open question — proceeding without further check-in.)

## Next action

Tasks 0-13 complete (Task 13, refund funding, was the highest-risk task in the program — now fully
closed after 2 fix rounds and 2 review rounds). Proceed to Task 14: wire `post_payment_recorded`/
`post_payment_refunded` (both already built and directly tested, `posting.py`) to the real
`payment.recorded`/`payment.refunded` event-bus subscriptions — today nothing calls either from a
real payment event. Task 14 must also account for the two residual notes flagged during Task 13's
review: (1) the module CLAUDE.md's own forward-looking note that `_is_consumable_fund`'s safety
argument depends on `treasury_entries` staying append-only — don't introduce a status mutation
without re-deriving the consumption-bounds argument; (2) tier-2's FIFO ordering assumes a
settlement's `at` is set to the real settlement time — Task 15 (settlement confirmation) must honor
that. Check the plan file's own Task 14 brief text before dispatching.
