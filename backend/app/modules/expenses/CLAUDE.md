# Expenses module

Fixed/recurring office expense tracking (rent, utilities, salaries, supplies,
equipment, insurance, maintenance, other). Custom clinic module — standalone,
no dependency on any other module.

## Public API

Routes mounted at `/api/v1/expenses/`.

- `GET    /expenses`                  — list, filterable by category/date range; `expenses.read`
- `GET    /expenses/monthly-totals`   — totals per category for a given year+month; `expenses.read`
- `POST   /expenses`                  — create; `expenses.write`
- `POST   /expenses/import.csv`        — CSV import (dry-run default,
  `dry_run=false` commits); `expenses.write`
- `PATCH  /expenses/{id}`             — plain edit, never touches `payment_status`/`source_ref`; `expenses.write`
- `POST   /expenses/{id}/corrections` — audited correction (F6 Task 22, see "Data model" below); `expenses.write`
- `POST   /expenses/{id}/mark-paid`   — `unpaid`→`paid` (F6 Task 22, idempotent); `expenses.write`
- `POST   /expenses/{id}/mark-unpaid` — `paid`→`unpaid` (F6 Task 22, idempotent, reuses the reversal event); `expenses.write`
- `DELETE /expenses/{id}`             — soft delete; `expenses.write`

## Dependencies

`manifest.depends = []` — standalone.

## Permissions

`expenses.read`, `expenses.write`. Default role grants: **admin only** —
rent and salaries are sensitive, so no other role sees the module out of
the box. Clinics can widen `role_permissions` in `__init__.py` (or from
the module admin UI) if e.g. reception should record supplies.

## Tools exposed

| Tool | Category | Wraps | Permission |
|---|---|---|---|
| `list_expenses` | READ | `ExpenseService.list_expenses` | `expenses.read` |
| `create_expense` | WRITE | `ExpenseService.create_expense` | `expenses.write` |
| `expense_monthly_totals` | READ | `ExpenseService.monthly_totals_by_category` | `expenses.read` |

CSV import is HTTP-only (no agent tool — same PII-volume reason as
patients).

`list_expenses` and `create_expense` return the user-entered `description`
(free prose, may name employees) and are marked `exposes_free_text=True`,
so they are excluded from the cloud LLM path under redaction.
`expense_monthly_totals` returns only categories and totals and stays
cloud-eligible.

## Events emitted (F6 Task 22, 2026-12-24)

All payload-only, transactional (`db=db`, ADR 0019):

- `EXPENSE_RECORDED` — `create_expense` when `payment_status='paid'` (the default), or
  `mark_paid` flipping `'unpaid'`→`'paid'`. Not two mechanisms: `mark_paid` is the same
  creation-time publish applied later. Payload: `clinic_id`, `expense_id`, `amount` (string,
  `Numeric(13,3)`'s real DB scale — see the Gotchas entry below), `currency`, `category`,
  `method`, `expense_date`, `occurred_at`.
- `EXPENSE_REVERSED` — `delete_expense` when the row being deleted is currently
  `payment_status='paid'`, or `paid_to_unpaid` flipping `'paid'`→`'unpaid'`. Same event, reused —
  not a third mechanism. Payload: `clinic_id`, `expense_id`, `amount`, `currency`, `occurred_at`.
- `EXPENSE_CORRECTED` — `correct_expense`. Payload: `clinic_id`, `expense_id`, `correction_id`,
  `reason`, `occurred_at` — deliberately no changed-fields diff in the event itself; a subscriber
  that needs the detail reads `ExpenseCorrection` by `correction_id`.

This module's own `TREASURY_FEE_RECORDED`/`_ADJUSTED`/`_REVERSED` subscriber — the thing that
actually uses `source_ref` — is F6 Task 23, not yet built.

## Events consumed

None yet — see "Events emitted" above; Task 23 is what adds the subscription.

## Data model (F6 Task 21, 2026-12-24)

`Expense` gained four columns (`exp_0005`), on top of the pre-existing `category`/`amount`/
`expense_date`/`description`/`created_by`/`deleted_at`/`idempotency_key`:

- `amount` widened `Numeric(10, 2)` → `Numeric(13, 3)` — same precedent as every other money
  column this program has touched, so a 3-decimal currency (KWD/BHD/OMR) isn't silently rounded.
  `ExpenseCreate`/`ExpenseUpdate`'s own `amount` field was widened in the same pass (`schemas.py`)
  — leaving it at the old `(10, 2)` bound would have made the DB widening unreachable from real
  HTTP traffic, the exact gap this program already hit twice before on `treasury`'s
  `AccountCreate`/`TransferRequest`/`CorrectionRequest`.
- `currency` — NOT NULL, `server_default='USD'` (root CLAUDE.md's "Default currency is USD, never
  EUR"). Every pre-existing row backfills to a real value in the same `ALTER`.
- `method` (`EXPENSE_METHODS` — `cash | bank_transfer | card | check | other`, deliberately **not**
  `payments.PAYMENT_METHODS`: insurance/upi/netbanking describe how a *patient* pays the clinic,
  meaningless for how a clinic pays a vendor/rent/payroll) — NOT NULL, `server_default='other'`.
  `'other'` is the honest backfill for a row recorded before this column existed; this module has
  no way to know how a historical payment was actually made, and guessing `'cash'` would be
  fabricating data.
- `payment_status` (`EXPENSE_PAYMENT_STATUSES` — `paid | unpaid`) — NOT NULL,
  `server_default='paid'`. Every pre-existing row was, implicitly, already paid.
- `source_ref` — nullable `String(100)`, partial-unique per clinic (`uq_expenses_clinic_
  source_ref`, same shape as the existing `uq_expenses_clinic_idempotency`). Tags a row created by
  Task 23's own event subscriber. **Never accepted on any public-facing schema** — not a field on
  `ExpenseCreate`/`ExpenseUpdate` at all (`test_source_ref_is_not_a_field_on_any_public_schema`),
  the only legal way to set it is that one internal code path. `correct_expense`/`delete_expense`/
  `mark_paid` (Task 22) all reject acting on a row where this is set, through the ordinary
  user-facing endpoints.

`ExpenseCorrection` (new table, `exp_0006`) — one row per correction, snapshotting the
*pre-correction* state of every field `correct_expense` (Task 22) may change:
`previous_amount`/`previous_expense_date`/`previous_category`/`previous_currency`/
`previous_method`/`previous_payment_status`, plus `reason` (NOT NULL, non-empty — `CHECK
reason != ''`), `corrected_by`/`corrected_at`, and `idempotency_key` (UNIQUE — not per-clinic
partial, since a correction always targets one already-clinic-scoped `expense_id`). Never
mutated/deleted — same convention as `TreasuryEntry`/`FundConsumption`/`CardSettlement`'s own
reversal columns.

`previous_posting_reference` (nullable `String(100)`) resolves the one real tension this plan's
own review raised: "preserve the actual resolved posting reference" vs. "an override hint alone
isn't authoritative." It stores the **key `expenses` itself generated and published** for the
original posting (e.g. `f"expense:{expense_id}"`, the same convention `treasury.posting`'s own
`f"payment:{payment_id}"` idempotency keys use) — a traceable reference this module legitimately
knows, since it's the key *it* generated — **never** "the actual account the money posted to,"
which only `treasury`'s own ledger knows and which this module structurally cannot store without
creating a cross-module dependency (`expenses.manifest.depends` stays `[]` except `media`).
Nullable because an `Expense` created `payment_status='unpaid'` never published
`EXPENSE_RECORDED` in the first place, so it has no posting reference to snapshot.

Written by `ExpenseService.correct_expense` (F6 Task 22) — see "Events emitted" above and
`tests/modules/expenses/test_expense_corrections.py`.

## Lifecycle

- `installable=True`, `auto_install=False` (ships inactive, activated
  from the module admin UI), `removable=True`.
- Migrations on the `expenses` Alembic branch, chained directly off the
  core `0001` migration (no cross-module foreign keys).
- `tests/modules/expenses/test_uninstall_roundtrip.py` covers the
  branch-scoped downgrade/upgrade round trip required for
  `removable=True` modules. The branch now has six revisions
  (`exp_0001`..`exp_0006` — F6 Task 21 added `expense_corrections`,
  `exp_0006`), so the test walks `expenses@-1` in a loop until **both**
  tables (`expenses`, `expense_corrections`) are actually gone rather
  than assuming one step — same pattern as `documents`/`inventory`.
  `ExpenseCorrection` was also added to `get_models()` in the same pass
  (it was missing before this task — the same class of gap F6 Task 16's
  review found for `treasury`'s `StagedCollection`: low severity in
  practice since the model self-registers via transitive import, but
  load-bearing for this module specifically since `removable=True`
  makes `get_models()` the real uninstall-table-backup list).

## Gotchas

- **Delete is soft, not hard (FIN-09, closed 2026-12-16).**
  `ExpenseService.delete_expense` sets `deleted_at` instead of issuing a
  DELETE — rent/salaries/other fixed-cost rows are exactly the data a
  clinic most needs for audit/accounting, so a mis-click must stay
  recoverable. Every read path (`list_expenses`, `get_expense`,
  `monthly_totals_by_category`) filters `deleted_at IS NULL`. There is
  no self-service restore endpoint yet (out of this fix's scope) —
  recovery today is a direct DB operation; add a restore endpoint only
  if a real need for one shows up.
- **`create_expense` must refresh before publishing `EXPENSE_RECORDED` (F6 Task 22).** A
  just-constructed `Expense.amount` is the raw Python `Decimal` passed in (e.g. `1200.00`), not
  yet reflecting `Numeric(13, 3)`'s real DB scale — every other lifecycle method
  (`mark_paid`/`paid_to_unpaid`/`delete_expense`) reads the row post-lock (`_lock_expense`,
  `SELECT ... FOR UPDATE`), so without an explicit `await db.refresh(expense)` right after the
  insert flush, `EXPENSE_RECORDED` would serialize `"1200.00"` while a later `EXPENSE_REVERSED`
  for the exact same row serializes `"1200.000"` — a real cross-event inconsistency, found while
  writing this task's own tests, not a hypothetical. If you add another code path that publishes
  straight off a freshly-constructed (never-refreshed) ORM object, check this first.

## CHANGELOG

See `./CHANGELOG.md`.
