# treasury — permissions

| Permission | Grants | Gated endpoints |
|---|---|---|
| `treasury.read` | list accounts + balances, statements, page, list settlements | `GET /accounts`, `GET /accounts/eligible`, `GET /accounts/{id}/entries`, `GET /settlements` |
| `treasury.write` | create/rename/delete, transfers, corrections | `POST/PATCH/DELETE /accounts*`, `POST /transfers`, `POST /accounts/{id}/corrections` |
| `treasury.confirm` | settle card-processor payouts | `POST /settlements` (F6 Task 19 — creates a new settlement; the endpoint was planned here as `POST /settlements/{id}/confirm` before Task 19 actually built it, which was wrong — confirming is a creation, not an action on an existing id) |
| `treasury.reverse` | reverse a confirmed settlement | `POST /settlements/{id}/reverse` |

Role defaults: admin `*` only (payroll-grade blast radius until a
clinic widens grants via the roles UI).
