# Accounting export module

Optional, removable, **model-free** module that exports billing data for
the clinic's accountant (*gestoría*). Generates a downloadable ZIP with
`facturas.csv` + `cobros.csv` for a chosen period. Issue #73.

## Public API

Routes mounted at `/api/v1/accounting_export/`.

| Method | Path       | Permission                       |
|--------|------------|----------------------------------|
| GET    | `/preview` | `accounting_export.export.read`  |
| GET    | `/run`     | `accounting_export.export.run`   |

`/preview` returns counts, totals and a 10-row sample of each dataset.
`/run` streams a ZIP (`separator` query param `,`/`;` — `;` uses comma
decimals for Excel-ES).

## Dependencies

`manifest.depends = ["billing", "payments"]`. Data is read **only** via
`InvoiceService.list_for_export` (billing's service API). No model
imports from billing/payments, no FKs, no own tables.

## Permissions

`export.read`, `export.run`. Admin-only by default (`role_permissions`
grants `admin: ["*"]` and no other role).

## Tools exposed

None (`get_tools()` → `[]`). This is a UI-driven file export; nothing to
expose to the agent.

## Off-books boundary (critical)

**Invoice-centric.** Only issued invoices and the payments **allocated to
them** (`InvoicePayment`) are exported. The raw `Payment` ledger is never
surfaced and the export never juxtaposes the collection axis against the
invoice axis — see ADR 0010 and the payments module gotchas. A cash
payment not tied to any invoice does not appear. Drafts are excluded
(not fiscal documents).

## Lifecycle

- `installable=True`, `auto_install=False` (activated from admin UI),
  `removable=True`.
- Model-free → owns no tables. Carries an empty isolated Alembic branch
  (`accexp_0001`, no-op) only to satisfy the removable-branch invariant
  (ADR 0002). Uninstall never touches the schema; round-trip is trivial.

## Gotchas

- **`cobros.csv` carries signed correction rows for refunds (GitHub #19, DF-18 · FIN-04,
  closed 2026-12-18).** `payment_rows` never mutates the original allocation row — a refund
  on the underlying payment gets its own separate negative row instead, dated to the refund's
  own `refunded_at`, attributed proportionally across every invoice that payment funded (same
  share `billing.service.compute_paid_summary` uses). `InvoiceService.list_for_export` eager-
  loads `Payment.refunds` for exactly this — if that eager-load ever gets dropped, refund rows
  silently disappear again (no error, just a quiet regression back to overstated net receipts).
  **Repeated partial refunds on the same payment are allocated via a cumulative walk, not
  independently per refund (GitHub #198, reconciled with the above at merge time 2026-12-23 —
  #19/FIN-04 and #198 turned out to be the same defect, found independently).**
  `_allocate_cumulative_refund_shares` processes a payment's refunds in `(refunded_at, id)`
  order, allocating the *running cumulative* refunded total at each step and taking the new
  refund's own share as the delta against the previous cumulative allocation — this telescopes
  to the exact original weights once every cent is refunded, and an already-exported refund's
  row never changes retroactively when a later refund arrives. See `CHANGELOG.md` for the full
  worked example and why independent per-refund allocation drifted.
- **No new dependencies.** CSV via stdlib `csv`, bundle via stdlib
  `zipfile`. XLSX/ContaPlus/A3 are deliberate follow-ups.
- **Verifactu data is out.** Verifactu is optional and can't go in
  `depends`. If an "AEAT state" column is ever wanted, read it from
  `Invoice.compliance_data['ES']` (a billing-owned field) — no new
  dependency.
- **Taxable base** is `subtotal - total_discount`, not `subtotal`.
- **VAT rate** column shows the single item rate, or `varios` when the
  invoice mixes rates.

## Related ADRs

- `docs/adr/0001-modular-plugin-architecture.md`
- `docs/adr/0010-payments-as-primitive-module.md`

## CHANGELOG

See `./CHANGELOG.md`.
