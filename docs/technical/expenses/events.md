---
module: expenses
last_verified_commit: 81e76313
---

# expenses — events

The module emits three events (F6 Task 22, 2026-12-24) and consumes none
yet. All three are payload-only and transactional (`db=db`, ADR 0019).

| Event | `EventType` constant | Published by | Payload |
|-------|----------------------|---------------|---------|
| `expense.recorded` | `EventType.EXPENSE_RECORDED` | `create_expense` (on `payment_status='paid'`), `mark_paid` | `clinic_id`, `expense_id`, `amount`, `currency`, `category`, `method`, `expense_date`, `occurred_at` |
| `expense.reversed` | `EventType.EXPENSE_REVERSED` | `delete_expense` (when the deleted row was `payment_status='paid'`), `paid_to_unpaid` | `clinic_id`, `expense_id`, `amount`, `currency`, `occurred_at` |
| `expense.corrected` | `EventType.EXPENSE_CORRECTED` | `correct_expense` | `clinic_id`, `expense_id`, `correction_id`, `reason`, `occurred_at` |

`EXPENSE_RECORDED`/`EXPENSE_REVERSED` are not three independent mechanisms layered on top of each
other — `mark_paid` is the same creation-time publish applied later, and `paid_to_unpaid` reuses
the exact reversal path `delete_expense` uses. `EXPENSE_CORRECTED` deliberately carries no
changed-fields diff; a subscriber that needs the detail reads `ExpenseCorrection` by
`correction_id`.

`amount` is a string formatted from the DB's real `Numeric(13, 3)` scale (e.g. `"1200.000"`, not
`"1200.00"`) — every publish path reads the row post-DB-round-trip (either a post-insert
`db.refresh()`, or a post-lock `SELECT ... FOR UPDATE` re-read) specifically so the two events
never disagree on formatting for the same logical amount; see `CLAUDE.md`'s own Gotchas entry.

This module's own future subscriber to `treasury.fee_recorded`/`treasury.fee_adjusted`/
`treasury.fee_reversed` — the thing that will create `source_ref`-tagged system-generated
`Expense` rows — is F6 Task 23, not yet built.
