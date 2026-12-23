# treasury module

Cash/bank accounts, transfers, and manual corrections — where the money
sits (expenses tracks where it went).

## Public API

Routes mounted at `/api/v1/treasury/` (admin only, payroll-grade blast
radius until clinics widen grants via roles).

- `GET    /accounts` — list with derived balances; `treasury.read`
- `POST   /accounts` — create (409 on duplicate name); `treasury.write`
- `PATCH  /accounts/{id}` — rename/deactivate (all-optional + `exclude_unset`); `treasury.write`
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

`treasury_accounts` (name unique per clinic, kind cash|bank,
opening balance — `Numeric(13, 3)`, widened from `(12, 2)` in `tre_0006` so a
3-decimal currency like KWD/BHD/OMR doesn't round — active flag) +
`treasury_entries` (append-only signed legs:
transfer_out/transfer_in/correction_in/correction_out/opening; `amount` is
also `Numeric(13, 3)` as of `tre_0006`). Balances are always derived
(opening + signed entries), never stored.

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

## Dependencies

None (core only). Payment/expense auto-posting explicitly Later.

## Permissions

`treasury.read`, `treasury.write`, granted to `admin` (`*`) only.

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
- Overdraft guard (negative balances show a red warning in v1, never block).
- Multi-currency accounts.
- Recurring transfers.

## Lifecycle

- `installable=True`, `auto_install=False`, `removable=True`.
- Own Alembic branch (`treasury`, `tre_0001`).

## CHANGELOG

See `./CHANGELOG.md`.
