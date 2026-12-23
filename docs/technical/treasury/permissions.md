# treasury — permissions

| Permission | Grants | Gated endpoints |
|---|---|---|
| `treasury.read` | list accounts + balances, statements, page | `GET /accounts`, `GET /accounts/eligible`, `GET /accounts/{id}/entries` |
| `treasury.write` | create/rename/delete, transfers, corrections | `POST/PATCH/DELETE /accounts*`, `POST /transfers`, `POST /accounts/{id}/corrections` |
| `treasury.confirm` | settle card-processor payouts | `POST /settlements/{id}/confirm` |
| `treasury.reverse` | reverse a confirmed settlement | `POST /settlements/{id}/reverse` |

Role defaults: admin `*` only (payroll-grade blast radius until a
clinic widens grants via the roles UI).
