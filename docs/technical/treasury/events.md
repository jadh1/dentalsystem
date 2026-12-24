---
module: treasury
last_verified_commit: 61a1419f
---

# treasury - events

Per-module slice of [`docs/events-catalog.md`](../../events-catalog.md)
(auto-generated). Update both files when adding or removing events.

## Published

| Event | When | Consumers |
|-------|------|-----------|
| `treasury.transferred` | Paired transfer legs written | activity_journal |
| `treasury.corrected` | Manual correction written | activity_journal |
| `treasury.fee_recorded` | Card-processor settlement confirmed (`SettlementService.confirm_settlement`, Task 15) | `expenses` (optional, Task 23) — payload-only, zero `depends` |
| `treasury.fee_adjusted` | Settlement reversed with a partial fee waiver (`SettlementService.reverse_settlement`, Task 18) — see note below | `expenses` (optional, Task 23) — payload-only, zero `depends` |
| `treasury.fee_reversed` | Settlement reversed with the whole fee undone (`SettlementService.reverse_settlement`, Task 18) | `expenses` (optional, Task 23) — payload-only, zero `depends` |

**`generate_catalogs.py`'s scanner cannot see `treasury.fee_adjusted` (Task 20 finding, confirmed
by running the real generator, not assumed):** `reverse_settlement` publishes one of two
constants via a single ternary — `EventType.TREASURY_FEE_REVERSED if is_full else EventType
.TREASURY_FEE_ADJUSTED` (`settlement.py`) — and the grep-based publisher scanner only picks up
the first `EventType.X` token near an `event_bus.publish(` call, so `docs/events-catalog.md`
correctly (per the tool's own real output) shows `treasury.fee_reversed` as published by
`treasury` but still shows `treasury.fee_adjusted` as "none in tree — declared but unused," even
though both branches are genuinely reachable at runtime and `reverse_settlement`'s own test suite
(`test_processor_reversal_with_partial_fee_waiver`, `test_reversal_publishes_treasury_fee_
adjusted_or_reversed_with_a_payload_only_design`) proves `fee_adjusted` really does fire. This is
a static-scanner false negative, not a code defect — fixing the scanner's regex to understand a
conditional expression is a separate, not-yet-scoped improvement; don't "fix" this by rewriting
`reverse_settlement` to use two literal `publish()` calls just to satisfy the scanner, since that
would duplicate the whole transactional-publish block for no runtime benefit.

## Consumed

All five transactional (`db=db`, ADR 0019) — a posting failure rolls back the whole
payment/refund/expense transition, not just the treasury side (F6 Tasks 14 and 23).

| Event | Handler | Effect |
|-------|---------|--------|
| `payment.recorded` | `treasury.events.on_payment_recorded` | Posts the matching `TreasuryEntry` via `posting.post_payment_recorded`. |
| `payment.refunded` | `treasury.events.on_payment_refunded` | Posts the refund-funding cascade's outflow leg(s) via `posting.post_payment_refunded`. |
| `expense.recorded` | `treasury.events.on_expense_recorded` | Posts a confirmed `expense_out` outflow via `posting.post_expense_recorded` (F6 Task 23). |
| `expense.corrected` | `treasury.events.on_expense_corrected` | Reverses the original leg and posts the corrected one (possibly a different account) via `posting.post_expense_corrected`. |
| `expense.reversed` | `treasury.events.on_expense_reversed` | Posts a confirmed `expense_in` inflow via `posting.post_expense_reversed`. |
