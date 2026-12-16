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
- `PATCH  /expenses/{id}`             — edit; `expenses.write`
- `DELETE /expenses/{id}`             — delete; `expenses.write`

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

## Events emitted

None.

## Events consumed

None.

## Lifecycle

- `installable=True`, `auto_install=False` (ships inactive, activated
  from the module admin UI), `removable=True`.
- Migrations on the `expenses` Alembic branch, chained directly off the
  core `0001` migration (no cross-module foreign keys).
- `tests/modules/expenses/test_uninstall_roundtrip.py` covers the
  branch-scoped downgrade/upgrade round trip required for
  `removable=True` modules. The branch now has 2 revisions
  (`exp_0001`, `exp_0002`), so the test walks `expenses@-1` in a loop
  until the table is actually gone rather than assuming one step —
  same pattern as `documents`/`inventory`. Don't revert to a single
  `expenses@-1` call if a third migration is ever added.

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

## CHANGELOG

See `./CHANGELOG.md`.
