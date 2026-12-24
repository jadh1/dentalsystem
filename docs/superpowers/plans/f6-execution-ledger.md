# F6 Execution Ledger

Persistent record of F6 (treasury posting & reconciliation) autonomous execution, per the
2026-12-23 autonomous mandate. Updated as work proceeds so a new session can resume without
re-deriving anything below. The plan itself (task definitions, worked examples, DB constraints)
lives in `docs/superpowers/plans/2026-12-23-f6-treasury-financial-architecture.md` (Revision 3,
corrected) — this ledger tracks *execution state against that plan*, not the design itself.

## Status: IN PROGRESS — Tasks 0-30 complete, Task 31 next (frontend begins)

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
| 14 | **COMPLETE** | New `treasury/events.py` (free-function pattern, matching `recalls/events.py`) wires `post_payment_recorded`/`post_payment_refunded` to `payment.recorded`/`payment.refunded`, both transactional, raise-not-swallow; `TreasuryModule.get_event_handlers()` registers both, deliberately excludes expense/fee events (no publisher until Task 23) (e1427c23 prereq fix + 9d9438cd wiring + 9ed75618 docs). **Controller-found prerequisite gap** (reading `core/events/bus.py` directly before dispatch, not in the plan): `payments/workflow.py`'s `PAYMENT_RECORDED` publish call had no `db=db` at all — registering treasury's transactional handler against it would have raised `RuntimeError` for every payment recorded in production. Fixed additively. **Review round 1**: Needs fixes — one Critical finding, independently confirmed by the controller before dispatching the fix: `notifications.on_payment_recorded` (the event's other, pre-existing subscriber, registered before treasury) committed its "payment received" notification on its own independent session — a treasury posting failure afterward rolled back the whole payment but left that notification durably committed, a real false-confirmation defect (the second instance of a previously-fixed bug class, GitHub #29/DF-28 "B34-TX"). **Fix round**: converted the handler to the established `begin_nested()`-on-shared-session shape (b76550b8); a small controller doc fix for one self-flagged leftover (8f692044). **Review round 2**: Approved — the fix verified empirically (reviewer reverted it, watched the new regression test fail for the exact claimed reason, restored it, confirmed green). One Minor (citation numbers disagreed across two commits) fixed directly by the controller post-review (1aa91b09), unifying every doc citation to the real, verified line spans. |
| 15 | **COMPLETE** | New `treasury/settlement.py` (`SettlementService.confirm_settlement`) — 3-leg accounting model derived from `CardSettlement`'s own conservation CHECK (`clearing_net`/`clearing_fee` outflows from card_clearing summing to `gross_amount`, one `bank_net` inflow to bank carrying the `source_type`/`status`/`origin_payment_id` Task 13's tier 2 depends on); new `tre_0012` migration (`settlement_out`/`settlement_in` kinds); CardSettlement-level idempotency + 3 derived leg keys; `TREASURY_FEE_RECORDED` payload-only, zero `expenses` import (beb7ba01). Proven against the real tier-2 consumer, not just in isolation: a genuine `posting.post_payment_refunded` call after a real settlement correctly draws from the new `bank_net` leg (single-payment case) and correctly falls through to tier 1 + tier 3 without touching the NULL `bank_net` leg (batch case, two different payments). **Review round 1**: Needs fixes — 2 real, live-reproduced findings exactly matching what the review brief asked to check: Critical, no validation that a selected source entry's own account matches the declared `card_clearing_account_id` (reproduced: an unbacked -50.000 balance on the wrong account, zero error); Important, a duplicate `source_entry_id` in one selections list crashed with an unhandled `NoResultFound` instead of a clean `ValueError` (the `consumptions` list used raw `selections` instead of the already-deduplicated `allocated` dict, colliding on `uq_fund_consumptions_source_consumer`). **Fix round**: account-membership check + kind checks + dedup fix, each with a test independently querying DB state rather than just catching the exception (97718c6d). **Review round 2**: Approved — all three fixes independently re-verified live, including re-running the full 20-test file. |
| 16 | **COMPLETE** | `bank_transfer`/`direct_debit` can no longer be recorded directly — new `StagedCollection` model + `claim`/`cancel` (`payments/staged_collection.py`), `record_payment(..., pending_collection_id=None)` as the chokepoint: 4-field validation (clinic_id, patient_id, amount, currency, each with its own error), atomic confirm-flip inside the same transaction as the `Payment` insert, a stray id rejected for any non-staged method. New `payments/exceptions.py` resolving a real import-cycle. 6 required tests including a genuine 3-session atomicity/rollback proof and a real 2-connection concurrency proof (b5ced37e). One interrupted dispatch mid-task (an agent's own API session-usage limit, not a defect) and one process incident (an unintentional parallel-agent overlap, resolved without harm — both converged on identical work, independently re-verified) — both recorded in the SDD ledger for process learning. **Review**: Approved, 0 Critical, 0 Important — every spec element and both highest-risk tests independently re-verified live. 2 Minors deferred (pre-existing-pattern inheritances, not new gaps). |
| 17 | **COMPLETE** | Verification-only, zero new production code: a `direct_debit` payment that later "returns" (bank bounce) is reversible via the existing `refund_payment` with `reason_code="payment_returned"` (added Task 3), with zero direct-debit-specific branching anywhere — confirmed by two genuinely discriminating end-to-end tests (full refund + partial/cap-enforcement), each with a same-amount cash payment+refund built alongside as a concrete control and explicit tier-1-not-tier-3 treasury-account verification (7d9b4836). Verified directly by controller (small, low-risk, no separate reviewer dispatch). |
| 18 | **COMPLETE** | `SettlementService.reverse_settlement` — type-distinguished (`correction`/`processor_reversal`), fee-reversibility table, positive `FundConsumption` sign (independently hand-traced against two concrete scenarios and confirmed correct), the double-counting fix (`outstanding_clearing_balance` formalized with zero special-case term), new `tre_0013` migration (`reversal_out`/`reversal_in` kinds, correctly added to `_SIGN`). 12 tests including a direct proof the persisted sign is positive and a direct numeric proof the double-counting defect can't recur (deba1c17). **Verified entirely directly by the controller — no reviewer agent dispatched**, per the new one-task-at-a-time-no-agents instruction: full code read, independent hand-trace of the signed equation against real numbers, and an independent full test-suite re-run (174/174, matching the implementer's claim exactly). |
| 19 | **COMPLETE** | Settlement API — `POST /settlements` (`treasury.confirm`), `POST /settlements/{id}/reverse` (`treasury.reverse`), `GET /settlements` (`treasury.read`); thin wrappers over Tasks 15/18, new `SettlementService.list_settlements`. Added `except ValueError` → 422 and `SettlementFullyConsumedError` → 409 mappings (no global `ValueError` handler exists — confirmed by reading `app/main.py` directly; an uncaught one would have been a raw 500). Fixed a second stale-doc gap in `docs/technical/treasury/permissions.md` (a Task-10-era guessed endpoint path that turned out wrong once Task 19 actually built it). 8 new HTTP tests (0b11b017). **Implemented, tested, and verified entirely directly by the controller — the first F6 task with no agent dispatch at all**, per the explicit no-more-agents instruction. Full regression: 177 passed (169+8), 5 deselected, zero regressions; ruff clean. |
| 20 | **COMPLETE** | Structural regression guard — new `test_settlement_no_expenses_import.py`, AST-parses `settlement.py`/`posting.py` for any `app.modules.expenses` import, passed clean on the first run (no production code changed, Tasks 15/18's zero-cross-module-call property already held). Found and fixed two real catalog-drift gaps while documenting (`treasury.fee_reversed` missing as a detected publisher — confirmed by running the real `generate_catalogs.py` via `uv run` from the host, discovering a genuine scanner limitation: a ternary picking between two `EventType` constants in one `publish()` call makes the second one permanently invisible to the grep-based scanner). Full regression: 179 passed (177+2), zero regressions. **Implemented entirely directly by the controller — no agent dispatch.** Commit `f3fb61ec` on `main`. |
|  | **Process incident (fully resolved, zero data loss)** | This commit was first made while a different concurrent session's `git checkout` on this shared working tree had silently switched the branch to `feat/patient-arrival-v1-checkin-notify` (between Task 19 and Task 20) — caught immediately by reading `git commit`'s own echoed branch name, fixed via `git cherry-pick` onto `main` (confirmed byte-identical by diffing each commit against its own parent) plus `git branch -f` to restore the other session's branch pointer without ever checking it out. **Lesson, now standing practice**: check `git branch --show-current` immediately before every commit in this shared sandbox. |
| 21 | **COMPLETE** | `Expense` gains `currency`/`method`/`payment_status`/`source_ref` (`exp_0005`), new `ExpenseCorrection` audit table (`exp_0006`), `amount` widened to `Numeric(13,3)`. Found and fixed two real gaps in the same pass: `ExpenseCreate`/`ExpenseUpdate`'s own `amount` field was still bounded at the old precision (the exact DB-widened-but-schema-unreachable gap this program already hit twice on treasury); `ExpensesModule.get_models()` omitted `ExpenseCorrection` (load-bearing here since `expenses` is `removable=True`). 9 new tests including a real end-to-end precision round-trip and 3 schema-only `ExpenseCorrection` tests. Full regression: 29 passed + 1 `alembic_roundtrip` passed (real migrations verified against real Postgres), zero regressions. **Implemented entirely directly by the controller — no agent dispatch.** Commit `1b0d447e` on `main`. |
|  | **Process incident #2 (fully resolved, zero data loss)** | The branch switched out from under this session a second time, mid-task, to a different concurrent session's own feature branch (`feat/staff-push-notification-infra`) — caught this time by the now-standing practice of checking `git branch --show-current` before every commit, confirmed all uncommitted work survived untouched, switched back to `main` before committing anything. Confirms this is a recurring hazard in this shared sandbox, not a one-off — the check-before-commit practice is necessary and has now caught it cleanly twice. |
| 22 | **COMPLETE** | `create_expense`/`mark_paid` publish `EXPENSE_RECORDED`; `delete_expense`/`paid_to_unpaid` publish `EXPENSE_REVERSED` (one reversal mechanism reused both ways, not two). New `correct_expense` (`POST /expenses/{id}/corrections`) reuses treasury's plain-update-vs-audited-correction split (plain `PATCH`/`update_expense` kept as ordinary edit — resolved directly, the plan left it open); idempotent via `ExpenseCorrection.idempotency_key`'s UNIQUE constraint through `begin_nested()`/`IntegrityError` recovery. New `SystemGeneratedExpenseError` (409) guards every lifecycle mutator against a `source_ref`-tagged row. **Real defect found and fixed during testing** (not in the brief): `EXPENSE_RECORDED`'s `amount` was read pre-DB-round-trip, serializing `"1200.00"` vs. `EXPENSE_REVERSED`'s post-lock `"1200.000"` (`Numeric(13,3)`'s true scale) for the same logical row — a genuine cross-event inconsistency, caught by a real test failure, fixed with an explicit `db.refresh()` before the publish. All 4 brief-named tests present (29 new total: 20 in `test_expenses.py` + 9 in new `test_expense_corrections.py`). Full module regression: 50 passed, 1 deselected, zero failures. Structural guards (`test_module_isolation`/`test_module_fk_isolation`/`test_manifest_validator`/`test_tenant_scope_convention`): 12 passed. `docs/events-catalog.md`/`modules-catalog.md` regenerated and diff-reviewed; `docs/technical/expenses/events.md` (previously stale — claimed zero events) and `CLAUDE.md`/`CHANGELOG.md` updated. **Implemented, tested, and verified entirely directly by the controller — no agent dispatch.** Commit `28f9e438` on `main`. |
| 23 | **COMPLETE** | Bidirectional event wiring. treasury subscribes to `EXPENSE_RECORDED`/`_CORRECTED`/`_REVERSED` (new `post_expense_recorded`/`_corrected`/`_reversed` in `posting.py`, new `EXPENSE_METHOD_TO_KIND` routing table, new `expense_out`/`expense_in` kinds via migration `tre_0014`) — a correction changing currency/method reverses the original account and reposts into the new one. `expenses` subscribes to `TREASURY_FEE_RECORDED`/`_ADJUSTED`/`_REVERSED` (new internal, non-public `record_fee_expense`/`reduce_fee_expense` in `service.py`, deliberately bypassing `SystemGeneratedExpenseError` and never re-publishing `EXPENSE_RECORDED` to avoid double-posting the fee treasury already ledgers via `confirm_settlement`'s `clearing_fee` leg). Required widening `EXPENSE_CORRECTED`'s payload (previously too thin for treasury's reversal) and `EXPENSE_REVERSED` with `method`. **Real defect found and fixed during testing**: `correct_expense`'s own `EXPENSE_CORRECTED` publish had the identical amount-precision-formatting gap Task 22 already fixed in `create_expense` — fixed with the same `db.refresh()`-before-publish pattern. 19 new tests across 3 files, including both plan-named required tests and a symmetric AST-based structural guard (expenses never imports `treasury.models`) mirroring treasury's own Task 20 guard. Full regression: 247 passed (treasury+expenses, fast) + 6 passed (`alembic_roundtrip`, confirming `tre_0014`), zero regressions. Structural guards: 12 passed. **Implemented, tested, and verified entirely directly by the controller — no agent dispatch.** Commit `3a71466b` on `main`. |
| 24 | **COMPLETE** | New `ExpenseReceipt` table (migration `exp_0007`): `clinic_id`, `expense_id` (FK `expenses.id`, CASCADE), `original_filename`, `storage_path` (globally unique), `mime_type`, `file_size`, `uploaded_by` (FK `users.id`, NOT NULL). `expenses.manifest.depends` gains `media` — resolved directly against real code (`media/models.py`, `media/storage/base.py`, `clinical_notes`' established attachment-registry precedent) rather than the unrecoverable "Revision 2" text: a bespoke table was chosen over the generic polymorphic `media.Document`/`MediaAttachment`/`AttachmentService` registry because `Document.patient_id` is a mandatory FK and a receipt has no patient at all. No FK into any `media` table — schema-only, write side is Task 25. 3 new schema-only tests. `test_uninstall_roundtrip.py` updated for seven revisions/three tables. Full regression: 61 passed (expenses) + 1 passed (`alembic_roundtrip`). Structural guards re-run after the `depends` change: 12 passed. **Implemented, tested, and verified entirely directly by the controller — no agent dispatch.** Commit `faf5cc34` on `main`. |
| 25 | **COMPLETE** | New `ExpenseReceiptService.upload` (`receipts.py`) — size check, real magic-byte content sniff (PDF/JPEG/PNG, deliberately not `media.validation.validate_mime_type`'s header-trust check), pre-storage-write 404 via `get_expense`, `storage.store()` via `media`'s pluggable backend, DB insert, inline compensating `storage.delete()` on insert failure. **Real bug found and fixed via a genuine test failure**: the compensating-cleanup `except` block didn't `db.expunge()` the never-flushed object before re-raising — SQLAlchemy's autoflush-before-query mechanism bypasses `AsyncSession.flush()` entirely (operates on the sync session directly), so the pending row could be silently resurrected by a later, unrelated query despite the upload having failed; caught by the required test itself failing on its own final assertion before the fix. 7 new tests, including both plan-named required tests; storage faked in-memory via the same convention `imaging_viewer`'s own tests already established for this seam. Full regression: 68 passed, zero regressions. Structural guards: 12 passed. **Implemented, tested, and verified entirely directly by the controller — no agent dispatch.** Commit `b086a412` on `main`. |
| 26 | **COMPLETE** | Receipt API: `POST`/`GET /expenses/{id}/receipts`, `GET .../download`, wired to Task 25's service; new `ExpenseReceiptResponse` schema; `ReceiptTooLargeError`/`UnrecognizedReceiptContentError` map to 422 (this module's own existing oversize-upload convention, not `media`'s separate 400). **Real bug found and fixed while writing the HTTP tests**: both `from app.modules.expenses import router as x` and the dotted `import ... as x` form resolve `x` to the `APIRouter` instance, not the `router.py` module (this module's own `__init__.py` rebinds the package's `router` attribute) — fixed via `importlib.import_module`, confirmed live before assuming the dotted form would differ. 4 new HTTP-level tests. Full regression: 72 passed, zero regressions. Structural guards: 12 passed. Catalogs regenerated, confirmed zero diff. **Implemented, tested, and verified entirely directly by the controller — no agent dispatch.** Commit `5602bdc2` on `main`. |
| 27 | **COMPLETE** | Cross-currency transfers. `TreasuryService.transfer` gains `fx_rate` (required iff currencies differ, rejected otherwise); `amount` leaves `from_account` in its own currency, `to_account` receives `amount*fx_rate` quantized to its own minor unit (the two legs can now genuinely differ, unlike every same-currency case before). Each leg's own `fx_rate`/`counter_amount`/`counter_currency` record the other leg's data (`tre_0009`'s schema, Task 7 — schema-only until now). **Found and fixed a real pre-existing gap**: `EntryResponse` never serialized these columns at all since `tre_0009` landed. **Found and fixed a regression the change itself would cause, caught before running anything**: the pre-existing mismatched-currency test asserted the now-obsolete "leave unconverted, don't crash" behavior — rewritten to assert the new 422. New tests: a worked example (100 USD → 9,000,000 LBP @ 90,000), same-currency-with-`fx_rate` rejection, 2 HTTP tests. Full regression: 193 passed + 5 `alembic_roundtrip` passed, zero regressions in any pre-existing transfer test. Structural guards: 12 passed. **Implemented, tested, and verified entirely directly by the controller — no agent dispatch.** Commit `fd7d0d0a` on `main`. |
| 28 | **COMPLETE** | Reconciliation evidence-gathering. `ReconciliationService.plan_activation` reports currency-mismatch evidence (real historical `Payment` rows, not just rate-history existence), manual entries (`source_type IS NULL`), and gap-scoped unposted payments/refunds — the same shape found after the clinic's current activation period is reported as a `defect` instead. New `TreasuryModuleActivation` table (`tre_0015`), written by new `install()`/`uninstall()` lifecycle hooks. New `ReconciliationResolution` table (`resolve`/`apply_safe_backfill` land in Task 29). **Real architectural decision, made directly and documented**: `treasury.manifest.depends` gains `payments` (judged safe — `removable=False`/`auto_install=True`, formalizes an existing reality); `expenses` deliberately NOT added (genuinely optional) — `unposted_expenses` is a documented, surfaced gap, not silently guessed past. **Found and fixed a real structural-guard finding**: `uninstall()`'s global query needed the same `ALLOWLIST` exemption other modules' uninstall hooks already use. 9 new tests, including both plan-named required tests and one driving the real install/uninstall hooks end to end. Full regression: 294 passed (treasury+payments) + 5 `alembic_roundtrip` passed (re-verified after correcting the uninstall-roundtrip test's own table set), zero regressions. Structural guards: 12 passed. **Implemented, tested, and verified entirely directly by the controller — no agent dispatch.** Commit `a9797191` on `main`. |
| 29 | **COMPLETE** | `resolve`/`apply_safe_backfill`, extending Task 28's `reconciliation.py`. `resolve` validates against the real CHECK-constrained enums, idempotent via the real UNIQUE constraint (a mismatch raises new `ReconciliationConflictError`, 409). `apply_safe_backfill` never posts a `TreasuryEntry` — auto-resolves gap-scoped items as `marked_already_settled` only when `currency_mismatch_evidence` is `False`, does nothing otherwise. New `GET`/`POST /reconciliation/{plan,apply,resolve}`. 7 new tests, both plan-named required tests. Full regression: 209 passed + 5 `alembic_roundtrip` passed, zero regressions. Structural guards: 12 passed. **Implemented, tested, and verified entirely directly by the controller — no agent dispatch.** Commit `fd12d6b9` on `main`. |
| 30 | **COMPLETE** | Currency-literal regression guard — new `tests/test_f6_currency_literal_regression_guard.py`, AST-scanning `treasury`/`expenses` (not a repo-wide sweep — a codebase-wide grep for hardcoded `Decimal("0.01")` found 40+ pre-existing, unrelated hits elsewhere that would need their own allowlist) for a hardcoded `"EUR"` literal or a hardcoded `Decimal("0.01")`/`Decimal(".01")`. Zero allowlist entries needed. **Verified genuinely discriminating before trusting it green**: injected both violation classes into a scratch fake module inside the running container, confirmed the real detection function catches both with correct attribution, then confirmed the real `treasury`/`expenses` trees are clean. Full guard suite: 14 passed. **Implemented, tested, and verified entirely directly by the controller — no agent dispatch.** Commit `f0d9b70b` on `main`. |
| 31–51 | not started | |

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

**Tasks 26, 27, 28: all COMPLETE** (commits `5602bdc2`, `fd7d0d0a`, `a9797191` on `main`,
implemented and verified entirely directly, no agent dispatch — see each task's own row in the
table above and its own commit's evidence block for full detail). In short: Task 26 built the
Receipt API; Task 27 built real cross-currency treasury transfers (`fx_rate`, found and fixed a
pre-existing un-serialized-field gap and a now-obsolete test along the way); Task 28 built
`ReconciliationService.plan_activation` plus the `TreasuryModuleActivation`/
`ReconciliationResolution` tables and install/uninstall lifecycle hooks, and made the real,
documented architectural call to widen `treasury.manifest.depends` to `["payments"]` (not
`expenses` — a deliberately surfaced, not silently decided, scope boundary).

Proceed to Task 29: `apply_safe_backfill` + `resolve`, extending `treasury/reconciliation.py`
(same file Task 28 built), plus `router.py`/`schemas.py`. `resolve(db, clinic_id, item_type,
item_id, resolution_type, reason, idempotency_key, approved_by) -> ReconciliationResolution` is
already fully designed from Task 28's own work (the exact signature was drafted and then
deliberately held back out of Task 28's commit to keep that task scoped to `plan_activation` and
the schema/lifecycle) — re-add it to `reconciliation.py` basically as already drafted: validates
`item_type`/`resolution_type` against the real CHECK-constrained enums
(`RESOLUTION_ITEM_TYPES`/`RESOLUTION_TYPES`, already defined at module level in
`reconciliation.py`), idempotent via the real UNIQUE constraint on `idempotency_key`. For
`apply_safe_backfill` (no recoverable spec beyond "high-confidence only, idempotent, never
creates a `TreasuryEntry`"), the most defensible direct interpretation: for each gap-scoped
`unposted_payment`/`unposted_refund` from a fresh `plan_activation` call, when
`currency_mismatch_evidence` is `False` (no real currency complexity for this clinic — the
"high confidence" signal `plan_activation` itself already computes), auto-create a
`marked_already_settled` `ReconciliationResolution` with a deterministic idempotency key (e.g.
`f"safe-backfill:{item_type}:{item_id}"`) unless one already exists for that item; when
`currency_mismatch_evidence` is `True`, do nothing — too ambiguous to auto-resolve. Never posts a
`TreasuryEntry` either way. `POST /treasury/reconciliation/{plan,apply,resolve}`
(`treasury.read`/`treasury.confirm`/`treasury.confirm` respectively — note `plan` is a read-only
report but the brief names it `treasury.read`, consistent with every other read-only GET in this
module). Required tests (don't skip):
`test_resolve_rejects_an_invalid_resolution_type_at_the_schema_layer`,
`test_marked_already_settled_creates_zero_treasury_entries` (a direct row-count assertion, not
an indirect proof).

**Before touching anything else in this shared sandbox**: run `git branch --show-current` and
confirm it says `main` — this has now happened **twice** (Task 20's commit landing on
`feat/patient-arrival-v1-checkin-notify`; mid-Task-21, the branch silently switching again to
`feat/staff-push-notification-infra`, caught before committing this time). Check the branch
explicitly before every commit, and ideally again before any extended block of file edits — this
is a demonstrated, recurring hazard in this shared sandbox, not a one-off.

**Process rule, effective 2026-12-24 (explicit user instruction, superseding the one below it)**:
**no more agent dispatches at all.** Every task from Task 19 onward is implemented, verified, and
documented directly by the controller in this same session — read the code, write the code, run
the real tests directly (`docker compose exec backend python -m pytest ...`), verify by hand-
tracing the numbers, update the ledger. No `Agent` tool calls for implementation or review. Task
18 was the last task that went through a dispatched implementer (its review, however, was already
done directly by the controller per this same new rule — see that task's own ledger entry for the
full direct-verification method, which is now the template for every task that follows: read the
real code in full, hand-trace the signed arithmetic against concrete numbers before trusting a
docstring's claim about it, run the actual test suite and cross-check the count, don't accept a
claim without checking it against the file it's about).

**Pattern established across Tasks 13-18, still worth repeating even without dispatches**: read
the actual framework/precedent code directly before touching anything (not just the plan's prose)
— this caught a real prerequisite gap in Task 14 (`db=db` missing on `PAYMENT_RECORDED`), a real
production defect in Task 14's own work (the B34-TX-class notification-rollback bug), 2 real
edge-case gaps in Task 15's first pass, and was the exact method that confirmed Task 18's sign-
critical equation was correct by hand-tracing two concrete scenarios against the committed tests'
own asserted numbers rather than trusting the docstring's prose alone.
