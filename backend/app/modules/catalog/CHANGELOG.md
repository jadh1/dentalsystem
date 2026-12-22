# Changelog — catalog module

## Unreleased

- feat(GitHub #50, DF-49 · B10): treatment bundles — `TreatmentBundle`/`TreatmentBundleMember`
  (migration `cat_0009_treatment_bundles.py`) tie together N existing catalog items with a
  quantity each, plus a flat `bundle_price`. No discount field is stored — the price is
  validated at create/update time against the live sum of its members' *current* prices and can
  never exceed it, so a catalog price change is immediately visible on the bundle rather than
  requiring a second, possibly-stale discount to stay in sync. New endpoints `GET/POST
  /catalog/bundles`, `GET/PUT/DELETE /catalog/bundles/{id}`, gated on `catalog.write`/`read` (a
  bundle is a sellable composite product, same tier as a treatment — not `catalog.admin`, which
  stays reserved for categories/VAT types). Soft-deleting a catalog item still referenced by an
  active bundle now returns 409 — the first FK-style delete guard this module has had; previously
  nothing checked for references since a soft-deleted row simply stays in place. New tests:
  `tests/test_catalog_bundles.py` (10 tests — price-boundary validation, live re-validation on
  update, the delete guard, cross-clinic member rejection, permission/tenant isolation).

- feat(GitHub #51, DF-50 · B11, export half): `GET /catalog/items/export.csv` and
  `/export.xlsx` — the first `openpyxl` *write* path in this codebase (every other `.xlsx` use
  is read-only import). Columns: `id, internal_code, code_system, code_system_version,
  category_key, name_en, name_ar, name_fr, default_price, cost_price, vat_type_id, is_active`
  (`vat_type_id` is the raw UUID, not a human key — `VatType` has no key/slug column anywhere
  in this codebase; locale columns are restricted to this product's three maintained locales
  per the root CLAUDE.md). Every free-text cell routed through `app/core/csv_safety.csv_row`
  (#611). Gated on `catalog.read`, not `write` — export-only staff never need to mutate.
  3 new tests (`test_catalog_csv_export.py`).

- feat(GitHub #51, DF-50 · B11, import half): `POST /catalog/items/import.csv` (dispatched by
  filename extension to CSV or `.xlsx`, one shared endpoint — same convention as `patients`'
  identical importer) completes the round trip. A blank `id` creates a new item
  (`CatalogItemCreate`-validated); a present `id` updates **only that item's commercial fields**
  (price, cost, names merged into the existing dict, VAT, active flag) — never its
  code/category identity, deliberately avoiding re-implementing the router's system-item
  structural-field lock a second time here. A create-shaped row colliding on
  `(code_system, internal_code)` with a live item resolves to an update instead of a 409 —
  reimporting the same file twice never duplicates. Duplicate `id`, duplicate
  `(code_system, internal_code)`, and duplicate column headers within one file are all rejected.
  Size/zip-bomb caps copied from `patients.csv_import` (independent per-module files, not a
  shared base — the established convention, confirmed for `patients`/`expenses`). New
  `CatalogImportLog` audit row (migration `cat_0010_catalog_import_log.py`), written in the same
  transaction as any created/updated items — never on a dry run — plus
  `GET /catalog/items/import.csv/history`. 9 new tests (`test_catalog_csv_import.py`), including
  the idempotent-retry case and a genuine mid-batch-failure transactional-rollback proof (same
  precedent as patients' own equivalent test).

- feat(GitHub #50/#51, DF-49/DF-50 · B10/B11, frontend): two new settings screens —
  `/settings/catalog/bundles` (CRUD + member picker + live subtotal/savings preview,
  `useCatalogBundles`) and `/settings/catalog/import-export` (export CSV/XLSX, upload →
  check (dry run) → commit, collapsible import history, `useCatalogCsvImport`) — registered in
  `plugins/settings.registry.ts` and `tests/e2e/route-catalog.ts`. "Add bundle" entry points
  also added to the budget and treatment-plan editors (see those modules' own CHANGELOGs). E2E
  coverage: `tests/e2e/catalog-bundles.spec.ts`, `tests/e2e/catalog-csv-import-export.spec.ts`,
  `tests/e2e/budget-treatment-plan-add-bundle.spec.ts` — all run live against headless
  Chromium, not just written. One genuine environment finding surfaced while verifying these
  live: a cold Nuxt dev-server process pays Vite's on-demand per-route compile cost on its
  *first* hit to any given route, during which a click can reach a button's DOM before Vue's
  `@click` listener has attached — the same class of race `agenda-quick-patient-create.spec.ts`
  already documented, generalized here into an explicit `expect(async () => {...})
  .toPass({timeout: 30_000})` retry wrapper (re-clicking an idempotent open-modal trigger,
  re-triggering a download, or re-uploading the same file buffer are all safe to repeat) —
  confirmed to close the gap by deliberately restarting the dev server cold and re-running all
  6 new tests clean on the very first hit of every route.

- fix(GitHub #9, DF-08 · FIN-14 follow-up): `VatType.rate` was `Numeric(5, 3)`, which only fits
  up to 99.999 — the documented upper boundary of exactly 100 was `le=100`-permitted at the
  schema layer but couldn't actually be stored. Widened to `Numeric(6, 3)` (migration
  `cat_0007_vat_rate_widen.py`), `max_digits` bumped to 6 in `VatTypeCreate`/`Update`. The three
  snapshot columns copying this rate (`billing.InvoiceItem.vat_rate`, `budget.BudgetItem
  .vat_rate`, `payments.PatientEarnedEntry.vat_rate`) were widened in the same pass — see each
  module's own CHANGELOG. New regression:
  `test_vat_rate_accepts_the_full_documented_range` (0, 19.123, 99.999, 100).

- fix(FIN-14, financial architecture program F1): `VatType.rate` was a Float
  column — a double-precision round-trip through binary floating-point before
  every downstream VAT computation, with a real, demonstrated drift at the
  3rd decimal (confirmed via a regression test that genuinely fails against
  the old column: `test_vat_rate_precise_at_three_decimals`). Now
  `Numeric(5, 3)` (migration `cat_0006_vat_rate_numeric.py`); the
  `VatTypeCreate`/`Update`/`Response`/`Brief` schemas are `Decimal` too, so
  the fix covers the API boundary, not just storage. The matching snapshot
  field (`billing.InvoiceItem.vat_rate`) was fixed in the same pass — see
  that module's CHANGELOG.
- fix: UInput form-row consumers across this module now carry `class="w-full"`, closing the UInput width defect family (Stage A of the core-system-stabilization roadmap — same root cause as the already-fixed USelect/USelectMenu bug; see root `CLAUDE.md`'s "Form input/dropdown width convention" and master ledger §Q.41/§Q.46).

- fix: the catalog settings page's category-filter `USelect` was missing `class="w-full"`, so it never actually filled its own `w-full sm:w-64` wrapper div — dropdown-width defect family, see root `CLAUDE.md`.

- fix(#861): an item's `vat_type_id` and a category's `parent_id` must be the clinic's. An unknown id was a 500. Another clinic's VAT type was stored, and budget lines made from the item snapshotted its rate. A category could be its own parent or descendant. Now each case is a 400, the same as the existing `category_id` check.

- fix: `POST /catalog/seed` answered 500 (`MultipleResultsFound`) when the clinic had its own VAT type at one of the preset's rates, such as a second 0% type next to the seeded exempt one. `_ensure_vat_types` now reuses the system row first, then the active one, the same tolerance #736 gave the treatment lookup.

- fix(#740): a treatment's price, cost or duration could not be removed.
  - Clearing the input and saving answered 422: a cleared input sends `""`,
    and Nuxt UI's `UInput` keeps `""` even for `type="number"`.
  - An explicit `null` returned 200 but changed nothing, because
    `update_item` skipped every `None`.
  - Now `""` reads as `None` on those three fields (create and update),
    and `update_item` stores an explicit `None` for them
    (`_CLEARABLE_ITEM_FIELDS`). Any other omitted or `None` field is still
    left untouched.
- fix(#736): a deleted treatment frees its internal code. `uq_catalog_item_clinic_code` is now a partial unique index over live rows (`cat_0005`); creating or renaming an item to a deleted item's code used to pass the duplicate check and 500 on the constraint.
- fix(#730): the Settings → Catalog pager never changed page. It used the Nuxt UI v3 `UPagination` binding (`:model-value` / `@update:model-value`, `:page-count`); v4 emits only `update:page` and pages by `items-per-page` (default 10). Items after the first 20 were only reachable through search.

- fix(#723): the paginated list query now ends its `order_by` on the primary key. Rows that tied on the sort column (same date, name or timestamp) were cut from different orderings on each page, so some appeared twice and others on no page.

- fix(#701): `Category{Create,Update}.icon` is capped at the column
  length (`VARCHAR(50)`) instead of 500-ing on the INSERT.

- feat(i18n): Hindi (`hi`) locale: Hindi names for the default VAT types and the seeded catalog (categories, treatments, sessions).
- chore(#557): slot/settings permission gates now reference PERMISSIONS constants (no behavior change).

- feat(i18n): Telugu (`te`) names for the seeded catalog (categories, treatments, sessions) and the default VAT types.
- fix(#326): the catalog onboarding rule carries `permission: 'catalog.read'` (module-activation-aware gating).

- refactor(#126): agent-tool name resolution delegates to the shared `app.core.i18n_names.catalog_name` helper; all-empty name dicts now resolve to `None` instead of an empty string.

- feat(i18n): the frontend layer's directional spacing, borders, text alignment and inset positioning now resolve against the document direction (physical→logical CSS utilities, Arabic RTL support).


- fix(#101): the module's frontend adopts the useApi error contract — 400/409/422 failures the UI used to swallow now toast the backend's message; calls whose surrounding code already presents the error pass `errorToast: false` (single toast), and hand-built error reads use the shared `errorMessage`/`errorDetail` helpers.

- fix(#101): a failed catalog load shows an error banner with Retry instead of the 'no items' empty state (which even offered the seed CTA on a mere fetch failure).

- fix(#127): every icon-only button in the module's frontend has an i18n-sourced `aria-label` (screen readers announced them as just "button").

- feat(#204): `VatType.legal_note` (`cat_0004`) — statutory clause invoices print when a line uses the VAT type. The "es" preset seeds the art. 20.Uno.5º LIVA exemption text on the exempt type (migration backfills existing ES clinics); the generic preset stays clean. Exposed on the VAT type schemas; editable on system types alongside `is_default` (#237 precedent).

- fix(#237): `PUT /catalog/items/{id}` no longer rejects every edit on
  system items. Price, cost, VAT, names, duration, sessions and `is_active`
  are editable; only structural fields (`SYSTEM_ITEM_LOCKED_FIELDS`) return
  403 when changed. Modal: `is_active` switch enabled, tooltip on the
  *System* badge, 403 toast shows the server detail.
- fix: the treatment modal sent `odontogram_mapping.visualization_rules`
  as the legacy string list, so saving any mapped treatment (create or
  edit) failed with 422. It now sends only type + clinical category; the
  layered rules stay server-owned.
- fix: `GET /catalog/odontogram-treatments` also returns **unmapped
  global-scope items** (`global_mouth`/`global_arch`) with
  `odontogram_treatment_type`/`clinical_category` as `null` — hygiene and
  diagnostic treatments (limpieza, primera visita, radiografía…) were
  invisible to the TreatmentBar because none of them carries a
  `TreatmentOdontogramMapping`. Unmapped tooth/multi_tooth items stay
  excluded; `/by-category` skips the null category (contract unchanged).
  `OdontogramTreatmentResponse` mapping fields are now nullable/defaulted.

- fix(#184): type-check clean — VAT-type toasts use semantic colours; `useCatalog` passes typed payloads to `useApi` without `Record` casts; `CatalogItemModal` builds a typed payload (create narrows the required fields instead of casting), option lists are typed to the form's unions, `UTextarea :rows` is a number; VAT badge colours are `UiColor`.
- feat(onboarding): the `catalog-empty` getting-started step resolves inline — `CatalogSeedQuickModal` calls `POST /catalog/seed` from the dashboard card, or hands off to `/settings/catalog`.

- feat: `POST /catalog/seed` (`catalog.admin`) loads the stock VAT types, categories and treatments for the clinic — idempotent repair path for installs created before `clinic.created` seeding existed (≤ v2.2.2) or where that seed failed silently. Surfaced as "Load default catalog" in the empty state of `/settings/catalog`.
- feat: category management UI (`CatalogCategoriesModal`) — create, rename, reorder, deactivate/reactivate from `/settings/catalog`. The category CRUD endpoints and composable existed with no consumer; the treatment modal requires a category, so a clinic with none could not create treatments.
- fix: `PUT /catalog/categories/{id}` now finds inactive categories, so a soft-deleted category can be reactivated (`is_active: true`); previously 404.
- fix: `seed_catalog` summary reports `vat_types` *created* (was the preset size), consistent with `categories`/`items`.
- refactor: `seed_clinic_defaults(db, clinic_id)` derives `vat_preset`/`with_prices` from the clinic row; `on_clinic_created` and the seed endpoint share it.
- docs(#183): `on_clinic_created` documented as own-session — `clinic.created` is published after setup commits, and seeding must not stretch the signup transaction.
- feat(onboarding): getting-started rule `catalog-empty` (frontend plugin) — flags a clinic with no catalog items on the dashboard card.

- feat(onboarding): subscribe to `clinic.created` — seed VAT types by country preset (`VAT_PRESETS`: `es` | `generic`), categories and the default catalog for every new clinic; `seed_catalog(..., vat_preset, with_prices)` (non-EUR → prices 0).

- i18n: add `ta` fallback to the agent-tool catalog name resolver so
  Tamil-localized treatment names resolve.

- fix(i18n): the REST-AMAL seed item had its Tamil name under a stray
  `"name"` key instead of `"ta"` (#165 follow-up).

- style(lint): first ESLint pass over this module's frontend layer —
  module layers were outside the linter's base path until now, so
  CI had never checked them. Mostly auto-fixed formatting; see the
  PR for the handful of manual fixes.

- fix(ui): surface the API error instead of a generic toast in the VAT-type composable (load, create, update, delete).
  `catch {}` discarded the server's message, so any failure read as
  "Error" with no way to tell what went wrong. Now via
  `errorMessage()` / `errorDetail()`.

- i18n: add `pt` fallback to the agent-tool catalog name resolver so
  Portuguese-localized treatment names resolve.

- fix(frontend): error toasts in `useCatalog` now show the exact API
  error `detail` (string or 422 validation list) instead of always
  falling back to the generic "Error al crear/actualizar/eliminar"
  message. Generic text remains the fallback for network errors.

- i18n: correct French dental terminology in seed data (Contention,
  Bracket, Scellement de sillons, Fluoration, Diagnostic, ...).

- i18n: add French names/descriptions to seed data (categories,
  treatment items, session labels, VAT type names).

- feat(tools): expose `list_catalog_items` + `get_catalog_item` READ
  agent tools (wrap `CatalogService`) so the copilot can read the
  treatment catalog — name, code, category, price, duration, scope.

- feat(seed): cover advanced surgical, periodontal and orthodontic
  techniques that any modern Spanish clinic offers and the Gesdén
  importer was previously dumping into ``Importado de Gesdén``. New
  catalog items: ``SURG-PRP`` (Plasma rico en plaquetas / PRGF),
  ``SURG-PERIIMP`` (tratamiento de periimplantitis), ``SURG-BONE-VERT``
  + ``SURG-BONE-HORIZ`` (aumento óseo vertical y horizontal),
  ``SURG-SINUS-CLOSED`` (elevación de seno cerrada / atraumática),
  ``PERIO-GINGIV`` (gingivectomía), ``PERIO-SURG-RESECT`` +
  ``PERIO-SURG-REGEN`` (cirugía periodontal resectiva y regenerativa),
  ``ORTO-TAD`` (microtornillo / anclaje esquelético temporal),
  ``ENDO-APICOFORM`` (apicoformación), ``PED-SPACE-COMPOUND``
  (mantenedor de espacio compuesto). Renames ``PED-FILL-TEMP`` from
  "Obturación en pieza temporal" to "Obturación en dentición
  temporal" — the standard Spanish wording, disambiguates from
  ``REST-TEMP`` (temporary filling material on any tooth).
- feat(seed): broaden coverage for Gesdén imports — add 36 treatments
  across diagnóstico (urgencia, segunda opinión, telerradiografía),
  preventivo (tartrectomía con curetaje, profilaxis infantil),
  restauradora (reconstrucción amplia, recementado de corona, corona
  sobre endodonciado, pilares de cicatrización/definitivo, reparación
  de obturación), endodoncia (apertura cameral urgente, recambio
  medicación, endo en temporal), periodoncia (curetaje por sextante,
  estudio periodontal, férula post-RAR), cirugía (injerto conectivo,
  alargamiento coronario, exéresis de quiste, exodoncia de incluido,
  regularización ósea), ortodoncia (cementado / descementado de
  bracket, separadores, expansor palatino), estética (reconstrucción
  estética, eliminación de pigmentación), prótesis (provisional
  removible, ajuste oclusal), odontopediatría (extracción / obturación
  en temporal, pulpectomía). Lifts the seed from 82 to 118 items so
  the migration_import fuzzy matcher finds a real destination instead
  of dumping treatments in ``Importado de Gesdén``.
- feat(seed): add catalog items for implant-supported crowns —
  ``REST-CROWN-IMPL-MC`` (metal-ceramic), ``REST-CROWN-IMPL-ZIR``
  (zirconia) and ``REST-CROWN-IMPL-PROV`` (provisional). They map to
  the new odontogram clinical types ``crown_on_implant`` and
  ``provisional_crown_on_implant``.
- feat(sessions): new ``CatalogItemSession`` entity defines named,
  priced steps for treatments billed in stages (e.g. crown: "Toma de
  medidas" 200€ + "Colocación" 600€). Sum of session prices must
  equal the item ``default_price`` (422 on mismatch). Updates replace
  the template atomically. Migration ``cat_0003`` adds the table.
  Frontend admin ``CatalogItemModal`` gets a "Sesiones" section with
  editor + sum-validation chip.
- perf(list): ``CatalogService.list_items`` now counts directly via
  ``COUNT(TreatmentCatalogItem.id)`` instead of materialising the
  joined data query as a subquery.
- fix(isolation): drop the cross-module imports of
  ``billing.InvoiceItem`` and ``budget.BudgetItem`` from
  ``CatalogService.get_popular_items``. Catalog is foundational
  (``manifest.depends = []``) — importing consumer-module models
  inverted the DAG and blocked uninstall of billing / budget. The
  usage ranking now reads the sibling tables through a single raw
  ``UNION ALL`` SQL fragment and falls back to the most recent
  active items when a clinic has no budgets / invoices yet.
- Added per-module `CLAUDE.md` for AI-agent context (2026-04-27).

## 0.1.0 — initial

- Treatment catalog with categories.
- VAT types with versioning.
- Pricing rules in `pricing.py`.
- Idempotent seed in `seed.py`.
