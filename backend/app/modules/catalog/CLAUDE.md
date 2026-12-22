# Catalog module

Treatment catalog, categories, VAT types. Foundational pricing source
of truth for budgets and billing.

## Public API

Routes mounted at `/api/v1/catalog/`.

## Dependencies

`manifest.depends = []`. Foundational.

## Permissions

`catalog.read`, `catalog.write`, `catalog.admin`.

## Tools exposed

Agent tools in `tools.py` (wrap `CatalogService`, no logic duplicated).

| Tool | Category | Wraps | Permission |
|---|---|---|---|
| `list_catalog_items` | READ | `CatalogService.list_items` | `catalog.read` |
| `get_catalog_item` | READ | `CatalogService.get_item` | `catalog.read` |

Both filter by `ctx.clinic_id`. `names`/`descriptions` are localized
JSONB; the tools collapse to `es` → `en` → first value for the agent.

## Events emitted

None.

## Events consumed

- `clinic.created` → `events.on_clinic_created` (own-session) seeds VAT
  types / categories / treatments via `seed.seed_clinic_defaults`. Failures
  are logged, not raised; the `catalog-empty` getting-started rule surfaces
  an empty catalog and `POST /catalog/seed` repairs it (same function).

## Lifecycle

- `removable=False`. Budget, billing, odontogram, treatment_plan all
  depend on this.

## Gotchas

- **Treatment bundles** (``TreatmentBundle``/``TreatmentBundleMember``, GitHub #50 · DF-49 · B10)
  store only ``bundle_price`` — never a discount field. The discount a bundle implies is always
  *derived* at consumption time (by `budget`/`treatment_plan`, see their own CLAUDE.md gotchas) as
  ``max(0, members_subtotal_now - bundle_price)``, computed fresh from each member's current
  ``default_price``. ``bundle_price`` is validated on every create/update against that live
  subtotal and can never exceed it (422 `BundlePriceError` otherwise) — a no-op update still
  re-validates, so raising a member's price *after* the bundle was created doesn't leave a stale,
  now-invalid bundle behind. A bundle member referencing another clinic's catalog item is a 400
  (`BundleMemberError`). **Soft-deleting a catalog item that's still a member of a non-deleted
  bundle is blocked (409)** — the first FK-style delete guard this module has had; every other
  soft-delete in this module has never needed to check for references, since the row simply stays
  and `deleted_at` is a marker nothing else depended on breaking cleanly around. Permission is
  `catalog.write` for bundle mutations (a bundle is a sellable composite product, same tier as a
  treatment), not `catalog.admin` (reserved for categories/VAT types — taxonomy/tax policy, a
  different tier).
- **Catalog CSV/XLSX round trip** (GitHub #51, DF-50 · B11): `csv_export.py`/`csv_import.py` are
  the catalog-only export/edit/reimport pair — one shared `POST /items/import.csv` endpoint
  dispatches by filename extension to CSV or `.xlsx` (same convention as `patients`' identical
  importer), and the size/zip-bomb-defense constants are copied, not imported, from
  `patients.csv_import` (catalog has `manifest.depends = []`; cross-module imports are
  forbidden). An **update** row (`id` present) only ever applies commercial fields
  (`default_price`, `cost_price`, `names` merged into the existing dict, `vat_type_id`,
  `is_active`) — `category_key`/`internal_code`/`code_system`/`code_system_version` are read
  from the file but never applied on an update, which is what lets this bypass the router's
  system-item structural-field lock entirely rather than re-implementing it a second time here.
  A **create** row (`id` blank) that collides on `(code_system, internal_code)` with a live item
  silently resolves to an update instead of hitting the DB's unique constraint — reimporting the
  same exported file twice is idempotent. `CatalogImportLog` (migration
  `cat_0010_catalog_import_log.py`) is written only on a real commit, in the same transaction as
  the rows it describes. **Frontend**: `/settings/catalog/import-export` (export/upload/check/
  commit/history, `useCatalogCsvImport`) and `/settings/catalog/bundles` (bundle CRUD,
  `useCatalogBundles`) — both wired with "Add bundle" entry points mirrored into the budget and
  treatment-plan editors (see those modules' own CLAUDE.md/CHANGELOG). Both have live e2e
  coverage (`tests/e2e/catalog-bundles.spec.ts`, `catalog-csv-import-export.spec.ts`,
  `budget-treatment-plan-add-bundle.spec.ts`) — see those specs' own comments for a documented
  dev-server cold-compile race and its `toPass()` retry fix, applicable to any new first-visit
  route interaction in this codebase's e2e suite, not just these two screens.
- **Session template** (``CatalogItemSession``) is optional per item;
  when present, the sum of ``default_price`` across sessions must
  equal the item's ``default_price`` (tolerance ±0.01). PUT
  ``/items/{id}`` with ``sessions`` (list, even empty) replaces the
  template atomically via ORM ``item.sessions.clear()`` + re-append;
  omitting the key preserves the existing template. Consumers
  (treatment_plan) snapshot this template at plan-add time.
- **VAT types are versioned** — when changing a VAT rate, create a new
  version rather than mutating in place. Historical invoices must
  reproduce their original VAT.
- **`VatType.legal_note`** — statutory clause the invoice PDF prints
  when a line uses the type (e.g. the Spanish dental exemption,
  art. 20.Uno.5º LIVA — seeded by the `es` preset, backfilled by
  `cat_0004`). Clinic-owned even on system types (editable alongside
  `is_default`, #237 precedent). Billing reads it via
  `vat_legal_notes_for_invoice` (#204).
- **Pricing rules live in `pricing.py`** — keep service code thin and
  delegate calculations there.
- **Seed data** is shipped via `seed.py` and idempotent — re-running it
  must not duplicate categories. `seed_clinic_defaults` is the single entry
  point (derives preset/prices from the clinic); `seed_catalog` is the
  low-level worker.
- **System items are partially locked** — `SYSTEM_ITEM_LOCKED_FIELDS` in
  `router.py` (code, category, pricing strategy, scope, diagnostic,
  surfaces) return 403 only when the value actually changes; price, cost,
  VAT, names, duration, sessions and `is_active` are clinic-owned and
  editable. Rows are per-clinic and downstream consumers snapshot the
  price, so editing it never rewrites history (#237).
- **`update_item` treats `None` as "not sent"** except for the nullable
  `default_price`, `cost_price` and `default_duration_minutes`
  (`_CLEARABLE_ITEM_FIELDS`), where an explicit `null` (or a cleared
  input's `""`, read as `None` by the schema) clears the value (#740).
- **Categories are mandatory on items** (`category_id` NOT NULL). Anything
  that can leave a clinic with zero categories blocks treatment creation —
  keep the seed endpoint and the categories UI working.
- **`VatType.rate` is `Numeric(6, 3)`, not Float (FIN-14, closed
  2026-12-16; widened from `Numeric(5, 3)` to `(6, 3)` — GitHub #9,
  DF-08, closed 2026-12-18).** A double-precision column round-trips
  rates like 7.7%/5.5% through binary floating-point before every
  downstream computation — a real, demonstrated drift, not theoretical:
  see `tests/test_catalog.py::test_vat_rate_precise_at_three_decimals`,
  confirmed to fail against the old `Float` column (`19.123` read back
  as the raw IEEE-754 double, not the clean decimal). The Pydantic
  schemas (`VatTypeCreate`/`Update`/`Response`/`Brief`) are `Decimal`
  too — a `float`-typed request schema would reintroduce the exact same
  drift one layer earlier, before the value ever reaches the DB.
  **5 digits/3 decimals only fits up to 99.999** — the documented upper
  boundary of exactly 100 was `le=100`-permitted at the schema layer but
  couldn't actually be persisted; `max_digits` must stay in lockstep
  with the column's own precision (`6, 3` → `max_digits=6` in
  `VatTypeCreate`/`Update`), not just with `le=100`, or the schema will
  silently re-narrow the range the column was just widened to accept.
  Migrations `cat_0006_vat_rate_numeric.py` (Float → Numeric),
  `cat_0007_vat_rate_widen.py` ((5,3) → (6,3)). Every snapshot field
  that copies this rate (`billing.InvoiceItem.vat_rate`,
  `budget.BudgetItem.vat_rate`, `payments.PatientEarnedEntry.vat_rate`)
  must stay on the same precision — all three were widened in the same
  pass. Regression: `tests/test_catalog.py::test_vat_rate_accepts_the_
  full_documented_range` (0, 19.123, 99.999, 100) and
  `tests/modules/billing/test_invoice_foreign_ids.py::test_invoice_
  line_snapshots_the_full_documented_vat_range`.

## Related ADRs

- `docs/adr/0001-modular-plugin-architecture.md`

## CHANGELOG

See `./CHANGELOG.md`.
