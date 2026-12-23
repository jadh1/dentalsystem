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

409s come from UNIQUE constraints, never select-then-insert (L6).

## Events published

- `treasury.transferred` on every transfer — payload: `clinic_id`,
  `group_id` (shared by both legs), `from_account_id`,
  `to_account_id`, `amount`, `created_by` (nullable). Consumed by
  `activity_journal`.
- `treasury.corrected` on every manual correction — payload:
  `clinic_id`, `account_id`, `entry_id`, `amount`, `direction`
  (`in`/`out`), `memo`, `created_by` (nullable). Consumed by
  `activity_journal`.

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
transfer_out/transfer_in/correction_in/correction_out/opening/payment_in (the last added
`tre_0010`, F6 Task 12 — see "Payment posting" below); `amount` is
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

`card_settlements` (added `tre_0008`, financial architecture program F6 — **schema only; nothing
writes it yet**) — one card-processor payout. `gross_amount` (what the processor collected),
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

`fund_consumptions` (added `tre_0008`, same program phase — **schema only; nothing writes it
yet**) — the general fund ledger: "this consumer drew this much from that treasury entry."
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
constraint and no index — these are read/displayed alongside the entry, never queried by it; the
service that actually writes a cross-currency transfer (and any amount↔rate↔counter_amount
arithmetic validation) is a later task, not this schema-only migration.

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
left to settle them against. **This check is a deliberate, temporary inline duplication**: a
later task's `SettlementService.outstanding_clearing_balance(account)` (Task 14, not built yet)
is the intended eventual canonical home for this formula; this task does not import or guess at
that interface, and the inline code carries an explicit comment flagging it for consolidation
once that service exists. Every other `kind` is unaffected — existing deactivation behavior
(always allowed) is unchanged.

## Payment posting (`posting.py`, financial architecture program F6, Task 12)

The first payment-posting service code in the F6 program. `post_payment_recorded(db, payload)
-> TreasuryEntry` is a plain, payload-only, directly-testable function — this task's own tests
call it directly with a hand-built payload dict shaped exactly like the real `PAYMENT_RECORDED`
event (`payments/workflow.py:336-346`: every value is a string, even `amount`, parsed here via
`Decimal(payload["amount"])`). Wiring it to the real `payment.recorded` event-bus subscription is
a later task (14), not this one — `posting.py` never imports `app.core.events` or subscribes to
anything itself.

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
kind — deliberately not added here, since nothing in this task's scope writes one.

Tests: `tests/modules/treasury/test_posting.py` (5 tests — cash→confirmed, card→pending, a
sequential double-call proving the real unique constraint protects a duplicate delivery (not a
pre-check SELECT — this implementation has none), a mismatched-amount replay raising the
conflict error, and the one real reachable `resolve_account` failure mode since Task 9's
auto-create-default design means a brand-new currency is never literally "unresolvable"); plus
2 migration tests in `test_migrations.py` for the widened CHECK.

## Dependencies

None (core only). Payment/expense auto-posting is in progress, payload-only, as part of the F6
program (see "Payment posting" above) — `post_payment_recorded` exists and is directly tested,
but nothing yet calls it from the real event bus (that's Task 14); `treasury` still imports
nothing from `payments`/`expenses`.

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
  **Update, F6 Task 12**: the payload-only posting function itself now exists
  (`post_payment_recorded`, see "Payment posting" above) and is directly unit-tested, but it is
  not yet reachable from any real payment — the event-bus subscription that actually calls it
  (Task 14) hasn't landed, so a real `record_payment` call still does not touch treasury at all
  as of this entry. The `balanceScopeNote` caption above therefore still accurately describes
  the live UI.
- Overdraft guard (negative balances show a red warning in v1, never block).
- Multi-currency accounts.
- Recurring transfers.

## Lifecycle

- `installable=True`, `auto_install=False`, `removable=True`.
- Own Alembic branch (`treasury`, `tre_0001`).

## CHANGELOG

See `./CHANGELOG.md`.
