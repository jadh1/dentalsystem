# Changelog — treatment_consumables module

## Unreleased

- fix(GitHub #25, DF-24/INV-226): `on_treatment_performed` degraded a
  missing or malformed `treatment_id` to a referenceless deduction
  instead of skipping it. `InventoryService.apply_consumption`'s
  idempotency guard (`is_consumption_ref` in `inventory/service.py`)
  only activates when `reference_id` is set — a referenceless call
  falls through to an unconditional stock update with no duplicate
  check at all, so replaying the same malformed event (the
  at-least-once bus contract explicitly tolerates replays, ADR 0019)
  deducted stock again on every replay. The handler now skips the
  deduction entirely (logs and returns) when `treatment_id` is missing
  or not a valid UUID, rather than proceeding with
  `treatment_reference_id=None`. The normal publisher
  (`odontogram.service.py`) always supplies a real `treatment_id`; this
  only affects a malformed/third-party payload. Two new tests
  (`tests/modules/inventory/test_auto_deduction.py`) confirmed to fail
  against the old degrade-and-proceed behavior (stock deducted again on
  replay) and pass with the fix (stock unchanged across two identical
  replays, for both a missing and a malformed `treatment_id`).

- fix: UInput form-row consumers across this module now carry `class="w-full"`, closing the UInput width defect family (Stage A of the core-system-stabilization roadmap — same root cause as the already-fixed USelect/USelectMenu bug; see root `CLAUDE.md`'s "Form input/dropdown width convention" and master ledger §Q.41/§Q.46).

- The Hindi screen subtitle no longer says stock is never deducted, and
  the module docstrings point at the deduction handler (follow-up to #821).

- Display consumable links as readable cards on narrow screens.

- Clarify that stock can be deducted when a linked treatment is marked performed.

- fix(#761): the link picker (`GET /link-options`) only offers active,
  undeleted catalog treatments and active inventory items, and creating
  a link to a deleted catalog treatment answers 404. Both modules' own
  lists already hid those rows.

- fix(#723): the paginated list query now ends its `order_by` on the primary key. Rows that tied on the sort column (same date, name or timestamp) were cut from different orderings on each page, so some appeared twice and others on no page.

- fix(#703): `tc_0002` makes `created_at` / `updated_at` NOT NULL, the
  same `tc_0001` omission as `mc_0002` fixes for medication_catalog.

- feat(i18n): Hindi (`hi`) locale for the module's frontend layer.

- feat(i18n): Telugu (`te`) locale for the module's frontend layer.
- feat(i18n): Arabic (ar) locale for the module's frontend layer.
- feat(i18n): the frontend layer's directional spacing, borders, text alignment and inset positioning now resolve against the document direction (physical→logical CSS utilities, Arabic RTL support).

- feat(#226): handle `odontogram.treatment.performed` (subscription
  inversion) — resolve this module's links for the performed catalog
  item and deduct stock via `InventoryService.apply_consumption`
  (transactional per ADR 0019; idempotent per treatment; clamps at
  zero). The module emits nothing and still writes only its own table.

- fix(#101): the module's frontend adopts the useApi error contract — 400/409/422 failures the UI used to swallow now toast the backend's message; calls whose surrounding code already presents the error pass `errorToast: false` (single toast), and hand-built error reads use the shared `errorMessage`/`errorDetail` helpers.

- feat(#144, #132): Polish (pl) and Italian (it) locales for the module's frontend layer.

## 0.1.0 — initial release

- Junction table linking catalog treatments to inventory items with a
  quantity per link. Pure mapping — no stock deduction (lands with the
  inventory core upgrade #226).
- DB-level FKs into `catalog` and `inventory` (CI-enforced against the
  `depends` declaration); unique (clinic, treatment, item) triple.
- Create validates both endpoints inside the caller's clinic (404 on
  foreign rows) and answers 409 on duplicate pairs — from the unique
  constraint, so concurrent creates get the same 409 instead of a 500.
- Optional per-link note ("per session", "only if surgery"), editable
  and clearable from the API and the UI.
- `/treatment-consumables` page: history table with resolved names from
  both modules, quantity rendered with the item's unit, per-side search
  boxes fed by one permission-gated `link-options` endpoint, quantity +
  note editing, unlink confirmation, and toasts on failure (duplicate
  pairs get their own message).
- Agent tool `get_treatment_consumables` (READ, cloud-eligible).
- `auto_install=False`, `removable=True`, own Alembic branch
  (`treatment_consumables`), uninstall round-trip + tenant isolation +
  duplicate-pair tests.
- Default roles: admin full, dentist read-only.
- UI strings in en/es/fr/pt/ta/de/hu; `nav.treatmentConsumables` added
  to the host locales so the sidebar entry is translated.
- Docs: technical overview/events/permissions pages, user manual en+es
  with real `last_verified_commit`, module CHANGELOG, CLAUDE.md tools
  section.
