# treasury module

Cash/bank accounts, transfers, and manual corrections — where the money
sits (expenses tracks where it went).

## Public API

Routes mounted at `/api/v1/treasury/` (admin only, payroll-grade blast
radius until clinics widen grants via roles).

- `GET    /accounts` — list with derived balances; `treasury.read`
- `GET    /accounts/eligible?method=&currency=` — active accounts eligible to receive a payment
  of this method/currency, via `routing.METHOD_TO_KIND` + `list_eligible_accounts` (Task 11; an
  unmapped `method` is 422, not a 500); `treasury.read`
- `POST   /accounts` — create (409 on duplicate name); `treasury.write`
- `PATCH  /accounts/{id}` — rename/deactivate (all-optional + `exclude_unset`); deactivating a
  `card_clearing` account with a nonzero outstanding balance is rejected (409) — see "Account
  routing" below; `treasury.write`
- `PATCH  /accounts/{id}/set-default` — atomically make this account the routing default for its
  own `(clinic_id, kind, currency)` triple, clearing the flag on every sibling in one
  transaction (Task 11); 422 if the account has no `currency`; `treasury.write`
- `DELETE /accounts/{id}` — delete only when the account has no entries (409 otherwise, deactivate instead); `treasury.write`
- `GET    /accounts/{id}/entries` — statement; `treasury.read`
- `POST   /transfers` — paired legs, same group; `treasury.write`
- `POST   /accounts/{id}/corrections` — manual adjustment, memo required; `treasury.write`
- `GET    /settlements` — most-recent-first, no cursor pagination (settlements are low-volume
  compared to treasury entries — `SettlementService.list_settlements`); `treasury.read`
- `POST   /settlements` — confirm a card-processor settlement (`SettlementService
  .confirm_settlement`, Task 15); 409 on an idempotency-key replay with different content, 422 on
  any other validation failure (bad account, non-consumable entry, amount exceeding availability,
  …) — the router's `except ValueError` is what turns `confirm_settlement`'s plain `ValueError`s
  into a 422 instead of the global handler's 500 (Task 19); `treasury.confirm`
- `POST   /settlements/{id}/reverse` — reverse a confirmed settlement (`SettlementService
  .reverse_settlement`, Task 18); `reversal_type` has no default at this layer either (Pydantic
  rejects a request missing it with 422 before the handler body ever runs — Task 19's own named
  requirement); 409 on `SettlementFullyConsumedError` (nothing left to reopen — the response body
  names the blocking refund(s)) or an idempotency-key replay with different content, 422 on any
  other `ValueError`; `treasury.reverse`
- `GET    /reconciliation/plan` — evidence-gathering report, never mutates anything (F6 Task
  28/29, see "Reconciliation" below); `treasury.read`
- `POST   /reconciliation/apply` — `ReconciliationService.apply_safe_backfill`; never creates a
  `TreasuryEntry`, only `marked_already_settled` resolutions when the clinic has no
  currency-mismatch evidence; `treasury.confirm`
- `POST   /reconciliation/resolve` — `ReconciliationService.resolve`; 409 on an idempotency-key
  replay with different content (`ReconciliationConflictError`), 422 on an invalid
  `item_type`/`resolution_type` (schema-validated away before reaching the service in practice);
  `treasury.confirm`

409s come from UNIQUE constraints, never select-then-insert (L6).

## Events published

- `treasury.transferred` on every transfer — payload: `clinic_id`,
  `group_id` (shared by both legs), `from_account_id`,
  `to_account_id`, `amount` (the `from_account`'s own amount, in its
  currency), `created_by` (nullable), plus — cross-currency only (F6
  Task 27) — `counter_amount`, `counter_currency`, `fx_rate`. Consumed
  by `activity_journal`.
- `treasury.corrected` on every manual correction — payload:
  `clinic_id`, `account_id`, `entry_id`, `amount`, `direction`
  (`in`/`out`), `memo`, `created_by` (nullable). Consumed by
  `activity_journal`.
- `treasury.fee_recorded` (`EventType.TREASURY_FEE_RECORDED`) — on every `confirm_settlement`
  (Task 15), as its own last transactional step. Payload: `clinic_id`, `settlement_id`,
  `fee_amount`, `currency`, `settled_at`. Payload-only, zero import of or call into `expenses` —
  `expenses`' own subscriber (Task 23, not yet built) is what turns this into a reportable
  `Expense` row, if that module happens to be installed. Task 20's own structural guard
  (`test_settlement_no_expenses_import.py`) makes the zero-import property permanent.
- `treasury.fee_adjusted` (`EventType.TREASURY_FEE_ADJUSTED`) — on `reverse_settlement` (Task 18)
  whenever `fee_to_reverse > 0` and is less than the settlement's full `fee_amount` (a partial fee
  waiver). Same payload shape as `treasury.fee_recorded` — `fee_amount` here is the
  *reversed/adjusted* amount, not the settlement's original fee, and `settled_at` carries the
  reversal's own timestamp (deliberately the same key, not a new `reversed_at` field, so a future
  subscriber can handle all three fee events generically).
- `treasury.fee_reversed` (`EventType.TREASURY_FEE_REVERSED`) — same trigger and payload shape as
  `treasury.fee_adjusted` above, fired instead of it when `fee_to_reverse` equals the settlement's
  full `fee_amount` (the whole fee was undone, not just partially waived).

## Data model

`treasury_accounts` (name unique per clinic, kind cash|bank|card_clearing —
`card_clearing` added `tre_0007` — opening balance — `Numeric(13, 3)`,
widened from `(12, 2)` in `tre_0006` so a 3-decimal currency like KWD/BHD/OMR
doesn't round — active flag) +
`TreasuryService.create_account` quantizes `opening_balance` to the account's
own `core.utils.currency.minor_unit(currency)` (not a hardcoded `0.01` — fixed
as a standalone bug found during F6 Task 9 dispatch, the widening above had
silently been defeated by exactly that hardcoding) when `currency` is set;
when `currency` is `None` (an account predating currency reconciliation) the
value is left unquantized, since there is no correct precision to assume.
`treasury_entries` (append-only signed legs:
transfer_out/transfer_in/correction_in/correction_out/opening/payment_in (`tre_0010`, F6 Task 12)
/payment_out (`tre_0011`, F6 Task 13 — a refund funding leg; see "Payment posting" and "Refund
funding" below)/settlement_out/settlement_in (`tre_0012`, F6 Task 15 — a settlement's
clearing-outflow and bank-inflow legs; see "Settlement confirmation" below); `amount` is
also `Numeric(13, 3)` as of `tre_0006`). Balances are always derived
(opening + signed entries), never stored.

`TreasuryService.transfer`/`.correct` quantize `amount` the same way `create_account` quantizes
`opening_balance` above — to the real minor unit, never a hardcoded `0.01` — via
`_transfer_quantized_amount`/`_correction_quantized_amount` (fixed as a follow-up to the
`create_account` bug, same F6 program, found in all four sites: each method's idempotency-replay
comparison *and* its stored-value assignment). `correct` quantizes to
`minor_unit(account.currency)` when set, else leaves the amount unquantized. `transfer` quantizes
to `minor_unit(from_account.currency)` only when both legs' `currency` is set and equal — since
same-currency is the only transfer this method supports today (cross-currency is a separate,
not-yet-built F6 task) — and leaves the amount unquantized otherwise (either side has no
currency, or — a defended-against data-integrity case — the two disagree). Both helpers are used
identically for the stored value and the replay comparison, so a legitimate retry's
pre-quantization amount can never spuriously conflict.

**Schema-layer precision widening — the third and closing layer of this same fix.**
`tre_0006`'s DB widening and the two service-layer quantize fixes above were still unreachable
from real HTTP traffic: `schemas.py`'s `AccountCreate.opening_balance`,
`TransferRequest.amount`, and `CorrectionRequest.amount` all still hardcoded
`max_digits=12, decimal_places=2` (the OLD precision), so Pydantic rejected a genuine
3-decimal KWD/BHD/OMR amount with a 422 before the request ever reached the already-fixed
service code. Widened all three to `max_digits=13, decimal_places=3` (matching the DB columns
exactly) and raised `TransferRequest`/`CorrectionRequest`'s `le` bound to `9999999999.999`
(10 integer digits + 3 decimals = 13, matching `max_digits`). **Division of responsibility**
(documented in a comment at each field): the schema's only job is to stop rejecting a value
the database can legitimately hold — it is deliberately NOT currency-aware, since no account
is loaded yet at Pydantic-validation time. The real per-currency rounding (2 decimals for
USD, 3 for KWD) is still applied afterward by the service-layer quantize logic above; the
schema and the service have two different, complementary jobs.

Also surfaced, not fixed here (separate, pre-existing, out-of-scope gap): `AccountCreate` has
no `currency` field at all — there is no public HTTP path to set an account's currency at
creation time; only `TreasuryService.create_account` called directly (e.g. a reconciliation
script) can. Tests: `tests/modules/treasury/test_treasury.py` — `test_decimal_edges_are_422_
not_500` updated to assert the new boundary (3 decimals accepted, 4 still rejected) rather
than the old one; 12 new end-to-end HTTP tests covering all three endpoints' "3 decimals now
accepted," "4 decimals still rejected," and "over-the-new-bound still rejected" cases, plus a
currency-aware KWD/USD pair for the transfer and correction endpoints (whose fixture accounts
are created via `TreasuryService.create_account` directly only because of the `AccountCreate`
gap above — the actual field under test, `amount`, goes through the real HTTP client). Full
module regression: 104/104 passed, zero regressions.

`treasury_entries` also carries (added `tre_0006`, financial architecture
program F6 — schema foundation only, nothing writes these yet):
`status` (`pending`|`confirmed`, defaults `confirmed` so every existing row
and every pre-`tre_0006` write path keeps reading as already-settled
cash — reserved for a future card-clearing/pending-settlement state
machine); `source_type`/`source_id` (polymorphic query metadata — which
module/table an entry originated from, e.g. `"payment"` — no FK, since this
module stays `depends=[]`); `origin_payment_id` (denormalized, no FK for the
same reason — the originating payment's id, copied forward onto every
descendant entry so a refund-funding lookup can find every fund tied to a
payment with one indexed query).

`treasury_accounts` also carries (added `tre_0007`, financial architecture program F6):
`currency` (ISO 4217, nullable — existing rows predate this column; backfilling a real value is
a separate reconciliation task, not scoped to this migration) and `is_default` (marks the
routing default account for a given `(clinic_id, kind, currency)` combination, e.g. "the"
default cash account for USD; `server_default='false'`). Two constraints protect it:
`ck_treasury_accounts_default_requires_currency` (`NOT is_default OR currency IS NOT NULL` — an
account can only become a default once its currency is resolved) and the partial unique index
`uq_treasury_accounts_clinic_kind_currency_default` on `(clinic_id, kind, currency) WHERE
is_default`, built with `postgresql_nulls_not_distinct=True` so two defaults sharing a NULL
currency can never silently coexist (in practice the CHECK above already forbids a NULL-currency
default outright, so the flag's effect is only ever observed at the Postgres catalog level —
see `tests/modules/treasury/test_migrations.py` for why the data-level collision test this would
normally get isn't constructible here).

`card_settlements` (added `tre_0008`, financial architecture program F6 — schema only at that
revision; written by `SettlementService.confirm_settlement`, F6 Task 15, see "Settlement
confirmation" below) — one card-processor payout. `gross_amount` (what the processor collected),
`fee_amount` (what it kept), `net_amount` (what it deposited), all `Numeric(13, 3)`; the two
account legs `card_clearing_account_id` → `bank_account_id` (both FK `treasury_accounts.id`
**ON DELETE RESTRICT**, same TOCTOU reasoning as `tre_0004`'s entry→account FK); `currency`,
`settled_at`, `confirmed_by`, and a globally-unique **NOT NULL** `idempotency_key` (unlike a
manual transfer, a settlement is never recorded without one). Which pending funds a settlement
actually drew down is **not** recorded here — that lives in `fund_consumptions` below, because a
settlement can span many pending entries and one entry can be partly consumed by different
consumers. Constraints:

- `ck_card_settlements_totals` — `gross_amount = fee_amount + net_amount`. The settlement's own
  conservation rule, enforced at the database because every later task's arithmetic assumes it
  holds unconditionally.
- `ck_card_settlements_fee_reversed_within_fee` — `fee_reversed_amount <= fee_amount`. A
  processor can only hand back a fee it actually charged.
- `ck_card_settlements_status` — `confirmed` | `reversed` | `partially_reversed`.
- `ck_card_settlements_reversal_type` — `reversal_type` is NULL or one of `correction` (the
  settlement was recorded wrongly: an operator error) / `processor_reversal` (the processor
  genuinely clawed the payout back). Same shape, **different financial meaning** — they must stay
  distinguishable in the audit trail forever, which is why this is a type and not a boolean.
  `reversed_amount` and `fee_reversed_amount` are tracked separately because a processor can hand
  back the gross without refunding its fee. `reversal_idempotency_key` (nullable, UNIQUE) makes a
  repeated *reversal* request idempotent, independently of the original confirmation's own key.

`fund_consumptions` (added `tre_0008`, same program phase — schema only at that revision; written
by `posting.post_payment_refunded` (Task 13) and `SettlementService.confirm_settlement` (Task 15))
— the general fund ledger: "this consumer drew this much from that treasury entry."
Deliberately **general-purpose**, not settlement-specific, so "how much of this fund is still
available?" is one indexed SUM against one table rather than a per-feature bespoke calculation.
`consumer_id` is polymorphic and carries **no FK on purpose** — it may point at a
`card_settlements` row, at a refund (which lives in `payments`, a module this one does not and
must not depend on), or at another `treasury_entries` row; `consumer_type`
(`settlement` | `refund` | `settlement_reversal`) names which. `amount` is **signed**: positive
consumes availability, negative restores it, so availability is always
`source_entry.amount - SUM(fund_consumptions.amount)` and never a stored, drift-prone running
total. `uq_fund_consumptions_source_consumer` — `UNIQUE(source_entry_id, consumer_type,
consumer_id)` — is the duplicate-delivery guard: a redelivered event re-attempting the same
consumption collides there instead of double-consuming the source. Its leading column also serves
every `WHERE source_entry_id = ?` availability lookup, so there is deliberately no separate index
on that column.

**`fn_check_fund_consumption_bounds()` — the trigger every later settlement/refund/reversal task
depends on.** `BEFORE INSERT ON fund_consumptions FOR EACH ROW`, created by `tre_0008`'s raw SQL
(so it exists only in a real migrated database — a `Base.metadata.create_all()` test schema has
no knowledge of it; see `tests/modules/treasury/test_migrations.py` for how the regression tests
install the migration's own exported DDL constants instead of assuming it). Its exact rules, in
order — **read these before writing any code that inserts a `FundConsumption`**:

1. **Source must exist** — the `treasury_entries` row named by `NEW.source_entry_id` is read
   `FOR NO KEY UPDATE`; a missing row raises. (The lock serializes two concurrent consumptions
   against the same source, which would otherwise both pass a stale availability check and
   jointly over-consume. `FOR NO KEY UPDATE`, not `FOR UPDATE`: the weakest lock that still
   conflicts with itself, and the only one that does not conflict with the `FOR KEY SHARE` lock
   the `source_entry_id` foreign key itself takes on that same parent row.) **The serialization
   claim in this bullet is proven by a real two-connection test, not by this prose** —
   `tests/modules/treasury/test_fund_consumption_concurrency.py` (`alembic_roundtrip`-marked,
   so it runs against the real migrated schema where the trigger actually exists). It asserts
   three independent things: exactly one of two jointly-impossible concurrent consumptions
   commits, the *persisted* ledger total re-read on a fresh connection, and that the loser
   genuinely **blocked** for roughly the winner's hold time rather than failing instantly. It
   was verified to fail without the lock by removing the clause from the live function and
   re-running: both consumptions then committed (120.000 against a 100.000 source entry) with
   the loser resolving in ~11ms. A companion case (60.000 + 40.000 against 100.000, both
   accepted, ledger exactly 100.000) proves the lock does not *over*-reject. If you change this
   locking at all, re-run that file and re-do the clause-removal check — the arithmetic in rule
   4 alone does **not** hold under concurrency.
2. **Clinic isolation** — `NEW.clinic_id` must equal the source entry's own `clinic_id`. Tenant
   isolation at the database itself, not only in whatever service inserts the row.
3. **Valid direction** — the source entry must satisfy `status = 'pending'` **OR**
   `source_type = 'settlement'`. The second half exists for exactly one case: a settlement's own
   bank-inflow leg is real, settled money (`status = 'confirmed'` from the moment it is created,
   never `'pending'`) and is still a fund a later refund may legitimately draw against. Everything
   else — a plain transfer leg, a correction, an opening balance, a fee outflow — fails both
   halves and is correctly rejected: those are not funds anything draws down. Written NULL-safely
   (`source_type IS DISTINCT FROM 'settlement'`) because `source_type` is nullable and plain
   three-valued logic would turn `NOT (false OR NULL)` into `NULL`, which `IF` silently treats as
   "don't raise."
4. **Non-negative remaining availability** —
   `remaining = source_entry.amount - (signed sum of existing consumptions + NEW.amount)` must
   stay within `[0, source_entry.amount]`. The lower bound stops over-consumption; the **upper**
   bound stops a wrongly-large *negative* row from restoring more than was ever consumed.

`treasury_entries` also carries (added `tre_0009`, same program phase) three nullable
cross-currency transfer fields — a transfer's two legs (`transfer_out`/`transfer_in`) each record
the *other* currency's own rate/amount on themselves: `fx_rate` (`Numeric(18, 6)` — this table's
amounts are `Numeric(13, 3)`, but a rate needs the wider exchange-rate precision this program
already uses for `organization_exchange_rate_history.rate`/`Payment.fx_rate_applied`),
`counter_amount` (`Numeric(13, 3)`, matching `amount` exactly — it's the other currency's own
money amount on this same leg), `counter_currency` (`String(3)`, bare ISO 4217). No CHECK
constraint and no index — these are read/displayed alongside the entry, never queried by it.
**Written since F6 Task 27**: `TreasuryService.transfer`'s own `fx_rate` parameter — see
"Cross-currency transfers" below for the write side and its own amount↔rate↔counter_amount
arithmetic.

A violation surfaces to SQLAlchemy as a plain `sqlalchemy.exc.DBAPIError` wrapping
`asyncpg.exceptions.RaiseError` (**not** `IntegrityError` — that is what a CHECK/UNIQUE violation
raises), so a test or service distinguishing the two must match on the message text
(`over-consumption`, `over-restoration`, `not consumable`, `does not match`).

## Account routing (`routing.py`, financial architecture program F6, Task 9)

The first service-layer code of this program's F6 phase (every prior F6 task was schema-only).
`METHOD_TO_KIND: dict[str, str]` is the complete, explicit routing table from a
`payments.PAYMENT_METHODS` value to a `TreasuryAccount.kind` — see the module's own docstring for
the full per-method reasoning: `cash`→`cash`; `card`→`card_clearing` (pending-settlement money,
not straight-to-bank, until a later settlement task confirms the payout); `bank_transfer`/
`direct_debit`→`bank` but not directly reachable through this table *today* — both route through
a later F6 task's staged-collection mechanism first, and this is only what they resolve to once
confirmed; `insurance`/`upi`/`netbanking`→`bank`, confirmed immediately but only when recording an
actual, verified receipt (not a claims-tracking feature — this system has none); `other`→`bank`,
confirmed immediately, with its risk profile stated plainly as unknowable rather than silently
glossed over. This dict is a plain literal in `treasury`, never an import of `payments
.PAYMENT_METHODS` itself — `treasury` stays `depends=[]` (see Dependencies below); only the test
file imports `PAYMENT_METHODS` (test code, not scanned by the module-isolation guard) to assert
every payment method has an explicit entry.

`list_eligible_accounts(db, clinic_id, kind, currency)` — active accounts matching all three.

`resolve_account(db, clinic_id, kind, currency, override_account_id=None,
caller_can_override=False)` — the entry point. An explicit `override_account_id` is honored only
from an authorized caller, and even then only for an active account in the same clinic matching
both `kind` and `currency` — any mismatch raises `ValueError`, never a silent fallback to
automatic routing. Without an override: exactly one eligible account is returned as-is; zero
triggers just-in-time default creation via `_create_default_account`; more than one requires
exactly one to be flagged `is_default` (anything else is a defended-against data-integrity state,
also `ValueError` — not expected to occur given the partial unique index documented above).

`_create_default_account` takes a deterministic Postgres advisory transaction lock —
`func.pg_advisory_xact_lock(func.hashtextextended(f"{clinic_id}:{kind}:{currency}", 0))`, the
same idiom as `core/utils/currency.py`'s `lock_organization_currency_change` (never Python's
built-in `hash()`, which is per-process-salted and does not agree across connections) — *before*
re-checking eligibility, so two concurrent callers that both observe zero eligible accounts can
never create two competing defaults; the loser's re-check (after the winner commits) finds the
account the winner just created and returns it instead. Proven with a real two-connection test,
not just asserted: `tests/modules/treasury/test_routing.py::
test_concurrent_default_creation_yields_exactly_one_account` (same shape as
`tests/test_budget_number_lock.py`), and confirmed to actually depend on the lock by temporarily
removing it and observing both sessions insert a duplicate default account.

**`TreasuryService.set_default_account(db, clinic_id, account_id)` (Task 11)** — the write side
of routing, letting an operator flip which account is "the" default for a `(clinic_id, kind,
currency)` triple without first deleting/recreating anything. Loads the target, rejects (422) a
deactivated account or one with no `currency` set (mirrors
`ck_treasury_accounts_default_requires_currency` — the same courtesy `create_account` already
extends for its own constraints), then takes **the exact same advisory lock key shape** as
`_create_default_account` above (`f"{clinic_id}:{account.kind}:{account.currency}"`) before
clearing `is_default` on every other account sharing that triple and setting it on the target —
all inside the one transaction the lock scopes. This closes two different races with one lock:
two concurrent `set_default_account` calls targeting different accounts of the same triple (only
one ends up flagged), and a `set_default_account` call racing `_create_default_account`'s
just-in-time creation for that same triple (they serialize against each other, never create a
second competing default). Proven with a real two-connection test, same shape as the routing
test above: `tests/modules/treasury/test_account_management.py::
test_concurrent_set_default_yields_exactly_one_default`.

**Deactivation guard (Task 11)** — `TreasuryService.update_account` rejects (409) setting
`is_active=False` on a `kind='card_clearing'` account whose outstanding balance (`SUM(pending
TreasuryEntry.amount for this account) - SUM(FundConsumption.amount joined through those
entries)`) is nonzero — deactivating would otherwise strand unsettled card funds with no account
left to settle them against. **Formalized, F6 Task 18**: the formula now lives in
`SettlementService.outstanding_clearing_balance(db, account)` — see "Settlement reversal" below —
and `update_account` calls it directly instead of duplicating it inline. (This section originally
named the not-yet-built home as "Task 14," a stale renumbering artifact from this plan's own
history corrected during Task 18 — the real task was always this one.) Every other `kind` is
unaffected — existing deactivation behavior (always allowed) is unchanged.

## Payment posting (`posting.py`, financial architecture program F6, Task 12)

The first payment-posting service code in the F6 program. `post_payment_recorded(db, payload)
-> TreasuryEntry` is a plain, payload-only, directly-testable function — this task's own tests
call it directly with a hand-built payload dict shaped exactly like the real `PAYMENT_RECORDED`
event (`payments/workflow.py:336-363`: every value is a string, even `amount`, parsed here via
`Decimal(payload["amount"])`). **Wired to the real `payment.recorded` event-bus subscription as
of Task 14** — see "Event subscriptions" below; `posting.py` itself still never imports
`app.core.events` or subscribes to anything — that wiring lives entirely in `events.py`.

Routes `payload["method"]` through `routing.METHOD_TO_KIND` → `routing.resolve_account` to find
the destination account (an unmapped method raises `KeyError`, a genuine routing failure raises
`ValueError` — both propagate uncaught, never swallowed). Posts `status="pending"` for `card`
(the pending-settlement `card_clearing`-kind account), `"confirmed"` for every other method.
Tags the entry `source_type="payment"`, `source_id=payment_id`, `origin_payment_id=payment_id`
(the first entry in its own lineage — see the "Data model" section above for what later
settlement/refund/reversal tasks do with this field). `at` is parsed from the payload's
`occurred_at` (the real processing timestamp, not `payment_date`, which is a bare `date` with no
time component and can't round-trip through `datetime.fromisoformat`). `group_id` is a fresh
`uuid4()` — same convention as `TreasuryService.correct`'s solo entries, since a payment posting
has no second leg to share a group with.

Idempotent via `idempotency_key=f"payment:{payment_id}"` against the real, pre-existing
`uq_treasury_entries_clinic_idempotency` partial unique index — follows this codebase's
established optimistic insert-or-recover pattern exactly (root `CLAUDE.md`): `db.add()` happens
**inside** `begin_nested()`, never before it; on `IntegrityError`, the handler never calls a
plain `db.rollback()` (`begin_nested()`'s own `__aexit__` already leaves the session usable) —
it re-reads by the same key and compares `clinic_id`/`account_id`/`amount`: a match returns the
existing row (an idempotent replay, not a second row); a mismatch raises
`TreasuryIdempotencyConflictError` (409), never a silent return of stale data.

**Found and fixed as part of this task, not a separate follow-up**: `ck_treasury_entries_kind`
only allowed `transfer_out`/`transfer_in`/`correction_in`/`correction_out`/`opening` before this
task — none of which correctly describes a payment inflow. New migration `tre_0010` widens the
CHECK to add `payment_in` (fits the existing `String(16)` column with no width change). A future
payment-side outflow (e.g. a refund posting, Task 13) will need its own symmetric `payment_out`
kind — deliberately not added here, since nothing in this task's scope writes one. (**Landed
since**: `tre_0011`, Task 13 — see "Refund funding" below.)

Tests: `tests/modules/treasury/test_posting.py` (5 tests — cash→confirmed, card→pending, a
sequential double-call proving the real unique constraint protects a duplicate delivery (not a
pre-check SELECT — this implementation has none), a mismatched-amount replay raising the
conflict error, and the one real reachable `resolve_account` failure mode since Task 9's
auto-create-default design means a brand-new currency is never literally "unresolvable"); plus
2 migration tests in `test_migrations.py` for the widened CHECK.

## Refund funding (`posting.py`, financial architecture program F6, Task 13)

`post_payment_refunded(db, payload, explicit_funding=None) -> list[TreasuryEntry]` — the
counterpart to `post_payment_recorded`, same payload-only shape (the real `PAYMENT_REFUNDED`
event, `payments/workflow.py:613-628`: `clinic_id, payment_id, refund_id, amount, currency,
reason_code, refunded_by, occurred_at`, every value a string). Returns a **list** because one
refund can legitimately need several funding legs. **Wired to the real `payment.refunded`
event-bus subscription as of Task 14** — see "Event subscriptions" below.

**Resolution order — read this before changing any of it.**

1. **`explicit_funding`**, a list of real `(account_id, amount)` pairs an authorized caller
   supplied, wins outright and nothing below runs. Each account must exist, be active, belong to
   this clinic, and match the refund's currency; amounts must sum **exactly** to the refund
   amount; one account may not appear twice (the derived key can't represent two legs on one
   account). Any failure is a plain `ValueError` with nothing posted — **never** a silent fallback
   to automatic routing, since the caller's whole point was that the cascade's answer wasn't the
   one they wanted. Same contract as `routing.resolve_account`'s own override path.
2. **The three-tier cascade**, in order:
   - **Tier 1 — the payment's own original entry, whatever its `status`.** `origin_payment_id` +
     `source_type='payment'`, **no status condition** (`post_payment_recorded` creates exactly one
     per payment). Funds `min(still_unfunded, entry.amount - Σ fund_consumptions)` from that
     entry's **own account** — for `card` that is the unsettled clearing entry; for every other
     method it is the already-`confirmed` cash/bank entry. See "Tier 1 is the payment's own entry,
     not just a pending one" below — this was a real bug, fixed after the first implementation.
   - **Tier 2 — this payment's settled bank leg(s).** Every confirmed `source_type='settlement'`
     entry carrying this `origin_payment_id`, **oldest settlement first** (FIFO by `at`), each
     against its own remaining availability, each with its own key.
   - **Tier 3 — ordinary bank balance.** Anything still unfunded comes from
     `resolve_account(db, clinic_id, "bank", currency)`.

   A **positive** `FundConsumption` (`consumer_type='refund'`, `consumer_id=refund_id`) is written
   only against a source that is genuinely a **consumable fund** — `_is_consumable_fund(entry)`,
   which mirrors `fn_check_fund_consumption_bounds()`'s own "valid direction" rule exactly
   (`status='pending'` **or** `source_type='settlement'`). So: a card payment's pending clearing
   entry → yes; every tier-2 settlement bank leg → yes; a **confirmed** payment entry (cash,
   insurance, upi, netbanking, other) → **no**; tier 3 → **no**. A refund draw-down consumes
   availability exactly like a settlement's does; only a reversal ever restores, and
   `fund_consumptions.amount` being signed is what makes that distinction expressible.

**Serialization across both resolution paths (task-review finding, Important — fixed).** The
cascade-vs-cascade race was already closed: two concurrent cascade calls both take `FOR UPDATE`
on the same payment lineage (`_lock_funding_sources`) before either checks for a replay, so
whichever goes second genuinely blocks and then sees the first one's committed legs. The
`explicit_funding` branch took **no lock of any kind** — a real gap, not a theoretical one: an
operator's `explicit_funding=[(A, 100)]` for `refund_id=R` arriving at the same instant as the
real cascade (no explicit funding) for that same `R` use different idempotency keys
(`refund:R:explicit:{A}` vs `refund:R:clearing`), so neither call's uncommitted row is visible to
the other's own `_existing_refund_legs` replay check — both commit, and `R` ends up funded twice
(200 posted against a 100 refund).

Fixed with a Postgres advisory transaction lock keyed on `(clinic_id, refund_id)` —
`func.pg_advisory_xact_lock(func.hashtextextended(f"{clinic_id}:refund:{refund_id}", 0))`, the
same idiom as `routing._create_default_account` /
`core.utils.currency.lock_organization_currency_change` (never Python's built-in `hash()`, which
is per-process-salted and does not agree across connections) — taken at the very top of
`post_payment_refunded`, **before either branch does anything**. Scoped to this one refund's own
lineage only, so it never serializes two unrelated refunds against each other. This is
**additional to**, not a replacement for, the existing `FOR UPDATE` row lock below — that lock
still does its own real work (letting the cascade's own tier-1/tier-2 availability computation
see prior consumption correctly); the new advisory lock's only job is closing the gap between the
explicit path and everything else for the *same* `refund_id`.

Proven with a real two-connection test, same shape as the cascade-vs-cascade concurrency test
below: one call's transaction is deliberately held open (after posting, before commit) while the
other starts on its own connection and genuinely blocks —
`tests/modules/treasury/test_refund_posting.py::
test_concurrent_explicit_and_cascade_refunds_for_the_same_refund_id_fund_exactly_once`. Asserts
both calls resolve as `"committed"` (the second as an idempotent replay of the first's legs, not
a rejection and not a second post), both agree on the exact same persisted leg ids, the refund's
total posted amount is exactly 100.000 (never 200.000), and the second call's resolution time
shows it genuinely blocked for roughly the first call's hold duration rather than merely not
colliding by luck.

**A zero-tier-1-candidate refund now logs a warning instead of funding silently from tier 3
(task-review finding, Important — fixed).** `post_payment_recorded` guarantees exactly one
`source_type='payment'` entry per payment. So once tier 1 matches regardless of status (the
correction below), `_lock_funding_sources` returning **zero** rows for a real `payment_id` is
itself an anomaly, not a legitimate "nothing to see here" — out-of-order event delivery, a failed
earlier posting, or a refund of a payment that predates treasury's installation in this clinic.
Before this fix that case was handled completely silently: the tiered loop did nothing and the
full refund amount fell through to tier 3 with zero signal — exactly the misattribution class the
tier-1 correction below exists to eliminate, just with no observability at all.

Fixed by logging `logger.warning(...)` (module-level `logger = logging.getLogger(__name__)`,
lazy `%s`-style formatting — the same convention `notifications/service.py` uses) naming the
`payment_id`/`clinic_id`/`refund_id` whenever `_lock_funding_sources` returns empty. **Never
raises** — a payment genuinely predating treasury installation is a legitimate, non-exceptional
case, and blocking the refund outright would be worse than paying it from the clinic's general
bank account. Behavior is otherwise completely unchanged: the refund still completes in full,
entirely from tier 3, with no `FundConsumption` row. Tests:
`test_a_payment_with_no_treasury_entry_at_all_logs_a_warning_and_still_refunds_from_tier_three`
(the warning fires and the refund still completes correctly) and its negative control,
`test_a_payment_with_a_real_treasury_entry_logs_no_warning` (the ordinary case — a real tier-1
candidate exists — logs nothing at `WARNING` or above).

## Tier 1 is the payment's own entry, not just a pending one (bug found and fixed within Task 13)

Worth reading in full before touching `_lock_funding_sources` — this was a real money-misattribution
bug in the task's own specification, caught only after the first implementation shipped.

The original tier-1 filter was `source_type='payment' AND status='pending'`. But
`post_payment_recorded` posts `status='pending'` **only for `card`** — cash, insurance, upi,
netbanking and other all post `confirmed`. So for every one of those methods tier 1 matched
nothing, tier 2 matched nothing (they have no settlement concept at all), and the refund fell
straight through to tier 3: a $50 cash refund was paid out of the clinic's generic routing-default
**bank** account, reducing the bank balance while the cash drawer the money actually came from was
left untouched.

- **Before** (200.000 cash payment, 50.000 refund): cash account `200.000`, bank account
  `-50.000`.
- **After**: cash account `150.000`, bank account `0.000` — the refund leaves where the payment
  arrived.

**The fix has two halves, and the second is not optional.** Dropping the `status` condition alone
makes the account correct but then attempts a `FundConsumption` against a confirmed entry, which
`fn_check_fund_consumption_bounds()` **refuses** — verified live, not reasoned about:
`fund_consumptions: source treasury entry … is not consumable (status=confirmed,
source_type=payment)`. That would have turned every cash refund into a hard failure in production
while passing every `create_all` test. Hence `_is_consumable_fund` above: tier 1 funds from a
confirmed entry against that entry's own account and writes **no** consumption row.

That is also the semantically correct rule, not just the one the database enforces:
`fund_consumptions` tracks availability of money **not yet in its final place**. A confirmed cash
payment's money is already in its final account — its availability simply *is* that account's
derived balance, and tracking it twice is exactly the drift-prone duplicate this ledger exists to
avoid. The "a payment can never be over-refunded" guarantee lives upstream where it belongs:
`payments.refund_payment` enforces `already_refunded + other_reserved + amount <= payment.amount`
under a row lock on the payment.

**Card behaviour is unchanged** by all of this: a card payment's own entry is `pending` already,
so tier 1 picks it up under either filter, and the unsettled-first ordering the cascade is named
for still holds wherever it means anything — only a card payment can have a tier-2 fallback at all.

**This bug class is why `test_refund_posting.py` now carries one `alembic_roundtrip`-marked test**
(`test_cash_refund_posts_cleanly_against_the_real_migrated_schema_with_its_bounds_trigger`): every
other test in the file runs on the `create_all` schema, which has no knowledge of the trigger, and
that blind spot is precisely what let the half-fix look correct. Any future change to which
sources tier 1 matches, or to when a consumption row is written, must be re-verified against the
migrated schema — not just the fast suite.

Leg keys: `refund:{refund_id}:clearing` · `refund:{refund_id}:bank:{settlement_entry_id}` (one per
contributing settlement — a refund spanning two gets two distinct keys, never one merged leg) ·
`refund:{refund_id}:bank:general` · `refund:{refund_id}:explicit:{account_id}`.

**Why tier 3 exists (the F6 plan's own Review Focus #1).** A processor fee means the bank never
received the full gross, so tiers 1-2 alone cannot fund a *full* refund of a settled payment: $200
collected, $5 fee, $195 settled, $200 refunded needs the last $5 from the clinic's general funds.
Without tier 3 that refund is simply impossible to post.

**Unsettled-first, never proportional.** $200 payment, $120 settled / $80 still pending, $50
refund → **$50 entirely from clearing**, not a 60/40 split. This is the behaviour
`test_refund_after_partial_settlement_splits_by_unsettled_first_not_proportionally` exists to pin
down; don't "fix" it into a proportional split.

**Locking.** Tier 1's and tier 2's candidates are selected and locked `FOR UPDATE` in **one**
statement ordered by `id` ascending — a single deterministic order across both tiers, so a
concurrent refund or settlement touching the same lineage can never take them in the opposite
order and deadlock (Postgres's `LockRows` node sits above the `Sort`, so the rows really are
locked in that order). Availability is computed only **after** the lock, so a refund that went
second genuinely sees what the first one already consumed. Proven with a real two-connection test
and confirmed to depend on the lock: removing `.with_for_update()` and re-running made two
concurrent 150.000 refunds consume **300.000** against a 200.000 clearing entry. `kind` is
deliberately *not* part of the candidate filter — which `kind` a settlement's bank leg carries is
Task 15's decision; tier-2 membership is `source_type`/`status`/`origin_payment_id` alone.

**Idempotent as a whole unit, not merely per leg** — and the ordering of the two mechanisms is
load-bearing. Per-leg keys alone are *not* sufficient: once the first delivery has drawn a tier to
zero, re-running the cascade would skip that tier and fund the same money from a *different* tier
under a *different* key, colliding with nothing and double-refunding. So the replay check (every
entry already posted for this `refund_id`; the total must match the refund amount, else
`TreasuryIdempotencyConflictError`) runs **after** the locks are taken — therefore after any
concurrent first delivery has committed and become visible. The comparison is on the *total*
rather than leg-by-leg on purpose: the same refund amount can legitimately be funded by a
different split (an explicit override vs. the cascade), and all of those mean the same thing — the
money already left. Each leg additionally follows the established `begin_nested()` + unique-key
pattern against the real constraints.

`created_by` is deliberately **not** set from the payload's `refunded_by`: it is an FK to
`users.id`, and a second `IntegrityError` source inside the exact `except` branch that implements
idempotency would make a genuine FK failure indistinguishable from a key collision. The acting
user is already recorded authoritatively on the `payments.Refund` row.

**Batch-settlement NULL `origin_payment_id` — now handled, Task 15.** Tier 2 finds settlement bank
legs via `origin_payment_id`. A *batch* settlement spanning several payments (`SettlementService
.confirm_settlement`, see "Settlement confirmation" below) cannot carry a single
`origin_payment_id` on its `bank_net` leg and leaves it NULL. This is now proven **safe**, not
resolved with a new lookup mechanism (that mechanism — a direct `fund_consumptions`-table lookup
replacing the denormalized `origin_payment_id` shortcut — stays deferred to whatever later task
actually needs it, per Task 15's own brief): a refund of one of the batch's underlying payments
still resolves correctly, because tier 1 above computes its own entry's remaining availability via
a genuine, direct `fund_consumptions` sum (`_consumed_by_source`) against that **original pending
entry**, scoped by `source_entry_id` alone — never by `origin_payment_id`. The batch settlement's
own consumption row against that pending entry is found by this sum regardless of what the
*settlement's* `bank_net` leg carries; the NULL leg is simply never a tier-2 candidate (invisible
to that query, not "exhausted") and is never touched. Proven with a real worked example, not
asserted in isolation: `tests/modules/treasury/test_settlement.py::
test_batch_settlement_across_two_payments_leaves_origin_payment_id_null_and_refund_funding_stays_safe`.

**Also found and fixed in this task**: `test_treasury_uninstall_roundtrip_is_branch_scoped`'s
downgrade loop was bounded at `range(10)` while the branch reached 11 revisions with `tre_0011`,
so it stopped one step short of the table-dropping revision and reported "treasury tables survived
full downgrade" — a stale guard, not an uninstall defect (same stale-step-count defect already
repaired once in `whatsapp_kapso` after `wak_0011`). Now `range(50)`, with a comment stating it is
a runaway guard and not a step count.

Tests: `tests/modules/treasury/test_refund_posting.py` (18 + 1 `alembic_roundtrip` — the 3 added
by the task-review findings above are included in the 18) — settlement
fixtures are built
**ORM-direct** (predates Task 15's `SettlementService.confirm_settlement` and was never updated
to use it — these tests exercise `post_payment_refunded`'s own cascade logic against whatever a
confirmed settlement leaves behind in the schema, which is unaffected by how that schema got
written). Plus 2 in `test_migrations.py` (the widened CHECK accepts `payment_out`; `payment_in`
100.000 then `payment_out` 25.000 derives 75.000, not 125.000 — the sign half a CHECK test alone
would miss).

## Settlement confirmation (`settlement.py`, financial architecture program F6, Task 15)

`SettlementService.confirm_settlement` is the write side of `CardSettlement`/`FundConsumption`
(`tre_0008`, F6 Task 6 — schema only until this task). It posts one card-processor payout: money
moves out of a `card_clearing` account and into a `bank` account, and exactly which pending fund
entries it drew down is recorded via `FundConsumption` rows, mirroring `posting.py`'s own
locking/idempotency/optimistic-insert shapes rather than inventing new ones.

**The accounting model**, derived directly from `CardSettlement`'s own `ck_card_settlements_totals`
CHECK (`gross_amount = fee_amount + net_amount`): `gross_amount` is the sum of whatever pending
entries the caller selected (`selections: list[tuple[source_entry_id, amount]]`); `net_amount` is
what actually lands in the bank; `fee_amount` is the difference the processor kept. Three
`TreasuryEntry` legs, all sharing one `group_id`:

- **`clearing_net`** — `net_amount` outflow from `card_clearing_account_id`.
- **`clearing_fee`** — `fee_amount` outflow from `card_clearing_account_id`. Together with
  `clearing_net`, these remove exactly `gross_amount` from clearing — matching the total drawn
  down from the selected pending entries.
- **`bank_net`** — `net_amount` inflow into `bank_account_id`. **The critical leg**: this is what
  `posting._lock_funding_sources` (refund funding's tier 2, see "Refund funding" above) finds via
  `source_type == "settlement" AND status == "confirmed" AND origin_payment_id == <payment_id>`.
  Get any of those three fields wrong here and a refund silently falls through to tier 3 every
  time, with no error raised anywhere.

Both outflow legs share one new `kind`, `settlement_out` (following the established
`{noun}_{direction}` convention — `transfer_out`/`transfer_in`, `correction_in`/`correction_out`,
`payment_in`/`payment_out` — the *purpose* distinction between `clearing_net`/`clearing_fee` lives
in each leg's own derived idempotency-key suffix, not in `kind`); the inflow leg gets
`settlement_in`. New migration `tre_0012` widens `ck_treasury_entries_kind` for both — mirrored in
`TreasuryEntry`'s own model-level `CheckConstraint`, since `Base.metadata.create_all()`-built test
schemas read that directly rather than the migration's DDL. `TreasuryService._SIGN` gains
`settlement_out` (negative, load-bearing — `balances()`'s `case()` defaults any kind absent from
the negative list to `+1`, so an omitted outflow kind would be summed as a positive inflow) and
`settlement_in` (positive, documentation only, same as `payment_in`'s own entry).
`clearing_net`/`clearing_fee` carry `source_type="settlement"`/`source_id=settlement_id`/
`status="confirmed"` for audit traceability, same as `bank_net`, but nothing downstream keys off
them the way it does the bank leg.

**Zero-amount legs are omitted, never posted** — found while implementing, not in the task brief.
`TreasuryEntry.amount` is `CHECK amount > 0`
(`ck_treasury_entries_amount_positive`). A zero-fee settlement (`fee_amount == 0`, legal on
`CardSettlement` itself — nothing requires a processor fee) would otherwise attempt an invalid
zero-amount `clearing_fee` row; an all-fee settlement (`net_amount == 0`) would attempt two
(`clearing_net` and `bank_net`). `confirm_settlement` only builds a leg whose own amount is
positive. `gross_amount` is always positive (every selection amount must be, and `selections`
must be non-empty), so at least one leg always exists.

**`origin_payment_id` propagation.** If every selected source entry shares one `origin_payment_id`
(the common, single-payment settlement), the `bank_net` leg inherits it — the property tier 2's
indexed lookup depends on. If the selections span pending entries of *different* payments (a
batch settlement), it is NULL — see "Batch-settlement NULL `origin_payment_id` — now handled, Task
15" above for how refund funding stays safe in that case without a new lookup mechanism.

**Idempotency, two layers, same shape as `post_payment_refunded`'s own cascade.**
`CardSettlement.idempotency_key` (globally unique, not per-clinic — the model's own column) is the
unit a retry is judged against: a repeated call with the exact same key and the exact same
resulting `clinic_id`/`card_clearing_account_id`/`bank_account_id`/`gross_amount`/`fee_amount`/
`net_amount`/`currency` returns the original row unchanged — the legs/consumptions from the first
successful attempt are not re-created. A key reused with different content raises
`TreasuryIdempotencyConflictError`. This existing-settlement check runs **before** the
availability-validation step (lock the selected sources first, then check for a replay, then — only
if no replay — validate each selection against remaining availability) — the same ordering
`post_payment_refunded` uses (lock, then `_existing_refund_legs`, then tier computation) and for
the same reason: an ordinary sequential retry of a *full* settlement would otherwise find its own
pending entry already fully drawn (by its own first attempt) and spuriously fail
"exceeds remaining availability" on the second call. The `begin_nested()`/`IntegrityError` catch
(same `db.add()`-inside-the-block, never-plain-`db.rollback()` pattern as `posting.py`) handles the
genuinely concurrent case: two calls for the same key that both miss the early check because
neither has committed yet.

Each of the three legs *additionally* carries its own derived idempotency key
(`f"{idempotency_key}:clearing_net"` / `":clearing_fee"` / `":bank_net"`) against the real,
pre-existing `uq_treasury_entries_clinic_idempotency` partial index — the "two keys for three
legs" gap the task brief named explicitly; now one key per leg, each independently
read-back-and-verified in `tests/modules/treasury/test_settlement.py::
test_three_legs_have_three_distinct_keys_all_individually_verifiable`.

**Locking.** Every selected source entry is locked `FOR UPDATE`, one statement, `id` ascending —
the same shape as `posting._lock_funding_sources`, so a concurrent settlement/refund touching the
same lineage can never take rows in the opposite order and deadlock. Availability
(`posting._consumed_by_source`, imported directly rather than duplicated) is computed only after
the lock. Proven with a real two-connection test:
`test_concurrent_settlements_cannot_jointly_over_consume_the_same_pending_entry` — two settlements
each try to draw 60.000 from the same 100.000 pending entry (jointly 120.000, impossible); the one
that goes second re-reads availability after the first commits, sees only 40.000 remaining, and
correctly raises `ValueError` rather than committing a second, jointly-impossible draw. Unlike
refund funding (which always has tier 3 as a fallback and therefore always succeeds), a settlement
has no such fallback — a genuine over-selection is a real `ValueError`, not silently absorbed.

**Validation** (all plain `ValueError`, raised uncaught, never swallowed): every selected source
entry must exist, belong to this clinic, be a genuinely consumable fund
(`posting._is_consumable_fund`'s exact rule, imported directly), and **belong to the declared
`card_clearing_account_id`** (fixed as a review follow-up — see "Two review-confirmed bugs fixed
after the initial commit" below); each selection's amount is checked against that entry's own
remaining availability; `fee_amount >= 0` and the derived `net_amount >= 0`; both
`card_clearing_account_id` and `bank_account_id` must belong to this clinic, actually have
`kind="card_clearing"`/`kind="bank"` respectively (same review pass), and share one currency
(stored as `CardSettlement.currency`).

**Event**: publishes `EventType.TREASURY_FEE_RECORDED` (payload: `clinic_id`, `settlement_id`,
`fee_amount`, `currency`, `settled_at`) as the last step inside the same `begin_nested()` block —
never on a replay (an early-returned existing settlement skips the whole insert-and-publish
attempt entirely). Payload-only: `settlement.py` imports nothing from `expenses`;
`treasury.manifest.depends` stays `[]`.

Tests: `tests/modules/treasury/test_settlement.py` (20 tests) — full/partial settlement with
correct resulting balances; the three-distinct-keys test above; the single-payment tier-2 interop
proof (a real `posting.post_payment_refunded` call against this task's own `bank_net` leg); the
batch/NULL-`origin_payment_id` case; idempotent retry and same-key-different-content conflict; the
event publish; eight validation-failure cases (the original six plus the two review-follow-up
account-kind cases below); the duplicate-`source_entry_id`-collapses-cleanly case below; and the
concurrency test above. Full module regression: `tests/modules/treasury/` 162 passed (157 fast +
5 `alembic_roundtrip`), zero regressions.

**Two review-confirmed bugs fixed after the initial commit, plus a secondary finding.**

1. **(Critical) A selected source entry was never checked against the declared clearing
   account.** Reviewer's live repro: two `card_clearing` accounts A and C in the same clinic, a
   $100 pending entry in A, `confirm_settlement(card_clearing_account_id=C.id,
   selections=[(entry_in_A, 50)])` — succeeded with no error. Account C (which never received any
   money) went to **-50.000**; account A (which actually holds the $100) stayed at **100.000**
   even though `fund_consumptions` recorded 50.000 as drawn down — an unbacked negative balance
   on one account, a silently-understated-but-unreflected availability on the other, breaking
   the ledger's conservation invariant with zero error. Fixed by adding
   `entry.account_id != card_clearing_account_id` to the existing per-selection validation loop
   (right after the `_is_consumable_fund` check) — raises `ValueError` naming the entry, its real
   account, and the declared clearing account. Test:
   `test_selection_naming_an_entry_from_a_different_clearing_account_raises_value_error` —
   reproduces the exact two-account repro and additionally asserts zero `CardSettlement`/
   `TreasuryEntry`/`FundConsumption` rows exist afterward and both accounts' balances are
   untouched, proving the whole attempt is cleanly rejected, never partially applied.

2. **(Important) A `selections` list naming the same `source_entry_id` twice crashed with an
   unhandled `NoResultFound`, not a clean `ValueError`.** The per-selection loop correctly
   accumulates a repeated `entry_id` into `allocated` (two valid sub-amounts against the same
   entry, each individually within remaining availability, pass validation fine) — but
   `consumptions` was built from raw `selections`, not `allocated`, so a repeated `entry_id`
   produced two `FundConsumption` rows sharing the same `(source_entry_id,
   consumer_type="settlement", consumer_id)` — straight into
   `uq_fund_consumptions_source_consumer`. The resulting `IntegrityError` fell into the generic
   `except IntegrityError` handler below, which assumes any `IntegrityError` there means an
   idempotency-key race and does `.scalar_one()` against `CardSettlement` by that key — but since
   the whole `begin_nested()` savepoint had rolled back and nothing was ever committed under that
   key, the query found zero rows and raised an unhandled `NoResultFound` instead of the
   `ValueError` this module's own raise-not-swallow contract requires. Fixed by deriving
   `consumptions` from `allocated.items()` instead of raw `selections` — `allocated` already
   correctly sums every sub-amount against a repeated entry_id into one total, so one
   `FundConsumption` row per distinct source entry (for its *total* allocated amount) is both the
   correct accounting and avoids the constraint collision entirely; `selections` was always meant
   to represent draws against *distinct* funds, so a legitimately repeated entry collapsing to one
   summed consumption, not two sub-amount rows, is the right behavior, not a compromise. Test:
   `test_duplicate_source_entry_id_in_selections_collapses_to_one_fund_consumption` — confirmed
   pre-fix to crash with `NoResultFound`; post-fix asserts the settlement succeeds, exactly one
   `FundConsumption` row exists with the summed total, and all three legs reflect the correct
   combined `gross_amount`/`net_amount`.

3. **(Secondary, also fixed) No validation that `card_clearing_account_id`/`bank_account_id`
   actually have the expected `kind`.** Only clinic-membership and shared currency were checked —
   a `bank` account could be passed as `card_clearing_account_id` (or vice versa) and nothing
   caught it. Added a `kind` check for each account, right after its own existence/clinic check.
   Tests: `test_card_clearing_account_id_of_wrong_kind_raises_value_error`,
   `test_bank_account_id_of_wrong_kind_raises_value_error`.

   All three fixes are within `settlement.py` and its own test file only — no change to
   `posting.py`, `routing.py`, `service.py`, or any migration; the idempotency-replay ordering and
   locking shape above are both unchanged.

## Settlement reversal (`settlement.py`, financial architecture program F6, Task 18)

`SettlementService.reverse_settlement` is the counterpart to `confirm_settlement` — the highest-
risk task in the F6 plan, because this exact equation went through two full architecture review
rounds before any code was written, and the second review caught a genuine sign error in the
first revision (marking a reversed leg "fully spoken for" with a **negative** `FundConsumption`
instead of a positive one — which would let repeated reversal requests increase apparent
availability without bound instead of being correctly rejected).

**The equation, every leg, signed.** `B_remaining = net_amount - Σ(fund_consumptions against the
bank_net leg)`. If `B_remaining == 0` the leg is fully spoken for — by a refund, or by an earlier
reversal of this same settlement — and `SettlementFullyConsumedError` is raised, naming every
blocking consumer (`blocking_refund_ids`, plus any non-refund consumer named in the message text).
Otherwise:

1. Insert a **positive** `FundConsumption` of `+B_remaining` against the `bank_net` leg
   (`consumer_type="settlement_reversal"`, a fresh `consumer_id` per call — never the
   settlement's own id, since `uq_fund_consumptions_source_consumer` would then refuse a second
   reversal attempt against the same leg even if that attempt were legitimately a different call).
   **Why positive, not negative — re-derived here, not assumed**: `remaining = net_amount -
   Σ(signed consumptions)`, so a *positive* entry is what drives this leg's own remaining
   availability to exactly zero — which is what makes a second, independent reversal attempt
   against the same settlement correctly compute zero remaining and be rejected. A negative entry
   would do the opposite: `remaining` would increase without bound on repeated calls, since each
   wrongly-signed consumption pushes it *up* instead of down.
2. Post a confirmed `reversal_out` outflow of `B_remaining` from the settlement's own
   `bank_account_id` — real money leaving the bank, undoing the original `bank_net` deposit.
3. **Restore availability — a separate, distinct fact, never a second `FundConsumption` row and
   never a sign-flipped mirror of step 1's entry.** Post a new, *pending* `reversal_in` inflow of
   `B_remaining + fee_to_reverse` into the settlement's own `card_clearing_account_id`. This is the
   one and only place reopened money is ever represented — the original entries (E1...En) this
   settlement first drew from are never touched; their own consumption-by-this-settlement stays an
   accurate historical fact, and the *current* availability of that value lives entirely in this
   one new entry instead. `outstanding_clearing_balance` (below) needs no special-cased term for
   it — it is summed by the exact same base query as every other pending entry on the account. This
   is **the fix for the double-counting defect** an earlier design revision had (a separate "+
   reversed settlements gross" term in the balance formula) — that term is deleted outright, not
   patched, because the whole point of this design is that the reopened money is just an ordinary
   pending entry the formula already sums correctly.

New migration `tre_0013` widens `ck_treasury_entries_kind` to add `reversal_out`/`reversal_in`
(also mirrored in the model's own `CheckConstraint`). `TreasuryService._SIGN` gains `reversal_out`
(load-bearing, negative) and `reversal_in` (documentation only, same shape as every prior inflow
kind).

**`fee_to_reverse`** (see `settlement.py`'s own `_fee_to_reverse` for the exact table):
`reversal_type="correction"` + `fee_was_incurred=False` → the whole `fee_amount` (nothing real
happened — the fee is fully undone too); `"correction"` + `fee_was_incurred=True` → `0` (the fee
was genuinely charged even though the settlement *record* was wrong — correcting the record
doesn't undo a real charge); `reversal_type="processor_reversal"` → `fee_waived_amount` (`0` by
default — sunk cost unless staff confirm an actual waiver), capped at `fee_amount` so a caller can
never claim back more fee than was ever charged. `fee_was_incurred` is required (raises
`ValueError` if omitted) only for `"correction"` — `"processor_reversal"` never reads it.

**`CardSettlement` is updated with**: `status` (`'reversed'` iff `B_remaining == net_amount` —
nothing was ever drawn down by a refund or a prior reversal before this call; `'partially_
reversed'` otherwise); `reversed_amount = B_remaining` (this call's own reopened amount, an
assignment, not a running total — the task brief's own wording, verbatim); `fee_reversed_amount +=
fee_to_reverse` (additive); `reversal_type`, `reversal_reason`, `reversed_at`, `reversed_by`,
`reversal_idempotency_key`.

**Event**: publishes `EventType.TREASURY_FEE_REVERSED` (`fee_to_reverse` equals the settlement's
full `fee_amount` — the whole fee was undone by this call) or `EventType.TREASURY_FEE_ADJUSTED`
(anything less — a partial waiver), whenever `fee_to_reverse > 0`, in the same transaction,
payload-only: `clinic_id`, `settlement_id`, `fee_amount` (the reversed/adjusted amount —
deliberately the same key `TREASURY_FEE_RECORDED` uses rather than a new one, so a future
subscriber can handle all three fee events generically), `currency`, `settled_at`. Zero import of,
or call into, `expenses`, same as `confirm_settlement`.

**`Payment`/`Refund` are never touched** — this module has no import of `payments` at all.
Confirmed by a dedicated test
(`test_reversal_never_changes_payment_amount_or_refund_totals`) that creates real `Payment`/
`Refund` rows (deliberately unrelated to the settlement being reversed, to prove the general
claim) and re-reads them fresh after a real reversal — not merely by the absence of an import.

**Idempotency, same shape as `confirm_settlement`.** The settlement row (and its `bank_net` leg)
are locked `FOR UPDATE` first; if `settlement.reversal_idempotency_key` already equals this call's
key, this is a replay of an already-applied reversal — its content (`reversal_type`, `reason`, and
the recomputed `fee_to_reverse`, checked against the delta actually applied, read back from the
reversal's own two legs rather than trusted from the settlement's own — possibly cumulative —
`reversed_amount`/`fee_reversed_amount` columns) is checked, and the original result is returned
without writing anything new. This check runs **before** `B_remaining` is computed — for the same
reason `confirm_settlement`'s own existing-settlement check runs before its availability
validation: the first successful call already drove this leg's remaining availability to zero, so
an ordinary sequential retry would otherwise spuriously see "fully consumed" instead of being
recognized as the same request. A key reused with different content, or reused for a different
settlement, raises `TreasuryIdempotencyConflictError` — including via the
`begin_nested()`/`IntegrityError` catch, for the genuinely concurrent case (in practice only
reachable for two *different* settlements racing to reuse the same global `reversal_idempotency_
key` — a same-settlement race is already serialized by the `FOR UPDATE` lock taken at the top, so
that path is defensive, matching `confirm_settlement`'s own symmetric shape, rather than
independently proven with a live two-connection test).

**Load-bearing ordering inside the transaction, found during implementation — not in the task
brief.** `CardSettlement`'s own attribute mutations (`status`, `reversed_amount`, …) happen
*inside* `async with db.begin_nested():`, never before it — exactly the same rule root `CLAUDE.md`
states for a new `db.add()`-ed row, generalized to an already-persistent object's dirtied
attributes. `begin_nested()` auto-flushes any pending change (new *or* dirty) while establishing
its SAVEPOINT, before the SAVEPOINT SQL is even sent; mutating `settlement` earlier would risk the
exact same "no SAVEPOINT ever existed to roll back to" failure mode that rule exists to prevent,
just triggered by a dirty UPDATE instead of a new INSERT, for an `IntegrityError` on the globally-
unique `reversal_idempotency_key` column.

**`SettlementService.outstanding_clearing_balance(db, account) -> Decimal`** — the formula
`TreasuryService.update_account`'s `card_clearing` deactivation guard inlined as a deliberate,
temporary duplicate back in Task 11 (that task's own comment named this method, not-yet-built, as
the eventual canonical home — mistakenly citing "Task 14," a stale renumbering artifact from this
plan's own history; fixed to say Task 18). `Σ(pending TreasuryEntry.amount for this account) -
Σ(FundConsumption.amount joined through those entries)`, with **no special-cased term for a
reversal's reopened money** — the whole point of this design is that the `reversal_in` entry it
posts is just another ordinary pending entry this same query already sums correctly. `update_
account` now calls this method directly (a local import inside the function, to break the circular
import `settlement.py`→`service.py`→`settlement.py` that a top-level import would create — `
settlement.py` already imports `TreasuryIdempotencyConflictError` from `service.py`).

Tests: `tests/modules/treasury/test_settlement.py` (12 new, the 11 worked examples named in the
task brief plus one — the brief's own prose runs to 12 distinct test names) — every correction/
processor_reversal/fee-waiver combination with hand-computed expected amounts (a single $200/
fee-$5/net-$195 settlement reused across most of them so the numbers stay comparable); a partial
reversal after a real $50 refund (via `post_payment_refunded`, tier 2) naming the blocking refund;
a fully-consumed rejection; a same-key replay that writes nothing a second time and never
re-publishes the fee event; the direct sign-regression proof (reads the first reversal's own
`FundConsumption` row and asserts it is `+100.000`, then shows a second, independent reversal
attempt against the same settlement is correctly rejected); the `Payment`/`Refund`-untouched
proof; the double-counting-defect-is-gone proof via `outstanding_clearing_balance`; and the
`TREASURY_FEE_REVERSED`/`TREASURY_FEE_ADJUSTED` payload-only event proof. Full module regression
after this task: `tests/modules/treasury/` 174 passed (169 fast + 5 `alembic_roundtrip`), zero
regressions.

## Cross-currency transfers (`service.py`, financial architecture program F6, Task 27)

`TreasuryService.transfer` gains an `fx_rate: Decimal | None` keyword parameter — the write side
of `tre_0009`'s schema-only `fx_rate`/`counter_amount`/`counter_currency` fields (Task 7).
**Required** when `from_account.currency` and `to_account.currency` are both set and differ;
**rejected** (422) otherwise — a same-currency transfer carrying an `fx_rate` is a caller
mistake, not something to silently ignore. `amount` is always what leaves `from_account`, in its
own currency, quantized to its own minor unit; `to_account` receives `amount * fx_rate`,
quantized to **its own** minor unit — never the same raw `amount` both legs share in the
same-currency path. Each leg's own `fx_rate`/`counter_amount`/`counter_currency` record the
*other* leg's currency/rate on itself, per `tre_0009`'s own schema comment: the `to_account`
leg's `fx_rate` is the reciprocal of the caller's own rate, quantized to the column's own
6-decimal scale (`Numeric(18, 6)`).

**Deliberately not auto-resolved from `core.utils.currency.latest_exchange_rate`** — that
organization-level historical rate exists for patient billing (CUR-04, a different real-world
question: "what rate did the operator's own bank actually apply to this specific account-to-
account movement, entered with the real receipt in hand"). Trusting the caller's own figure,
validated for internal self-consistency via the quantization above (not cross-checked against
any external rate source), is the correct contract here — this module has no FK/import into
`organizations`'s exchange-rate history and this task doesn't add one.

The idempotency-replay comparison (`idempotency_key`) now compares each leg against its **own**
quantized amount (`from_amount`/`to_amount`) rather than one shared `quantized` value, since the
two can legitimately differ for a cross-currency transfer. `TREASURY_TRANSFERRED`'s payload gains
`counter_amount`/`counter_currency`/`fx_rate` — cross-currency only, additive, so
`activity_journal`'s existing non-transactional subscriber is unaffected either way.
`EntryResponse` (HTTP layer) gains `fx_rate`/`counter_amount`/`counter_currency` (`None` for
every same-currency entry, including every kind that existed before this task) — these columns
had been schema-only and un-serialized since `tre_0009`, a real pre-existing gap closed as part
of this task.

**Found and fixed in the same pass, not a separate follow-up**: the pre-existing
`test_transfer_between_mismatched_currencies_does_not_guess_and_does_not_crash` test asserted the
OLD (pre-Task-27) "leave the amount unconverted, don't crash" behavior as correct — that premise
is now obsolete (silently accepting an unconverted amount across two different currencies would
misstate the destination account's own balance in its own currency) and was rewritten to assert
the new 422. Tests (`tests/modules/treasury/test_treasury.py`): the rewritten mismatched-currency
test, a worked example (100 USD → 9,000,000 LBP at 90,000/USD, both legs' stored
amount/fx_rate/counter_amount/counter_currency asserted, both accounts' resulting balances
re-read fresh), a same-currency-with-fx_rate rejection, and two HTTP-level tests (a full
round trip asserting the response body's cross-currency fields, and a 422 when `fx_rate` is
omitted for a genuinely cross-currency pair). Full module regression: `tests/modules/treasury/`
all green, zero regressions in every pre-existing transfer test.

## Reconciliation (`reconciliation.py`, financial architecture program F6, Tasks 28-29)

`ReconciliationService.plan_activation(db, clinic_id) -> ReconciliationReport` — evidence
gathering only, never creates or mutates a `TreasuryEntry`/`TreasuryModuleActivation`/
`ReconciliationResolution` row. Three pieces of evidence:

- **`currency_mismatch_evidence`** — `True` only when this clinic has a real, historical
  `Payment` row in a currency other than its organization's own `base_currency`
  (`core.utils.currency.organization_currency_pair`) — evidence-based, not merely "an
  exchange-rate-history row happens to exist" (a clinic can configure a secondary currency and a
  rate history and never actually use it).
- **`manual_entries`** — every `TreasuryEntry` with `source_type IS NULL`: a manual
  transfer/correction/opening-balance entry, as opposed to one an automated posting (Tasks
  12-23) created. Not "missing" anything — surfaced for a human reviewing this clinic's books.
- **`unposted_payments`/`unposted_refunds`** — `Payment`/`Refund` rows with no matching
  `TreasuryEntry` (`source_type`/`source_id`) whose own timestamp falls inside a real
  **activation gap**: before the clinic's first `TreasuryModuleActivation` row, or strictly
  between a deactivation and the next reactivation. A matching item found **after** the clinic's
  current (open) activation period is reported in `defects` instead — treasury was already
  installed and should have posted it, a live defect to investigate, never silently treated as
  reconciliation-eligible or backfilled.

**`TreasuryModuleActivation`** (new table, `tre_0015`) is the real, queryable activation-cutoff
log this gap-scoping depends on — not a documented concept. Written by `TreasuryModule
.install`/`.uninstall` (`__init__.py`): every install opens one row per existing clinic; every
uninstall closes every currently-open row. A partial unique index enforces at most one open
period per clinic at a time. `install()`/`uninstall()` are exempted in
`test_tenant_scope_convention.py`'s own `ALLOWLIST` — module install/uninstall is a global,
not-per-clinic action by design, the same documented exemption `nav_online`/`prescriptions`/
`sdi_it`/`sistema_ts`/`verifactu` already use for their own uninstall hooks.

**A real, scoped dependency exception, decided directly.** Detecting an unposted payment/refund
structurally requires reading `payments.models.Payment`/`Refund` — there is no way to reconcile
what this module's own ledger is *missing* using only its own data, by definition (an unposted
item never fired an event, so it left no trace here). `treasury.manifest.depends` gains
`payments` for exactly this (see "Dependencies" below for why it's judged safe).
**`expenses` is deliberately NOT added**, and `ReconciliationReport.unposted_expenses` is
therefore always an empty list — `expenses` is genuinely optional
(`installable=True`/`removable=True`), and widening `treasury`'s dependency to include it would
force every future `treasury` install to also install `expenses`, a real behavioral change to
this module's own optionality that no recovered plan text or product-owner conversation in this
program actually authorizes. Flagged here as a real, surfaced gap for whoever makes that call
next, not silently guessed past.

**`ReconciliationResolution` (new table, `tre_0015`, Task 28) — written by `.resolve` (Task 29).**
`resolve(db, clinic_id, item_type, item_id, resolution_type, reason, idempotency_key,
approved_by) -> ReconciliationResolution` — validates both `item_type`/`resolution_type` against
the real CHECK-constrained enums (`RESOLUTION_ITEM_TYPES`/`RESOLUTION_TYPES`, module-level in
`reconciliation.py`, not a free-form dict) and that `reason` is non-empty. Idempotent via the
real UNIQUE constraint on `idempotency_key` — a replay with identical `clinic_id`/`item_type`/
`item_id`/`resolution_type` returns the original row; a mismatch raises
`ReconciliationConflictError` (409 at the router). `confirmed_currency`/
`marked_already_settled`/`flagged_unresolvable` are all financially inert by construction — none
of the three ever creates a `TreasuryEntry`.

**`apply_safe_backfill(db, clinic_id, approved_by) -> list[ReconciliationResolution]`** — despite
its name, never posts a `TreasuryEntry` either ("backfill" means "resolve the gap," never
"retroactively post"). Re-runs `plan_activation`; when the resulting report's own
`currency_mismatch_evidence` is `False` (no real currency complexity for this clinic — the exact
"high confidence" signal the report already computes), auto-creates a `marked_already_settled`
resolution for every gap-scoped `unposted_payment`/`unposted_refund`, via `resolve` itself (same
validation, same idempotency — keyed deterministically as `f"safe-backfill:{item_type}:
{item_id}"`, so calling this twice is a safe no-op the second time). When
`currency_mismatch_evidence` is `True`, does nothing at all — too ambiguous to auto-resolve; a
human must call `resolve` directly.

Tests: `tests/modules/treasury/test_reconciliation.py` — both Task 28 plan-named required tests
(a payment with no posting after activation is a defect, not a reconciliation item; a
deactivation→reactivation gap is correctly scoped), a before-any-activation case, a
posted-payment-is-never-reported-unposted control, the refund side, both currency-mismatch-
evidence cases, the manual-entries case, the always-empty `unposted_expenses` case, one test
driving the real `install()`/`uninstall()` hooks end to end; plus both Task 29 plan-named required
tests (`resolve` creates zero `TreasuryEntry` rows, over both the direct call and the real HTTP
endpoint; an invalid `resolution_type` 422s at the schema layer), `resolve`'s own idempotent-
replay and conflicting-replay cases, and both `apply_safe_backfill` cases (resolves when
confident, does nothing when not — including a second, idempotent call producing no duplicate).

## Dependencies

`manifest.depends = ["payments"]` (F6 Task 28) — the one exception, added for
`ReconciliationService.plan_activation`'s own need to read `Payment`/`Refund` directly (see
"Reconciliation" below for why this is structurally unavoidable and why it's judged safe:
`payments` is `auto_install=True`/`removable=False`, so every deployment already has it
unconditionally — this formalizes an existing reality, not a new installation constraint).
Everything else stays payload-only: payment auto-posting is wired end-to-end as of F6 Task 14,
and expense auto-posting as of F6 Task 23 (see "Event subscriptions" below) —
`post_payment_recorded`/`post_payment_refunded`/`post_expense_recorded`/`post_expense_corrected`/
`post_expense_reversed` are all reachable from real service calls, payload-only throughout;
`posting.py`/`settlement.py`/`events.py` still import nothing from `payments` or `expenses`
(only `reconciliation.py` does, and only `payments`). The other direction of the expense
relationship — `expenses`' own subscription to `TREASURY_FEE_RECORDED`/`_ADJUSTED`/`_REVERSED` —
is `expenses/events.py`, not this module; see that module's own CLAUDE.md. `expenses` is
deliberately **not** a declared dependency here — see "Reconciliation" below.

## Event subscriptions (`events.py`, financial architecture program F6, Tasks 14 and 23)

`TreasuryModule.get_event_handlers()` returns:

```python
{
    EventType.PAYMENT_RECORDED: on_payment_recorded,
    EventType.PAYMENT_REFUNDED: on_payment_refunded,
    EventType.EXPENSE_RECORDED: on_expense_recorded,
    EventType.EXPENSE_CORRECTED: on_expense_corrected,
    EventType.EXPENSE_REVERSED: on_expense_reversed,
}
```

All five handlers are free functions in a dedicated `events.py` (not methods on
`TreasuryModule`), the same shape `recalls`' own `events.py` already established for a module
reacting to another module's lifecycle purely via event payloads. Each declares `db`
(transactional, ADR 0019) and does nothing but call straight through to the matching
`posting.py` function, discarding the return value — `on_payment_recorded(data, *, db)` calls
`post_payment_recorded(db, data)`; `on_payment_refunded(data, *, db)` calls
`post_payment_refunded(db, data)` (never with `explicit_funding` — that parameter is for a
different, non-event-driven authorized-override caller elsewhere in this program; the
event-driven path always uses the automatic cascade); `on_expense_recorded`/`_corrected`/
`_reversed` call `post_expense_recorded`/`post_expense_corrected`/`post_expense_reversed`
respectively (F6 Task 23). None of the five handlers catch anything: a posting failure (a
routing `ValueError`, an unmapped-method `KeyError`, a genuine
`TreasuryIdempotencyConflictError`) propagates uncaught, aborting the whole publisher's
transaction — proven concretely for the payment handlers in
`tests/modules/treasury/test_events.py::test_posting_failure_rolls_back_the_whole_payment`.

**Expense posting (`posting.py`, F6 Task 23).** `post_expense_recorded`/`post_expense_reversed`
route `method` through a new `EXPENSE_METHOD_TO_KIND` table (`routing.py`, deliberately separate
from `METHOD_TO_KIND` — `expenses.EXPENSE_METHODS` describes how a clinic pays a vendor, not how
a patient pays the clinic): `"cash"`→`"cash"`, every other method→`"bank"`, always
`status="confirmed"` (no clearing concept for an outgoing expense payment, unlike an *incoming*
card payment). Two new `TreasuryEntry` kinds, `expense_out`/`expense_in` (migration `tre_0014`,
`expense_out` load-bearing in `TreasuryService._SIGN`). Idempotent via
`f"expense:{expense_id}:recorded:{occurred_at}"`/`f"expense:{expense_id}:reversed:{occurred_at}"`
— the `occurred_at` component (not just `expense_id` alone) is load-bearing: an expense can be
marked paid, then unpaid, then paid again over its lifetime
(`ExpenseService.mark_paid`/`paid_to_unpaid`), firing `EXPENSE_RECORDED`/`_REVERSED` more than
once for the same `expense_id` — a fixed key (the `payment_in` convention) would wrongly treat
the second occurrence as a replay of the first.

`post_expense_corrected` is the "account-aware reversal" the task's own plan names: when a
correction changes `currency`/`method`, the money moves out of the *original* account and into
the *corrected* one (two legs, `expense_in` reversing the original + `expense_out` reposting the
new amount), never left split across both or silently re-pointed in place. This needed
`expenses`' own `EXPENSE_CORRECTED` event payload widened (F6 Task 23) from its original
Task-22 shape (`clinic_id`/`expense_id`/`correction_id`/`reason`/`occurred_at` only) to also
carry `payment_status`, `previous_amount`/`previous_currency`/`previous_method`, and
`amount`/`currency`/`method` (the corrected, current state) — see `expenses/CLAUDE.md`'s own
"Events emitted" section. `payment_status` gates whether anything is posted at all: an
`'unpaid'` expense was never posted by `post_expense_recorded` in the first place (`correct_
expense` forbids changing `payment_status`), so correcting it posts nothing, not a spurious
reversal of a posting that never happened. Both legs are keyed off `correction_id` (already a
genuine per-correction UUID, no `occurred_at` component needed — one correction ID can only ever
mean one specific correction).

Tests: `tests/modules/treasury/test_posting.py` (direct-call tests for all three functions,
including the one plan-named worked example,
`test_correcting_an_expenses_currency_reverses_the_original_account_and_posts_the_new_amount_to_a_different_one`,
and a multi-toggle test proving the `occurred_at`-keyed idempotency survives being posted and
reversed more than once); `tests/modules/treasury/test_events.py` (2 new, through the real
`ExpenseService`); `tests/modules/expenses/test_fee_events.py` (the other direction — see
`expenses/CLAUDE.md`'s own "Events consumed" section).

**Prerequisite fix this task required, in a different module**: `payments/workflow.py`'s
`record_payment` published `EventType.PAYMENT_RECORDED` with no `db=` at all
(`app/modules/payments/workflow.py:336-363`, before this task) — `EventType.PAYMENT_REFUNDED`'s
own publish call a few hundred lines later already passed `db=db` and needed no change. Since
`EventBus.publish` (`app/core/events/bus.py:85-90`) raises `RuntimeError` for *every* delivery of
an event the instant any one of its subscribers declares a `db` parameter while the publisher
offers none, `on_payment_recorded` above could not have been registered at all until the
publish call gained `db=db`. Confirmed via `grep -rn "PAYMENT_RECORDED" app/modules/*/` that
`notifications.on_payment_recorded` was the event's only pre-existing subscriber and that, at
the time, it declared no `db` parameter (own-session), so adding `db=db` at the publish site was
purely additive and changed nothing about how that handler ran. **Stale as of 2026-12-23**: that
handler was itself later found to be the second instance of the B34-TX bug class — registered
before `treasury` (so it ran first, on its own independent connection, and committed a
notification durably before a later `treasury`-posting failure could roll the whole payment
back) — and was converted to transactional (`begin_nested()` on the publisher's own session,
same shape as `on_credit_note_issued`). See `on_payment_recorded`'s own docstring in
`notifications/handlers.py` for the current, corrected behavior. Full detail in
`payments/CHANGELOG.md` and `notifications/CHANGELOG.md`.

Tests: `tests/modules/treasury/test_events.py` (5 new) — see that file's own module docstring for
what each test proves; unlike `test_posting.py`/`test_refund_posting.py` (direct calls with a
hand-built payload), every test here goes through the real `payments.workflow.record_payment`/
`refund_payment` and the real, process-global `event_bus`.

## Permissions

`treasury.read`, `treasury.write`, `treasury.confirm`, `treasury.reverse`, granted to
`admin` (`*`) only until a clinic widens grants via the roles UI.

## Frontend

`pages/treasury/index.vue` — accounts, transfer modal, statement.

## Later (out of scope, needs its own design)

- **Payment/expense auto-posting (touches money write paths).** Re-confirmed as a deliberate,
  not-yet-authorized scope boundary 2026-12-18 (GitHub #13, DF-12/FIN-07) — the audit finding
  is correct that a transfer-only balance isn't a complete cash position, but building the real
  mechanism (event-driven posting from `payment.recorded`/a new expense event, a card-clearing
  pending/confirmed state machine per the financial architecture program's own §6 design) is a
  substantial feature, not a bug fix, and stays gated behind that program's own F6 phase. Closed
  the user-facing half only: `pages/treasury/index.vue` now shows an explicit `balanceScopeNote`
  caption under the accounts list so staff don't mistake this balance for complete cash on hand.
  **Update, F6 Task 14**: the payment side of this gap closed — `post_payment_recorded`/
  `post_payment_refunded` (Tasks 12/13) are wired to the real `payment.recorded`/
  `payment.refunded` events (see "Event subscriptions" above), so a real `record_payment`/
  `refund_payment` call now does post/unwind the matching `TreasuryEntry`.
  **Update, F6 Task 23**: the expense side is now closed too — `post_expense_recorded`/
  `_corrected`/`_reversed` are wired to the real `expense.recorded`/`_corrected`/`_reversed`
  events (same "Event subscriptions" section above), so a real `ExpenseService.create_expense`/
  `mark_paid`/`correct_expense`/`paid_to_unpaid`/`delete_expense` call now does the matching
  posting/reversal. A clinic's treasury balance is therefore now a complete cash position for
  every payment/refund/expense this backend knows about.
  `pages/treasury/index.vue`'s `balanceScopeNote` caption has not yet been revisited/reworded to
  reflect this (frontend copy update, out of scope for this backend-wiring task — tracked as a
  follow-up, not silently dropped).
- Overdraft guard (negative balances show a red warning in v1, never block).
- Multi-currency accounts.
- Recurring transfers.

## Lifecycle

- `installable=True`, `auto_install=False`, `removable=True`.
- Own Alembic branch (`treasury`, `tre_0001`).

## CHANGELOG

See `./CHANGELOG.md`.
