---
module: expenses
last_verified_commit: 28f9e438
---

# expenses — events

The module emits three events (F6 Task 22, payloads widened Task 23) and consumes three more
(F6 Task 23). All six are payload-only and transactional (`db=db`, ADR 0019).

## Published

| Event | `EventType` constant | Published by | Payload | Consumed by |
|-------|----------------------|---------------|---------|-------------|
| `expense.recorded` | `EventType.EXPENSE_RECORDED` | `create_expense` (on `payment_status='paid'`), `mark_paid` | `clinic_id`, `expense_id`, `amount`, `currency`, `category`, `method`, `expense_date`, `occurred_at` | `treasury.events.on_expense_recorded` |
| `expense.reversed` | `EventType.EXPENSE_REVERSED` | `delete_expense` (when the deleted row was `payment_status='paid'`), `paid_to_unpaid` | `clinic_id`, `expense_id`, `amount`, `currency`, `method`, `occurred_at` | `treasury.events.on_expense_reversed` |
| `expense.corrected` | `EventType.EXPENSE_CORRECTED` | `correct_expense` | `clinic_id`, `expense_id`, `correction_id`, `reason`, `occurred_at`, `payment_status`, `previous_amount`, `previous_currency`, `previous_method`, `amount`, `currency`, `method` | `treasury.events.on_expense_corrected` |

`EXPENSE_RECORDED`/`EXPENSE_REVERSED` are not three independent mechanisms layered on top of each
other — `mark_paid` is the same creation-time publish applied later, and `paid_to_unpaid` reuses
the exact reversal path `delete_expense` uses.

**Widened F6 Task 23**: `expense.reversed` gained `method`, and `expense.corrected` gained
`payment_status`/`previous_amount`/`previous_currency`/`previous_method`/`amount`/`currency`/
`method` — both specifically so `treasury`'s own subscriber can resolve/reverse the right
account without looking anything up in its own ledger (`expense.corrected` originally carried
no changed-fields diff at all; `treasury`'s "account-aware reversal" requirement needed one).

`amount` is a string formatted from the DB's real `Numeric(13, 3)` scale (e.g. `"1200.000"`, not
`"1200.00"`) — every publish path reads the row post-DB-round-trip (a post-insert/post-setattr
`db.refresh()`, or a post-lock `SELECT ... FOR UPDATE` re-read) specifically so no two events ever
disagree on formatting for the same logical amount; see `CLAUDE.md`'s own Gotchas entry.

## Consumed (F6 Task 23)

The other direction of the relationship above — `treasury`'s own settlement-fee events,
subscribed to via `events.py`'s internal (non-public, `SystemGeneratedExpenseError`-bypassing)
functions in `service.py`:

| Event | Handler | Effect |
|-------|---------|--------|
| `treasury.fee_recorded` | `expenses.events.on_treasury_fee_recorded` → `service.record_fee_expense` | Creates a reportable, `source_ref=f"settlement_fee:{settlement_id}"`-tagged `Expense` row (no row for a `fee_amount` of `0`). |
| `treasury.fee_adjusted` | `expenses.events.on_treasury_fee_adjusted` → `service.reduce_fee_expense` | Reduces that row's `amount` by the waived `fee_amount`. |
| `treasury.fee_reversed` | `expenses.events.on_treasury_fee_reversed` → `service.reduce_fee_expense` | Same reduction; reaching zero or below soft-deletes the row. |

The fee-expense row is a pure reporting artifact — it never goes through `create_expense`/
`_publish_recorded`, so it never re-publishes `EXPENSE_RECORDED` and never causes `treasury` to
post the fee a second time (the fee is already reflected in `treasury`'s own ledger via
`confirm_settlement`'s `clearing_fee` leg). This is the one legal path
`ExpenseService._reject_system_generated` (Task 22) exists to carve out.
