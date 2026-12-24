# Changelog — treasury

## Unreleased

- feat(financial architecture program, F6, Task 33): treasury settlement UI — the four pieces
  named in the task brief, all backed by already-existing endpoints (Tasks 11/15/18/19/27).
  Set-default (accounts list, `PATCH /accounts/{id}/set-default`); cross-currency transfer (an
  Exchange rate field appears/is required only when the two selected accounts' currencies
  genuinely differ, mirroring the backend's own 422); settlement confirmation (new
  `ConfirmSettlementModal.vue` — explicit selection of pending card_clearing entries, never an
  implicit "settle everything"); settlement reversal (new `ReverseSettlementModal.vue` —
  `reversal_type` has no default anywhere in the form, matching `SettlementReverseRequest`'s own
  no-default; choosing "correction" additionally requires an explicit yes/no answer to whether the
  fee was incurred before submit unlocks). `EntryResponse` now serializes `TreasuryEntry.status`
  (existed since `tre_0006`, never serialized until this task — a real prerequisite gap, fixed and
  tested separately first). Also closed a separate pre-existing i18n gap in the same pass:
  `treasury.kind.{payment_in,payment_out,settlement_out,settlement_in,reversal_out,reversal_in,
  expense_out,expense_in}` had never been given a label since Tasks 12/15/18/23 shipped those
  entry kinds — the statement table would have rendered the raw i18n key for any such entry.
  See `docs/superpowers/plans/f6-execution-ledger.md`'s own Task 33 row for the full evidence
  block, including two bugs found and fixed before anything was committed and a pre-existing,
  unrelated test failure confirmed (via a clean `git stash` against pristine `main`) and
  documented rather than silently absorbed into this task's own scope.

- test(financial architecture program, F6, Task 30): new
  `tests/test_f6_currency_literal_regression_guard.py` — AST-scans `treasury`/`expenses` for a
  hardcoded `"EUR"` literal (root CLAUDE.md's "Default currency is USD, never EUR," caught three
  times during this program) or a hardcoded `Decimal("0.01")`/`Decimal(".01")` (should always go
  through `core.utils.currency.minor_unit(currency)` instead). Scoped to the two modules this
  program actually touched, not a repo-wide sweep — a codebase-wide audit for hardcoded
  `Decimal("0.01")` turns up dozens of pre-existing, legitimate hits in modules F6 never touched
  (ratio/percentage math, other programs' own already-reviewed rounding), a separate, much larger
  undertaking this task's own placement doesn't call for. Confirmed genuinely discriminating, not
  vacuous: verified live against a scratch fake module with both violation classes injected,
  confirmed the guard catches both with correct file/line/function attribution, before confirming
  the real `treasury`/`expenses` trees are clean (zero allowlist entries needed).

- feat(financial architecture program, F6, Task 29): `ReconciliationService.resolve`/
  `apply_safe_backfill` + the reconciliation router/schemas, extending Task 28's own file.
  `resolve` validates `item_type`/`resolution_type` against the real CHECK-constrained enums
  (not a free-form dict) and is idempotent via the real UNIQUE constraint on `idempotency_key`
  (a mismatch raises a new `ReconciliationConflictError`, 409 at the router — the one `ValueError`
  genuinely reachable from a real HTTP request, since the other validation failures are
  schema-validated away first). `apply_safe_backfill` never posts a `TreasuryEntry` either —
  "backfill" means "auto-resolve the gap," never "retroactively post" — auto-creating
  `marked_already_settled` resolutions only for gap-scoped unposted payments/refunds when the
  clinic's own `plan_activation` report shows no currency-mismatch evidence; does nothing when it
  does, leaving that case for a human via `resolve` directly. New `GET /reconciliation/plan`,
  `POST /reconciliation/apply`, `POST /reconciliation/resolve` (`treasury.read`/`treasury.confirm`/
  `treasury.confirm`), new `ReconciliationReportResponse`/`ReconciliationResolveRequest`/
  `ReconciliationResolutionResponse` schemas. Tests: 7 new in `test_reconciliation.py`, including
  both plan-named required tests (`resolve` creates zero `TreasuryEntry` rows, direct and over
  HTTP; an invalid `resolution_type` 422s at the schema layer). Full module regression: zero
  regressions.

- feat(financial architecture program, F6, Task 28): reconciliation evidence-gathering.
  `ReconciliationService.plan_activation` reports currency-mismatch evidence (real historical
  `Payment` rows in a non-base currency, not just "a rate history exists"), manual entries
  (`source_type IS NULL`), and gap-scoped unposted payments/refunds — an item with no matching
  `TreasuryEntry` whose timestamp falls inside a real activation gap is reconciliation-eligible;
  the same shape found *after* the clinic's current activation period is reported as a `defect`
  instead (treasury was already installed and should have posted it). New
  `TreasuryModuleActivation` table (`tre_0015`) — a real, queryable activation-cutoff log, written
  by new `install()`/`uninstall()` lifecycle hooks (one row per clinic per install; closed on
  uninstall). New `ReconciliationResolution` table (same migration, `resolve`/
  `apply_safe_backfill` land in Task 29). `treasury.manifest.depends` gains `payments` — a real,
  scoped exception (judged safe: `payments` is `auto_install=True`/`removable=False`, so this
  formalizes an existing reality) — needed because detecting an unposted payment/refund
  structurally requires reading `payments.models.Payment`/`Refund` directly; there is no way to
  reconcile what this module's ledger is missing using only its own data. `expenses` is
  deliberately NOT added as a dependency (it's genuinely optional) — `unposted_expenses` is
  therefore always empty, a documented, surfaced gap rather than a forced dependency. Found and
  fixed a real structural-guard finding while verifying, not a defect in the feature itself:
  `uninstall()`'s own global (not per-clinic) query needed the same `ALLOWLIST` exemption
  `nav_online`/`prescriptions`/`sdi_it`/`sistema_ts`/`verifactu` already use for their own
  uninstall hooks. Tests: 9 new in `test_reconciliation.py`, including both plan-named required
  tests and one driving the real install/uninstall hooks end to end. Full module regression:
  zero regressions.

- feat(financial architecture program, F6, Task 27): cross-currency transfers.
  `TreasuryService.transfer` gains `fx_rate` — required when the two accounts' currencies differ,
  rejected otherwise (422 either way it's wrong). `amount` leaves `from_account` in its own
  currency; `to_account` receives `amount * fx_rate` quantized to its own minor unit — never the
  same raw amount both legs share in the same-currency path. Each leg's own `fx_rate`/
  `counter_amount`/`counter_currency` record the other leg's currency/rate on itself (`tre_0009`'s
  own schema, Task 7 — schema-only until now); the `to_account` leg's `fx_rate` is the reciprocal,
  quantized to the column's own 6-decimal scale. Deliberately not auto-resolved from
  `core.utils.currency.latest_exchange_rate` (that's an organization-level historical rate for
  patient billing, a different question from what an operator's own bank actually applied to this
  specific movement) — the caller's own figure is trusted, validated only for internal
  self-consistency via quantization. `EntryResponse` (HTTP layer) gains `fx_rate`/
  `counter_amount`/`counter_currency` — these had been schema-only and un-serialized since
  `tre_0009`, closed as part of this task. **Found and fixed in the same pass**: the pre-existing
  `test_transfer_between_mismatched_currencies_does_not_guess_and_does_not_crash` asserted the now
  -obsolete pre-Task-27 "leave it unconverted, don't crash" behavior — rewritten to assert the new
  422. Tests: a worked example (100 USD → 9,000,000 LBP at 90,000/USD), a same-currency-with-
  fx_rate rejection, 2 new HTTP-level tests. Full module regression: zero regressions in any
  pre-existing transfer test.

- test(financial architecture program, F6, Task 20): structural regression guard — new
  `test_settlement_no_expenses_import.py` (`test_settlement_module_never_imports_expenses`,
  `test_posting_module_never_imports_expenses`) AST-parses `settlement.py`/`posting.py` for any
  `app.modules.expenses` import and fails if one is found, making the "settlement/fee events stay
  payload-only, zero cross-module call" property (Tasks 15/18) a permanent, structural guarantee
  rather than something that merely happens to be true today. Passed clean on the first run — no
  production code changed, proving the property already held. Narrower companion to the existing
  generic `tests/test_module_isolation.py` guard (which `treasury.manifest.depends == []` already
  makes apply here too) — this one names the specific property explicitly rather than relying on
  inference from a generic whole-module rule. Also closed two real, independently-confirmed
  catalog-drift gaps found while documenting this (not retrofitted to look complete — confirmed
  via the real `generate_catalogs.py` run, then hand-applied only the treasury-scoped lines to
  avoid sweeping in an unrelated concurrent session's own uncommitted drift): `docs/events-
  catalog.md`/`docs/modules-catalog.md` never picked up `treasury.fee_reversed` as a real
  publisher (confirmed live: the scanner's grep only sees the first `EventType.X` token near an
  `event_bus.publish(` call, so the `EventType.TREASURY_FEE_REVERSED if is_full else EventType
  .TREASURY_FEE_ADJUSTED` ternary in `reverse_settlement` makes `treasury.fee_adjusted`
  permanently invisible to it — a static-scanner false negative, not a code defect; documented in
  `docs/technical/treasury/events.md` rather than "fixed" by splitting the ternary into two
  literal publish calls just to satisfy the scanner).

- feat(financial architecture program, F6, Task 19): Settlement API — `POST /settlements`
  (`treasury.confirm`), `POST /settlements/{id}/reverse` (`treasury.reverse`), `GET /settlements`
  (`treasury.read`); new `treasury/schemas.py` request/response models
  (`SettlementConfirmRequest`/`SettlementReverseRequest`/`SettlementResponse`/
  `SettlementReversalResponse`/`SettlementSelection`) and `SettlementService.list_settlements`
  (most-recent-first, no cursor pagination — settlements are low-volume compared to treasury
  entries, so the account-statement page's own cursor mechanism isn't proportionate here). Both
  idempotency-key fields are capped at 87 chars (not the column's own 100) to leave room for the
  longest derived leg suffix each service call appends internally (`:clearing_net`/
  `:clearing_fee`, 13 chars), same reasoning as `TransferRequest.idempotency_key`'s existing
  94-char cap. `reversal_type` has no default on `SettlementReverseRequest` either — Pydantic
  rejects a request omitting it with 422 before the handler body ever runs, the explicit
  requirement this task's own brief named. `confirm_settlement`/`reverse_settlement` raise plain
  `ValueError` for most validation failures (never wrapped in `HTTPException` at the service
  layer, unlike every exception this router previously only needed to catch
  `TreasuryIdempotencyConflictError` for) — both new endpoints add an explicit `except ValueError`
  mapping to 422, since an uncaught `ValueError` would otherwise reach `app/main.py`'s global
  handler and surface as an unhandled 500. `SettlementFullyConsumedError` (also a `ValueError`
  subclass, so caught first) maps to 409 instead, since "nothing left to reopen" is a conflict
  with the settlement's current state, not a malformed request — its own message already names
  the blocking refund(s) (Task 18), so the 409 body does too with no extra structuring needed.
  Found and fixed a stale planning artifact while documenting this: `docs/technical/treasury/
  permissions.md` had guessed the confirm endpoint's path as `POST /settlements/{id}/confirm`
  back when `treasury.confirm`/`treasury.reverse` were first granted (Task 10, before either
  endpoint existed) — the real shape is `POST /settlements` (confirming creates a new resource,
  it doesn't act on an existing settlement id); corrected.

- feat(financial architecture program, F6, Task 18 — highest-risk task in the plan):
  `SettlementService.reverse_settlement` (`settlement.py`) undoes a confirmed settlement's
  `bank_net` deposit, type-distinguished (`correction` vs `processor_reversal`) and
  fee-reversibility-aware. `B_remaining = net_amount - Σ(fund_consumptions against the bank_net
  leg)`; zero remaining raises `SettlementFullyConsumedError` naming the blocking refund(s).
  Otherwise: a **positive** `FundConsumption` (`consumer_type="settlement_reversal"`) against the
  `bank_net` leg drives its own remaining availability to exactly zero (re-derived explicitly, not
  assumed, after an earlier design revision used a negative entry there — the sign a second
  architecture review caught as wrong, since a negative entry would let repeated reversal
  requests increase apparent availability without bound instead of being rejected); a confirmed
  `reversal_out` outflow undoes the bank deposit; a new, *pending* `reversal_in` inflow
  (`B_remaining + fee_to_reverse`) on the clearing account is the one and only place reopened
  money is represented — the original consumed entries are never touched, and
  `outstanding_clearing_balance` needs no special-cased term for the reopened amount (the fix for
  an earlier design's double-counting defect, deleted outright rather than patched). New migration
  `tre_0013` widens `ck_treasury_entries_kind` for `reversal_out`/`reversal_in`;
  `TreasuryService._SIGN` gains both (the outflow genuinely load-bearing).

  `CardSettlement` gains writers for every reversal column that existed unused since Task 6:
  `status` (`'reversed'`/`'partially_reversed'`), `reversed_amount` (this call's own `B_remaining`,
  an assignment per the task brief's own wording, not a running total), `fee_reversed_amount`
  (additive), `reversal_type`, `reversal_reason`, `reversed_at`, `reversed_by`,
  `reversal_idempotency_key`. Publishes `EventType.TREASURY_FEE_REVERSED` (full fee reversal) or
  `EventType.TREASURY_FEE_ADJUSTED` (partial waiver) whenever `fee_to_reverse > 0`, payload-only
  (same `fee_amount`/`currency`/`settled_at` shape as `TREASURY_FEE_RECORDED`), zero import of or
  call into `expenses`. `Payment`/`Refund` are never touched — no import of `payments` at all.

  Idempotent the same shape as `confirm_settlement`: the settlement row and its `bank_net` leg are
  locked `FOR UPDATE` first; a replay (same `reversal_idempotency_key`) is detected *before*
  `B_remaining` is recomputed (otherwise an ordinary retry of a successful reversal would
  spuriously see "fully consumed," since the first call already drove remaining availability to
  zero) and returns the original result, reconstructed from the reversal's own two legs rather
  than trusted from the settlement's possibly-cumulative columns. **Found while implementing, not
  in the brief**: `CardSettlement`'s own attribute mutations must happen *inside*
  `async with db.begin_nested():`, never before it — the same root-`CLAUDE.md` rule stated for a
  new `db.add()`-ed row, generalized to an already-persistent object's dirtied attributes (
  `begin_nested()` auto-flushes any pending change, new or dirty, while establishing its
  SAVEPOINT, before the SAVEPOINT SQL is even sent).

  **Task 11's `update_account` deactivation guard formalized**: its inline, deliberately temporary
  `card_clearing` outstanding-balance duplicate is now a real
  `SettlementService.outstanding_clearing_balance(db, account)` method (`Σ(pending
  TreasuryEntry.amount) - Σ(FundConsumption.amount)`, no special term), called via a local import
  (breaks the `settlement.py`↔`service.py` circular import). Fixed Task 11's own comment, which
  mistakenly cited "Task 14" (a stale renumbering artifact) as the eventual canonical home — the
  real task was always this one.

  Tests (`tests/modules/treasury/test_settlement.py`, 12 new — the 11 worked examples the task
  brief names, plus one; its own prose runs to 12 distinct test names): every
  correction/processor_reversal/fee-waiver combination with hand-computed expected amounts (one
  $200/fee-$5/net-$195 settlement reused across most of them so the numbers stay comparable); a
  partial reversal after a real $50 refund (via `post_payment_refunded`, tier 2) naming the
  blocking refund; a fully-consumed rejection (nothing written, settlement read back unchanged);
  a same-key replay that writes nothing a second time and never re-publishes the fee event; the
  direct sign-regression proof
  (`test_a_second_independent_reversal_attempt_after_the_first_succeeded_computes_zero_remaining_
  and_is_rejected` — reads the first reversal's own `FundConsumption` row and asserts it is
  `+100.000`, then confirms a second, independent reversal attempt against the same settlement is
  correctly rejected); the `Payment`/`Refund`-untouched proof (real rows, re-read fresh after a
  real reversal); the double-counting-defect-is-gone proof via `outstanding_clearing_balance`; and
  the `TREASURY_FEE_REVERSED`/`TREASURY_FEE_ADJUSTED` payload-only event proof. Full module
  regression after this task: `tests/modules/treasury/` 174 passed (169 fast + 5
  `alembic_roundtrip`), zero regressions.

- fix(financial architecture program, F6, Task 15 review follow-up — two real bugs, Critical +
  Important, plus a secondary finding): `SettlementService.confirm_settlement` had three gaps a
  reviewer found and reproduced live after the initial Task 15 commit above.

  **Bug 1 (Critical) — no check that a selected source entry actually belongs to the declared
  clearing account.** `confirm_settlement` validated that `card_clearing_account_id`/
  `bank_account_id` exist, belong to the clinic, and share a currency, but never checked that
  each entry named in `selections` actually lives in the account named by
  `card_clearing_account_id`. Reviewer's live repro: two `card_clearing` accounts A and C in the
  same clinic, a $100 pending entry in A, `confirm_settlement(card_clearing_account_id=C.id,
  selections=[(entry_in_A, 50)])` — succeeded with no error. Account C (which never received any
  money) went to **-50.000**; account A (which actually holds the $100) stayed at **100.000**
  even though `fund_consumptions` recorded 50.000 as drawn down — an unbacked negative balance on
  one account and a silently-understated-but-unreflected availability on the other, breaking the
  ledger's conservation invariant with zero error raised anywhere. Fixed with one check in the
  existing per-selection validation loop (right after `_is_consumable_fund`):
  `entry.account_id != card_clearing_account_id` raises a `ValueError` naming the entry, its
  real account, and the declared clearing account.

  **Bug 2 (Important) — a `selections` list naming the same `source_entry_id` twice crashed with
  an unhandled `NoResultFound`, not a clean `ValueError`.** The per-selection loop correctly
  validated and accumulated a repeated `entry_id` into the `allocated` dict (so two valid
  sub-amounts against the same entry, each individually within remaining availability, passed
  validation fine) — but the `consumptions` list was built directly from raw `selections`, not
  the deduplicated `allocated` dict, so a repeated `entry_id` produced **two** `FundConsumption`
  rows sharing the same `(source_entry_id, consumer_type="settlement", consumer_id)` — a direct
  violation of `uq_fund_consumptions_source_consumer`. The resulting `IntegrityError` fell into
  the function's generic `except IntegrityError` handler, which assumes any `IntegrityError`
  there means an idempotency-key race and does `.scalar_one()` against `CardSettlement` by that
  key — but since the whole `begin_nested()` savepoint had rolled back and nothing was ever
  committed under that key, that query found zero rows and raised an unhandled
  `sqlalchemy.exc.NoResultFound` instead of the `ValueError` the module's own raise-not-swallow
  contract requires. Fixed by deriving `consumptions` from `allocated.items()` instead of raw
  `selections` — `allocated` already correctly sums every sub-amount against a repeated entry_id
  into one total, so one `FundConsumption` row per distinct source entry (for its *total*
  allocated amount) is both correct accounting (a legitimately repeated-entry input collapses to
  one consumption of the summed amount, not two rows of the sub-amounts) and avoids the
  constraint collision entirely. Checked every existing test for an assumption of
  one-row-per-`selections`-tuple before changing this — none made that assumption; `selections`
  was always meant to represent draws against *distinct* funds.

  **Secondary finding (also fixed) — no validation that `card_clearing_account_id`/
  `bank_account_id` actually have `kind="card_clearing"`/`kind="bank"`.** Only clinic-membership
  and shared currency were checked. Added a `kind` check for each account, right after its own
  existence/clinic check, raising a clean `ValueError` naming the account and its actual `kind`.

  Tests (`tests/modules/treasury/test_settlement.py`, 4 new):
  `test_selection_naming_an_entry_from_a_different_clearing_account_raises_value_error`
  (reproduces the reviewer's exact two-`card_clearing`-account repro; confirmed pre-fix to
  "DID NOT RAISE" — the defect was real, not hypothetical — and additionally asserts zero
  `CardSettlement`/`TreasuryEntry`/`FundConsumption` rows exist afterward and both accounts'
  balances are untouched, proving the rejected attempt was never partially applied);
  `test_duplicate_source_entry_id_in_selections_collapses_to_one_fund_consumption` (confirmed
  pre-fix to crash with `NoResultFound`, not `ValueError`; post-fix asserts the settlement
  succeeds, exactly one `FundConsumption` row exists with the summed 100.000 total, and all three
  legs reflect the correct combined `gross_amount`/`net_amount`); `test_card_clearing_account_id_
  of_wrong_kind_raises_value_error` and `test_bank_account_id_of_wrong_kind_raises_value_error`
  (each confirmed pre-fix to "DID NOT RAISE"). Full regression after all three fixes:
  `tests/modules/treasury/test_settlement.py` 20/20 passed (16 original + 4 new, unchanged);
  full `tests/modules/treasury/` 162/162 passed (157 fast + 5 `alembic_roundtrip`), zero
  regressions.

- feat(financial architecture program, F6, Task 15): `SettlementService.confirm_settlement`
  (`settlement.py`, new file) is the write side of `CardSettlement`/`FundConsumption`
  (`tre_0008`, F6 Task 6 — schema only until now). Posts exactly three `TreasuryEntry` legs per
  settlement, all sharing one `group_id`: `clearing_net`/`clearing_fee` (outflows from
  `card_clearing_account_id`, `kind="settlement_out"` — the purpose distinction between the two
  lives in each leg's own derived idempotency-key suffix, not in `kind`) and `bank_net` (the
  inflow into `bank_account_id`, `kind="settlement_in"`) — the leg `posting
  ._lock_funding_sources` (refund funding's tier 2) depends on, via
  `source_type="settlement" AND status="confirmed" AND origin_payment_id=<payment_id>`. New
  migration `tre_0012` widens `ck_treasury_entries_kind` to add both kinds (also mirrored in the
  model's own `CheckConstraint`, which `Base.metadata.create_all()`-built test schemas read
  directly). `TreasuryService._SIGN` gains `settlement_out` (load-bearing, negative) and
  `settlement_in` (documentation only, same shape as `payment_in`/`payment_out` before it).

  **Zero-amount legs are omitted, never posted** — found while implementing, not in the task
  brief: `TreasuryEntry.amount` is `CHECK amount > 0`, so a zero-fee settlement (`fee_amount ==
  0`, legal on `CardSettlement` itself) would have attempted an invalid zero-amount
  `clearing_fee` row, and an all-fee settlement (`net_amount == 0`) would have attempted two
  (`clearing_net` and `bank_net`). `confirm_settlement` now only builds a leg when its own
  amount is positive; `gross_amount` is always positive (every selection amount must be, and
  `selections` must be non-empty), so at least one leg always exists.

  **`origin_payment_id` propagation** — if every selected source entry shares one
  `origin_payment_id`, the `bank_net` leg inherits it (the common, single-payment case); if the
  selections span pending entries of *different* payments (a batch settlement), it's `NULL` —
  this is the case `posting.py`'s own "Refund funding" section named as a known limitation
  deferred to this task. Proven safe (not resolved with a new lookup mechanism, which stays
  deferred to whatever later task actually needs it): a refund of one of the batch's underlying
  payments still resolves correctly via tier 1's own, pre-existing `fund_consumptions` sum
  against that payment's *original* pending entry — the batch settlement's own consumption row
  is right there, scoped by `source_entry_id` alone, never `origin_payment_id` — never touching
  the NULL `bank_net` leg and never over/under-funding.

  **Idempotency, two layers**: `CardSettlement.idempotency_key` (globally unique) is the retry
  unit — a repeated call with the same key and the same resulting
  `clinic_id`/`card_clearing_account_id`/`bank_account_id`/`gross_amount`/`fee_amount`/
  `net_amount`/`currency` returns the original row unchanged, without re-validating availability
  against funds the original attempt already consumed (the existing-settlement check runs
  *before* the availability-validation step, mirroring `posting.post_payment_refunded`'s own
  replay-before-tiering order — required so a full settlement's own retry doesn't spuriously
  fail against its own already-consumed availability). A key reused with different content
  raises `TreasuryIdempotencyConflictError`. Each of the three legs *additionally* carries its
  own derived key (`f"{idempotency_key}:clearing_net"` / `":clearing_fee"` / `":bank_net"`) — the
  "two keys for three legs" gap the task brief named explicitly, now one key per leg, each
  independently verifiable.

  Validation (all plain `ValueError`, raised uncaught): every selected source entry must exist,
  belong to this clinic, and be a genuinely consumable fund (`posting._is_consumable_fund`'s
  exact rule, imported directly rather than duplicated); each selection's amount is checked
  against that entry's own remaining availability (`posting._consumed_by_source`, imported
  directly); `fee_amount >= 0` and the derived `net_amount >= 0`; both accounts must belong to
  this clinic and share one currency.

  **Tests** (`tests/modules/treasury/test_settlement.py`, new file, 16 tests): full/partial
  settlement with correct resulting balances; three distinct, individually-read-back leg keys;
  the single-payment tier-2 interop proof (confirms a real `posting.post_payment_refunded` call
  draws from the new `bank_net` leg, not tier 1 or tier 3); the batch/NULL-`origin_payment_id`
  case described above; idempotent retry and same-key-different-content conflict; the event
  publish (payload-only, no `expenses` import); six validation-failure cases; and a real
  two-connection concurrency test proving the `FOR UPDATE` lock over selected source entries
  prevents two concurrent settlements from jointly over-consuming the same pending entry (one
  commits, the other's own availability re-check after the lock correctly rejects it — the
  timing assertion confirms it genuinely blocked rather than resolving by luck). Full module
  regression after this task: `tests/modules/treasury/` 158 passed (153 fast + 5
  `alembic_roundtrip`), zero regressions.

- feat(financial architecture program, F6, Task 14): `post_payment_recorded`/
  `post_payment_refunded` (Tasks 12/13) are now actually reachable from the real event bus — new
  `treasury/events.py` with two transactional (`db`-declaring) subscribers,
  `on_payment_recorded`/`on_payment_refunded`, registered via a new
  `TreasuryModule.get_event_handlers()` against `EventType.PAYMENT_RECORDED`/
  `EventType.PAYMENT_REFUNDED`. Payload-only, same convention as `posting.py` itself: `events.py`
  imports nothing from `payments`, and `treasury.manifest.depends` stays `[]`. Neither handler
  catches anything — a posting failure propagates and aborts the whole publisher transaction
  (ADR 0019), matching `posting.py`'s own "raise-not-swallow" module docstring. Deliberately does
  **not** yet subscribe to any expense/fee event (`EXPENSE_RECORDED`/`TREASURY_FEE_*`) — those
  publishers don't exist until Task 23 of this same program; subscribing now would leave this
  commit in a broken intermediate state, not add real coverage.

  **Prerequisite fix, found during this task's own investigation, not in the task brief**:
  `payments/workflow.py`'s `record_payment` published `EventType.PAYMENT_RECORDED` with no `db=`
  at all (`app/modules/payments/workflow.py:336-363`, before this fix) — unlike its own
  `PAYMENT_REFUNDED` publish call a few hundred lines later (`:600-613`), which already passed
  `db=db`. `EventBus.publish` (`app/core/events/bus.py`) raises `RuntimeError` immediately, for
  *every* event of that type system-wide, the instant any subscriber to an event declares a `db`
  parameter while the publisher offers none — so treasury's new transactional handler could not
  be registered against `PAYMENT_RECORDED` until this was fixed first. Confirmed via
  `grep -rn "PAYMENT_RECORDED" app/modules/*/` that `notifications.on_payment_recorded` was the
  *only* existing subscriber before this change, and that it declared no `db` parameter (own-
  session, by design at the time — see its own corrected docstring in `notifications/handlers.py`),
  so adding `db=db` to the publish call was purely additive at the time: `_wants_db` inspects each
  handler's own signature, so the notifications handler kept being invoked exactly as before
  (`handler(data)`, no `db` kwarg). **Stale as of 2026-12-23**: registering `treasury` as a second,
  transactional (raise-not-swallow) subscriber to the same event, running *after* notifications'
  own own-session subscriber, is exactly what turned out to make that own-session shape unsafe —
  see `notifications/handlers.py`'s `on_payment_recorded` docstring and `notifications/CLAUDE.md`
  for the fix (converted to `begin_nested()` on the publisher's own session; no treasury-side code
  changed). See `payments/CHANGELOG.md` and `notifications/CHANGELOG.md` for the corresponding
  entries in those modules.

  **Tests** (`tests/modules/treasury/test_events.py`, new file, 5 tests) — deliberately go
  through the real `payments.workflow.record_payment`/`refund_payment` and the real,
  process-global `event_bus` (unlike `test_posting.py`/`test_refund_posting.py`, which call
  `posting.py`'s functions directly with a hand-built payload) — proving the *wiring*, not
  re-proving the cascade arithmetic those two files already cover exhaustively:
  a real cash payment posts exactly one confirmed entry and a real card payment posts exactly one
  pending entry; a real refund posts the correct outflow leg against the same account the
  original payment landed in; a posting failure (`post_payment_recorded` monkeypatched to raise)
  rolls back the *whole* payment — proven via a genuinely independent `async_session_maker`
  connection (not the shared test fixture session) so commit/rollback behave exactly like
  production, and a second, separate connection confirms the `Payment` row is truly gone from
  the database, not merely absent from one session's identity map; and, with treasury's own
  handlers temporarily unsubscribed (restored in a `finally` block — no project-wide `event_bus`
  test-isolation fixture exists, confirmed by grep before relying on one), `record_payment` still
  succeeds completely normally with zero treasury entries created, proving treasury's presence is
  additive and its absence breaks nothing. Full regression after this task: `tests/modules/
  treasury/` 136 passed (131 fast + 5 `alembic_roundtrip`), `tests/modules/payments/` 73 passed,
  `tests/modules/notifications/` unaffected (docstring-only change there), zero regressions.

- fix(financial architecture program, F6, Task 13 — task review findings, both Important):
  `post_payment_refunded` had two gaps found during review of the tier-1 correction above.

  **1. The explicit-funding path had no serialization point at all.** The cascade path's two
  concurrent-cascade-calls race was already closed (`_lock_funding_sources`'s `FOR UPDATE` on the
  payment lineage, taken before either call's own `_existing_refund_legs` replay check), but the
  `explicit_funding` branch (lines 231-253 before this fix) took no lock of any kind. Concrete
  failure: an operator posts `explicit_funding=[(A, 100)]` for `refund_id=R` at the same instant
  the real cascade (no explicit funding) runs for the same `R` — different idempotency keys
  (`refund:R:explicit:{A}` vs `refund:R:clearing`) mean neither call's uncommitted row is visible
  to the other's replay check, so both commit: refund `R` funded twice for 200 against a 100
  refund. Fixed with a Postgres advisory transaction lock keyed on `(clinic_id, refund_id)` —
  `func.pg_advisory_xact_lock(func.hashtextextended(f"{clinic_id}:refund:{refund_id}", 0))`, same
  idiom as `routing._create_default_account` / `core.utils.currency
  .lock_organization_currency_change` — taken at the very top of `post_payment_refunded`, before
  either branch does anything. Scoped to this one refund's own lineage only (never a broader lock
  that would serialize unrelated refunds against each other); **additional** to, not a
  replacement for, the existing `FOR UPDATE` row lock (which still does its own real work:
  letting the cascade's tier-1/tier-2 availability computation see prior consumption correctly).
  Proven with a real two-connection test (two separate engines/sessions, one call's transaction
  deliberately held open after posting but before commit while the other starts and blocks):
  `tests/modules/treasury/test_refund_posting.py::
  test_concurrent_explicit_and_cascade_refunds_for_the_same_refund_id_fund_exactly_once` — asserts
  both calls commit (the second as an idempotent replay, not a rejection), both agree on the exact
  same persisted leg ids, the refund's total posted amount is exactly 100.000 (never 200.000), and
  the second call genuinely blocked for roughly the first's hold duration before resolving.

  **2. A zero-tier-1-candidate refund fell through to tier 3 with no signal at all.**
  `post_payment_recorded` guarantees exactly one `source_type='payment'` entry per payment
  (`idempotency_key=f"payment:{payment_id}"`), so after the tier-1 correction above (tier 1 now
  matches regardless of status), `_lock_funding_sources` returning zero rows for a real
  `payment_id` is itself an anomaly — out-of-order event delivery, a failed earlier posting, or a
  refund of a payment that predates treasury's installation in this clinic — not a legitimate
  "nothing to see here." Before this fix the tiered loop simply did nothing and the full refund
  amount silently fell through to tier 3 (the generic bank account) — exactly the misattribution
  class the tier-1 fix above exists to eliminate, just with zero observability. Fixed by logging a
  `logger.warning(...)` (module-level `logger = logging.getLogger(__name__)`, lazy `%s`
  formatting, same convention as `notifications/service.py`) naming the payment/clinic/refund ids
  whenever `_lock_funding_sources` returns empty — **never raises**: a payment genuinely predating
  treasury installation is a legitimate, non-exceptional case, and blocking the refund would be
  worse than paying it from the general bank account. Behavior is otherwise unchanged — the refund
  still completes in full, entirely from tier 3, with no `FundConsumption` row. Tests:
  `test_a_payment_with_no_treasury_entry_at_all_logs_a_warning_and_still_refunds_from_tier_three`
  (warning fires, refund still completes correctly) and its negative control,
  `test_a_payment_with_a_real_treasury_entry_logs_no_warning` (the ordinary case logs nothing at
  WARNING or above).

  Full module regression after both fixes: 136/136 passed (131 fast + 5 `alembic_roundtrip`),
  zero regressions.

- fix(financial architecture program, F6, Task 13 — money misattribution, found and fixed within
  the same task): `post_payment_refunded`'s tier 1 matched only
  `source_type='payment' AND status='pending'`, but `post_payment_recorded` posts `pending`
  **only for `card`** — cash, insurance, upi, netbanking and other all post `confirmed`. For every
  one of those methods tier 1 matched nothing, tier 2 matched nothing (they have no settlement
  concept at all), and the refund fell through to tier 3: **a $50 cash refund was paid out of the
  clinic's generic routing-default bank account, reducing the bank balance while the cash drawer
  the money actually came from was left untouched.** Worked example, 200.000 cash payment + 50.000
  refund — before: cash `200.000`, bank `-50.000`; after: cash `150.000`, bank `0.000`.

  **Two-part fix; the second part is not optional.** (a) Tier 1's membership is now
  `source_type='payment'` with **no status condition** (the `status='confirmed'` condition stays on
  the `settlement` branch, where it is the only status that type ever has). (b) A `FundConsumption`
  is now written only when the source is genuinely a consumable fund — new `_is_consumable_fund`,
  mirroring `fn_check_fund_consumption_bounds()`'s own rule (`status='pending'` **or**
  `source_type='settlement'`). Part (a) alone fixes the account but then attempts a consumption
  against a confirmed entry, which the Task-6 trigger **refuses** — confirmed live against the real
  migrated schema, not reasoned about: `fund_consumptions: source treasury entry … is not
  consumable (status=confirmed, source_type=payment)`. That half-fix passes every `create_all` test
  and turns every cash refund into a hard failure in production.

  Writing no consumption row for a confirmed entry is also the semantically correct answer, not
  merely the one the database allows: `fund_consumptions` tracks availability of money **not yet in
  its final place**, and a confirmed cash payment's money is already in its final account — its
  availability *is* that account's derived balance. The over-refund guarantee lives upstream, where
  it belongs: `payments.refund_payment` enforces
  `already_refunded + other_reserved + amount <= payment.amount` under a row lock on the payment.

  **Card behaviour is unchanged** — a card payment's own entry is `pending` already, so tier 1
  picks it up under either filter; every pre-existing card/settlement test passes untouched.

  Tests: 3 new (`test_cash_refund_draws_from_the_same_cash_account_the_payment_posted_into`,
  asserting the outflow's `account_id` equals the original entry's *and* the derived balances
  `150.000`/`0`; `test_bank_routed_method_refund_draws_from_the_same_account_the_payment_posted_into`
  — the `other` method, with the payment recorded into a non-default "Insurance Receipts" account so
  tier 1 is genuinely distinguishable from tier 3, proving the fix generalizes rather than patching
  the cash case; `test_a_confirmed_original_entry_funds_tier_one_without_a_fund_consumption_row`),
  **plus the first `alembic_roundtrip`-marked test in this file** —
  `test_cash_refund_posts_cleanly_against_the_real_migrated_schema_with_its_bounds_trigger`, which
  runs the real cash-payment → cash-refund sequence through real sessions on a genuinely migrated
  database. That test exists because the `create_all` blind spot is exactly what let the half-fix
  look correct: it is the only one of the 16 that fails on part (b) being missing. Module
  regression: 128 passed (unmarked) + 5 passed (`alembic_roundtrip`).

- feat(financial architecture program, F6, Task 13): `post_payment_refunded(db, payload,
  explicit_funding=None)` (`treasury/posting.py`) — the refund-funding cascade, the counterpart to
  Task 12's `post_payment_recorded`. Payload-only (the real `PAYMENT_REFUNDED` event,
  `payments/workflow.py:613-628`), returns `list[TreasuryEntry]` (a refund can need several legs);
  wiring it to the real `payment.refunded` subscription is still Task 14.

  **Resolution order.** An `explicit_funding` list of real `(account_id, amount)` pairs wins
  outright: each account must exist, be active, belong to this clinic and match the refund's
  currency, and the amounts must sum **exactly** to the refund amount — any failure is a plain
  `ValueError` and nothing is posted, never a silent fallback to automatic routing (the same
  contract `routing.resolve_account`'s own override path enforces). Otherwise the three-tier
  cascade runs: **tier 1** the payment's own unsettled pending clearing entry, **tier 2** this
  payment's confirmed settlement bank leg(s) oldest-settlement-first (FIFO by `at`), **tier 3**
  the clinic's routing-default `bank` account for the currency. Tiers 1-2 each fund
  `min(still_unfunded, entry.amount - Σ fund_consumptions)` and record a **positive**
  `FundConsumption` (a refund draw-down consumes availability exactly like a settlement's does —
  only a reversal ever restores); tier 3 records **none**, because it is an ordinary withdrawal
  rather than the draw-down of a specific prior inflow. Leg keys:
  `refund:{refund_id}:clearing`, `refund:{refund_id}:bank:{settlement_entry_id}` (one per
  contributing settlement — a refund spanning two settlements gets two distinct keys, never one
  merged leg), `refund:{refund_id}:bank:general`, `refund:{refund_id}:explicit:{account_id}`.

  **Why tier 3 exists at all (the plan's own Review Focus #1)**: a processor fee means the bank
  never received the full gross, so tiers 1-2 alone cannot fund a *full* refund of a settled
  payment — $200 collected, $5 fee, $195 settled, $200 refunded needs the last $5 from the
  clinic's general funds. Without tier 3 that refund would be impossible to post.

  **Not proportional.** $200 payment, $120 settled / $80 still pending, $50 refund → **$50
  entirely from clearing**, not a 60/40 split. Unsettled money is drawn first, in full, before
  any settled bank leg is touched.

  **Locking.** Tier 1's and tier 2's candidates are selected and locked `FOR UPDATE` in **one**
  statement ordered by `id` ascending — a single deterministic order across both tiers, so a
  concurrent refund/settlement on the same lineage can never take them in the opposite order and
  deadlock. Availability is computed only *after* the lock, so a refund that went second sees what
  the first already consumed. Proven with a real two-connection test, and confirmed to actually
  depend on the lock by removing `.with_for_update()` and re-running: two concurrent 150.000
  refunds then consumed **300.000** against a 200.000 clearing entry (both read `SUM = 0` from
  their own READ COMMITTED snapshot); with the lock, the second correctly sees 50.000 remaining,
  takes it, and draws the other 100.000 from tier 3 — total consumed exactly 200.000, both refunds
  still funded in full.

  **Idempotent as a whole unit, not merely per leg.** Per-leg keys alone are *not* sufficient:
  once the first delivery has drawn a tier to zero, re-running the cascade would skip that tier and
  fund the same money from a different tier under a different key, colliding with nothing. So the
  replay check (every entry already posted for this `refund_id`; total must match the refund
  amount, else `TreasuryIdempotencyConflictError`) runs **after** the locks are taken — therefore
  after any concurrent first delivery has committed and become visible. Each leg additionally
  follows the established `begin_nested()` + unique-key pattern (`db.add()` inside the savepoint,
  never a plain `db.rollback()` on conflict, re-read and compare), against the real
  `uq_treasury_entries_clinic_idempotency` index and `fund_consumptions`' own
  `uq_fund_consumptions_source_consumer`.

  `created_by` is deliberately **not** set from the payload's `refunded_by`: it is an FK to
  `users.id`, and a second `IntegrityError` source inside the exact `except` branch that
  implements idempotency would make a genuine FK failure indistinguishable from a key collision.
  The acting user is already recorded authoritatively on the `payments.Refund` row itself.

  **New migration `tre_0011`** widens `ck_treasury_entries_kind` to add `payment_out` — the
  symmetric outflow `tre_0010` explicitly deferred to this task. `TreasuryService._SIGN` gains
  `"payment_out": -1`, which unlike `payment_in`'s positive entry is genuinely load-bearing:
  `balances()` derives its negative-kind list from exactly that dict, so an omission would have
  made every refund *increase* the account's balance.

  Tests: `tests/modules/treasury/test_refund_posting.py` (12 new) — the five worked examples
  (clearing-only; second-refund-sees-reduced-remaining, deliberately using a $180 second refund
  rather than the $40 that would discriminate nothing; after-full-settlement; after-partial-
  settlement-not-proportional; the fee-shortfall full refund with two *different* bank accounts so
  "tier 3 resolved the ordinary account" is actually observable), two-settlements-two-keys (with
  the newer settlement inserted first, so FIFO is proven to be by `at` and not by insertion
  order), explicit funding used verbatim, explicit funding rejected on a bad sum and on a
  foreign-clinic/wrong-currency/nonexistent account, idempotent-as-a-unit on the multi-leg
  fee-shortfall case, a mismatched-amount replay conflict, and the real two-connection race above.
  Settlement fixtures are built **ORM-direct** — `SettlementService.confirm_settlement` is Task 15
  and does not exist yet; what a confirmed settlement leaves behind in the schema does (`tre_0008`),
  and that is what the tests construct. Plus 2 new `test_migrations.py` tests (the widened CHECK
  accepts `payment_out`; a `payment_in` of 100.000 followed by a `payment_out` of 25.000 derives a
  balance of 75.000, not 125.000 — the half a CHECK-constraint test alone would miss). Full module
  regression: 125 passed (unmarked) + 4 passed (`alembic_roundtrip`, including the real uninstall
  round-trip that now walks `tre_0011` up and back down), zero regressions.

- fix(tests): `test_treasury_uninstall_roundtrip_is_branch_scoped`'s downgrade loop was bounded at
  `range(10)` while the treasury branch reached 11 revisions with `tre_0011` — the loop stopped one
  step short of the table-dropping revision and the test failed with "treasury tables survived full
  downgrade," which is a stale guard rather than a real uninstall defect. Exactly the same
  stale-step-count defect already repaired once in `whatsapp_kapso` after `wak_0011`. Raised to a
  generous `range(50)` with a comment stating it is a runaway guard and **not** a step count, so no
  future revision has to touch it again.

- feat(financial architecture program, F6, Task 12): `TreasuryPostingService.post_payment_recorded`
  (`treasury/posting.py`) — the first payment-posting service code in the F6 program. A plain,
  payload-only, directly-testable function (`post_payment_recorded(db, payload) -> TreasuryEntry`);
  wiring it to the real `payment.recorded` event-bus subscription is a later task (14), not this
  one. Routes the payload's `method` through `routing.METHOD_TO_KIND` → `resolve_account` to find
  the destination account, posts `status="pending"` for `card` (pending-settlement,
  `card_clearing`-kind account) and `"confirmed"` for every other method, tags the entry
  `source_type="payment"`/`source_id`/`origin_payment_id=payment_id`. Idempotent via
  `idempotency_key=f"payment:{payment_id}"` against the real, pre-existing
  `uq_treasury_entries_clinic_idempotency` partial unique index — `db.add()` happens **inside**
  `begin_nested()`, never before it, and a conflict re-reads and compares content: a matching
  replay returns the existing row, a mismatched one raises `TreasuryIdempotencyConflictError`
  (409), never a silent return of stale/wrong data. Raise-not-swallow: nothing in this function
  catches any exception except that one deliberate idempotent-replay case — an unmapped payment
  method (`KeyError`) or a genuine `resolve_account` routing failure (`ValueError`) propagates
  uncaught, aborting the whole caller transaction (ADR 0019).

  **Found and fixed as part of this task, not a separate follow-up**: `TreasuryEntry.kind`'s
  CHECK constraint (`ck_treasury_entries_kind`) only allowed `transfer_out`/`transfer_in`/
  `correction_in`/`correction_out`/`opening` before this task — none of which correctly
  describes a payment inflow (mislabeling a payment as a manual `correction_in` or as an
  `opening` balance would corrupt the ledger's own audit trail). New migration `tre_0010` widens
  the CHECK to add `payment_in`, following the existing `{noun}_{direction}` naming convention
  (`transfer_in`/`correction_in`). No column-width change needed (`kind` was already
  `String(16)`). `TreasuryService._SIGN` gained an explicit, self-documenting `"payment_in": 1`
  entry — purely for readability; `balances()`'s own `case()` already defaults every kind absent
  from that dict's negative keys to a positive sign, so behavior is unchanged. A future
  payment-side outflow (e.g. a refund posting, F6 Task 13) will need its own symmetric
  `payment_out` kind — deliberately **not** added here, since nothing in this task's scope
  writes one yet.

  Tests (`tests/modules/treasury/test_posting.py`, 5 new): `test_cash_payment_posts_one_
  confirmed_entry`, `test_card_payment_posts_one_pending_entry`, `test_duplicate_delivery_
  posts_once_via_the_real_unique_constraint_inside_begin_nested` (calls the function twice with
  an identical payload — chosen over a two-connection concurrency test because the
  implementation has no pre-check SELECT at all, so the second call's flush genuinely collides
  with the first's inside the same transaction, exercising the real `IntegrityError` branch, not
  a short-circuiting guard), `test_same_payment_id_different_amount_raises_conflict_not_silent_
  success`, `test_unresolvable_currency_raises_and_is_not_swallowed` (constructs the one real
  reachable `resolve_account` failure mode — multiple eligible accounts with none flagged
  default — since Task 9's auto-create-default design means a brand-new currency is never
  literally "unresolvable"; see the test's own docstring for the full reasoning). Plus 2 new
  migration tests (`tests/modules/treasury/test_migrations.py`) asserting the widened CHECK
  accepts `payment_in` and still rejects a bogus value. Full `tests/modules/treasury/` regression:
  111 passed (unmarked) + 4 passed (`alembic_roundtrip`-marked, including the real uninstall
  round-trip that walks `tre_0010` up and back down), zero regressions.

- fix(financial architecture program, F6, third and final layer of the KWD/BHD/OMR precision
  fix, after `tre_0006`'s DB widening and the `5b7cec37`/`8017700f` service-layer quantize
  fixes below): `AccountCreate.opening_balance`, `TransferRequest.amount`, and
  `CorrectionRequest.amount` in `app/modules/treasury/schemas.py` still hardcoded
  `max_digits=12, decimal_places=2` — the OLD, narrower precision — even after
  `TreasuryEntry.amount`/`TreasuryAccount.opening_balance` were widened to `Numeric(13, 3)`
  and the service layer was fixed to quantize to the account's own currency precision. A real
  HTTP client submitting a genuine 3-decimal KWD/BHD/OMR amount (e.g. `"12.345"`) got a 422
  from Pydantic validation *before the request ever reached the already-fixed service-layer
  code* — the entire widening effort (migration + two service fixes) was unreachable from real
  traffic. Fixed by widening all three fields to `max_digits=13, decimal_places=3` (matching
  the DB columns exactly) and raising `TransferRequest`/`CorrectionRequest`'s `le` bound from
  `9999999999.99` to `9999999999.999` (still 10 integer digits + 3 decimals = 13 total,
  matching `max_digits=13`). **Division of responsibility, stated explicitly in a comment at
  each of the three fields**: the schema's only job is to stop rejecting a value the DATABASE
  can legitimately hold — it is deliberately NOT currency-aware (no account is loaded yet at
  Pydantic-validation time, so the schema cannot know a given amount's real currency). The
  actual per-currency rounding (still 2 decimals for USD, 3 for KWD) is applied afterward by
  the already-fixed service-layer quantize logic; the schema and the service have two
  different, complementary jobs, and a future reader should not expect the schema alone to
  enforce per-currency correctness.

  Found via a pre-existing test, `test_decimal_edges_are_422_not_500`, which locked in the OLD
  (wrong) boundary — a 3-decimal `"10.005"` was asserted to be a 422. Updated it to assert the
  NEW boundary instead (3 decimals accepted, 4 decimals still rejected), rather than deleting
  its coverage. Added 12 new tests (`tests/modules/treasury/test_treasury.py`), all real
  end-to-end HTTP tests through `client`, not direct service calls — exactly the layer the bug
  lived in: `POST /accounts`/`POST /transfers`/`POST /accounts/{id}/corrections` each get a
  "3 decimals now accepted and persisted," a "4 decimals still rejected," and an
  "over-the-new-bound still rejected" case; `POST /transfers`/`POST /accounts/{id}/corrections`
  additionally get a currency-aware pair (KWD keeps its third decimal, USD still rounds to
  cents) proving the full schema→service→DB→re-read chain now actually works over HTTP, which
  is the entire point of this fix. **Incidental finding, not fixed here (separate, pre-existing
  gap, out of scope for this precision fix)**: `AccountCreate` has no `currency` field at all —
  there is no public HTTP path to set an account's currency at creation time; only
  `TreasuryService.create_account` called directly (e.g. by a reconciliation script) can. The
  two new `POST /accounts` tests above account for this directly in their own docstrings; the
  two new `POST /transfers`/`POST /accounts/{id}/corrections` currency-aware pairs work around
  it by creating their fixture accounts via `TreasuryService.create_account` directly (test
  setup only) and then exercising the actual field under test — `TransferRequest.amount`/
  `CorrectionRequest.amount` — through the real HTTP client. Full module regression (excluding
  `alembic_roundtrip`): 104/104 passed, zero regressions.

- fix(financial architecture program, F6, follow-up to the `create_account` fix below):
  `TreasuryService.transfer`/`.correct` had the exact same bug class as `create_account`'s
  `opening_balance`, in four separate places — `transfer`'s idempotency-replay comparison and its
  stored-value assignment both hardcoded `amount.quantize(Decimal("0.01"))`, and `correct`'s own
  replay comparison and stored-value assignment did too. Harmless while `TreasuryEntry.amount`
  was `Numeric(12, 2)`, but `tre_0006` widened it to `Numeric(13, 3)` for exactly this reason (a
  3-decimal currency like KWD/BHD/OMR) — these four sites kept silently discarding the third
  decimal on every transfer and manual correction, defeating that widening for the two write
  paths that matter most. Fixed with two small helpers, `_transfer_quantized_amount`/
  `_correction_quantized_amount`, each used identically for the stored value and the
  idempotency-replay comparison (so a legitimate retry's pre-quantization amount is compared
  against the exact same logic that quantized the original, never a spurious 409).
  `_correction_quantized_amount` is `create_account`'s own rule verbatim: quantize to
  `minor_unit(account.currency)` when `currency` is set, leave unquantized when it's `None`.
  `_transfer_quantized_amount` resolves the minor unit from **both** legs, since `transfer` only
  ever supports a same-currency movement today (cross-currency transfer is a separate,
  not-yet-built F6 task) — quantizes only when `from_account.currency` and `to_account.currency`
  are both set and equal; leaves the amount exactly as given when either is `None`, or (a
  data-integrity case that shouldn't occur in practice, but must not crash or guess if it does)
  the two disagree. Tests (`tests/modules/treasury/test_treasury.py`, 9 new): KWD-to-KWD transfer
  keeps its third decimal on both legs (re-read fresh, not from a cached ORM object); a transfer
  between two `currency=None` accounts round-trips exactly; a transfer between mismatched
  currencies (USD/KWD) doesn't crash and doesn't guess, storing the amount unquantized; a
  USD-to-USD transfer still rounds to cents exactly as before (`12.345` → `12.34`,
  `ROUND_HALF_EVEN`); a KWD transfer's idempotent replay (same key, same pre-quantization amount)
  is recognized as a genuine replay, not a 409; the same four scenarios (KWD round-trip,
  `None`-currency round-trip, USD still-correct, idempotent replay) for `correct`. Full module
  regression (excluding `alembic_roundtrip`): 93/93 passed, zero regressions — confirmed every
  pre-existing transfer/correct test (almost all of which never set a `currency` on their
  fixtures) sees byte-identical behavior under the new "don't quantize when currency is `None`"
  rule.

- feat(financial architecture program, F6, Task 11): `GET /accounts/eligible` (`method` +
  `currency` query params, mapped through `routing.METHOD_TO_KIND` then
  `routing.list_eligible_accounts` — reusing the same lookup automatic routing itself uses, not
  a second parallel query; an unmapped `method` is a clear 422, not a 500); `PATCH
  /accounts/{id}/set-default` (new `TreasuryService.set_default_account`) atomically clears
  `is_default` on every other account sharing the target's `(clinic_id, kind, currency)` triple
  and sets it on the target, inside one transaction — serialized by the exact same deterministic
  Postgres advisory lock key shape as `routing._create_default_account` (Task 9,
  `f"{clinic_id}:{kind}:{currency}"`) so set-default and just-in-time default auto-creation can
  never race each other for the same triple; a target with no `currency` is rejected with a
  clear 422 (mirrors `ck_treasury_accounts_default_requires_currency`, same courtesy
  `create_account` already extends for other constraints). `AccountResponse` gained `currency`/
  `is_default` so both new endpoints (and the existing `/accounts` list) can surface routing
  state without a second round trip.
- feat(financial architecture program, F6, Task 11): deactivation guard — `update_account`
  rejects (409) setting `is_active=False` on a `kind='card_clearing'` account with a nonzero
  outstanding balance (`SUM(pending TreasuryEntry.amount) - SUM(FundConsumption.amount joined
  through those entries)`), so a clinic can't deactivate a clearing account while it still has
  unsettled card funds sitting in it with no account left to settle them against. **Deliberate,
  documented interim duplication**: the brief for this task named a not-yet-built
  `SettlementService.outstanding_clearing_balance(account)` (Task 14) as the eventual canonical
  home for this formula — this task does not import or guess at that interface; the check is
  inlined here with an explicit code comment flagging it for consolidation once that service
  exists. Every other `kind` is unaffected — existing deactivation behavior (always allowed,
  regardless of balance) is preserved, confirmed by a dedicated regression test with a pending
  entry on a `bank` account.
  Tests (`tests/modules/treasury/test_account_management.py`, 9 new): eligible-accounts
  filtering (inactive excluded, cross-clinic excluded, wrong kind/currency excluded) and an
  unmapped-method 422; set-default over HTTP flips the flag; set-default with no currency is
  422; set-default's atomicity under a **real two-connection race** (one session's write left
  deliberately uncommitted while a second session's call is started on its own connection, so
  the second genuinely blocks on `pg_advisory_xact_lock` rather than merely racing the first —
  same proof shape as `test_routing.py::test_concurrent_default_creation_yields_exactly_one_
  account`); the deactivation guard's 409/success/non-card_clearing cases. Full module
  regression (including `alembic_roundtrip`-marked): 88/88 passed, zero regressions.

- feat(financial architecture program, F6, Task 10): new permissions `treasury.confirm` and
  `treasury.reverse` added for settlement confirmation/reversal operations (D4 phase). These
  permissions are exposed alongside the existing `treasury.read` and `treasury.write`;
  `manifest["role_permissions"]` unchanged (`admin` retains wildcard `*` over all treasury
  actions). Tests: `test_treasury_permissions_include_confirm_and_reverse` asserts the new
  permissions are present; `test_require_permission_treasury_confirm_rejects_write_only`
  verifies the permission catalog is correctly namespaced. Full module regression: 75/75
  passed, zero regressions.

- fix(financial architecture program, F6, standalone — found during Task 9 dispatch, not a
  numbered F6 task): `TreasuryService.create_account` hardcoded
  `opening_balance.quantize(Decimal("0.01"))` — harmless while the column was `Numeric(12, 2)`,
  but `tre_0006` widened it to `Numeric(13, 3)` specifically so a 3-decimal currency (KWD/BHD/OMR)
  doesn't round, and this one write path kept silently discarding the third decimal digit before
  the value ever reached the database, defeating that widening. Fixed per this file's own
  "Currency decimal-precision convention" rule: quantize to `core/utils/currency.minor_unit
  (row.currency)` when `currency` is set (`KWD` → `0.001`, `USD` → `0.01`, unchanged); when
  `currency` is `None` (an account created before currency reconciliation — the column is
  nullable), don't quantize at all — there is no correct precision to assume, and the raw
  `Numeric(13, 3)` column holding whatever precision the caller supplied is strictly safer than
  forcing a wrong one. Tests (`tests/modules/treasury/test_treasury.py`): a KWD account with
  `opening_balance=Decimal("12.345")` now round-trips exactly (previously silently became
  `12.340`); a `currency=None` account with the same value also round-trips exactly (previously
  also silently rounded); a USD account confirms the existing, correct 2-decimal rounding
  behavior is unchanged (`12.345` → `12.34`, `ROUND_HALF_EVEN`, confirmed independently via a
  bare `Decimal.quantize` call, not assumed). Full module regression: 77/77 passed (73 + 4
  `alembic_roundtrip`-marked), zero regressions.

- feat(financial architecture program, F6, Task 9): new `routing.py` —
  `AccountRoutingService`-equivalent module (`list_eligible_accounts`,
  `resolve_account`, `_create_default_account`), the first service-layer
  code of this program's F6 phase (every prior F6 task was schema-only).
  `METHOD_TO_KIND` is the complete `payments.PAYMENT_METHODS` → `kind`
  routing table, documented per-method in the module's own docstring:
  `cash`→`cash`; `card`→`card_clearing` (a card payment is pending-
  settlement money, not straight-to-bank, until a later settlement task
  confirms the payout); `bank_transfer`/`direct_debit`→`bank` but not
  directly reachable through this table today — both route through the
  staged-collection mechanism a later F6 task builds, and this is only
  what they resolve to *once confirmed*; `insurance`/`upi`/
  `netbanking`→`bank`, confirmed immediately but only when recording an
  actual, verified receipt (explicitly not a claims-tracking feature —
  this system has none); `other`→`bank`, confirmed immediately, with its
  risk profile stated plainly as unknowable rather than silently
  defaulted. `resolve_account` honors an explicit `override_account_id`
  only from an authorized caller (`caller_can_override=True`), and even
  then only for an active account in the same clinic matching both
  `kind` and `currency` — any mismatch raises `ValueError`, never a
  silent fallback. Without an override: one eligible account is used
  as-is; zero triggers just-in-time default creation; more than one
  requires exactly one to be flagged `is_default` (anything else is a
  defended-against data-integrity state, also `ValueError`).
  `_create_default_account` takes a deterministic Postgres advisory
  transaction lock (`func.hashtextextended(f"{clinic_id}:{kind}:
  {currency}", 0)` — the same idiom as `core/utils/currency.py`'s
  `lock_organization_currency_change`, never Python's built-in `hash()`,
  which is per-process-salted) *before* re-checking eligibility, closing
  the race where two concurrent callers both see zero eligible accounts
  and both try to create one. Tests: `tests/modules/treasury/
  test_routing.py` (10 cases) — all eight `resolve_account`/override
  scenarios, the method-routing-table structural check (every
  `PAYMENT_METHODS` value has an explicit `METHOD_TO_KIND` entry), and a
  **real two-connection** concurrency proof
  (`test_concurrent_default_creation_yields_exactly_one_account`, same
  shape as `tests/test_budget_number_lock.py`: a session's write is left
  uncommitted so the second session's call genuinely blocks on the held
  advisory lock rather than merely racing it). Verified the concurrency
  test actually depends on the lock, not just that it passes: commented
  out the `pg_advisory_xact_lock` call and re-ran — both sessions
  inserted a duplicate `"Default cash (USD)"` account, confirming the
  test catches the regression; restored the lock and confirmed the test
  passes again. Full module regression (excluding `alembic_roundtrip`):
  70/70 passed, zero regressions.

- feat(financial architecture program, F6), migration `tre_0009`: `TreasuryEntry` gains three
  nullable columns so a cross-currency transfer's two legs (`transfer_out`/`transfer_in`) can
  each record the *other* currency's own rate/amount on themselves — `fx_rate` (`Numeric(18, 6)`,
  the same exchange-rate precision already established in this program for
  `organization_exchange_rate_history.rate`/`Payment.fx_rate_applied`, **not** `Numeric(13, 3)` —
  that's this table's own money-amount precision, not a rate's), `counter_amount`
  (`Numeric(13, 3)`, matching `amount` exactly — it IS a money amount, just the other currency's
  amount on this same leg), `counter_currency` (`String(3)`, bare ISO 4217). No CHECK constraint
  and no index — not queried by, only displayed alongside, the entry they're on; any cross-field
  arithmetic validation (`amount * fx_rate = counter_amount`) belongs to the later task that
  actually writes cross-currency transfers, not this schema-only migration. Mirrors the
  `tre_0006`/CUR-04 precedent (plain nullable columns, no backfill, no row rewritten). Tests:
  `tests/modules/treasury/test_migrations.py` — both legs of a transfer pair round-trip a real
  6-decimal `fx_rate` (`89.750000`, proving the actual `Numeric(18, 6)` width rather than just
  the column's existence) plus `counter_amount`/`counter_currency`, and an ordinary same-currency
  entry (every pre-`tre_0009` insert path) reads back `NULL` on all three. Full module
  regression: 64/64 passed (60 unit + 4 `alembic_roundtrip`-marked), zero regressions.

- feat(financial architecture program, F6), migration `tre_0008`: two new tables —
  `card_settlements` and the general `fund_consumptions` ledger — plus the BEFORE INSERT trigger
  `fn_check_fund_consumption_bounds()` that enforces the ledger's core financial invariants in
  the database itself. Schema only at this revision: nothing writes either table yet
  (`confirm_settlement`/`reverse_settlement` and the refund-funding path land in later tasks of
  this same program).

  `card_settlements` — one card-processor payout: `gross_amount` (what the processor collected),
  `fee_amount` (what it kept), `net_amount` (what it deposited), the two account legs
  (`card_clearing_account_id` → `bank_account_id`, both FK `treasury_accounts.id` **ON DELETE
  RESTRICT**, same TOCTOU reasoning as `tre_0004`'s entry→account FK), `currency`, `settled_at`,
  `confirmed_by`, and a globally-unique, NOT NULL `idempotency_key` (unlike a manual transfer, a
  settlement is never recorded without one). `CHECK gross_amount = fee_amount + net_amount` is
  the settlement's own conservation rule, enforced at the database because every later task's
  arithmetic assumes it holds unconditionally. Reversals are **type-distinguished** —
  `reversal_type` is `correction` (recorded wrongly: an operator error) or `processor_reversal`
  (the processor genuinely clawed the payout back): the same shape, different financial meaning,
  and they must stay distinguishable in the audit trail forever. `reversed_amount` and
  `fee_reversed_amount` are tracked separately because a processor can hand back the gross
  without refunding its fee — hence the second CHECK, `fee_reversed_amount <= fee_amount` (it can
  only ever hand back a fee it actually charged). `reversal_idempotency_key` (nullable, UNIQUE)
  is what makes a repeated *reversal* request idempotent, independently of the original
  confirmation's own key.

  `fund_consumptions` — "this consumer drew this much from that treasury entry," deliberately
  **general-purpose** rather than settlement-specific (it replaces the narrower
  `CardSettlementAllocation` idea this program's plan originally sketched), so "how much of this
  fund is still available?" is one indexed SUM against one table instead of a per-feature bespoke
  calculation. `consumer_id` is polymorphic and carries **no FK on purpose** — it may point at a
  `card_settlements` row, at a refund (which lives in `payments`, a module `treasury` does not and
  must not depend on), or at another `treasury_entries` row; `consumer_type`
  (`settlement`|`refund`|`settlement_reversal`) names which. `amount` is **signed**: positive
  consumes availability, negative restores it, so availability is always
  `source_entry.amount - SUM(fund_consumptions.amount)` and never a stored, drift-prone running
  total. `UNIQUE(source_entry_id, consumer_type, consumer_id)` is the duplicate-delivery guard —
  a redelivered event re-attempting the same consumption collides there instead of
  double-consuming the source; its leading column also serves every availability lookup (and the
  trigger's own SUM), so no separate index on `source_entry_id` is needed.

  `fn_check_fund_consumption_bounds()` (BEFORE INSERT, FOR EACH ROW) enforces the three
  invariants a CHECK constraint cannot express, because all three need the *source row* and/or
  the rest of the ledger: **(1) clinic isolation** — `NEW.clinic_id` must equal the source
  entry's own `clinic_id`; **(2) valid direction** — the source entry must be either
  `status = 'pending'` (money posted but not yet settled) **or** `source_type = 'settlement'`,
  the OR's second half existing for exactly one case (a settlement's own bank-inflow leg is real,
  settled money — `status = 'confirmed'` from creation, never `'pending'` — yet is still a fund a
  later refund may legitimately draw against), with everything else (a plain transfer leg, a
  correction, an opening balance, a fee outflow) correctly rejected; **(3) non-negative remaining
  availability** — `source_entry.amount - (signed sum of existing consumptions + NEW.amount)` must
  stay within `[0, source_entry.amount]`, the lower bound stopping over-consumption and the
  **upper** bound stopping a wrongly-large *negative* row from restoring more than was ever
  consumed. Two details that are load-bearing rather than stylistic: the direction check is
  written NULL-safely (`source_type IS DISTINCT FROM 'settlement'`) because `source_type` is
  nullable and plain three-valued logic would turn `NOT (false OR NULL)` into `NULL`, which `IF`
  silently treats as "don't raise" — admitting every `source_type IS NULL` entry (covered by its
  own regression test); and the function takes `FOR NO KEY UPDATE` on the source entry before
  reading the ledger, so two concurrent consumptions against the same source serialize instead of
  both passing a stale availability check and jointly over-consuming (`FOR NO KEY UPDATE` rather
  than `FOR UPDATE`: the weakest lock that still conflicts with itself, and the only one that
  does not conflict with the `FOR KEY SHARE` lock the `source_entry_id` foreign key itself takes
  on that same parent row). **That serialization is proven, not asserted** — see the
  concurrency-test entry below. `CREATE OR REPLACE FUNCTION`, never a bare `CREATE` — precedent
  and full reasoning in core migration `0025`.

  Tests: 14 new cases in `tests/modules/treasury/test_migrations.py` (both CHECK constraints
  rejecting and *not* over-rejecting at the real `Numeric(13, 3)` boundary, reversal-key
  uniqueness, a settlement with two consumptions summing exactly to its gross, over-consumption
  rejected at +0.001 past exhaustion, a +145.000/−145.000 pair restoring availability to exactly
  the original amount — proven both by the signed sum being exactly `Decimal("0")` and by a fresh
  full-amount draw then being accepted — over-restoration rejected, both halves of the direction
  check (`source_type='expense'` and `source_type IS NULL`) rejected, a settlement's own bank leg
  accepted, cross-clinic rejected, duplicate consumer rejected, invalid `consumer_type`
  rejected). **The trigger tests install the migration's own exported DDL constants** rather than
  assuming the trigger is present: `db_session` builds its schema via
  `Base.metadata.create_all()`, which by construction knows nothing about a raw-SQL
  function/trigger created in an `op.execute(...)` — the exact trap documented in
  `tests/test_organization_currency_concurrency.py`, whose first version "passed" while the
  trigger never fired at all. Verified the tests genuinely depend on the trigger by running them
  once with the installation disabled: exactly the five trigger-enforced cases failed with "DID
  NOT RAISE", the nine constraint-level cases still passed. Also re-ran the
  `alembic_roundtrip`-marked `test_alembic_model_parity.py` (real `alembic upgrade heads` on a
  scratch database — zero model/migration drift for either new table) and
  `test_uninstall_roundtrip.py` (its `TRE_TABLES` set widened to the four tables), and confirmed
  against the real migrated dev database that `pg_proc`/`pg_trigger` actually carry the function
  and trigger and that a live over-consumption attempt is refused with the expected message
  (probe run inside an explicit `ROLLBACK`; nothing persisted).

- test(financial architecture program, F6): new
  `tests/modules/treasury/test_fund_consumption_concurrency.py` (3 tests, `alembic_roundtrip`-
  marked) — the real two-connection proof that `fn_check_fund_consumption_bounds()`'s
  `FOR NO KEY UPDATE` actually serializes concurrent consumptions, rather than that claim living
  only as prose in `tre_0008`'s docstring and this module's CLAUDE.md (review finding on the
  original `tre_0008` commit: this repo's standing convention — root `CLAUDE.md`'s
  `begin_nested()` section, `test_organization_currency_concurrency.py`,
  `uq_treatment_reversal_treatment`'s race test — is that a concurrency-correctness claim gets a
  real two-connection test). Two genuinely independent asyncpg connections each try to consume
  60.000 from the same 100.000 `pending` source entry while the first is still uncommitted;
  60 + 60 = 120 > 100 makes them jointly impossible, so exactly one must win. Asserts three
  independent things, because the outcome alone is weaker evidence than it looks (a lockless
  trigger could still produce one rejection if the two happened to be scheduled far enough
  apart): the outcome, the **persisted** total re-read on a fresh connection (60.000, never
  120.000), and the *timing* — the loser must have blocked for roughly the winner's hold duration,
  which is only possible if it genuinely waited on the row lock. A companion case
  (60.000 + 40.000 against the same 100.000 entry → both accepted, ledger exactly 100.000) proves
  the lock does not *over*-reject, which the first test alone would not catch. Plus a cheap
  function/trigger-existence check first, mirroring
  `test_organization_currency_lock_triggers_exist`, so a race failure can't be misread as "the
  trigger was never created."

  **Verified to actually fail without the lock**, not just to pass with it: the clause was
  removed from the live function mid-run and the race re-run — **both** consumptions committed
  (120.000 consumed against a 100.000 entry, no error anywhere) with the loser resolving ~11ms
  after starting, i.e. never blocking at all. One wrong turn worth recording: the first attempt
  at this check mutated the function on the *dev* database and saw the test still pass — the
  conftest redirects `settings.DATABASE_URL` to a per-process scratch database on `db_test`
  (`dental_clinic_test_s…`), so the mutation never touched the database under test. The dev
  database's function was restored afterwards (confirmed by re-reading `pg_proc.prosrc`).
  `tre_0008`'s docstring, its inline SQL comment, and the CLAUDE.md rule now all name this test
  instead of asserting the behaviour as self-evident.

- feat(financial architecture program, F6), migration `tre_0007`: `TreasuryAccount` gains
  `currency` (ISO 4217, nullable — existing rows predate this column; backfilling a real value
  is a separate reconciliation task, not this migration's job) and `is_default`
  (`server_default='false'`, marks the routing default account for a given
  `(clinic_id, kind, currency)` combination, e.g. "the" default cash account for USD). `kind`
  widens from `String(8)` to `String(13)` and gains its first-ever CHECK constraint
  (`ck_treasury_accounts_kind` — there was no explicit CHECK on this column before `tre_0007`,
  confirmed by reading the model directly before assuming one existed), now allowing a third
  value, `card_clearing`, alongside the existing `cash`/`bank`. New
  `ck_treasury_accounts_default_requires_currency` (`NOT is_default OR currency IS NOT NULL`)
  — an account can only be flagged default once its currency is resolved, so an unreconciled
  account can never become a routing default. New partial unique index
  `uq_treasury_accounts_clinic_kind_currency_default` on `(clinic_id, kind, currency) WHERE
  is_default`, with `postgresql_nulls_not_distinct=True` (precedent: billing's `bil_0006`,
  `ix_invoices_series_year_sequential_unique`) — a plain Postgres partial unique index never
  considers two NULLs equal, so without this flag two `is_default=true` rows sharing
  `currency=NULL` would silently coexist. **Found while writing the regression test**: the
  data-level "two NULL-currency defaults collide" proof originally planned for this flag turns
  out to be structurally unreachable given the CHECK constraint above — `ck_treasury_accounts_
  default_requires_currency` already rejects a single `is_default=true`/`currency=NULL` row on
  its own, so the very first insert fails before a second row could ever reach the index's
  NULL-handling branch at all. The flag is kept anyway (keeps the index correct on its own
  terms if the CHECK were ever relaxed later) and is instead verified directly against
  Postgres's own catalog (`pg_index.indnullsnotdistinct`, PG15+) rather than via a data
  collision. Tests: `tests/modules/treasury/test_migrations.py` (catalog-level NULLS NOT
  DISTINCT proof, CHECK-constraint rejection of a NULL-currency default, two defaults with
  different currencies coexisting, `card_clearing` accepted, an invalid `kind` rejected) plus
  the existing `alembic_roundtrip`-marked `test_alembic_model_parity.py` and
  `test_uninstall_roundtrip.py`, both re-run clean to confirm the real migration's DDL matches
  the model with zero drift and the module still installs/uninstalls cleanly through the new
  revision.

- feat(financial architecture program, F6), migration `tre_0006`: `TreasuryEntry` gains `status`
  (`pending`|`confirmed`, `server_default='confirmed'` so every pre-existing row and every
  pre-`tre_0006` insert path — none of which ever mention this column — keep reading back as
  already-settled cash; `ck_treasury_entries_status` CHECK enforces the two values), plus
  `source_type`/`source_id` (polymorphic query metadata — `source_type` names which
  module/table `source_id` points into, e.g. `"payment"` — and `origin_payment_id`
  (denormalized lineage: set to the originating payment's own id on the first posting and
  copied forward onto every descendant entry a later settlement/refund/reversal creates from
  it, so a refund-funding lookup can find every fund ever connected to a payment with one
  indexed query instead of a recursive lineage walk). **None of the three carry a real FK** —
  this module stays `depends=[]` (see Dependencies below), so it cannot FK into `payments` or
  `expenses`; all three are nullable and unenforced beyond the CHECK on `status`. New composite,
  non-unique index `ix_treasury_entries_source` on `(source_type, source_id)` for query-time
  lookups. Also widens `treasury_entries.amount` and `treasury_accounts.opening_balance` from
  `Numeric(12, 2)` to `Numeric(13, 3)` — a 3-decimal currency (KWD/BHD/OMR) posting or funding
  through treasury would otherwise be silently rounded to 2 decimals. This is purely a schema
  foundation: nothing yet writes `status`/`source_type`/`source_id`/`origin_payment_id` — the
  payment/expense auto-posting and pending/confirmed state machine that will populate them stay
  explicitly Later (see below). Tests: `tests/modules/treasury/test_migrations.py` (old-style
  insert still defaults to `confirmed`, all three new columns accept `None` and round-trip real
  values, a `Decimal("12.345")` amount survives the precision widening intact, an invalid
  `status` is rejected) plus the existing `alembic_roundtrip`-marked
  `test_alembic_model_parity.py`, re-run to confirm the migration's DDL matches the model with
  zero drift.

- fix(CI repair, #203/#204/#384): `treasuryAccountSwitch.test.ts` was a real, deterministic
  regression from #197 (cursor-paginated statements), not a flake — `useTreasury().statement()`
  changed its return shape from a bare array to `{ entries, hasMore }`, but the test's
  `statementMock` was never updated to match, so `result.entries` in the real page destructured
  the mock array's own built-in `.entries` iterator method instead of any real data, and every
  assertion checking for a specific entry's memo text in the rendered output silently failed to
  find it. Added a `statementResult()` helper matching the real shape and updated every
  `statementMock`/`deferred` call site to use it. All 3 tests in the file now genuinely pass
  (previously failing every run, not intermittently — confirmed by reproducing with the old
  shape before fixing).

  **Design-prevention follow-up, 2026-12-23 (CI repair #203/#204/#384):** re-confirmed this
  was a stale test mock, not a production regression — the backend side already has a
  contract-level test pinning the exact JSON shape (`backend/tests/modules/treasury/
  test_treasury.py`'s pagination tests assert `page["entries"]`/`page["has_more"]` against the
  real HTTP response). Added a type-only pin on the frontend side too:
  `statementResult()` is now annotated against `Awaited<ReturnType<ReturnType<typeof
  useTreasury>['statement']>>` (a type-only import, zero runtime coupling to the stubbed
  composable), so a future shape drift is a compile error at this one helper instead of a
  silently-wrong mock. Verified both directions: reverting to the pre-#197 bare-array shape
  produces `TS2741: Property 'hasMore' is missing` at this exact line (via a scoped `vue-tsc`
  run whose `include` covers this test file), and the current shape compiles clean. **Known
  limitation, surfaced rather than hidden**: neither actual CI typecheck mechanism covers this
  file today — `nuxt typecheck`'s generated tsconfig only includes `tests/nuxt/**/*`, not this
  file's own `tests/treasury/**/*`, and `vitest.config.ts` has no `typecheck` block, so plain
  `vitest run` (what `npm run test`/CI's `frontend-test` job actually runs) never type-checks
  any `.test.ts` file. Confirmed empirically, not assumed — both mechanisms were tried directly
  against a deliberately-broken version of this file and neither caught it. The pin still
  helps any contributor running a local `vue-tsc`/editor check, but closing the CI gap itself
  is a repo-wide question (every `.test.ts` file, not just this one) — tracked under the
  engineering-enforcement investigation, not fixed here to avoid scope creep into unrelated
  test files.

- fix(CI repair, #203/#204/#384): `pages/treasury/index.vue`'s two `refresh()`-after-write
  catch blocks declared `catch (e: unknown)` with the body never referencing `e` — a real
  `@typescript-eslint/no-unused-vars` error blocking `frontend-lint` in CI. Switched to the
  bindingless `catch {}` already used elsewhere in this codebase (`app/utils/wallClock.ts`,
  `app/middleware/auth.global.ts`, etc.) rather than an ignore-pattern workaround. No behavior
  change — confirmed `tests/treasury/treasuryAccountSwitch.test.ts`'s 3 failures reproduce
  identically with and without this edit (pre-existing, unrelated to this fix; tracked
  separately as part of the `frontend-test`/`e2e` CI repair).

- fix(GitHub #197): `account_statement`'s `ORDER BY ... LIMIT` had no secondary tie-break (two
  entries sharing the same `at` had no deterministic order) and no way to page past the 500-row
  cap — a statement longer than that could never retrieve its oldest entries through this
  endpoint at all. `GET /accounts/{id}/entries` now returns `{entries, has_more}` and accepts
  `before_id` (the oldest entry already seen) to page further back; the cursor is the
  `(at, created_at, id)` tuple — `at` is the movement time staff actually order by (a correction
  can be backdated), `created_at`/`id` break ties deterministically when it's shared. Same shape
  as notifications' own `list_conversation` cursor. Frontend: a "Load older movements" button
  appends the next page, generation-guarded the same way account-switching already was (#196).
  Tests: `tests/modules/treasury/test_treasury.py` (101-row pagination with no duplicates, tied
  timestamps + a backdated correction, and running-balance reconciliation across pages).
- fix(GitHub #195): `organization_has_financial_activity` (`core/utils/currency.py`, the
  base-currency-change protection gate) checked `treasury_entries` but never
  `treasury_accounts` — an account's `opening_balance` is real funded money (`balance()`/
  `balances()` include it in the account total) with no corresponding `TreasuryEntry` row, so an
  account funded only at creation, with zero movements since, was invisible to the gate: a base
  currency change would reinterpret that figure in the new currency with no conversion at all.
  Added `treasury_accounts` (narrowed to `opening_balance <> 0`) to the checked table list.
  Also added `trg_lock_currency_treasury_accounts` (migration `tre_0005`) attaching the same
  shared currency-change-lock trigger `tre_0002` already put on `treasury_entries` — closes the
  matching concurrency gap (creating a new funded account raced a concurrent currency change the
  same way an un-triggered entry insert would have). Tests:
  `tests/test_organization_financial_settings.py` (activity-detection unit tests, run normally)
  and `tests/test_organization_currency_concurrency.py` (`alembic_roundtrip`-marked: trigger
  existence + a real timing proof the new trigger blocks).
- fix(GitHub #194): `delete_account` counted ledger entries, then deleted the account in two
  separate statements with no lock between them — a transfer/correction posted against the
  account in that gap had its entry silently wiped by the `account_id` FK's `ON DELETE CASCADE`,
  orphaning the other leg of a transfer pair. Changed the FK to `RESTRICT` (migration `tre_0004`
  + a matching `__table_args__`/`ForeignKey` change on the model, so Postgres itself refuses the
  DELETE if an entry still exists at that moment, closing the TOCTOU window regardless of
  timing — the service catches the resulting `IntegrityError` and returns the same existing 409
  rather than a 500. Also rejects deleting an account with a nonzero `opening_balance` even with
  zero entries — `balance()`/`balances()` include it in the account's real total, but no
  `TreasuryEntry` is ever posted for it, so deleting would silently drop real funds with no audit
  trail. Tests: `tests/modules/treasury/test_treasury.py` (nonzero-balance rejection, zero-balance
  still allowed, and a real call-order race simulation proving the DELETE fails cleanly instead
  of cascading).
- fix(GitHub #193): `TreasuryService.transfer`/`.correct` had no idempotency at all — a
  lost-response retry (or a double-click with no in-flight guard) could post the same movement
  twice. New optional `idempotency_key` on both request schemas; a transfer's two legs get
  derived keys (`f"{key}:out"`/`f"{key}:in"`), a correction's single row uses the key directly.
  Migration `tre_0003` + a matching `Index(...)` on the `TreasuryEntry` model itself (not just
  the migration — `create_all()`-built test schemas only see constraints declared on the model;
  found and fixed the same gap on `Expense` too, see that module's #192 entry, via a real
  two-path concurrency test that silently passed 4 rows instead of 2 until this was caught). A
  concurrent duplicate resolves via the same `begin_nested()`-savepoint-then-reread pattern
  `record_payment` uses — proven with a real race simulation, not just the sequential-retry
  case. Frontend: `pages/treasury/index.vue`'s transfer/correction submit buttons now disable
  while in flight and generate one stable key per attempt (reused across a retry, refreshed only
  when the modal reopens); the write and the follow-up `refresh()` now have separate error
  handling, so a refresh failure is reported as "saved but couldn't reload," never as if the
  money movement itself failed. Tests: `tests/modules/treasury/test_treasury.py` (sequential
  retry, rejected mismatch, distinct keys, and the concurrent-race simulation).
- fix(GitHub #175): `AccountUpdate` conflated "field omitted" with "field explicitly set to
  null" for `name`/`is_active` (both `NOT NULL` columns) — an explicit null reached
  `update_account`'s `setattr`, hit a NOT NULL violation at flush, and the service's own
  `except IntegrityError` block unconditionally reported it as "An account with this name
  already exists" (409), which was simply wrong for the `is_active` case and misleading even
  for `name`. Fixed two ways: a `model_validator(mode="before")` rejects the explicit null with
  a clear, field-naming 422 before mutation; and `_is_duplicate_name_violation` narrows the 409
  translation (both `create_account` and `update_account`) to the actual unique constraint
  (`uq_treasury_accounts_clinic_name`, sqlstate 23505) — any other `IntegrityError` now
  propagates instead of being mislabeled. Tests: `tests/modules/treasury/test_treasury.py`.
- fix(GitHub #196): `pages/treasury/index.vue`'s `refresh()` and a `watch(selectedId, ...)`
  independently wrote the same shared `entries` ref after their own `await statement()`, with no
  clearing beforehand and no check that an in-flight response still belonged to the
  currently-selected account — switching accounts quickly (or a slow/failed response) could show
  a mismatched statement under the new account's heading, including to the manual-correction
  flow which posts against `selectedId`. Replaced both call sites with a single `loadEntries`
  function guarded by a monotonic request-generation counter plus an account-id check, removed
  the separate watcher (account switching now goes through one explicit `selectAccount` instead),
  and split the statement panel's loading/error/empty states from the accounts list's own
  (previously shared `isLoading`). New `entriesError` state shows a request failure distinctly
  from "no entries". Test: `frontend/tests/treasury/treasuryAccountSwitch.test.ts` (3 cases,
  deferred promises resolving out of order, a rejected request, initial load) — first frontend
  test this module has ever had.

- fix(CUR-02, financial architecture program F1): `pages/treasury/index.vue`
  built its own `Intl.NumberFormat` (reading `currentClinic.value?.currency`
  correctly, but reimplementing the shared composable's logic — and
  defaulting to `'EUR'` if that lookup ever came back empty) instead of
  calling `useCurrency().format()`, which the page already imported for
  `symbol()`. Removed the local `formatMoney`; call sites unchanged (same
  single-argument shape).
- feat(i18n): Hindi (`hi`) locale for the module's frontend layer.

- feat(i18n): Telugu (`te`) locale for the module's frontend layer.
- Follow-up: fold `tre_0002_created_by` + `tre_0003_entry_guards`
  back into `tre_0001` (single-release module, agreed on #463);
  dev DBs that applied them must re-stamp the branch.
- Follow-up round 2: Correct modal labels the memo as required
  (`correctMemo`, per locale); new accounts accept an opening
  balance; accounts deactivate/reactivate from the statement header
  (PATCH `is_active`, reversible).
- Follow-up: Correct button stays disabled until the memo is filled
  (memo is required there); header buttons wrap on narrow screens;
  transfer selects show placeholders; `normAmount` parses full
  Spanish amounts (`1.234,50` → `1234.50`).
- Maintainer round 4: `fail()` reads the API `message` envelope via
  `errorDetail()`; nav self-places under `financials`; events.md +
  CLAUDE.md document `treasury.transferred` / `treasury.corrected`
  (DELETE is 409, not cascade); POST /transfers answers 201;
  future-dated movements are 422; transfer selects list active
  accounts only; amounts accept `25,50`; statement rows show date +
  signed out-legs; negative balances render red (warning, never block).
- `created_by` on every entry (nullable column, folded into
  `tre_0001`) + `treasury.transferred` / `treasury.corrected` events;
  accounts with ledger entries refuse DELETE with 409 (deactivate
  instead); table-level kind/amount guards (folded into `tre_0001`);
  decimal edges are 422.
- Round 2: single-query balances (no N+1), single error toast
  (`errorToast: false`), transfers/corrections refuse deactivated
  accounts (422), naive datetimes are clinic-local wall clock.

- Initial module: cash/bank accounts, paired transfers, manual
  corrections with required memos, derived balances, treasury page.
  Later (own design): payment/expense auto-posting, overdraft guards.
- Fix composable import depth in `pages/treasury/index.vue` (`../` →
  `../../`, TS2307 in CI frontend-typecheck) and stamp real
  `last_verified_commit` in the en/es screen docs.
