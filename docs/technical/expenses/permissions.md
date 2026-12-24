---
module: expenses
last_verified_commit: b086a412
---

# expenses — permissions

Namespaced by the registry from the module's `get_permissions()`.

| Permission | Gates | Endpoints |
|------------|-------|-----------|
| `expenses.read` | List, view, monthly totals, list/download receipts | `GET /api/v1/expenses`, `GET /api/v1/expenses/monthly-totals`, `GET /api/v1/expenses/{id}/receipts`, `GET /api/v1/expenses/{id}/receipts/{receipt_id}/download` (F6 Task 26) |
| `expenses.write` | Create, update, correct, mark paid/unpaid, delete, upload receipt | `POST /api/v1/expenses`, `PATCH /api/v1/expenses/{id}`, `POST /api/v1/expenses/{id}/corrections` (F6 Task 22 — audited correction, distinct from the plain PATCH), `POST /api/v1/expenses/{id}/mark-paid`, `POST /api/v1/expenses/{id}/mark-unpaid` (F6 Task 22), `DELETE /api/v1/expenses/{id}`, `POST /api/v1/expenses/import.csv`, `POST /api/v1/expenses/{id}/receipts` (F6 Task 26) |

Default role mapping: **admin only** — rent and salaries are sensitive,
so `role_permissions = {"admin": ["*"]}` and every other role gets
nothing out of the box. Clinics can widen it from the module admin UI.
