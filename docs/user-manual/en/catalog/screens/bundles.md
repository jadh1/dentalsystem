---
module: catalog
screen: bundles
route: /settings/catalog/bundles
related_endpoints:
  - GET /api/v1/catalog/bundles
  - POST /api/v1/catalog/bundles
  - GET /api/v1/catalog/bundles/{bundle_id}
  - PUT /api/v1/catalog/bundles/{bundle_id}
  - DELETE /api/v1/catalog/bundles/{bundle_id}
related_permissions:
  - catalog.read
  - catalog.write
related_paths:
  - backend/app/modules/catalog/frontend/pages/settings/catalog/bundles/index.vue
  - backend/app/modules/catalog/frontend/composables/useCatalogBundles.ts
last_verified_commit: 0c93590e
screenshots: []
---

# /settings/catalog/bundles

Package several treatment catalog items together at one price, so staff can
add them to a quote or treatment plan as a single grouped line (GitHub #50).

## Permissions

- `catalog.read` — view the bundle list.
- `catalog.write` — create, edit and delete bundles (same tier as editing a
  treatment — not `catalog.admin`, which is reserved for categories/VAT
  types).

## What this screen does

- **Bundle list** — each row shows the bundle name, its member count and
  codes, the bundle price, and either the implied savings (if the price is
  below the members' current total) or the members' total itself.
- **New bundle** — pick members from the catalog item search, set a
  quantity per member, and enter a bundle price. The price can never exceed
  the live sum of the members' current prices (the server re-validates this
  on every save); the implied discount is always derived from the members'
  *current* catalog price, never stored.
- **Edit bundle** — same form, pre-filled; raising a member's price after
  the bundle was created does not leave it in an invalid state — the price
  is re-checked against the live total on save.
- **Delete bundle** — blocked while a member catalog item would otherwise
  become undeletable because of it; soft-deleting a catalog item that is
  still an active bundle member is refused for the same reason.
- Once a bundle exists, "Add bundle" buttons on the budget editor
  (`/budgets/{id}`) and the treatment plan editor (`/treatment-plans/{id}`)
  let staff add every member as one grouped action instead of one at a
  time.
