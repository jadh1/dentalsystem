---
module: catalog
screen: import-export
route: /settings/catalog/import-export
related_endpoints:
  - GET /api/v1/catalog/items/export.csv
  - GET /api/v1/catalog/items/export.xlsx
  - POST /api/v1/catalog/items/import.csv
  - GET /api/v1/catalog/items/import.csv/history
related_permissions:
  - catalog.read
  - catalog.write
related_paths:
  - backend/app/modules/catalog/frontend/pages/settings/catalog/import-export/index.vue
  - backend/app/modules/catalog/frontend/composables/useCatalogCsvImport.ts
last_verified_commit: 0c93590e
screenshots: []
---

# /settings/catalog/import-export

Export the treatment catalog to a spreadsheet, edit prices or add new items
in bulk, and reimport the same file (GitHub #51).

## Permissions

- `catalog.read` — export the catalog.
- `catalog.write` — upload a file to check or commit an import.

## What this screen does

- **Export CSV / Export Excel** — downloads every catalog item for the
  clinic, including system items, in a spreadsheet-editable format.
- **Reimport** — choose a `.csv` or `.xlsx` file:
  - **Check file** runs a dry run: nothing is written. It reports how many
    rows will be created, how many will update an existing item, and lists
    any row-level errors (bad price, unknown category, duplicate id/code,
    etc.) before anything happens.
  - **Commit** writes the error-free rows. A row with a blank `id` creates
    a new item; a row with an existing `id` updates that item's commercial
    fields (price, cost, names, VAT, active flag) only — its code, category
    and pricing strategy never change through this import. Re-importing the
    same exported file again is safe: a "new" row that now collides with an
    existing item's code updates it instead of failing.
  - If the whole file has a structural problem (wrong header, unreadable
    encoding, over the row/size limit), nothing is imported and the error is
    shown directly on the page.
- **Import history** — a collapsible list of past commits (not dry runs),
  each with its date, source (CSV/Excel), and created/updated/error counts.
