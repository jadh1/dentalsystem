# F6 — Treasury Posting & Reconciliation Implementation Plan (Revision 3)

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Connect `payments`/`expenses` to `treasury` with automatic, currency-aware, idempotent posting; a selection-based card-clearing settlement workflow with a type-distinguished correction/reversal path; a generalized staged-collection mechanism covering both bank transfers and direct debits; expense corrections/reversals and receipt attachments; and the historical-reconciliation tooling needed before any clinic turns treasury on after already having payment history.

**Revision 3 changes (see the conversation's two verified-findings reports for full evidence):** fixes 13 confirmed defects/gaps from Revision 2 — a direct cross-module service call that violated the zero-`depends` architecture (Task 13 → now event-driven both directions); an under-specified settlement-reversal equation that didn't distinguish a data-entry correction from a genuine processor reversal, and didn't handle partial fee waivers; three settlement posting legs sharing two idempotency keys; a double-counting risk between the outstanding-clearing formula and reversal's reopened entries (redesigned around one uniform `fund_consumptions` ledger with signed amounts, eliminating the separate "+reversed settlements" term entirely); a refund-funding design that could make a legitimate full refund arithmetically impossible once a fee was deducted (now a three-tier cascade ending in ordinary bank balance, not capped at what a specific settlement net-deposited); a bare boolean flag standing in for real pending-transfer validation (now an atomic, locked, validated `pending_transfer_id` parameter); a payment-method semantics question that was documented instead of resolved (now resolved: `direct_debit` joins the staged workflow, reusing the same infrastructure as `bank_transfer`, with `other` explicitly addressed rather than silently defaulted); an expense-correction design that couldn't express "the actual resolved posting reference" without violating the zero-`depends` architecture (resolved: a reference key, not account data); a receipt-upload design that accepted an orphan-storage risk without even the minimal compensating cleanup a single function can do inline; a reconciliation design with no real resolution-type schema or activation-cutoff enforcement; and a task ordering with forward references (QA-00 after implementation; the event-subscription task registering handlers for events no earlier task had yet published; the fee-reporting task depending on files and schema two later tasks introduced) that would have left intermediate states broken — Revision 3's own task numbers below are a clean renumbering, not a patch over Revision 2's sequence, specifically so no number below means two different things across revisions. Also corrects an unverified external-infrastructure claim (`~/dev/dentisflow-qa` is real but is a read-only, execution-disabled Schemathesis-adjacent scaffold with empty `tests/stress`/`tests/api` directories — no k6, confirmed by direct inspection, not assumed) and files the Task 0 precision follow-up as a real, tracked ticket (**GitHub #390**) rather than a plan-internal note. No D1–D8 requirement has been removed or weakened.

**Architecture:** Same payload-only, zero-`depends` foundation as Revision 2 (verified correct, unchanged): `treasury`'s handlers never import `payments.models`/`expenses.models`; `treasury.manifest["depends"] = []`. **New in Revision 3:** the relationship is now symmetric — `treasury` also *publishes* events (`TREASURY_FEE_RECORDED`, `TREASURY_FEE_ADJUSTED`, `TREASURY_FEE_REVERSED`) that `expenses` optionally subscribes to, with the same zero-`depends` property in the other direction, so a settlement fee can be reportable in `expenses` without treasury ever calling `ExpenseService` directly. Every balance-adding `TreasuryEntry` (an original pending payment inflow, or a settlement's own bank-inflow leg) is a **source** that a single, general `fund_consumptions` ledger tracks draw-downs against — with **signed** amounts, so a reversal is represented as a *negative* consumption against whatever it undoes, never a separate formula term and never a disconnected new balance. Every entry descended from an original payment (via settlement, refund, or reversal) carries that payment's `origin_payment_id`, so refund-funding resolution — now a three-tier cascade (unsettled clearing → this payment's settled bank leg(s) → ordinary bank balance for any fee-created shortfall) — can find every fund that ever belonged to that payment with one query, regardless of how many settlements or reversals happened in between. Staged (pending-until-confirmed) collection is one generalized mechanism (`bank_transfer` and `direct_debit` both route through it) enforced at the one chokepoint every live payment-creation path already shares, with the staging and the final `Payment` creation committed atomically inside a single function call — never a caller-supplied boolean standing in for real validation.

**Tech Stack:** FastAPI, SQLAlchemy 2.0 async, Alembic (per-module branches), PostgreSQL 15/16, Vue 3/Nuxt UI, Playwright Test CLI (chromium only — confirmed this repo's sole configured browser project), pytest, Vitest, Schemathesis (wired in CI **and** available as a separate read-only inspection tool at `~/dev/dentisflow-qa`, confirmed scaffold-only — see QA-05).

**Spec:** D1–D8 plus the full QA-00…QA-16/E2E-01…17 acceptance program, as approved and twice revised across this conversation. `docs/technical/financial-architecture-program.md` §6/§12/§13 remains the canonical reference for the parts it covers.

## Global Constraints

- No external bank/gateway integration (D7).
- `treasury.manifest["depends"] = []`; `expenses.manifest["depends"] = []` except for `media` (storage reuse only, infra not business logic — confirmed standalone). Every event handler on both sides is payload-only — confirmed by this rule for every task below, not just asserted once.
- Every new money-amount column is `Numeric(13,3)` (real precedent: `Payment.amount`, GitHub #10/DF-09/CUR-DB) — empirically confirmed via a real `ALTER COLUMN TYPE` test that widening an existing column is a full table rewrite, acceptable on `treasury`/`expenses` (young, small), explicitly not attempted on `billing`/`budget`/`PatientEarnedEntry` — **tracked as GitHub #390**, not a plan-internal note.
- Every new PostgreSQL advisory lock uses `func.hashtextextended(key_string, 0)` — never Python's `hash()`.
- **Idempotency has two distinct layers, never conflated:** (1) a caller-supplied **operation key** (`confirm_settlement`, `reverse_settlement`, `correct_expense`, `claim`/`confirm` on a staged collection — every one of these takes an explicit `idempotency_key` parameter; a server-generated ID protects nothing against a genuine retry). (2) A **leg key** derived from the operation key for each individual balance-affecting row (`{operation_key}:clearing_net`, `{operation_key}:clearing_fee`, `{operation_key}:bank_net` — three distinct keys for three distinct rows, not two). Both layers are enforced by the real, existing `TreasuryEntry.idempotency_key` unique partial index — never a bare check-before-insert.
- **Every idempotent insert follows this codebase's own proven pattern exactly** (root CLAUDE.md, "Optimistic insert-or-recover via `begin_nested()`"): the row is `add()`-ed **inside** the `async with db.begin_nested():` block, never before it; on `IntegrityError`, the handler never calls a plain `db.rollback()` — `begin_nested()`'s own `__aexit__` already leaves the session usable; the loser re-reads and returns the winner's row. A same-key request with a **different payload** is rejected with a `TreasuryIdempotencyConflictError` (the real, already-existing exception class from GitHub #193/`treasury/service.py` — reused, not reinvented) → 409, never silently returns stale data and never silently creates a duplicate.
- `TreasuryEntry` stays append-only — no task may add an `UPDATE` route to it. `FundConsumption` rows are also append-only; a reversal is a **new row with a signed amount**, never a deletion or mutation of a prior one. The only genuine status mutation anywhere in this design is `CardSettlement.status`/`reversed_amount`/`fee_reversed_amount`, on a dedicated table built for exactly that lifecycle.
- **Staged (pending-until-confirmed) collection is one generalized mechanism**, not a bank-transfer-specific one: `direct_debit` reuses the identical claim/confirm/cancel infrastructure as `bank_transfer` (your approved decision). `record_payment(..., pending_collection_id: UUID | None = None)` — when provided, the function itself loads, locks, and validates the staged row (never trusting a caller-supplied boolean) and atomically flips it to confirmed in the same transaction that creates the `Payment`.
- A confirmed `direct_debit` payment is **not** immune to a later real-world return — that case is handled by the **existing** `refund_payment` mechanism with a new reason code (`"payment_returned"`, added to `REFUND_REASON_CODES`), never a second reversal mechanism. `insurance`/`upi`/`netbanking` stay confirmed-immediately **only when recording an actual, verified receipt** — this plan does not add claim-submission tracking (out of scope, no existing feature to extend) and the acceptance tests assert that recording one of these methods is documented and tested as "staff are recording money already received," never "staff are recording an expectation." `other` is explicitly addressed, not silently folded into a default: routed to `bank`-kind confirmed-immediately, same treatment as insurance/upi/netbanking, with its genuinely unknowable risk profile stated plainly in the routing table's own docstring rather than left implicit.
- **Settlement reversal is one of two explicit, required types** (`correction` | `processor_reversal`) — never inferred. `correction` means the recorded settlement details were simply wrong (an operator mistake); its own `fee_was_incurred: bool` parameter (required, not assumed) determines whether the fee leg is also reversed — a correction does **not** automatically reverse the fee merely by being a correction. `processor_reversal` means something genuinely happened on the bank/processor side after the fact; the fee is retained as a sunk cost by default, with an optional `fee_waived_amount: Decimal = 0` (supports a **partial** waiver, capped at the fee actually posted) for when staff have confirmed the processor did waive some or all of it. Both types require `reason: str` (non-empty) and `reversed_by`, and both are fully audited (append-only).
- **A settlement reversal never touches `Payment` or the patient's receivable** — it is purely treasury-internal bookkeeping (clearing/bank/fee). This is a dedicated, explicit invariant with its own test in every reversal task, not an assumption.
- `record_payment` itself rejects `method IN ("bank_transfer", "direct_debit")` unless called with a valid `pending_collection_id` — the one chokepoint, closing every live payment-creation path with one change.
- `migration_import`'s direct `Payment()` construction (pre-existing, unrelated to F6) stays out of scope; its rows surface correctly in D6's reconciliation counting.
- A settlement fee is **never** created by treasury calling into `expenses` directly. Treasury posts its own canonical, independently-auditable fee entry (satisfying D7 with zero dependency on whether `expenses` is even installed) and publishes `TREASURY_FEE_RECORDED`; `expenses`, if installed, subscribes and creates its **own** reportable `Expense` row with `source_ref` set. `source_ref` is **never** an accepted field on any public-facing schema (`ExpenseCreate`/`ExpenseUpdate`) — it can only ever be set by this one internal event-handler code path. `correct_expense`/`delete_expense`/`mark_paid` all reject any attempt to act on a row where `source_ref IS NOT NULL` through the ordinary user-facing endpoints — a system-generated row is not editable by the normal workflow, full stop. A partial/full fee waiver on reversal publishes `TREASURY_FEE_ADJUSTED`; a full settlement reversal publishes `TREASURY_FEE_REVERSED` — `expenses` reuses its own existing correction/reversal mechanics to react, never a parallel path.
- Refund funding is a **three-tier cascade**, approved: (1) unsettled clearing first (default), (2) this payment's own settled bank leg(s), (3) **ordinary, uncapped bank-account balance** for any remainder — this is what makes a full patient refund always possible even after a fee reduced what the bank actually received; tier 3 is a plain confirmed outflow, not tracked via `fund_consumptions` (it isn't consuming a specific prior inflow). An **explicit funding override** identifies real `(account_id, amount)` pairs, never a bare `{"clearing": X, "bank": Y}` aggregate, and always takes precedence over the default cascade.
- RBAC: `treasury.confirm`/`treasury.reverse` (new), `treasury.read`/`treasury.write` (existing) — no new role (D4).
- UI copy: English, French, Arabic only.

## Review Focus

1. **A full patient refund must remain possible even when a settlement fee means the bank never received the full gross amount** — the three-tier cascade's tier-3 fallback is what Task 15's test must prove with an exact worked example, not just tiers 1–2.
2. **Reversing a settlement must never change `Payment.amount`, `Refund` totals, or anything the patient-facing receivable reads** — a dedicated test in Task 22 asserts the patient-side numbers are bit-for-bit identical before and after a reversal.
3. **A correction-type reversal with `fee_was_incurred=True` must leave the fee as a real, reported cost** — distinguishing it from `fee_was_incurred=False` is the exact test Task 22 must not skip; a careless implementation treats "correction" as always reversing everything.
4. **Two settlements confirmed against overlapping selections (the same original pending entry split across two concurrent confirm requests) must never jointly consume more than that entry's own remaining amount** — the `fund_consumptions` trigger plus row lock, proven with a real concurrent-write test, not a sequential one (Task 9's `FundConsumption` design + Task 14's lock).
5. **A direct-debit payment that's confirmed today and returned three weeks later must correctly reduce the patient's receivable exactly once, through the existing refund mechanism, with no separate "direct debit return" ledger path to drift out of sync with it.**

---

## Task 0: File and scope the precision follow-up (no schema change)

**Done, GitHub #390.** This task is now "confirm the filed ticket's scope is accurate" rather than "create one":
- [ ] **Step 1:** Re-verify the exact column list in #390 against current `models.py` files (it may drift between now and implementation).
- [ ] **Step 2:** Verify whether any F6-authored code path (posting, settlement, reconciliation) ever reads `PatientEarnedEntry.amount`, `InvoiceItem.*`, or `BudgetItem.*` directly. (Provisional finding from this review: F6 only ever reads/writes `Payment`/`Refund`/`Expense`/`TreasuryAccount`/`TreasuryEntry` — none of #390's columns — so no F6 acceptance requirement is blocked by #390. This must be **re-confirmed by grep at implementation time**, not assumed from this plan's own design intent.)
- [ ] **Step 3:** If Step 2 finds a genuine touch point, name the specific affected acceptance requirement in #390 and in this plan's Task 51 report. If not, record that confirmation in both places.
- [ ] **Step 4:** Commit nothing (verification-only task) — update #390's description if Step 2/3 surfaces anything new.

---

## Task 1: QA-00 — Baseline investigation (moved first, per the review)

**Before any implementation code is written.**

- [ ] **Step 1:** Run every existing suite touching payments/billing/refunds/credit notes/expenses/treasury/currency/reports/permissions. Record exact pass/fail/skip counts — this is the baseline every later task's regression run compares against.
- [ ] **Step 2:** Confirm Schemathesis's real CI invocation (`.github/workflows/api-contract.yml`) and the separate, confirmed-scaffold `~/dev/dentisflow-qa` workspace (read-only inspection of a saved OpenAPI snapshot; `api_execution_enabled`/`stress_execution_enabled` both `False`; `tests/api`/`tests/stress` both empty — report this precisely, it is not a working load-testing or stress-testing capability today).
- [ ] **Step 3:** Confirm `frontend/playwright.config.ts`'s real shape (chromium only, trace/screenshot/video retained on failure already) and the two distinct E2E flows (`./scripts/e2e.sh` dev-server vs. `ci.yml`'s separate production-build job).
- [ ] **Step 4:** Confirm live branch-protection state via `gh api repos/{owner}/{repo}/branches/main/protection` immediately before this task closes (state can change between sessions — don't trust a prior conversation's result as still current).
- [ ] **Step 5:** Build the requirement-traceability matrix skeleton (D1–D8 × QA phase × task) as a living document, filled in as each later task lands — never written retroactively.
- [ ] **Step 6:** Commit the baseline report and matrix skeleton (docs only).

---

## Task 2: Core event types — payment, expense, and treasury-fee events

**Files:** `backend/app/core/events/types.py`
**Test:** existing event-catalog structural test (locate first; extend if needed)

**Produces:** `EXPENSE_RECORDED`, `EXPENSE_CORRECTED`, `EXPENSE_REVERSED` (treasury → nothing yet; expenses will publish these in Task 23+), `TREASURY_FEE_RECORDED`, `TREASURY_FEE_ADJUSTED`, `TREASURY_FEE_REVERSED` (treasury publishes; expenses optionally subscribes, Task 18+). Defining all six here, in one place, up front, is what lets later tasks reference a stable contract without forward-declaring types piecemeal.

- [ ] **Step 1–3:** Add the six members; run `generate_catalogs.py`; commit.

---

## Task 3: Extend `PAYMENT_REFUNDED` payload with `currency`; add `"payment_returned"` reason code

**Files:** `backend/app/modules/payments/workflow.py`, `backend/app/modules/payments/models.py` (`REFUND_REASON_CODES`)
**Test:** extend the existing refund test file

**Produces:** the `PAYMENT_REFUNDED` payload gains `"currency"` (the one missing field for payload-only posting — `PAYMENT_RECORDED` already carries everything, confirmed, unchanged). `REFUND_REASON_CODES` gains `"payment_returned"` (for the direct-debit-bounce path, Task 16).

- [ ] **Step 1: Write the failing tests** — payload includes `currency`; a refund with `reason_code="payment_returned"` is accepted by the existing closed-list validation.
- [ ] **Step 2–5:** Standard TDD shape; run the full payments suite; commit.

---

## Task 4: Migration tre_0006 — `TreasuryEntry.status`/`source_type`/`source_id`/`origin_payment_id`, precision widening

**Files:** `treasury/migrations/versions/tre_0006_entry_status_source_and_precision.py`, `treasury/models.py`
**Test:** new `test_migrations.py`

**Produces:** `status` (`"pending"|"confirmed"`, `server_default="confirmed"`), `source_type`/`source_id` (query metadata, no FK), **`origin_payment_id: UUID | None`** (denormalized — set to the payment's own id on the original posting, copied forward onto every descendant entry a settlement/refund/reversal creates from it; this is what lets refund-funding resolution find every fund ever connected to a payment with one indexed query instead of a recursive lineage walk), widened `amount`/`opening_balance` → `Numeric(13,3)`.

- [ ] **Step 1: Write the failing tests** — old-style insert reads back `status="confirmed"`; `Decimal("12.345")` round-trips post-widening; `origin_payment_id` is queryable and indexed.
- [ ] **Step 2–6:** Standard TDD shape; run the full `test_treasury.py` suite; commit.

---

## Task 5: Migration tre_0007 — `TreasuryAccount.currency`/`is_default`/`card_clearing` kind, NULL-safe uniqueness

**Files:** `treasury/migrations/versions/tre_0007_account_currency_and_default.py`, `treasury/models.py`
**Test:** extend `test_migrations.py`

**Produces:** `currency: str | None`, `is_default: bool`, widened `kind` CHECK (`+ 'card_clearing'`), partial unique index `(clinic_id, kind, currency) WHERE is_default` with `postgresql_nulls_not_distinct=True` (precedent: `bil_0006`), `CHECK (NOT is_default OR currency IS NOT NULL)`.

- [ ] **Step 1–6:** Standard TDD shape (unchanged from Revision 2 — this task had no defect); commit.

---

## Task 6: Migration tre_0008 — `CardSettlement` **and** the general `fund_consumptions` ledger, signed amounts, direction-aware trigger

**✅ COMPLETE** (commits `ecd701cc`, `bcb7aec4` — see `f6-execution-ledger.md`). **Reconciliation note, written after the fact**: this plan originally specified `CardSettlement` (this section) and `FundConsumption`+trigger (as a separate "Task 7") as two distinct migrations, `tre_0008` and `tre_0009`. During execution both landed together in one migration, `tre_0008_settlements.py` — the combination is correct and was reviewed as such (both tables are created together with no service code writing to either yet, so there was no ordering reason to split them, and the trigger needs `FundConsumption` to exist regardless of which migration creates it). This section now describes what was actually built; the old separate "Task 7: fund_consumptions ledger" section has been folded in below rather than left as a stale, already-completed duplicate.

**Files:** `treasury/migrations/versions/tre_0008_settlements.py`, `treasury/models.py`
**Test:** `test_migrations.py`, `test_fund_consumption_concurrency.py`

**Produces:**
- `CardSettlement(id, clinic_id, card_clearing_account_id FK, bank_account_id FK, currency, gross_amount, fee_amount, net_amount: Numeric(13,3), idempotency_key UNIQUE, settled_at, confirmed_by, status CHECK IN ('confirmed','reversed','partially_reversed'), reversed_amount: Numeric(13,3) default 0, fee_reversed_amount: Numeric(13,3) default 0, reversal_type: str | None CHECK IN ('correction','processor_reversal'), reversal_reason: str | None, reversed_at, reversed_by, reversal_idempotency_key: str | None UNIQUE)` — `CHECK gross_amount = fee_amount + net_amount`, `CHECK fee_reversed_amount <= fee_amount`.
- `FundConsumption(id, clinic_id, source_entry_id FK→treasury_entries, consumer_type: str CHECK IN ('settlement','refund','settlement_reversal'), consumer_id: UUID, amount: Numeric(13,3) — SIGNED, can be negative (a reversal's own consumption row is the negative mirror of what it undoes, never a deletion), consumed_at, UNIQUE(source_entry_id, consumer_type, consumer_id))`.
- A trigger `fn_check_fund_consumption_bounds()` (`BEFORE INSERT ON fund_consumptions`) enforcing: (a) clinic isolation; (b) valid direction (`status='pending' OR source_type='settlement'`, NULL-safe via `IS DISTINCT FROM`); (c) `0 <= remaining <= source.amount`. The source row is read `FOR NO KEY UPDATE` so concurrent consumptions serialize — proven by a real two-connection test, not just reasoned about (added in the fix round after review).

Deferred to the final whole-branch review (8 Minor findings, not blocking): superclass-exception-assertion specificity, no non-negativity floor on reversal amounts, a few untested CHECK constraints, a currency-consistency comment with no DB enforcement, trigger guards INSERT only (convention, not enforced), a same-flush multi-row consumption case, two cosmetic doc typos. Full list in the SDD ledger's Task 6 entries.

---

## Task 7: Migration tre_0009 — cross-currency transfer fields

**✅ COMPLETE** (commit `fd5bed0d`). **Reconciliation note**: originally planned as "Task 8" with revision `tre_0010` (back when Task 6/7 were still two separate migrations, `tre_0008`/`tre_0009`). Since Task 6 above consumed both of those revision numbers for the combined settlement+ledger migration, this is correctly `tre_0009` on disk — renumbered here to Task 7 so the plan's own task numbering has no gap and no reused number.

**Files:** `treasury/migrations/versions/tre_0009_cross_currency_transfer.py`, `treasury/models.py`
**Test:** `test_migrations.py`

**Produces:** `fx_rate: Numeric(18,6) | None`, `counter_amount: Numeric(13,3) | None`, `counter_currency: str | None` on `TreasuryEntry`. `latest_exchange_rate` never consulted — both real amounts supplied directly by the caller (confirmed correct, unchanged from earlier revisions of this plan).

---

## Task 8: RETIRED — merged into Task 6/7 above

This plan's draft numbering originally had a "Task 8" here (also cross-currency transfer fields, under a `tre_0010` revision that was never actually needed). Once Tasks 6 and 7 above correctly absorbed everything this section would have done, there was nothing left for a separate Task 8 to build. Left as an explicit tombstone — not silently deleted — so a resuming session sees why Task numbers continue at 9 with no `tre_0010` migration ever existing, rather than wondering whether something was skipped.

---

## Task 9: `AccountRoutingService` — deterministic locking, complete method-routing table

**Files:** `treasury/routing.py`
**Test:** `test_routing.py`

**Produces:** `METHOD_TO_KIND = {"cash": "cash", "card": "card_clearing", "bank_transfer": "staged→bank", "direct_debit": "staged→bank", "insurance": "bank", "upi": "bank", "netbanking": "bank", "other": "bank"}` — documented per-method in the docstring, per your approved resolution: `bank_transfer`/`direct_debit` route through the staged-collection mechanism (Task 16) before ever reaching this table; `insurance`/`upi`/`netbanking` are confirmed-immediately **only when recording an actual, verified receipt** — explicitly not a claim-tracking feature; `other` is confirmed-immediately with its unknowable risk profile stated plainly, not silently defaulted without comment.
`list_eligible_accounts`, `resolve_account`, `_create_default_account` (locks via `func.hashtextextended(f"{clinic_id}:{kind}:{currency}", 0)`) — unchanged from Revision 2 (confirmed correct).

- [ ] **Step 1–5:** Standard TDD shape, Revision 2's eight scenarios plus `test_method_routing_table_covers_every_payment_method` (a structural test — iterate `PAYMENT_METHODS`, assert every one has an explicit, documented entry, so a future new method can't silently fall through unrouted).

---

## Task 10: Treasury permissions (D4), no manifest `depends`

**Files:** `treasury/__init__.py`
**Test:** new permission test

- [ ] **Step 1–5:** Unchanged from Revision 2; commit.

---

## Task 11: `GET /treasury/accounts/eligible`, set-default, deactivation guard

**Files:** `treasury/router.py`, `service.py`, `schemas.py`
**Test:** `test_account_management.py`

- [ ] **Step 1–5:** Unchanged from Revision 2; commit.

---

## Task 12: `TreasuryPostingService` — payment posting, payload-only, raise-not-swallow, proper conflict handling

**Files:** `treasury/posting.py`
**Test:** `test_posting.py`

**Produces:** `post_payment_recorded(db, payload)` — idempotent via `idempotency_key=f"payment:{payment_id}"`, inserted **inside** `begin_nested()`, conflict on mismatched payload raises `TreasuryIdempotencyConflictError` (409), not a silent return. Raises (never swallows) on a genuinely unresolvable currency when treasury is installed — this aborts the whole payment transaction (ADR 0019).

- [ ] **Step 1: Write the failing tests** — `test_duplicate_delivery_posts_once_via_the_real_unique_constraint_inside_begin_nested` (force the collision directly, bypassing any pre-check, to prove the constraint — not the SELECT — is what protects), `test_same_payment_id_different_amount_raises_conflict_not_silent_success`, `test_unresolvable_currency_raises_and_is_not_swallowed`.
- [ ] **Step 2–5:** Standard TDD shape.

---

## Task 13: Refund funding — three-tier cascade, explicit real-account override

**Files:** `treasury/posting.py`
**Test:** extend `test_posting.py`

**Produces:** `post_payment_refunded(db, payload, explicit_funding: list[tuple[UUID, Decimal]] | None = None)`. Resolution order: (1) if `explicit_funding` is given (a list of real `(account_id, amount)` pairs, validated to belong to this clinic/currency and to sum to the refund amount) — use it verbatim, no default logic runs. (2) Otherwise: lock the payment's original entry (and every descendant entry reachable via `origin_payment_id`) `FOR UPDATE`, in id order (deterministic, avoids deadlock against a concurrent settlement/refund touching the same lineage); fund from unsettled clearing remainder first; then from this payment's settled bank-leg remainder(s), oldest settlement first; then — **this is the fix for Review Focus #1** — any still-unfunded remainder comes from the **destination bank account's ordinary balance**, a plain confirmed outflow with `source_type="refund"` but no `FundConsumption` row (it isn't consuming a specific prior inflow, so it isn't tracked as one). Each leg gets its own derived key: `refund:{refund_id}:clearing`, `refund:{refund_id}:bank:{settlement_id}` (one per contributing settlement — a refund spanning two settlements' bank legs gets two distinct keys, not one), `refund:{refund_id}:bank:general` (tier 3).

- [ ] **Step 1: Write the failing tests** — the full Revision 1/2 list (unsettled-first worked example, second-refund-sees-reduced-remainder, after-full-settlement, after-partial-settlement-not-proportional) **plus** `test_full_refund_despite_a_fee_shortfall_draws_the_difference_from_ordinary_bank_balance` (worked example: $200 payment, $5 fee, $195 settled, full $200 refund requested → $195 from the settled bank leg + $5 from ordinary bank balance, succeeds in full — this is the exact scenario Revision 2 could not represent), `test_refund_spanning_two_settlements_bank_legs_gets_two_distinct_keys`, `test_explicit_funding_names_real_accounts_not_an_aggregate_dict`, `test_concurrent_refunds_lock_the_full_lineage_in_deterministic_order_and_cannot_jointly_overdraw`.
- [ ] **Step 2–5:** Standard TDD shape; this is one of the highest-risk tasks in the plan.

---

## Task 14: Treasury subscribes to `payment.recorded`/`payment.refunded` only (expense subscriptions land later, Task 23)

**Files:** `treasury/events.py`, `treasury/__init__.py`
**Test:** `test_events.py`

**Produces:** `get_event_handlers() -> {"payment.recorded": ..., "payment.refunded": ...}` — **deliberately not** the expense events yet; registering a handler for an event whose publisher-side code doesn't exist until Task 23 would leave this task's own commit in a broken intermediate state (the exact ordering defect the review named). The expense entries are added to this same dict in Task 23, not duplicated into a second `get_event_handlers()`.

- [ ] **Step 1: Write the failing tests** — end-to-end through `record_payment`; posting-failure rolls back the whole payment; treasury-subscription-removed-from-registry is a true no-op.
- [ ] **Step 2–5:** Standard TDD shape; run the full payments regression suite.

---

## Task 15: `SettlementService.confirm_settlement` — explicit selection, three distinct leg keys, `origin_payment_id` propagation

**Files:** `treasury/settlement.py`
**Test:** `test_settlement.py`

**Produces:** `confirm_settlement(db, clinic_id, idempotency_key, card_clearing_account_id, bank_account_id, selections: list[tuple[UUID, Decimal]], fee_amount, confirmed_by)`. Locks every selected source entry `FOR UPDATE` in id order; validates each amount against `remaining_available` (computed from `fund_consumptions`, signed-sum); inserts the whole operation **inside one `begin_nested()` block** keyed by `idempotency_key` at the `CardSettlement` level (a retry with the same key returns the existing settlement; a different payload under the same key raises `TreasuryIdempotencyConflictError`). Posts exactly three entries with three distinct, derived leg keys — `{idempotency_key}:clearing_net`, `{idempotency_key}:clearing_fee`, `{idempotency_key}:bank_net` — **fixing the two-keys-for-three-legs gap**. The new bank-inflow entry inherits `origin_payment_id` from whichever original entries it drew from (if a batch settlement spans multiple payments, the bank entry can't carry a single `origin_payment_id` — in that case it's left `NULL` and refund-funding resolution for *that* entry falls back to a direct `FundConsumption`-table lookup instead of the `origin_payment_id` shortcut; document this explicitly as the one case where the denormalized tag doesn't apply, rather than silently breaking). **Publishes `TREASURY_FEE_RECORDED` (payload: `clinic_id, settlement_id, fee_amount, currency, settled_at`) as its own last step, in the same transaction — never a direct call into `ExpenseService`.** Building this in from the start (not deferred to a later task) is what makes the "zero cross-module call" property true from this task's first commit, not something bolted on afterward.

- [ ] **Step 1: Write the failing tests** — full/partial/batch via explicit selection; `test_retrying_the_same_idempotency_key_returns_the_existing_settlement`; `test_same_key_different_selection_raises_conflict`; `test_three_legs_have_three_distinct_keys_all_individually_verifiable`; `test_batch_settlement_spanning_two_payments_leaves_origin_payment_id_null_on_the_bank_leg_and_still_resolves_refunds_correctly_via_fund_consumptions`; `test_confirm_settlement_publishes_treasury_fee_recorded_with_a_payload_only_design` (asserts the event fires; does **not** assert anything about `expenses`, since nothing here may import it).
- [ ] **Step 2–5:** Standard TDD shape.

---

## Task 16: Generalized staged collection — `bank_transfer` and `direct_debit`, atomic confirmation

**Files:** `payments/migrations/versions/pay_00NN_staged_collection.py`, `payments/staged_collection.py` (renamed from the Revision 1/2 `pending_transfers.py` — the name must reflect that it now covers two methods, not one), `payments/workflow.py` (`record_payment`), `models.py`, `router.py`, `schemas.py`
**Test:** `test_staged_collection.py`

**Produces:**
- `StagedCollection(id, clinic_id, patient_id, method: str CHECK IN ('bank_transfer','direct_debit'), amount, currency, allocations: JSONB, status CHECK IN ('pending','confirmed','cancelled'), claimed_at, claimed_by, confirmed_payment_id, confirmed_at, idempotency_key UNIQUE)`.
- `claim(db, clinic_id, patient_id, method, amount, currency, allocations, claimed_by, idempotency_key) -> StagedCollection`.
- `record_payment(..., pending_collection_id: UUID | None = None)` **on the existing function itself** — when provided, loads and locks the `StagedCollection` row (`FOR UPDATE`), validates clinic/patient/amount/currency/status match the caller's request, flips it to `confirmed` with `confirmed_payment_id` set, and creates the real `Payment` row — **all in the one transaction `record_payment` already runs in**. Rejects `method IN ("bank_transfer", "direct_debit")` with no (or an invalid) `pending_collection_id` — the chokepoint. This replaces Revision 2's bare `confirmed_via_pending_transfer: bool` — a boolean can't be validated against anything; a real row id gets genuinely checked.
- `cancel(db, clinic_id, staged_id, cancelled_by) -> StagedCollection`.

- [ ] **Step 1: Write the failing tests** — `test_direct_post_payments_with_bank_transfer_is_rejected`, `test_direct_post_payments_with_direct_debit_is_rejected` (both methods, not just one), `test_manual_invoice_payment_with_either_staged_method_is_also_rejected` (through `billing/router.py`'s path), `test_confirming_atomically_commits_staging_state_payment_and_treasury_posting_together` (force a failure inside the treasury-posting step and assert the `StagedCollection` row is *also* rolled back to `pending`, not left half-confirmed), `test_a_fake_uuid_passed_as_pending_collection_id_is_rejected_not_silently_accepted` (the direct proof that a real id is checked, not trusted), `test_concurrent_confirmation_attempts_on_the_same_staged_row_only_one_succeeds`.
- [ ] **Step 2–5:** Standard TDD shape; run the full payments + billing regression suites.

---

## Task 17: Direct-debit post-confirmation return via the existing refund mechanism

**Files:** none new — this is a verification/documentation task plus the Task 3 reason-code addition already landed
**Test:** `test_direct_debit_return.py`

**Produces:** nothing new in code — confirms that a confirmed `direct_debit` `Payment` can be fully or partially reversed via the **existing** `refund_payment` with `reason_code="payment_returned"`, exactly like any other refund, and that this correctly reduces the patient's receivable and (via Task 12/13's existing posting path) the treasury ledger — with zero new mechanism.

- [ ] **Step 1: Write the failing test** — `test_a_returned_direct_debit_is_refunded_through_the_existing_mechanism_not_a_new_one` (confirm a direct-debit staged collection, then issue a full "return" refund, assert receivable and treasury state match an ordinary refund exactly).
- [ ] **Step 2–5:** Standard TDD shape; commit (a passing test, no production code change — the reuse itself is the deliverable).

---

## Task 18: Settlement reversal — type-distinguished, partial-fee-waiver-aware, patient-receivable-isolated

**Files:** `treasury/settlement.py`
**Test:** extend `test_settlement.py`

**Produces:** `reverse_settlement(db, clinic_id, settlement_id, reversal_idempotency_key, reversal_type: Literal["correction","processor_reversal"], reason: str, reversed_by, fee_was_incurred: bool | None = None, fee_waived_amount: Decimal = Decimal(0))`.

**The complete equation** (every leg, signed, worked through for every case the review named):
- Compute `B_remaining = net_amount − Σ(fund_consumptions against the bank-inflow leg)`. If `B_remaining == 0`: reject outright, naming the blocking refund(s) (fully consumed).
- `fee_to_reverse`: if `reversal_type == "correction"` and `fee_was_incurred == False` → `fee_amount` (nothing real happened, fee fully undone); if `reversal_type == "correction"` and `fee_was_incurred == True` → `0` (the fee was genuinely charged even though the settlement record itself was wrong — a correction of the *record* doesn't undo a *real* charge); if `reversal_type == "processor_reversal"` → `fee_waived_amount` (0 by default — sunk cost unless staff confirm an actual waiver, capped at `fee_amount`).
- **Consuming availability and restoring it are different operations, with different signs — this is the exact contradiction a second review caught, re-derived here, not assumed correct.** Insert a `FundConsumption` of **`+B_remaining`** (positive — the *same* direction as an ordinary settlement/refund draw-down, since "this leg is now fully spoken for by the reversal" is itself a consuming event, not a restoring one) against the bank-inflow leg. Since `remaining = net_amount − Σ(signed consumptions)`, a positive entry is what drives `B_remaining` to exactly zero — which is what makes a *second* reversal attempt against the same settlement correctly compute `B_remaining == 0` and reject it (Review Focus #4's "repeated requests" case; a negative entry here would do the opposite — increase `B_remaining` without bound on repeated calls, which is the mistake a second review found and this plan must not repeat). Restoring availability is a **separate, distinct action**, performed only once, below — never expressed as a sign flip on this same consumption record.
- Post a confirmed bank-outflow `TreasuryEntry` of `B_remaining` (undoing the deposit — real money leaving the bank account).
- **Restore availability**: post a confirmed clearing-inflow `TreasuryEntry` of `B_remaining + fee_to_reverse` (one new pending entry, `status='pending'`, `origin_payment_id` inherited where resolvable). This is the one and only place reopened money is represented — not a second `FundConsumption` row, not a sign-flipped mirror of the first bullet's entry, a genuinely new balance-adding fact. `outstanding_clearing_balance` needs no special-cased term for it, since it's summed by the exact same base query as every other pending entry (**this is the fix for the double-counting defect** — Revision 2's separate "+ reversed settlements gross" term is deleted, not patched). The original entries the settlement first drew from (`E1...En`) are deliberately **not** touched by this reversal — their own consumption-by-the-now-reversed-settlement remains an accurate historical fact (it genuinely happened), and the *current* availability of that value lives entirely in this one new entry instead; verified directly by `outstanding_clearing_balance` summing correctly with `E1...En` each contributing zero and the new entry contributing the full reopened amount, no double count either way.
- Update `CardSettlement`: `status = 'reversed'` if `B_remaining == net_amount` (nothing was ever consumed by a refund), else `'partially_reversed'`; `reversed_amount = B_remaining`; `fee_reversed_amount += fee_to_reverse`; `reversal_type`, `reversal_reason`, `reversed_at`, `reversed_by`, `reversal_idempotency_key` all recorded.
- **Publishes `TREASURY_FEE_REVERSED` (full) or `TREASURY_FEE_ADJUSTED` (partial waiver) whenever `fee_to_reverse > 0`, in the same transaction, payload-only** — the reportable fee `Expense` row (if `expenses` happens to be installed) stays consistent via its own subscriber (Task 23); nothing here ever imports or calls into `expenses`. Built in from this task's first commit, same reasoning as Task 15's `TREASURY_FEE_RECORDED`.
- **`Payment`/`Refund` are never touched by any of the above** — confirmed by a dedicated test, not by absence of code (Review Focus #2).

- [ ] **Step 1: Write the worked-example tests** — `test_correction_with_fee_not_incurred_reverses_everything` ($200 settlement, correction, fee never charged → $200 reopened), `test_correction_with_fee_incurred_reverses_only_the_net_not_the_fee` ($200 settlement, correction, fee *was* charged → $195 reopened, $5 stays a sunk cost), `test_processor_reversal_default_retains_the_fee` ($195 net settled, genuine reversal, no waiver → $195 reopened, fee untouched), `test_processor_reversal_with_full_fee_waiver` (same, `fee_waived_amount=5` → $200 reopened), `test_processor_reversal_with_partial_fee_waiver` (`fee_waived_amount=2` → $197 reopened), `test_partial_reversal_after_a_refund_reopens_only_the_remainder_and_names_the_blocking_refund` ($195 net, $50 already refunded from it, reversal reopens exactly $145 + whatever fee portion applies, `partial=True`, `blocking_refund_ids` populated), `test_fully_consumed_settlement_reversal_is_rejected`, `test_repeated_reversal_request_with_the_same_idempotency_key_returns_the_original_result_not_a_second_reversal`, `test_a_second_independent_reversal_attempt_after_the_first_succeeded_computes_zero_remaining_and_is_rejected` (the direct proof the consumption sign is correct — asserts the *mechanism*, not just the outcome: a negative-signed consumption here would wrongly leave remaining available for an unbounded second reversal, which this test must fail against if the sign regresses), `test_reversal_never_changes_payment_amount_or_refund_totals` (Review Focus #2, explicit), `test_outstanding_clearing_balance_after_reversal_equals_the_simple_sum_with_no_special_case_term` (the direct proof the double-counting formula defect is actually gone), `test_reversal_publishes_treasury_fee_adjusted_or_reversed_with_a_payload_only_design` (same shape as Task 15's equivalent test — asserts the event, nothing about `expenses`).
- [ ] **Step 2–5:** Standard TDD shape; this is the highest-risk task in the plan — run it against every Review Focus item explicitly before moving on.

---

## Task 19: Settlement API

**Files:** `treasury/router.py`, `schemas.py`
**Test:** `test_settlement_endpoint.py`

- `POST /treasury/settlements` (`treasury.confirm`), `POST /treasury/settlements/{id}/reverse` (`treasury.reverse`, body includes `reversal_type`/`reason`/`fee_was_incurred`/`fee_waived_amount` per Task 18), `GET /treasury/settlements` (`treasury.read`).

- [ ] **Step 1–5:** Standard TDD shape, including the RBAC-boundary test and a schema-validation test that `reversal_type` is a required field (not optional/inferred) at the API layer too.

---

## Task 20: Structural regression guard — settlement fee stays event-driven, zero cross-module call, permanently

**Files:** new `backend/tests/modules/treasury/test_settlement_no_expenses_import.py`; `treasury/CLAUDE.md` (new "Events emitted" table entry for `TREASURY_FEE_RECORDED`/`_ADJUSTED`/`_REVERSED`)
**Test:** itself

**Why this task exists, and why it's here, not back at Task 15/18:** Tasks 15 and 18 already publish the three fee events correctly from their very first commit — this task adds no new production behavior. Its job is to make the "treasury never calls into `expenses` directly for fee reporting" property a **permanent, structural guarantee** rather than something that merely happens to be true today and could regress silently in a future edit — this is exactly the cross-module-dependency violation the review caught in Revision 2's Task 13, and the fix is only real if it can't quietly come back.

**Produces:** a static test that greps/AST-parses `treasury/settlement.py` and `treasury/posting.py` for any import of `app.modules.expenses` and fails if one is found — same convention as this codebase's other structural guards (e.g. the off-books-boundary test in `billing`'s tool definitions). Documents the three fee events in `treasury/CLAUDE.md`'s events-emitted table, per this repo's own doc-update checklist.

- [ ] **Step 1: Write the test** — `test_settlement_module_never_imports_expenses`, `test_posting_module_never_imports_expenses`.
- [ ] **Step 2: Run it against the code Tasks 15/18 already wrote — confirm it passes clean**, proving the property is already true, not retrofitting a fix.
- [ ] **Step 3: Update `treasury/CLAUDE.md`. Commit.**

---

## Task 21: Expense migrations — currency/method/payment_status/source_ref, precision, corrections (posting *reference*, not account)

**Files:** `exp_0005_currency_method_status_precision.py`, `exp_0006_corrections.py`, `expenses/models.py`
**Test:** extend `test_expenses.py`

**Produces:** `Expense.currency`, `method`, `payment_status` (`server_default='paid'`), `source_ref: str | None` (never accepted on any public schema — Global Constraints), widened `amount` → `Numeric(13,3)`.
`ExpenseCorrection(id, expense_id, corrected_by, corrected_at, reason NOT NULL, previous_amount, previous_expense_date, previous_category, previous_currency, previous_method, previous_payment_status, previous_posting_reference: str | None, idempotency_key UNIQUE)` — `previous_posting_reference` stores the **key expenses itself published** for the original posting (e.g. `f"expense:{expense_id}"`) — a traceable reference `expenses` legitimately knows (it's the key it generated), **never** "the actual account," which only `treasury`'s own ledger knows and which `expenses` structurally cannot store without violating the zero-`depends` architecture. This resolves the apparent tension the review raised between "preserve the actual resolved posting reference" and "an override hint alone isn't authoritative."

- [ ] **Step 1–6:** Standard TDD shape, with the precision-widening worked-decimal-example test; commit.

---

## Task 22: Expense lifecycle service — mark-paid, correct (locked + idempotent + conflict-aware), paid↔unpaid transitions via reversal reuse, delete

**Files:** `expenses/service.py`, `schemas.py`, `router.py`, `CLAUDE.md`
**Test:** extend `test_expenses.py`, new `test_expense_corrections.py`

**Produces:**
- `create_expense`/`mark_paid` publish `EXPENSE_RECORDED` only when `payment_status == "paid"` and `source_ref is None`.
- `correct_expense(db, clinic_id, expense_id, changes, actor, reason, idempotency_key)` — locks the `Expense` row `FOR UPDATE` first; **rejects any correction where `source_ref IS NOT NULL`** (system-generated fee row — Global Constraints); the correction insert runs inside `begin_nested()` keyed by `idempotency_key`, conflict on a differing payload raises, not silently returns.
- **New:** `unpaid_to_paid` and `paid_to_unpaid` transitions are **not** separate mechanisms — `mark_paid` already covers the first; the second reuses the **existing** reversal path (`delete_expense`'s own `EXPENSE_REVERSED` publish), then resets `payment_status='unpaid'` on the same row rather than soft-deleting it — documented explicitly as reuse, not a third mechanism.
- `delete_expense` — rejects deleting a `source_ref IS NOT NULL` row through the ordinary endpoint (same system-generated guard); publishes `EXPENSE_REVERSED` only if posted and not already reversed.

- [ ] **Step 1–6:** Standard TDD shape, Revision 2's list plus `test_correcting_a_system_generated_fee_expense_is_rejected`, `test_deleting_a_system_generated_fee_expense_is_rejected`, `test_paid_to_unpaid_reuses_the_existing_reversal_event_not_a_new_one`, `test_repeated_correction_request_with_the_same_idempotency_key_does_not_duplicate_the_audit_row`.

---

## Task 23: Treasury subscribes to expense **and** fee events (added here, now that both sides exist)

**Files:** modify `treasury/events.py`'s existing `get_event_handlers()` dict (from Task 14) to add three keys; `treasury/posting.py` (`post_expense_recorded`/`_corrected`/`_reversed`, payload-only, account-aware reversal per Revision 2's already-correct design — unchanged); new `expenses/events.py` (`get_event_handlers()` for `TREASURY_FEE_RECORDED`/`_ADJUSTED`/`_REVERSED`, creating/correcting/reversing the `source_ref`-tagged `Expense` row via the **internal**, non-public service path that bypasses the Task 22 guard specifically for this system path)
**Test:** extend `test_posting.py`, `test_events.py`, new `expenses/test_fee_events.py`

- [ ] **Step 1: Write the failing tests** — the Revision 2 expense-posting list (including `test_correcting_an_expenses_currency_reverses_the_original_account_and_posts_the_new_amount_to_a_different_one`) **plus** `test_treasury_fee_recorded_creates_a_reportable_expense_row_with_zero_cross_module_import` (the symmetric structural guard to Task 20's — `expenses/events.py`'s handler never imports `treasury.models`), `test_fee_adjusted_event_reduces_the_reportable_expense_amount_consistently`, `test_fee_never_double_posts_when_both_modules_are_installed_simultaneously`.
- [ ] **Step 2–5:** Standard TDD shape; run the full treasury + expenses regression together.

---

## Task 24: Migration exp_0007 — `ExpenseReceipt`; manifest gains `media`

Unchanged from Revision 2.

- [ ] **Step 1–6:** Standard TDD shape; commit.

---

## Task 25: `ExpenseReceiptService` — content validation, inline compensating cleanup (smallest correct fix, not a new subsystem)

**Files:** `expenses/receipts.py`
**Test:** `test_receipts.py`

**Produces:** `upload(...)` — magic-byte content validation (unchanged from Revision 2); uploads to storage, **then**, if the subsequent DB insert fails, the same function's own `except` block makes a best-effort `storage.delete(path)` call inline — not a new background job, not a new reconciliation table, just correct handling of the one two-step operation this code itself performs. If the compensating delete *also* fails, it's logged with the storage path at `ERROR` level so the orphan is at least discoverable, rather than silently swallowed. This explicitly does not fix `media`'s own pre-existing gap (out of scope, unrelated module) and does not build new infrastructure (per the review's "choose the smallest correct solution") — it only ensures the **new** code this plan writes doesn't repeat the same gap it found elsewhere.

- [ ] **Step 1: Write the failing tests** — the Revision 2 list plus `test_db_insert_failure_after_successful_upload_triggers_a_compensating_storage_delete`, `test_compensating_delete_failure_is_logged_with_the_storage_path_not_silently_swallowed`.
- [ ] **Step 2–5:** Standard TDD shape.

---

## Task 26: Receipt API

Unchanged from Revision 2.

---

## Task 27: Cross-currency treasury transfers

Unchanged from Revision 2 (confirmed correct).

---

## Task 28: `ReconciliationService.plan_activation` — evidence-based confidence, activation-cutoff log

**Files:** `treasury/reconciliation.py`, new migration `tre_0011_activation_log_and_resolutions.py`
**Test:** `test_reconciliation.py`

**Produces:**
- `TreasuryModuleActivation(id, clinic_id, activated_at, deactivated_at: datetime | None)` — a real, queryable activation-cutoff log, not a documented concept. Every (re)install writes a new row; every uninstall sets `deactivated_at` on the open one. Reconciliation's "unposted payment/expense" detection filters to `created_at` falling inside a **gap** (before the first activation, or between a deactivation and the next reactivation) — a gap found **after** the clinic's current activation period is a live defect to investigate, never silently treated as reconciliation-eligible or silently backfilled.
- `ReconciliationResolution(id, clinic_id, item_type: str CHECK IN ('account_currency','unposted_payment','unposted_expense','unposted_refund'), item_id, resolution_type: str CHECK IN ('confirmed_currency','marked_already_settled','flagged_unresolvable'), resolved_by, resolved_at, reason NOT NULL, idempotency_key UNIQUE)` — a real table with real constraints, not a prose description. `marked_already_settled` has **zero** financial effect by construction (no `TreasuryEntry` created) — it only records that a human reviewed the gap and confirmed no retroactive posting is needed, closing the review's "documentation alone is insufficient" objection directly.
- `plan_activation(db, clinic_id) -> ReconciliationReport` — evidence-based confidence (unchanged from Revision 2's correction: checks actual historical `Payment.currency != base_currency` rows, not just rate-history absence), **plus** every existing manual `TreasuryEntry`, **plus** gap-scoped (not just all-time) unposted-item counts.

- [ ] **Step 1: Write the failing tests** — the Revision 2 ambiguous-case test, **plus** `test_a_payment_created_after_activation_with_no_posting_is_flagged_as_a_defect_not_a_reconciliation_item`, `test_a_deactivation_reactivation_gap_is_correctly_scoped_for_reconciliation`.
- [ ] **Step 2–5:** Standard TDD shape.

---

## Task 29: `apply_safe_backfill` + `resolve` (typed, constrained, idempotent)

**Files:** `treasury/reconciliation.py`, `router.py`, `schemas.py`
**Test:** extend `test_reconciliation.py`

**Produces:** `apply_safe_backfill` — unchanged (high-confidence only, idempotent, never creates a `TreasuryEntry`). `resolve(db, clinic_id, item_type, item_id, resolution_type, reason, idempotency_key, approved_by) -> ReconciliationResolution` — validated against the real CHECK-constrained `resolution_type` enum (Task 28), not a free-form dict. `POST /treasury/reconciliation/{plan,apply,resolve}` (`treasury.read`/`treasury.confirm`/`treasury.confirm`).

- [ ] **Step 1–5:** Standard TDD shape, including `test_resolve_rejects_an_invalid_resolution_type_at_the_schema_layer`, `test_marked_already_settled_creates_zero_treasury_entries` (row-count assertion, the direct proof).

---

## Task 30: Currency-literal regression guard

Unchanged from Revision 2.

---

## Task 31–35: Frontend

**31.** `CollectAmountModal` — account override + staged-collection claim UI for **both** `bank_transfer` and `direct_debit` (one shared component, not two).
**32.** Staged-collection list/confirm screen (generalized naming, matches Task 16).
**33.** Treasury settlement UI — explicit selection, reversal form requiring `reversal_type` + conditional `fee_was_incurred`/`fee_waived_amount` fields (the UI must not let staff skip stating the type), cross-currency transfer, set-default.
**34.** Expenses UI — mark-paid/correct/receipts/reconciliation screens; system-generated fee rows render read-only (no correct/delete controls at all, not just disabled ones — matching the backend guard).
**35.** i18n — en/fr/ar, locale-parity extension.

- [ ] Each gets the standard component-test-first TDD shape; RBAC-gated controls are also backend-enforced (D4); exact file paths confirmed by reading the current tree at implementation time.

---

## Task 36: QA-01 — Unit/business-logic coverage audit against the traceability matrix

- [ ] For every scenario in the approved QA spec's Payment/Routing/Refund/Expense/Settlement sections, confirm a specific test from Tasks 2–30 covers it; add any gap as its own small task before proceeding.

## Task 37: QA-02 — Multi-currency and precision verification

- [ ] Worked examples (zero/two/three-decimal currencies, exchange-rate-change-after-settlement, cross-currency transfer) as standalone, independently-computed invariant tests.

## Task 38: QA-03 — Database integrity and transactional failure injection

- [ ] Real two/three-connection tests: concurrent settlement confirmation over overlapping selections, concurrent expense correction, a forced exception mid-`confirm_settlement` between the clearing and bank legs (assert full rollback), two workers receiving the same event delivery, a forced exception inside `reverse_settlement` between the `FundConsumption` insert and the `TreasuryEntry` insert (assert full rollback — the review's "corrections where no ordinary reversal remains possible" edge is exercised here, not invented new machinery for it — falls back to the existing manual-correction mechanism, tested as a cross-reference to `treasury/service.py`'s own correction tests).

## Task 39: QA-04 — Event bus and module isolation, every installation combination

- [ ] Payments-only, expenses-only, both-with-treasury, treasury-installed-after-historical-data, treasury-deactivated-with-outstanding-balance, **and now**: expenses-installed-after-treasury-already-posted-fees (confirms `TREASURY_FEE_RECORDED` events published while expenses was absent are *not* retroactively replayed — same accepted limitation as the general event-bus has no durable replay, stated plainly, not silently assumed away).

## Task 40: QA-05 — API contract (Schemathesis), run for real, against both the CI job and (optionally) the `dentisflow-qa` inspection tool

- [ ] Run the real, already-wired CI job scoped to every new/modified F6 endpoint. A `not_a_server_error`/`status_code_conformance`/`response_schema_conformance` failure against a **new or modified F6 endpoint** blocks acceptance (the review's explicit tightening — Revision 2 only blocked on *new* endpoints); a failure against a pre-existing, unrelated endpoint is reported separately. Optionally cross-check the new endpoints' presence in `dentisflow-qa`'s saved `config/openapi.json` snapshot via its `api_inventory`/`list_api_endpoints` tools (read-only, confirms the snapshot would need refreshing — it does not execute anything itself).

## Task 41: QA-06 — RBAC and tenant isolation, full matrix

Unchanged scope from Revision 2.

## Task 42: QA-07 — Historical migration and reconciliation

- [ ] Fresh DB; DB with historical payments/refunds/expenses/manual entries/multiple currencies/clinics; migration upgrade + documented recovery; before/after reconciliation reports; **plus** a test driving `ReconciliationResolution` through all three `resolution_type` values with their exact financial effects asserted (zero for `marked_already_settled`, confirmed for `confirmed_currency`, permanently-open for `flagged_unresolvable`).

## Task 43: QA-08 — Playwright E2E, full E2E-01…17 mapping

- [ ] One spec file per feature cluster, chromium-only (reported explicitly), desktop + mobile viewport + Arabic/RTL, against both the dev-server and the separate production-build CI flow. E2E-05 (bank-transfer) is joined by an equivalent direct-debit scenario reusing the same staged-collection UI, per Task 16's generalization.

## Task 44: QA-09 — Frontend quality

Unchanged scope.

## Task 45: QA-10 — Financial reconciliation invariants, independently computed

- [ ] The full invariant list, **plus** the corrected card-clearing equation (no separate reversed-settlements term — one uniform pending-minus-consumptions sum) and the fee-reversibility equation (correction vs. processor-reversal, full vs. partial waiver) as explicit property tests with hand-computed expected values.

## Task 46: QA-11 — Concurrency, reliability, performance; k6/load-testing gap reported honestly, twice-confirmed

- [ ] Real multi-connection tests for every concurrency scenario. **k6, every alternative (locust/artillery/gatling), and the external `~/dev/dentisflow-qa` workspace are all confirmed to provide no working load/performance-testing capability today** — the workspace exists but is a read-only, execution-disabled scaffold (confirmed by direct inspection of its `server.py` and empty test directories, not assumed). Reported as a named, unresolved gap requiring its own scoping decision before F6 can claim performance-testing coverage — not silently dropped, and not fabricated as "reused" infrastructure that isn't actually usable yet.

## Task 47: QA-12 — Security testing

Unchanged scope (`trivy`/`semgrep` reuse, IDOR/mass-assignment/injection/upload checks folded into Tasks 25/26/41).

## Task 48: QA-13 — Complete regression

Unchanged scope; exact counts, never rounded.

## Task 49: QA-14 — Playwright quality standards audit

Unchanged scope.

## Task 50: QA-15 — CI/CD acceptance, verified live, tracked through existing governance

- [ ] Re-confirm live branch-protection state via `gh api` immediately before this task closes (state may have changed since Task 1's baseline check). Report the result as a named governance item referencing the existing QA/engineering-governance issues already open in this repo (#383/#384/#387 — the existing `[QA]` issue series) rather than opening a redundant new one — F6's own tests must still pass in CI regardless of what branch-protection state is found.

## Task 51: QA-16 — Final requirement traceability matrix + delivery report

- [ ] Every D1–D8 line item × every QA phase × its actual test reference × actual execution result, assembled from the running ledger (Task 1 onward), never written retroactively. Final report per the approved structure: executive summary, D1–D8 status, architecture/file/migration/API/frontend/RBAC changes, reconciliation results, before/after test inventory, every QA phase's actual results, discovered defects (#390, the receipt-orphan handling actually built — not just disclosed, the live branch-protection state, the k6/dentisflow-qa gap), explicit release-readiness conclusion. Exact counts; never classify an unexecuted test as passing; never claim a business decision is resolved if the plan itself still names one as open (none remain open as of this revision — both raised in this review round were put to the product owner and answered; re-verify this claim against the actual final task list before stating it, not by habit).

---

## Self-Review Notes (Revision 3)

- **Every defect named in the second review round now has its own task and its own named test**, not a prose fix: cross-module fee call (Task 20/23), reversal equation and fee-refundability (Task 18), three-leg idempotency (Task 15), fund-consumption double-counting (Task 7/18's unified formula), refund funding's fee-shortfall gap (Task 13), payment-method staging resolution (Task 9/16/17), staged-collection boolean-bypass (Task 16), expense posting-reference-vs-account (Task 21), receipt orphan handling (Task 25), reconciliation resolution typing and activation-cutoff (Task 28/29), and the task-ordering defects themselves (QA-00 is now Task 1; Task 14 registers only the handlers that exist at that point; the fee task no longer precedes its own dependencies).
- **D1–D8 preserved in full** — re-checked against this revision's task list exactly as in both prior self-reviews.
- **Both new business decisions from this round were put to the product owner and answered** (fee-reversibility-by-type, direct-debit staging) — neither was assumed.
- **Task count grew from 51 to ~51** (net roughly flat — several Revision 2 tasks split in two for correct ordering, offset by a few that collapsed into "confirmed unchanged, no new task needed").
- **No unrelated scope added**: the `expenses → media` dependency and the GitHub #390 follow-up are the only two items outside strict D1–D8 implementation, both explicitly justified and already accepted in earlier rounds.
