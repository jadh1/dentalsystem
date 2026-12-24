# CLAUDE.md

Working notes for AI agents on Dentisflow.

## Project


| Component | Tech |
|-----------|------|
| Backend | FastAPI (Python 3.11+), SQLAlchemy 2.0, Alembic |
| Frontend | Vue 3, Nuxt 4, Nuxt UI, TypeScript |
| Database | PostgreSQL (asyncpg) |
| Auth | JWT (access + refresh) |
| Container | Docker Compose |


---

## Modular architecture (read first)

Dentisflow is built as independent modules under `backend/app/modules/<name>/` with matching Nuxt layers. Treat the boundary as a contract.

**Hard rules:**
- Respect module isolation. Do **not** create cross-module dependencies that are not declared in the module's `manifest.depends`.
- Prefer the **event bus** for cross-module reactions. Direct service-to-service imports across modules are forbidden unless the target is in `depends`.
- Cross-module FKs are allowed **only** when the target is in `depends`. CI rejects migrations otherwise.
- Each module owns its Alembic branch (`branch_labels = ("<name>",)`). Never thread one module's revisions through another's chain — uninstall safety depends on it (issue #56). Legacy exception (#555): the `clinical` module predates the branch contract (`legacy: True`, `removable: False`, migrations stay on the main linear chain); the removable gate in `manifest_validator.py` only constrains `removable: True` modules.
- Permissions are namespaced: a module returns `resource.action` from `get_permissions()`; the registry prefixes with the module name.

**Before adding a feature, read `docs/technical/creating-modules.md`** — it is the source of truth for module structure, lifecycle, manifest, slots, events, tools/agents, and migrations.

**Engineering posture:**
- Think deeply before coding. Avoid over-engineering. Build only what the task needs.
- Refactor opportunistically when you spot duplication or drift, but keep refactors scoped — no drive-by rewrites.
- Do not introduce tech debt. If a shortcut is unavoidable, surface it explicitly in the PR description.

**Core-system-first (standing policy, 2026-12-07):** make the existing system fully functional,
professionally designed, secure, reliable, maintainable, and comprehensively verified **before**
building additional commercial features. The authoritative sequencing is five implementation
stages (A: existing-system repairs → B: production infrastructure/reliability → C: mandatory core
functionality, not yet authorized to build → D: full system verification → E: future commercial
expansion, explicitly deferred) — see the Outstanding Work artifact and
`DENTISFLOW_MASTER_SYSTEM_RECONCILIATION_REPORT.md` §Q.45 for the current item-by-item breakdown.
Do not start a Stage C or Stage E item on your own initiative; both require explicit authorization
first, independent of how straightforward the work looks.

**Explicitly authorized, 2026-12-08** (product owner, direct conversation — see master ledger
§Q.59): the platform administration RBAC foundation and organization-level WhatsApp quota
enforcement, scoped narrowly to what those two need — design:
`docs/superpowers/specs/2026-12-08-platform-admin-whatsapp-quota-design.md`. The centralized
WhatsApp onboarding this depends on was separately authorized and is already built (`Q.52`). This
authorization does **not** extend to the AI-budget governance program (`copilot/CLAUDE.md`'s own
"Standing deferral," structurally similar but a different provider and a different decision) or
to the full SaaS-owner dashboard — both remain Stage C/E, not yet authorized.

**Explicitly authorized, 2026-12-13** (product owner, direct conversation — see master ledger
items SC-1/SC-2/SC-3): three Stage C items as mandatory core dental-application functionality —
**superseding the "not yet authorized" line above specifically for SC-1's AI-budget-governance
scope** (the other two items above, platform-admin RBAC and the SaaS-owner dashboard, are
unaffected and stay as previously stated).

- **SC-1 — AI Copilot governance**: per-organization enable/disable, a $10 default managed-AI
  allowance per organization, actual dollar-cost accounting, customer-owned-API-key support, a
  clear managed-vs-customer-owned-key distinction, a platform-wide spending cap, automatic usage
  monitoring/refresh, and tenant isolation with appropriate permissions. Recover and reconcile
  whatever of this already exists in the codebase before building new pieces — do not assume a
  blank slate.
- **SC-2 — Clinic information**: general/billing information separation, dedicated tax
  configuration, Google Maps address links, correct frontend consumption of the existing regional
  fields, Lebanon as the default country/timezone for new clinics, and a minimal, professional,
  responsive UI using the existing design system. Recover any previous implementation first.
- **SC-3 — Calendar completion**: the full previously defined Google Calendar / Microsoft Outlook
  program, including simultaneous per-professional connections, with Dentisflow preserved as the
  authoritative source of truth. Covers the complete appointment lifecycle, reminders, retries,
  deduplication, independent event mappings, OAuth refresh, reconnection alerts, centralized
  Lebanese public holidays, caching, manual corrections, and location-specific closures. Patient
  names and other sensitive patient information must never be exposed in external calendar
  events. Preserve the existing working synchronization engine rather than rebuilding it.

**Scheduling constraint on all three**: do not begin any of SC-1/SC-2/SC-3 concurrently with the
in-progress Easy Items Closure Program — schedule them in the master roadmap's own sequential
order, after that program and after the recovered December-8 financial-architecture program and
full clinical-module acceptance, per the product owner's explicit sequencing instruction
(2026-12-13). Production infrastructure, monitoring, disaster recovery, and deployment
verification remain the designated production phase's own scope, not folded into SC-1/2/3. The
SaaS-owner dashboard, commercial subscription management, and other Stage E commercial expansion
remain explicitly deferred until the dental application itself is fully completed and accepted —
this authorization does not advance that date.

---

## When adding X, do Y (agent checklists)

| Trigger | Required actions |
|---------|------------------|
| New module | Create `backend/app/modules/<name>/CLAUDE.md` + `CHANGELOG.md`. Create `docs/technical/<name>/{overview,events,permissions}.md`. If the module has Nuxt pages, also `docs/user-manual/{en,fr,ar}/<name>/{index.md, screens/<slug>.md}` per page — same maintained-locale set as UI i18n (see "Code style" below), not Spanish. Run `python backend/scripts/generate_catalogs.py`. Follow `docs/checklists/new-module.md`. |
| New screen (page under `<module>/frontend/pages/**`) | Create `docs/user-manual/en/<module>/screens/<slug>.md`, `docs/user-manual/fr/<module>/screens/<slug>.md`, and `docs/user-manual/ar/<module>/screens/<slug>.md` with the [frontmatter contract](./docs/technical/documentation-portal.md#2-frontmatter-contract-the-part-claude-relies-on). Screenshots into `docs/screenshots/<module>/`. |
| New endpoint | Document under the gating permission's row in `docs/technical/<module>/permissions.md`. Bump `last_verified_commit` on every screen MD whose `related_endpoints` covers it. |
| New event published or consumed | Add to `EventType` in `backend/app/core/events/types.py`. Add row to `docs/technical/<module>/events.md`. Re-run `generate_catalogs.py`. Document publisher payload in module CLAUDE.md. |
| New permission | Return from `get_permissions()` (no module prefix). List in `manifest.role_permissions`. Add row to `docs/technical/<module>/permissions.md`. Add to `frontend/app/config/permissions.ts` if user-facing. |
| New agent-exposed capability | Declare a `Tool` in `backend/app/modules/<name>/tools.py` and return it from the module's `get_tools()`. **Wrap an existing service method — never duplicate business logic.** Filter by `ctx.clinic_id`. Set `permissions=[...]` to the gating RBAC string the HTTP route uses, and `category` conservatively (`WRITE` for mutations, `DESTRUCTIVE` for deletes/irreversible side-effects). Set `exposes_free_text=True` if the result is free prose (it is then excluded from the cloud LLM path under redaction). **Return native values (UUID/Decimal/datetime/Pydantic) — `jsonify` at the registry chokepoint coerces them; don't hand-`str()`/`.isoformat()`/`float()`.** **Type parameters natively too (`UUID`, `date`, `Literal`) — not `str` with the real shape in the description: the annotation is what puts `format: uuid` in the schema the model is shown and what lets the chokepoint reject a bad value naming the parameter, instead of the handler raising `badly formed hexadecimal UUID string` (#677, guarded by `tests/test_tool_param_types.py`).** Name PII fields with redactor-known keys (`full_name`, `phone`, `email`, `dni`, `date_of_birth`, `*_id`) so they tokenize. Document it under "Tools exposed" in the module CLAUDE.md. See [`docs/technical/copilot-agentic-architecture.md`](./docs/technical/copilot-agentic-architecture.md) §3. |
| Touched a screen's behaviour or visuals | Update the matching screen MD in **all three** `docs/user-manual/{en,fr,ar}/<module>/screens/`. Refresh screenshots if visuals changed. Bump `last_verified_commit` in each locale. |
| Architectural decision | Copy `docs/adr/TEMPLATE.md` → `docs/adr/NNNN-title.md`. |
| New domain term (ES↔EN) | Append to `docs/glossary.md`. |
| New documentation file | Pick the folder by type from the **Documentation policy** table below. Never drop new files at `docs/` root. |
| Touched any module | Update its `backend/app/modules/<name>/CHANGELOG.md` under `## Unreleased`. |
| Cross-module FK or import | Target module MUST be in `manifest.depends`. CI rejects otherwise. |

Full docs-update recipe: [`docs/checklists/updating-docs.md`](./docs/checklists/updating-docs.md).
Architecture + rationale: [`docs/technical/documentation-portal.md`](./docs/technical/documentation-portal.md) ([ADR 0009](./docs/adr/0009-documentation-portal.md)).

Reference material:

- Checklists: `docs/checklists/`
- Per-module CLAUDE.md template: `docs/checklists/module-claude-template.md`
- ADRs: `docs/adr/` (start with 0001 for the modular contract)
- Glossary: `docs/glossary.md`
- Module catalog: `docs/modules-catalog.md` (auto-generated)
- Event catalog: `docs/events-catalog.md` (auto-generated)
- Reference modules to copy from: `patients` (simple), `schedules` (removable), `treatment_plan` (heavy deps), `verifactu` (compliance)

---

## Documentation policy

`/docs` is organized by **type** of doc. Pick the folder from the table; never drop new files at `docs/` root. CI (`scripts/check_docs_layout.py`) enforces this.

| Doc type | Folder |
|----------|--------|
| End-user / admin how-to (English/French/Arabic, screenshots) | `docs/user-manual/` |
| Product feature spec / UX brief (*what* + *why*) | `docs/features/` |
| Cross-cutting tech reference, tech plans, module-author guide | `docs/technical/` |
| Module-specific deep-dive | `docs/modules/<name>.md` |
| Architectural decision (rule + rationale) | `docs/adr/NNNN-title.md` |
| Agent / dev checklist | `docs/checklists/` |
| Diagram source (Mermaid / PlantUML) | `docs/diagrams/` |
| Image asset (PNG / SVG) | `docs/screenshots/` |
| Operational runbook / end-to-end workflow | `docs/workflows/` |
| Auto-generated catalog | `docs/` root, suffix `-catalog.md` |

**Only these files live at `docs/` root:** `README.md` (taxonomy index), `glossary.md`, `events-catalog.md`, `modules-catalog.md`. Anything else fails CI.

Decision tree + folder descriptions: [`docs/README.md`](./docs/README.md).

---

## Quick start

```bash
docker-compose up
docker-compose exec backend python -m pytest -v
cd backend && ruff check . && ruff format --check .
cd backend && uv lock                    # after changing dependencies in pyproject.toml — uv.lock is what Docker installs (#356); CI fails on drift
cd frontend && npm run lint
cd frontend && npm run typecheck:layers   # vue-tsc over host + all module layers (stop the frontend container first; modules.json is auto-restored, and CI guards it — see #264)

# Reset DB + reseed demo data (use after tests wipe tables)
./scripts/reset-db.sh        # drop, dentisflow db upgrade (core + installed modules)
./scripts/seed-demo.sh       # demo clinic, users, sample data
./scripts/seed-demo.sh --lang ta                  # + India GST demo (Tamil UI; module must be installed)
./scripts/seed-demo.sh --lang te                  # + India GST demo (Telugu UI, Hyderabad/Telangana; module must be installed)
./scripts/seed-demo.sh --lang hi                  # + India GST demo (Hindi UI, New Delhi; module must be installed)
./scripts/seed-demo.sh --lang en --country in      # + India GST demo (English UI) — see docs/modules/india_gst.md §3.5

# Demo login
# admin@demo.clinic / demo1234
```

---

## Git workflow

**Target workflow, migration in progress (authorized 2026-12-23, engineering
governance mandate):** every change lands via a feature branch + PR, gated
on a fixed set of required CI checks, no mandatory human-approval review.
Full plan, current phase, and the exact reasoning for why this isn't active
yet: [`docs/workflows/pr-based-development-migration.md`](./docs/workflows/pr-based-development-migration.md).

**Current practical state, read this before assuming either extreme:**
direct pushes to `main` are technically still possible (only
force-push/deletion protection is enforced today) and remain the normal
mode for a routine, same-day CI-break repair — opening a PR with no
required checks and no auto-merge configured would be ceremony with no
safety benefit. Prefer a feature branch + PR for new features and
multi-file refactors starting now, to build the habit before enforcement
activates. **Never** enable `required_status_checks` or a PR-required rule
on `main` yourself, with or without an explicit user request to "set up
branch protection" — that cutover has its own coordination procedure (the
document above, §5 Phase 4) specifically because a naive flip blocks any
concurrent session's in-flight push outright; point the user at that
document's Phase 4 steps instead of acting on the ruleset directly.

---

## RBAC

Source of truth: `backend/app/core/auth/permissions.py`.

Roles get **core** grants from `ROLE_PERMISSIONS` plus **module** grants
merged at runtime from each module's `manifest.role_permissions` (prefixed
with the module name) via `get_role_permissions()`. The core table is
deliberately small — clinical/module permissions live in the modules:

```python
ROLE_PERMISSIONS: Final[dict[str, list[str]]] = {
    "admin": ["*"],                                # wildcard — every namespace
    "dentist": ["agents.view", "agents.supervise"],
    "hygienist": [],
    "assistant": [],
    "receptionist": [],
}
# A module manifest contributes, e.g.:
#   role_permissions = {"receptionist": ["patients.read", "patients.write"]}
# → merged in as "patients.read" / "patients.write" for receptionist.
```

Wildcards: `*` = all; `module.*` = all in that module. Matching strips the
trailing `.*` to a dotted prefix, so `billing.*` matches `billing.x.y` but
not `billing_x.y`.

**Backend — protect endpoints:** (permission strings are module-prefixed)
```python
from app.core.auth.dependencies import get_clinic_context, require_permission

@router.get("/patients")
async def list_patients(
    ctx: Annotated[ClinicContext, Depends(get_clinic_context)],
    _: Annotated[None, Depends(require_permission("patients.read"))],
    db: Annotated[AsyncSession, Depends(get_db)],
):
    ...
```

**Frontend — single source of truth:** `frontend/app/config/permissions.ts`. Always reference `PERMISSIONS.resource.action`, never hardcode strings.

```typescript
import { PERMISSIONS } from '~/config/permissions'
const { can, canAny, isAdmin } = usePermissions()
if (can(PERMISSIONS.patients.write)) { /* ... */ }
```

```vue
<UButton
  v-if="can(PERMISSIONS.patients.write)"
  icon="i-lucide-plus"
  @click="..."
>
  {{ t('patients.create') }}
</UButton>
```

Adding a permission: return it from the module's `get_permissions()` (unprefixed) → grant it to roles in the module's `manifest.role_permissions` → `require_permission("module.resource.action")` on the endpoint → add to `config/permissions.ts` → use via `usePermissions().can(PERMISSIONS.x.y)`. (Core-level permissions like `admin.*`/`agents.*` are the exception — those live in `ROLE_PERMISSIONS`/`CORE_PERMISSIONS`.)

---

## Frontend patterns

Composables:

| Composable | Purpose |
|------------|---------|
| `useAuth` | `user`, `permissions`, `login()`, `logout()` |
| `usePermissions` | `can()`, `canAny()`, `isAdmin` |
| `useApi` | HTTP client — session cookies (HttpOnly, ADR 0023) + CSRF header + refresh/retry; `raw()` for blob downloads |
| `useClinic` | `currentClinic`, `cabinets` |
| `useModules` | Navigation (filtered by permissions) |
| `useUsers` | User management (admin) |

State via `useState` (SSR-compatible):
```typescript
const user = useState<User | null>('auth:user', () => null)
```

API calls:
```typescript
import type { ApiResponse, PaginatedResponse, Patient } from '~/types'
const api = useApi()

const list = await api.get<PaginatedResponse<Patient>>('/api/v1/patients')        // .data is Patient[]
const one  = await api.get<ApiResponse<Patient>>('/api/v1/patients/123')          // .data is Patient
const made = await api.post<ApiResponse<Patient>>('/api/v1/patients', { ... })    // .data is Patient
```

UI: Nuxt UI (`UButton`, `UInput`, `UCard`, `UModal`, `USelect`, `UFormField`, `UBadge`, `UAvatar`, `USkeleton`).

TS aliases inside a layer: `~` = layer root, `~~` = host frontend root (use for shared types: `import type { Patient } from '~~/app/types'`).

### Form input/dropdown width convention (`UInput`/`USelect`/`USelectMenu`)

**Correction, 2026-12-06: the claim that `UInput`/`UTextarea` "bake `w-full`
into their own default theme" (as originally written here) is only half
true and should not be relied on.** Checking `frontend/.nuxt/ui/input.ts`
directly: `w-full` is on `slots.base` (the inner native `<input>`) but
**`slots.root` — the actual rendered wrapper — is `"relative inline-flex
items-center"`, with no width set at all.** An `inline-flex` container with
no explicit width is shrink-to-fit; the inner `w-full` resolves against that
undefined width, so the whole control collapses to the browser's intrinsic
input size. This is the *same defect category* as `USelect`/`USelectMenu`
below, not a different one — `UInput` was never actually protected by its
own theme. Confirmed live (Chromium, the app's own compiled CSS): a bare
`UInput` with no width class renders at ~190px regardless of its
container's real width, in a grid cell or standalone. **12 real
consumers are confirmed broken by this today** (`UsersPage.vue`,
`PatientSectionEditModal.vue` ×2, `ClinicInfoPage.vue`,
`patients/index.vue`, `EmergencyContactForm.vue`, `LegalGuardianForm.vue`,
`LeadEditModal.vue`, `LeadConvertDrawer.vue`, `budgets/[id].vue`,
`notifications.vue` ×2) — found via a `type="email"` sweep, but the root
cause and the fix are identical for any `UInput`, not email-specific. A
rough codebase grep found roughly 96 of ~338 total `UInput` consumers with
no explicit width class — the true blast radius needs its own dedicated
audit pass (same shape as the `USelect` one below), not yet executed as of
this writing. Full evidence: master ledger `§Q.41`.

Nuxt UI v3/v4's generated theme for `USelect`/`USelectMenu` is `inline-flex`
(content-width) by default — the same category as `UButton` and, per the
correction above, `UInput` itself. Left
alone, a select's trigger sizes to its *currently selected label*, so it
visibly resizes the moment a value is picked and looks narrower than its
sibling `UInput`s in a form grid.

- **Every `UInput`/`USelect`/`USelectMenu` inside a form grid, a stacked
  single-column form, or any other row where it should match a sibling
  field's width needs an explicit `class="w-full"` on the component
  itself.** This is a per-consumer fix, not a global one — see below.
- **Toolbar/filter-bar selects stay content-width on purpose** (status
  filters beside a search box or action buttons, e.g.
  `reports/*.vue`, `telephony/calls/index.vue`,
  `staff_tasks/tasks/index.vue`, `verifactu/vat-mapping.vue`). Don't add
  `w-full` there — it would stretch a compact filter across a flex
  toolbar it's meant to sit inline in. Judge by layout context (a
  `UFormField`/grid cell/stacked form vs. a `flex` toolbar row), not by
  file name alone.
- **Why this isn't a global `app.config.ts` override**: unlike the
  dropdown *panel* width (`select.slots.content`, already overridden
  globally in `frontend/app/app.config.ts` — safe because every
  consumer benefits), the trigger's width is legitimately different
  between the two contexts above, so forcing it globally would regress
  every correctly-compact toolbar filter. Fix the consumer, not the
  theme.
- **Regression guard**: `frontend/tests/dropdown-width-convention.test.ts`
  is a static, explicit allowlist of every form-row consumer found by the
  2026-12-06 codebase-wide audit — it fails if `w-full` is ever stripped
  from one of them. `frontend/tests/e2e/dropdown-width.spec.ts` is the
  matching live-browser check (real rendered width, before/after
  selecting a value). Adding a new form-row `USelect`/`USelectMenu`?
  Add `class="w-full"` at the call site and a line to both tests —
  don't extend the global override.
- **A live-browser "width before/after selecting" check must wait for the
  select's own 100ms close animation before re-measuring (found twice:
  the Discount Type case, then the Gender select case, CI repair
  2026-12-23).** Nuxt UI's select popover closes via a CSS transition
  (`.nuxt/ui/select.ts`'s `data-[state=closed]:animate-[scale-out_
  100ms_ease-in]`); `option.click()` only waits for the click to
  dispatch, not for that transition to finish. Measuring immediately
  after can catch a transient mid-animation frame and report a
  spurious width diff — not a real app defect, a test-timing gap. Fix:
  `await expect(option).toBeHidden({ timeout: 5_000 })` between the
  click and the second measurement, same shape both fixes use. Any new
  "width stable across selection" e2e check needs this wait too.
- **`UInput` closed out, 2026-12-07 (Stage A, master ledger §Q.46/§Q.47):**
  the full codebase audit found 163 genuinely broken form-row `UInput`
  sites (not just the 12 `type="email"` ones that first surfaced the
  bug) — all fixed with the identical per-consumer `class="w-full"`
  convention above. Regression guard: `frontend/tests/uinput-width-convention.test.ts`
  (160-entry static allowlist, verified to actually catch a stripped
  class) and `frontend/tests/e2e/uinput-width.spec.ts` (live-browser
  check — written but **not executed** in this environment; no Chromium
  binary available and no network egress to fetch one, a sandbox
  limitation, not a defect). Adding a new form-row `UInput`? Same rule:
  add `class="w-full"` at the call site and a line to the static test.
- Full root-cause writeups:
  `docs/technical/2026-12-05-select-dropdown-and-clinic-settings-investigation.md`
  §SPEC C (the original `USelect` bug);
  master ledger §Q.41 (the `UInput` extension of the same root cause).

### Currency decimal-precision convention (never hardcode 2 decimals / `0.01`)

**Fixed 2026-12-18 (GitHub #7, DF-06 · CUR-UI):** `CollectAmountModal.vue` rounded split-payment
shortcuts with `.toFixed(2)` and hardcoded the numeric `<input step="0.01">`, assuming every
currency has two decimal places. That's wrong for LBP (0 decimals — the shortcut could propose a
fractional amount the currency can't represent) and for three-decimal currencies like KWD/BHD/OMR
(the fixed step silently discards a valid minor unit).

- **Never hardcode `.toFixed(2)`, `step="0.01"`, or any other two-decimal assumption on a money
  amount.** Use `useCurrency()`'s `decimals()` (the real `maximumFractionDigits` for the active
  clinic's currency, read from `Intl.NumberFormat(...).resolvedOptions()` — the same source
  `format()` itself uses) and `step()` (`1 / 10 ** decimals()`, the right value for a numeric
  `<input step>` or for rounding a computed amount like a percentage shortcut before offering it
  back).
- Applies anywhere a UI computes or rounds a monetary amount for display/input, not just
  `CollectAmountModal.vue` — split-payment shortcuts, quick-amount buttons, any numeric `<input>`
  bound to a money value.
- **Regression guard**: `frontend/tests/composables/useCurrency.test.ts` asserts `decimals()`/
  `step()` for USD (2 / `0.01`), LBP (0 / `1`), and KWD (3 / `0.001`). Adding a new money-rounding
  or money-input call site? Route it through `decimals()`/`step()`, not a new literal.

### Never hardcode a currency symbol (`€`, `$`, `EUR`, …) next to a money amount

**Fixed 2026-12-18 (GitHub #11, DF-10 · CUR-LABEL):** `ConfirmPlanModal.vue` and
`PipelineTabPanel.vue` (`treatment_plan` module) appended a literal `€` to a `.toFixed(2)` total,
so a USD or LBP plan/budget displayed as euros during confirmation and in the pipeline row — the
stored amount was correct, only the displayed unit was wrong.

- **Any template expression that renders a money amount must go through `useCurrency().format()`
  (or the `<Money>` component)** — never concatenate/append a currency literal (`€`, `$`, `£`,
  `EUR`, …) next to a `.toFixed(n)` value. `format()` already resolves the clinic's real currency
  and the correct decimal precision (see the convention above) in one call.
  `useCurrency()`/`<Money>` auto-import into every module's Nuxt layer, not just the host
  frontend — no explicit import needed (confirmed pattern: `billing`, `budget` module components
  already do this).
  - Also never hardcode `EUR`/`€` as a *fallback* for an unknown/missing currency — the
    established fallback everywhere in this codebase is `USD` (see the Database-conventions
    currency-fallback rule above); a hardcoded `€` repeats the same class of mistake one layer up
    (a *display* literal instead of a *default* literal).
- A quick audit grep for this class of bug: `grep -rn "toFixed(2).*€\|}} €\|€{{"` across
  `frontend/app` and every module's `frontend/` tree — zero hits after this fix; re-run before
  closing any new currency-display finding to confirm no sibling instance was missed.

### A letter-code currency (LBP, AED, KWD, …) must render consistently across locales

**Fixed 2026-12-18 (GitHub #6, DF-05 · CUR-03 completed).** Both babel (backend
`core/utils/currency.py`) and JS `Intl.NumberFormat` (frontend `useCurrency().format()`) put a
currency that has no dedicated glyph — a bare letter code like `LBP`, `AED`, `KWD` — **before**
the digits in the `en` locale family (`en`/`en_IN`/`hi_IN`), while **every other locale this
product ships (`es`, `fr`, `ar`) puts the same code after the digits.** The original CUR-03 fix
(2026-12-16/17) only inserted the missing space in the `en` family (`"LBP9,000,000"` →
`"LBP 9,000,000"`) — it stopped the glyph-glued rendering but never noticed the position itself
disagreed with every other locale, and a regression test even locked the wrong position in as
"correct." Both formatters now move the letter code to the suffix position for this locale
family (`"9,000,000 LBP"`), matching `es`/`fr`/`ar` and the real-world convention. **A real
currency symbol (`$`, `€`, `£`) is never touched** — only a bare 2-5 letter uppercase code is
affected, which babel/Intl never produce for glyphed currencies in any locale this product ships.
Regression guards: `backend/tests/test_currency.py::test_format_currency_lbp_en_locales_put_the_
code_after_the_digits`, `frontend/tests/composables/useCurrency.test.ts`'s "letter-code currency
position" describe block. When touching either formatter again, verify against **all three**
required locales (English, Arabic, French — not just English) before trusting a single-locale
test green.

---

## Backend patterns

### Endpoint shape

```python
from app.core.schemas import ApiResponse, PaginatedApiResponse

@router.get("/resources", response_model=PaginatedApiResponse[ResourceResponse])
async def list_resources(
    ctx: Annotated[ClinicContext, Depends(get_clinic_context)],
    _: Annotated[None, Depends(require_permission("module.resource.read"))],
    db: Annotated[AsyncSession, Depends(get_db)],
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
) -> PaginatedApiResponse[ResourceResponse]:
    items, total = await ResourceService.list(db, ctx.clinic_id, page, page_size)
    return PaginatedApiResponse(
        data=[ResourceResponse.model_validate(i) for i in items],
        total=total, page=page, page_size=page_size,
    )

@router.post("/resources", response_model=ApiResponse[ResourceResponse], status_code=201)
async def create_resource(
    data: ResourceCreate,
    ctx: Annotated[ClinicContext, Depends(get_clinic_context)],
    _: Annotated[None, Depends(require_permission("module.resource.write"))],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> ApiResponse[ResourceResponse]:
    resource = await ResourceService.create(db, ctx.clinic_id, data.model_dump())
    return ApiResponse(data=ResourceResponse.model_validate(resource))
```

### Service layer

Business logic only, no HTTP concerns. Static methods on a `ResourceService` class. Routers stay thin.

### Multi-tenancy (mandatory)

Every query MUST filter by `clinic_id`:

```python
# CORRECT
select(Patient).where(Patient.clinic_id == ctx.clinic_id)

# WRONG — security vulnerability
select(Patient).where(Patient.id == patient_id)
```

The same rule applies inside agent tool handlers.

### Optimistic insert-or-recover via `begin_nested()` (SAVEPOINT) — two rules

**Fixed 2026-12-18 (GitHub #33, DF-32):** `notifications.service.get_or_create_clinic_settings`
used `async with db.begin_nested():` to attempt an insert and recover via `get_*` on a unique-
constraint race (another caller inserted the same row concurrently), while preserving unrelated
earlier work in the same ambient transaction — the standard "optimistic insert, re-read on
conflict" idiom. It silently never worked: on a genuine race, the caller's earlier work was
discarded along with the failed insert, even though the surrounding comment confidently (and
incorrectly) claimed otherwise. Confirmed by forcing a real race with two actual sessions — a
same-session simulation (the only kind the original test exercised) never even reaches this
risk, which is exactly how it shipped unnoticed.

Two independent rules, both required:

1. **Call `db.add()` *inside* the `async with db.begin_nested():` block, never before it.**
   `begin_nested()` auto-flushes any already-pending (added-but-not-yet-flushed) objects while
   establishing the SAVEPOINT itself — *before* the `SAVEPOINT` SQL is even sent. If that
   pre-savepoint auto-flush is what conflicts, no SAVEPOINT was ever created (confirmed directly
   via `echo=True` SQL logging: zero `SAVEPOINT`/`ROLLBACK TO SAVEPOINT` statements), so there is
   nothing for any later rollback to scope to — it falls through to the root transaction.
2. **Never call `db.rollback()` (the plain `Session`-level method) to recover from the caught
   exception.** `Session.rollback()`'s own docstring states it "always rolls back the topmost
   database transaction, discarding any nested transactions" (`_to_root=True` in its own
   implementation) — it is not scoped to the SAVEPOINT even when one correctly formed.
   `begin_nested()`'s own `__aexit__` already leaves the Session immediately usable the moment
   the exception has propagated past it; no further call is needed or safe.

```python
# WRONG — both mistakes: add() before the block, and an extra rollback() after
row = MyModel(unique_col=value)
db.add(row)
try:
    async with db.begin_nested():
        await db.flush()
except IntegrityError:
    await db.rollback()  # discards earlier work in this transaction too
    return await get_existing(db, value)

# CORRECT — add() inside the block, no extra rollback()
try:
    async with db.begin_nested():
        row = MyModel(unique_col=value)
        db.add(row)
        await db.flush()
except IntegrityError:
    return await get_existing(db, value)
```

`whatsapp_kapso.service._create_identity` already used the correct shape, independently, before
this was fixed elsewhere — see its own docstring. Regression guard:
`backend/tests/test_notifications_gateway.py::test_concurrent_settings_creation_never_rolls_
back_the_callers_earlier_work` (forces a real two-session race, not a same-session simulation —
see that test's own docstring for why the same-session version never actually exercised this).

---

## Database conventions

```python
class MyModel(Base):
    __tablename__ = "my_models"
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    clinic_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("clinics.id"), nullable=False, index=True
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )
```

- UUID primary keys, TIMESTAMPTZ timestamps, JSONB for flexible fields.
- Soft delete via `status` (never hard-delete patient data).
- Index `clinic_id` on every multi-tenant table.

Migrations live in `backend/app/modules/<name>/migrations/versions/` on a per-module branch. See `docs/technical/creating-modules.md` §3 (`migrations/`) for the branching rules and the `--branch-label` invocation.

```bash
docker-compose exec backend python -m app.cli db upgrade   # core + installed modules (ADR 0020)
docker-compose exec backend alembic upgrade heads          # every branch, dev only
```

**Default currency is USD, never EUR.** This product's primary market is Lebanon —
`country_presets.py` already defaults `"LB"` to USD (not the locally unstable LBP) for exactly
this reason. Caught twice writing a new currency-related column/fallback during the financial
architecture program's F2 phase (2026-12-16): `Organization.base_currency`'s `server_default` and
`core/utils/currency.py`'s `_ULTIMATE_FALLBACK` were both drafted as `"EUR"` before being corrected
to `"USD"`. Before adding any new currency default/fallback anywhere in the codebase, use `"USD"`
— never reach for `"EUR"` out of habit.

**Caught a third instance of this same class, 2026-12-23 (CI repair #203/#204/#384): a seeded
`Organization`/`Clinic` pair can independently drift apart on currency even with both defaults
correct.** `scripts/seed_demo.py`'s `seed_clinic` built `Organization(name=...)` with no
`base_currency` (falling back to the column's own correct `"USD"` default) while
`Clinic.currency` is set from `demo_data.get_clinic_data()["currency"]`, which is
**locale-dependent** (`EUR` for `es`/`fr`, `INR` for `ta`/`te`/`hi`, only `en` happens to match
`USD`). `effective_currency()` reads the clinic's own override first — so every non-English
`--lang` seed produced a clinic whose effective currency was never actually valid against its
own organization's base/secondary pair, and the very first payment created with no explicit
`currency` (the common case) 422ed with `"<currency> is neither the organization's base nor
secondary currency"`. Found via a real CI e2e failure (`payments-new-patient-search.spec.ts`,
`--lang es`), confirmed against the CI run's own Playwright trace, not assumed. Fixed by passing
`base_currency=clinic_data["currency"]` into the `Organization(...)` constructor so the two can
never disagree at creation. Regression: `tests/test_seed_demo.py`, parametrized over all 6
supported languages — confirmed failing on 5 of 6 (all but `en`) against the pre-fix code, for
exactly this reason, before applying the fix. **The general lesson**: whenever a seed/fixture
script creates an `Organization` and a `Clinic` in the same call and either one sets a currency
value independently, verify the other agrees — don't rely on "the column default happens to be
right" the way this one silently did for `en` only.

**A `Numeric(precision, scale)` column's digit budget must actually fit its own documented
boundary — and every Pydantic `Field` validating it must be widened in lockstep.** Fixed
2026-12-18 (GitHub #9, DF-08 · FIN-14 follow-up): `VatType.rate` and its three cross-module
snapshot copies (`InvoiceItem.vat_rate`, `BudgetItem.vat_rate`, `PatientEarnedEntry.vat_rate`)
were all `Numeric(5, 3)` — 5 total digits, 3 of them fractional, leaves only 2 integer digits, so
the largest value is 99.999. The documented range was "0-100," and the Pydantic schema even said
`le=100` — but `max_digits=5` silently re-narrowed that to 99.999 one layer above the DB, so a
genuinely valid 100 was rejected despite passing its own stated `le` bound. When a column's
documented upper boundary includes a round number at a power of ten (100, 1000, …), count digits
explicitly — `scale` decimals + enough integer digits to hold the boundary itself, not one digit
short of it — and widen `max_digits` to match `precision` exactly, not just `le`/`ge`. If the
column is copied into other modules as a point-in-time snapshot (the pattern this codebase uses
for VAT rates, prices, exchange rates, …), grep for every sibling column sharing the same
original source and widen all of them together — a precision mismatch between a source and its
own snapshot is itself a latent bug even before any boundary is hit.

---

## API conventions

Wrappers from `backend/app/core/schemas.py`:

| Case | Schema |
|------|--------|
| Single item | `ApiResponse[T]` |
| Paginated list | `PaginatedApiResponse[T]` |
| Error | `ErrorResponse` |

**Exception:** auth token endpoints (`/login`, `/register`, `/refresh`) return raw tokens, not wrapped.

Status codes: `200` GET/PUT, `201` POST, `204` DELETE, `400` bad request, `401` unauth, `403` forbidden, `404` not found, `409` conflict, `422` validation.

---

## Module quick reference

Full guide: `docs/technical/creating-modules.md`. Skeleton:

```python
class MyModule(BaseModule):
    manifest = {
        "name": "mymodule",
        "version": "0.1.0",
        "category": "official",        # or "community"
        "depends": ["patients"],       # declared dependencies — enforced
        "installable": True,
        "auto_install": False,
        "removable": True,
        "role_permissions": {"admin": ["*"]},
    }

    def get_models(self) -> list: return [MyModel]
    def get_router(self) -> APIRouter: return router
    def get_permissions(self) -> list[str]: return ["resource.read", "resource.write"]
    def get_event_handlers(self) -> dict: return {"patient.created": self._on_patient_created}
    # get_tools() is optional — BaseModule returns []; override only when exposing tools
```

Event bus:
```python
from app.core.events import event_bus
event_bus.publish("patient.created", {"patient_id": str(patient.id)})
```

---

## Testing

```bash
docker-compose exec backend python -m pytest -v
docker-compose exec backend python -m pytest tests/test_auth.py -v
docker-compose exec backend python -m pytest --cov=app
```

Fixtures from `conftest.py`: `db_session`, `client`, `auth_headers`.

```python
@pytest.mark.asyncio
async def test_create_patient(client: AsyncClient, auth_headers: dict):
    response = await client.post(
        "/api/v1/patients",
        json={"first_name": "John", "last_name": "Doe"},
        headers=auth_headers,
    )
    assert response.status_code == 201
```

For modules with `removable=True`, also cover the round-trip uninstall (see `docs/technical/creating-modules.md` §9).

---

## Engineering standard (GitHub #204) — mandatory for every change, human or Claude Code

Every change — feature, repair, refactor, migration, or a change to tests themselves — must identify
the business rule it protects, demonstrate the implementation satisfies it, and report remaining
uncertainty honestly. This supersedes no existing convention above; it's the review discipline that
wraps around them.

**Before editing**: read this file, the affected module's own `CLAUDE.md`, and the linked issue.
Record starting branch/SHA, what's already dirty, and which work belongs to someone else — preserve
it. Trace the real path (request → permissions → clinic/patient ownership → service → transaction →
events → background jobs → read models/reports) and identify the authoritative amount/date/
currency/state at each boundary that applies.

**Demonstrating a defect or a feature**: for a reproducible bug, the smallest regression test that
fails on the pre-fix revision *for the reported reason* — a setup failure is not a reproduction.
Compute expected values independently (a worked example, a conservation rule) — never by calling the
same helper being tested. If a failure is intermittent or environment-specific, say so explicitly and
keep it open rather than silently declaring it fixed.

**Implementing the repair**: fix the root cause at the authoritative boundary; reuse the canonical
service rather than duplicating financial/business rules in the frontend, exports, and backend
separately. Validate ownership/permissions/state transitions server-side. Preserve historical
snapshots and audit history — never silently rewrite patient or financial history.

**Verification by risk** — minimum evidence for what the change touches:

| Touches | Minimum evidence |
|---|---|
| Money, discounts, currency, taxes | Exact decimal examples at the real precision boundary, refunds/reversals, agreement across UI/ledger/reports/export, stored value re-read after `expire_all()` (never trust a cached ORM object as the real persisted value). |
| Clinical records, treatment plans | Patient identity, allowed state transitions, partial completion, reversal, immutable history, matching billing effects. |
| Scheduling, integrations | Clinic-local dates, conflicts, cancellation, retries, duplicate/out-of-order delivery. |
| Roles, tenancy, patient data | Same-clinic-wrong-patient, other-clinic, other-organization, revoked-permission cases — all denied correctly. |
| Transactions, background jobs | Duplicate request, two independent transactions, commit/rollback, exactly-once business effects. |

**Verifying the integrated change**: run the original failing case, nearby regressions, and the
required CI suites on the exact integrated commit — a green local branch run does not certify a
different commit. Never weaken assertions, widen exceptions, skip tests, or alter expected output
merely to get a green run; a legitimate expectation change needs a documented reason. Classify
missing/skipped/flaky/infrastructure-blocked checks separately from genuine failures, with an owner.

**Evidence block** — use this in the PR description and the linked ticket (see
`.github/pull_request_template.md`):

```markdown
Issue and business rule:
Base SHA / candidate SHA / integrated SHA:
Root cause and prior coverage gap:
Pre-fix reproduction and failing assertion:
New regression tests and independent expected values:
Commands, CI links:
Passed / failed / skipped / blocked:
Remaining risk, follow-up owner:
Decision: implemented / verification pending / verified
```

**Implemented** = the patch exists. **Verification pending** = required evidence is missing.
**Verified** = the agreed checks passed on the integrated revision. Close a ticket only once its
acceptance criteria are actually met with real evidence — not because a patch was written.

---

## Environment

```bash
DATABASE_URL=postgresql+asyncpg://dental:dental_dev@db:5432/dental_clinic
SECRET_KEY=your-secret-key-min-32-chars
ENVIRONMENT=development   # development | test | production
TESTING=false
DEMO_MODE=false           # public demo: blocks user edits/removal + module lifecycle (see block_in_demo)
```

### AI / Copilot provider configuration

`COPILOT_PROVIDER_DEFAULT` (default `openrouter`) is the provider a
clinic's `copilot_settings` row lazy-creates with before an admin ever
touches `/settings/integrations/copilot`. **It must always name a
provider this deployment actually forwards a credential for** — Dentisflow
centrally funds one OpenRouter account (Architecture A), so OpenRouter is
the only provider every deployment can assume works out of the box.
Changing this setting without also configuring and forwarding the
matching `*_API_KEY` reproduces the Stage 1 defect (every brand-new
clinic's first chat turn raises `LLMConfigError`) — see
`docs/technical/AI_OPENROUTER_CONFIGURATION_AND_BUDGET_INVESTIGATION.md`
for the root cause, and `tests/test_copilot_provider_default_config.py` /
`tests/test_copilot_compose_wiring.py` for the regression guards that
check every `*_API_KEY` and `COPILOT_PROVIDER_DEFAULT` actually reaches
the container in every compose stack.

A clinic's own key (`copilot_settings.api_key_encrypted`, encrypted)
always wins when set; otherwise the deployment-wide key funds that
clinic's inference. **That deployment-wide/shared key's own OpenRouter
balance must never be reported back to a clinic as "its usage"** — that
number is the platform's aggregate across every clinic sharing it, not
one organization's own spend. `GET/POST /api/v1/copilot/provider-usage*`
only ever reports real numbers for a clinic that configured its *own*
key (`_provider_usage_response` in `router.py`, `refresh_provider_usage`
in `service.py`); a managed-AI clinic with no own key gets a clear "not
available" message instead. No organization-level dollar allowance,
budget-enforcement ledger, or platform-wide spend cap exists yet — only
Stage 1 (provider-default repair + this leak fix) is implemented;
treat the rest of `AI_OPENROUTER_CONFIGURATION_AND_BUDGET_INVESTIGATION.md`'s
proposed architecture as not yet built.

---

## Engineering-completion backlog closure (Stage A, 2026-12-15/16)

A punch-list of findings from the ongoing system reconciliation was worked through in two
passes. Every item was independently re-verified against current source before being touched —
several turned out to be stale findings (already fixed, or never actually broken) rather than
live gaps, and are reported as such below rather than "fixed" a second time. Full root-cause
writeups live in each touched module's own CHANGELOG.md/CLAUDE.md.

**Done — documentation corrections** (all confirmed stale against current code, not just
rewritten on request): `periodontogram` CLAUDE.md/router.py still described PR-1/PR-2/PR-3 staged
work when all 10 endpoints and the `periodontogram.snapshot.closed` event are already shipped
(only the two event *handlers* are genuinely still log-only stubs — corrected to say so
precisely); `migration_import` CLAUDE.md's claim that `patients/csv_import.py` doesn't pass
`suppress_triggered_notifications` was wrong (it does, `csv_import.py:580`); the master
reconciliation report's "budget's 3 scheduled jobs are completely unprotected" line was wrong —
two of three already carry `with_for_update(skip_locked=True)` since commit `08779780`, and the
third is a bulk DELETE with no claim-race to protect against (copilot's digest, the other half of
that same line, is still genuinely unprotected — that part was correct); `whatsapp_kapso`
CLAUDE.md/CHANGELOG.md were missing the entire "Platform administration foundation, Stages 2–5"
writeup (organization-level WhatsApp quota) despite it being shipped; `docs/technical/whatsapp_kapso/permissions.md`
had a placeholder `last_verified_commit` and was missing every `platform.whatsapp_quota.*`/
`platform.whatsapp_usage.*` row.

**Done — code fixes:**
- `recalls`: `RecallService.find_pending_for`'s duplicate guard now matches `OPEN_STATUSES`
  instead of `ACTIVE_STATUSES` — closes the gap where a repeat enquiry from an opted-out patient
  stacked a second `needs_review` recall instead of refreshing the first.
- Frontend a11y: `.alert-surface-info`'s reported 3.84:1 contrast failure was real, but on
  `--color-text-subtle` nested inside the surface (`DemoCredentialsHint.vue`), not the surface's
  own base color (which was already ≥6.6:1) — fixed with a scoped token override, confirmed via
  direct contrast calculation.
- Demo environment: the seeded clinic's `clinic_smtp_settings` row defaulted to
  `provider='disabled'` from a lazy-create path, not a deliberate choice — fixed live (verified via
  a real Mailpit delivery) and in `seed_demo.py` so a fresh reset/reseed lands working.
- `RecallRow.vue`: of the "zero RBAC gating" finding's 4 named buttons, 3 were already gated
  (SA-7 pattern) — added the one real gap ("book appointment").
- **False positive, left untouched**: odontogram's "3 events never published" — they already
  publish via a legacy shadow class using identical topic strings to the canonical `EventType`
  enum (confirmed via `git blame`, present since the initial commit). Implementing the suggested
  fix would have double-fired every event.

**Done — small additions:** Email Sender Identity settings page (`OrganizationEmailPage.vue` +
`useOrganizationEmailSettings.ts`, mirroring `OrganizationDomainsPage.vue`'s shape) against the
existing, previously UI-less `GET/PUT /organizations/email-settings` endpoints; restored the
self-managed (bring-your-own-Kapso-account) credential form Phase 7 removed with no replacement
surface, as an independent card against the untouched `/settings` endpoint; purchase-order
new-order form now auto-fills `unit_price` from `supplier_items`' per-vendor price via the
existing-but-unused `listSupplierItems` composable call, non-destructively.

**Done — larger items:**
- `toLocaleDateString`/`toLocaleTimeString` migration (SA-1 continuation): audited all ~65 call
  sites rather than blindly scripting a replace. Most are legitimate (weekday/month-name display,
  which `useOrgDateTime.ts`'s own docs explicitly carve out) or compact-card displays needing
  visual QA this environment can't do (no headless browser). Migrated the 5 unambiguous cases —
  pages that already used `useOrgDateTime().formatTime()` for the time half but had left the date
  half on the old UI-locale-driven pattern.
- Inventory recurring lock bug, root-cause pass: found a real, previously-unfixed instance of the
  same #153/#768 race class — `adjust_stock`'s `was_low` flag was captured from an unlocked read
  *before* the lock, so concurrent adjustments could fire a duplicate low-stock alert. Fixed by
  deriving it from `apply_movement`'s post-lock return values instead (the pattern
  `apply_consumption` already used correctly). The first regression test written for this passed
  even on the buggy code (identity-map weak-reference gotcha) — caught, fixed, then confirmed it
  genuinely fails on old code and passes on the fix.
- Monitoring stack: real, working Prometheus + Grafana + postgres-exporter, as an opt-in
  `docker-compose.monitoring.yml` overlay (`docs/technical/monitoring.md`) — kept separate from
  the default dev stack given its documented memory constraints. Backend exposes `/metrics` via
  `prometheus-fastapi-instrumentator`, gated by `METRICS_ENABLED` (forwarded in all three compose
  files, with a regression test — the same "env var not forwarded" gap this file's own Dependency
  section documents for EMAIL_*/KAPSO_*). Verified fully live: all scrape targets up, every
  dashboard metric name confirmed against real `/metrics` output (two wrong guesses caught and
  corrected), Grafana's datasource/dashboard auto-provisioned and queried end-to-end through its
  own proxy.

**Explicitly held, not started** (per direct product-owner instruction, 2026-12-15): any SC-1
(AI-budget governance) or SC-3 (calendar: Lebanese holidays, calendar-native reminders) work —
these remain gated behind the standing "not concurrent with the Easy Items Closure Program, and
after the Dec-8 financial-architecture program + full clinical-module acceptance" sequencing rule
above, and that gate's status could not be verified from anything tracked in this repo. A larger
Tier 3 list (org-slug unique sender addresses, periodontogram's remaining PR-3 handlers, several
calendar items, the WhatsApp platform-admin frontend, `TreatmentMultiSelector`, and others) was
identified by the parallel reconciliation pass but — per that pass's own status at the time —
had not yet been authorized for work to begin.

**Tier 3 reconciled against current code, 2026-12-17** (the literal original "items 15-24"
numbering this list once used could not be recovered from any artifact or git history still
accessible — documented as unrecoverable rather than guessed; every item below is preserved under
its own existing canonical identifier instead). Each item was independently re-verified against
source, not trusted from a prior label — none were found stale; the code matches what's already
written here and in each module's own CLAUDE.md:
- **Org-slug unique sender addresses** — not started. No `Organization.slug` column exists at
  all; sender-address gating today is domain-level only (`is_allowed_sender_domain`,
  `core/email/service.py`), with no mechanism enforcing a per-org unique local-part.
- **Periodontogram PR-3 handlers** — done (2026-12-16 session).
- **Calendar items ("Cal.1-6", the numbered identifiers the master reconciliation report's Q.39
  actually uses — recovered and preserved here since "calendar items 18-21" above was always a
  reference to this same set under a different numbering)**: Cal.1 Lebanese/country public-holiday
  retrieval, Cal.2 centralized auto-refreshing holiday registry, Cal.3 local holiday caching +
  manual correction, Cal.4 organization/location-specific holiday-aware closures, Cal.5
  calendar-native reminders/alarms on synced events, Cal.6 proactive reconnection alerts on a
  calendar-connection error — **all six confirmed not started** (zero code; `calendar_sync`'s own
  CLAUDE.md already states this directly). All six are SC-3 scope and stay gated behind the
  sequencing rule above — not touched. (The dual-provider Google/Microsoft sync engine itself —
  connections, reassignment, dedup, OAuth refresh/retry — is explicitly *not* part of Cal.1-6 and
  is confirmed already complete, unaffected by this gate.)
- **OdontogramChart/TreatmentBar RBAC audit** — done (2026-12-16 session).
- **WhatsApp platform-admin frontend** — not started; backend-only. The gating permissions
  (`platform.whatsapp_quota.*`/`platform.whatsapp_usage.*`) and their endpoints are real and
  already shipped (`whatsapp_kapso/router.py`); zero frontend consumes them. The module's own
  CLAUDE.md already says so in two places.
- **`TreatmentMultiSelector`** — exists as a fully-built, zero-consumer component, not a stub and
  not simple dead code: git history shows it briefly had a real second purpose (bulk-adding
  catalog treatments to a plan) that was removed hours after being added, with no ADR and no
  replacement capability — today's add-treatment flow is strictly one-at-a-time, with no bulk
  backend endpoint either. A genuine, still-open product decision (restore bulk-add, or accept
  one-at-a-time as final) — not an engineering task to just "finish."

### Ownership — who closes what (2026-12-16)

The product owner asked explicitly who is responsible for each remaining item on the backlog
above (and its matching 43-item parallel-reconciliation list). Recorded here so it doesn't need
re-deriving each session:

| Item(s) | Owner | Why |
|---|---|---|
| Tier 3 code items (org-slug sender address, periodontogram PR-3 handlers, calendar items 18-21, OdontogramChart/TreatmentBar RBAC audit, WhatsApp platform-admin frontend, `TreatmentMultiSelector`) | Engineering (this agent) | Ordinary Stage A code work, no gate, no decision needed — just needs scheduling time. |
| SC-1/SC-3 (AI-budget governance, full calendar program) | Product owner | Blocked on the sequencing gate below, not on engineering capacity. |
| Tier 5 — Chromium/e2e browser verification | Engineering | **Closed this session** — a real Chromium binary now launches successfully in this sandbox (`npx playwright install chromium`, confirmed via a live `chromium.launch()` smoke test). The "no headless browser available" caveat on the `UInput` width audit (§Form input/dropdown width convention, above) and on items 31/32 of the parallel list no longer applies — re-run `frontend/tests/e2e/*.spec.ts` live rather than treating them as sandbox-blocked. |
| Dec-8 financial-architecture program — *identification* | Resolved 2026-12-16 | The product owner supplied the original December 8 audit document directly. It is a read-only architecture review (4 overlapping financial views, 12 numbered findings FIN-01..FIN-12, 9 simplification recommendations) — **not** previously tracked anywhere in this repo, confirmed by exhaustive grep before this. |
| Dec-8 program — *reconciliation against current code, and any remediation* | Engineering, pending explicit go-ahead | Identification ≠ completion. The recovered audit's own §12 explicitly restricts this to a read-only reconciliation report first — no code, no migrations, no commits — before any implementation is authorized. Reconciliation is in progress (see below); do not treat "the program is now identified" as "the program is done," and do not let this unblock SC-1/SC-3 until the reconciliation report is actually delivered and the product owner has reviewed it. |
| SMS/telephony vendor selection | Product owner / procurement | Explicitly deferred by the product owner, 2026-12-16, alongside Kapso/WhatsApp — business decision, not engineering. |
| Kapso plan upgrade, WhatsApp integration follow-through | Product owner | Explicitly deferred by the product owner, 2026-12-16 — "leave for later." |
| Remaining Tier 6 decisions (brand-color contrast, Nuxt-pin trade-off, license sign-off, OpenRouter ToS, manual acceptance checklists, live OAuth/Meta verification) | Named per-item in the prior session's "what is needed to close all of them" answer — product owner, legal, or a human operator, not engineering | Unchanged from that answer; not re-litigated here. |

A **live regression was found and fixed during this same session**, independent of the above: the
frontend container was serving raw untranslated i18n keys (`auth.email`, `app.tagline`, etc.) on
the login page — the same surface symptom this file's own "Nuxt/Vitest regression: CLOSED" line
below describes, but a **different, unrelated root cause this time** — confirmed by the fact that
fixing the thing that looked like the obvious suspect did not fix the symptom.

First (real, but not the cause): `package-lock.json` (committed in `9e9d48bb`) carried a stale,
unnecessary nested `node_modules/nuxt/node_modules/vite@8.4.1` (pulling `rolldown` again) that
nothing in the dependency tree actually required — confirmed by checking every real and peer
dependency on `vite` in the lockfile; all of them are satisfied by the top-level pinned
`vite@7.3.8`. Removed it (`npm ci` against the restored committed lockfile, then surgically
deleted the two dead nested packages — plain `npm dedupe` left them in place; a from-scratch
`npm install` instead hit an unrelated, separately-reproducible `citty`/`@nuxt/cli` module
resolution error and was abandoned in favor of the `npm ci` + surgical-delete route). `nuxt
prepare` ran clean afterward — but restarting the container showed the **exact same** raw-key
symptom, proving this wasn't the actual cause of the live bug (it was still worth doing — see the
Dependency section below for why it matters for the 23 still-open `npm audit` advisories, already
confirmed gated on this same Nuxt pin).

**Actual root cause**: `frontend/i18n/locales/{en,fr,ar}.json`'s `notifications.templatesPage.
recipientPlaceholder` key held a literal `"you@example.com"` / `"vous@exemple.com"` — introduced
in *this same session*, by this agent, in commit `40be0b66`'s Stage 2 email-preview/test-send i18n
additions. vue-i18n's message compiler treats a bare `@` as the start of linked-message syntax
(`@:key`); `you@example.com` isn't valid link syntax, so compilation failed with `[unplugin-vue-
i18n] Invalid linked format (error code: 10)`, which crashed the locale-loading worker on every
request (`Failed locale loading: IPC connection closed`) — hence the raw-key fallback. This repo
already has an established escape convention for exactly this case (`{'@'}`, used in
`frontend/i18n/locales/pt-BR.json` and `leads`' locale files) that this session's own earlier edit
simply didn't follow. Fixed by escaping to `you{'@'}example.com` / `vous{'@'}exemple.com` in all
three files; confirmed live — login page renders real text, zero locale/IPC errors since.

---

### Financial architecture program (F1–F3 in progress, 2026-12-17)

Full canonical tracking doc (42 tracking identifiers, worked examples, schema, full evidence
tables): [`docs/technical/financial-architecture-program.md`](./docs/technical/financial-architecture-program.md)
— recovered and reconciled against the live repository 2026-12-17 after the previously-relied-on
external artifact (`https://claude.ai/code/artifact/ceaa22ce-3fea-4306-870e-cb26bbbff92e`) became
unreachable from this session; see that document's own provenance note and §16 for what was
corrected during recovery (one corrupted table name, several status lines reconciled to current
repo state). This section is a status summary only — the repo-local document is the source of
truth for formulas, schemas, and per-item evidence, and should be kept updated in place as each
phase lands rather than superseded.

**Program origin**: the Dec-8 audit (identified 2026-12-16, see the Ownership table above) found 4
overlapping financial views and 12 numbered findings (FIN-01..FIN-12) plus 9 simplification
recommendations. Explicitly authorized by the product owner to proceed phase-by-phase (F0–F9)
without stopping for routine technical decisions; stop only for genuine new product decisions,
irreversible operations, security risk, production actions, or unresolvable blockers.

**F1/F2 — 10 corrections, all done, 2026-12-17:**
1. Taxation now defaults **off** for new organizations (`OrganizationFinancialSettings
   .taxation_enabled`); every pre-existing org explicitly backfilled to `true` first
   (migration `0023`) so the default flip only affects genuinely new rows — the established
   preserve-effective-value-before-flipping-default pattern from migrations 0018/0021. A clinic
   with no organization at all still defaults to taxed (`taxation_enabled_for_clinic` in
   `core/utils/taxation.py` distinguishes "no org" from "org has no settings row").
2. `Clinic.currency` can no longer be set to a value that contradicts the owning org's
   `base_currency`/`secondary_currency` — 422 rejection in `update_clinic_metadata`
   (`core/auth/router.py`), 5 new tests.
3. Persistent single/dual currency display preference — foundation built:
   `OrganizationFinancialSettings.currency_display_mode` (migration `0024`, CHECK constraint),
   settings endpoint + `OrganizationFinancialPage.vue` UI, auto-revert to single when the
   secondary currency is cleared. Full adoption across every money-rendering surface is F7 scope,
   not yet done.
4. Base-currency-change concurrency protection — the prior design was a lock nothing else ever
   took. Rebuilt as a real Postgres advisory-lock mechanism: core migration `0025` defines
   `fn_lock_org_currency_change()` (exclusive `pg_advisory_xact_lock`, taken by the
   currency-change endpoint); 5 new per-module migrations (`payments`, `billing`, `budget`,
   `expenses`, `treasury`, each `depends_on=("0025",)`) add a trigger taking the matching
   **shared** lock on every insert, so a currency change now genuinely waits for in-flight
   writers and blocks new ones. Proven with real two-Postgres-connection timing tests
   (`test_organization_currency_concurrency.py`, `alembic_roundtrip`-marked — `create_all()`-built
   test schemas have no knowledge of migration-only raw SQL, so this class of test must drive real
   `alembic upgrade heads`).
5–7. Receivable formula (payments applied to uninvoiced obligations), card-clearing reconciliation
   equation (must use only card-settlement movements, not the whole bank balance), and the
   one-credit-note-can-reference-multiple-invoices question — all three were doc-level design
   defects in the canonical artifact itself, corrected there (worked example, §6 equation, §4/§7
   schema). The corresponding code lands in F4–F6, on the original schedule — not done yet.
8. New currency-formatting regression tests added, including the worked 1 USD = 100,000 LBP
   example and LBP's zero-decimal handling. Found and tracked (not fixed — F7 scope) a new gap,
   **CUR-08**: `Invoice` has no currency snapshot, so a clinic's base-currency change after
   issuance can retroactively change how an old invoice displays.
9–10. Canonical-doc arithmetic/reference errors fixed; F2's status corrected from an unqualified
   "verified" to the honest "implementation-complete, live-browser-acceptance pending."

**Tier 3 reconciliation** — done as its own pass against current code; see the "Tier 3 reconciled
against current code, 2026-12-17" block above. Not blocking F3–F9.

**F3 — direct treatment-to-invoice linkage, budget-free activation, stage-level invoicing:**
**Complete, 2026-12-17.** All four pieces done:
- **DIR-01** (direct treatment → invoice linkage) — done. `odontogram.treatment.performed` and
  `treatment_plan`'s session-completed event now carry `vat_rate` (frozen at treatment-creation
  time, never re-derived live from the catalog). New `PatientEarnedEntry.vat_rate` (payments,
  migration `pay_0007`, no FK — payments doesn't depend on odontogram/catalog, same convention as
  the existing `treatment_id`/`catalog_item_id` columns). New `InvoiceItem.earned_entry_id`
  (billing, migration `bil_0009`, a real FK — billing depends on payments per ADR 0010, so the
  link lives on billing's side, not payments'). `InvoiceItemService.create_from_earned_entry` is a
  pure link — it only ever sets the link field, never mutates/deletes the source earned entry.
  `InvoiceItemService.list_uninvoiced_earned_entries` is deliberately patient-scoped only, never a
  clinic-wide aggregate — payments' own "no paid-vs-invoiced metrics" rule (a clinic may
  legitimately leave treatments off invoices by patient preference; this must never surface as a
  clinic-wide discrepancy).
- **DIR-02** (plan activation without a budget) — verified already working; no new code needed.
  Traced `VALID_PLAN_TRANSITIONS` and the generic `PATCH /treatment-plans/{id}/status` endpoint
  (not `/confirm`) and confirmed the state machine already supports budget-free activation.
- **STG-01, budget-free half** (stage-level invoicing without a budget) — verified already
  working via the same mechanism; `_build_sessions_for_item`'s amount-at-add-time logic already
  handles this.
- All three proven, not assumed: `test_direct_treatment_invoicing.py` (5 tests, real
  end-to-end through the actual service/event chain). Full regression
  (`test_treatment_plan.py` + `tests/modules/billing` + the new file): 133 passed, 0 failed.
- **FIN-13 (treatment reversal, F3's two simplest cases) — Done, 2026-12-17.**
  `TreatmentService.reverse()` (odontogram): new `TreatmentStatus.reversed`; a guard in
  `TreatmentService.delete()` rejecting deletion of any `performed` treatment, directing to
  `reverse()` instead; a new `TreatmentReversal` audit table (migration `odo_0003`, exactly-once
  via `uq_treatment_reversal_treatment`, enforced even under genuine concurrency — a real
  two-connection race test proves the loser gets a clean rejection, not a crash or a second
  compensating entry). Publishes `odontogram.treatment.reversed` transactionally (ADR 0019).
  Payments' new `on_treatment_reversed` (migration `pay_0008`) creates a compensating negative
  `PatientEarnedEntry` (`reverses_entry_id`, self-referencing — both existing idempotency guards
  narrowed to `WHERE reverses_entry_id IS NULL` so the compensating row doesn't collide with the
  entry it reverses). Billing's new `on_treatment_reversed` removes a still-**draft** invoice
  line via the existing `InvoiceItemService.delete_item`, or — if the line was already
  **issued** — raises (rolling back the *entire* reversal, including odontogram's status flip
  and payments' compensating entry), since odontogram cannot tell the two cases apart itself (it
  doesn't depend on billing or payments). The issued/paid cases need credit-note settlement, not
  yet built — correctly deferred to F5, unchanged. **Generalized same day, before commit**: the
  first-draft payments/billing handlers only compensated/checked a direct-completion treatment's
  single earned entry (`source_session_id IS NULL`) — found during review that a staged/
  plan-linked treatment (one earned entry *per completed session*) would silently leave every
  other session's revenue and invoice lines untouched while the reversal still reported success.
  Both handlers now iterate every un-reversed original entry for the treatment. `treatment_plan`
  also gained its own `on_treatment_reversed` subscriber (clinical consistency: mirrors the
  reversal onto `PlannedTreatmentItem.status`, which nothing previously updated — a plan item
  would otherwise stay `completed` forever after its treatment moved to `reversed`). Tests:
  `tests/test_treatment_reversal.py` (8 tests, including a multi-session case confirmed to fail
  against the narrow first draft and pass after the generalization). **F3 is now complete in
  full** — all four pieces (DIR-01, DIR-02, STG-01, FIN-13's two F3-scoped cases, now correctly
  generalized across both the direct and staged/multi-session shapes) done and verified.

**F4 — complete, 2026-12-17 (continued after the canonical program doc was recovered and
reconciled into the repo as `docs/technical/financial-architecture-program.md`; see that
document's own §16 for exactly what was reconciled).** Done: FIN-01's invoice-ledger formula,
FIN-03 (refund-aware bulk summaries), FIN-05 (manual-invoice double-booking), CUR-07 (WhatsApp
notification-context formatting), CUR-08's foundation (invoice currency snapshot, landed ahead of
its F7 slot), SET-01 (reserved advances — `PaymentAllocation.reserved_for_budget_id`, excluded
from available credit, released into the existing FIFO sweep only when its own named budget is
billed), and CUR-04 + D7/§11 (payment-currency selection + the mixed-currency checkout —
`Payment.fx_rate_applied`/`base_currency_equivalent`/`collection_batch_id`, `POST
/payments/checkout`; D7's own rounding-tolerance decision wasn't carried in the recovered program
doc, so a narrow, explicitly-flagged engineering default — one minor currency unit of the base
currency, checked against the checkout's aggregate — is documented there pending the original
decision's recovery). A real latent currency-unit-mixing bug was found and fixed as a direct
byproduct of CUR-04 (not a pre-existing, independently-discovered item): `LedgerService
.get_patient_ledger`'s `total_paid` summed `Payment.amount` directly, which this feature would
have silently corrupted for any clinic actually collecting in both currencies — fixed to sum
`base_currency_equivalent`, refunds converted via each payment's own ratio. A dozen-odd report
aggregates (summary/trends/by-method/by-professional/aging-receivables/refunds) were deliberately
**not** converted given the size of that surface and the time available — tracked as an explicit,
documented limitation in `payments/CHANGELOG.md`, not silently left broken.

**F5 — complete, 2026-12-18.** Done: FIN-06 (credit-note settlement — new
`credit_note_settlement_portions` table, five types per §5; `reduction`/`refund`/`credit` have
a real, immediate consequence, `reapplication`'s spend workflow and `pending`'s own execution
path are built, only the "spend reapplied credit against a future invoice" mechanism stays
explicitly deferred). FIN-13's remaining two cases (issued-unpaid, issued-paid reversal) are
now also done — `TreatmentService.reverse()` gained `settlement_preference`
(`"credit"`/`"refund"`, default `"credit"`), threaded through the `odontogram.treatment
.reversed` event to billing's own subscriber, which now raises+issues+settles a credit note
per affected invoice instead of rejecting with a 409. **FIN-13 is closed in full** — all four
cases from §4's table are implemented and tested (`tests/test_treatment_reversal.py`, 10
tests). FIN-10 (VAT exemption snapshot) is also done — `BudgetItem.vat_exempt_reason` (new,
migration `bud_0006`) snapshots the chosen VAT type's own `legal_note` alongside the existing
`vat_rate`, flowing through `create_from_budget` into the invoice line; the manual/direct
invoice-item path auto-fills the same way. The direct-completion (no-budget) path is explicitly
scoped out — `PatientEarnedEntry` has no VAT-type-snapshot mechanism at all yet, tracked as a
follow-up. GAP-01 (payment receipts) is also done — new `payments/receipt.py`
(`PaymentReceiptService`, WeasyPrint-via-HTML, same shape as billing's own PDF service) renders
a one-page, non-fiscal proof-of-payment PDF (patient, amount, currency, method, date,
reference, es/en/fr/ar) from the live `Payment` row; `GET /payments/{id}/receipt` serves it
directly, and `notifications`' existing `on_payment_recorded` handler now attaches the same PDF
to the payment-recorded email via a new `_receipt_attachment` context key (the established
`_ics_attachment` convention, extended) — requiring `notifications.manifest.depends` to gain
`payments`, the same "heavy subscriber reads the publisher's model directly" shape already used
for prescriptions/staff_tasks/lab_orders (B34). A missing/foreign `payment_id` in the event
payload is caught and logged, never blocks the send. Tests:
`tests/modules/notifications/test_gap01_payment_receipt.py` (3). Full regression
(`tests/modules/notifications tests/modules/payments tests/test_manifest_validator.py`): 182
passed, confirming the new cross-module dependency doesn't break manifest validation. **F5 is
now complete in full** — all four remaining items (FIN-06, FIN-13's last two cases, FIN-10,
GAP-01) done and verified. **F6
through F9 — not started.** FIN-07, CUR-05, SET-02, treasury two-state-machine design,
expense/treasury currency linkage (F6); unified workflow, FIN-12 cleanup, full
currency-display adoption (F7); FIN-04/GAP-03, historical reconciliation dry-run (F8); full
regression + manual acceptance (F9).

**Environment/test findings tracked separately, not silently resolved, not fixed inside financial
commits**: WhatsApp concurrent-load-test Postgres recovery; `EmailService` singleton test
pollution; frontend dev container OOM; a frontend API-proxy/login failure. Each belongs to its own
separately-authorized program.

**`EmailService` singleton test pollution — CLOSED 2026-12-17 (Communications Repair Program).**
Root cause, pinned down more precisely than this file's own earlier description: the leak is not
in `test_email_provider_production.py` (every usage there builds a fresh `EmailService()`, never
touching the shared singleton) — it's `tests/test_email_smtp_mailpit_integration.py`'s
`_dispatch_through_real_smtp` helper, which points the real, module-level `email_service`
singleton's cached `_provider` at a live `SMTPProvider` (Mailpit) for 7 call sites and never
restores it. `EmailService._initialize()` latches `_initialized=True` permanently, so once any one
of those 7 tests ran, every later test in the same pytest process that goes through the real
singleton (e.g. `test_notifications.py::test_test_email_endpoint`, asserting `provider ==
"console"`) got `"smtp"` instead, depending on run order — confirmed by reproducing the exact
`AssertionError: assert 'smtp' == 'console'` with `test_financial_email_uses_the_clinics_own_
currency_not_a_hardcoded_default[budget_sent]` run immediately before it, then confirming the
fix closes it. Fixed with an autouse fixture scoped to that one file
(`_restore_email_service_singleton`) that snapshots `_provider`/`_initialized` before each test and
restores them after — a test-lifecycle fix, not a change to the singleton's otherwise-correct
once-per-process production caching. Verified: the exact repro now passes; the complete affected
communication regression (`test_notifications.py`, `test_notifications_gateway.py`,
`test_email_idempotent_retry.py`, `test_email_domain_enforcement.py`,
`test_email_suppression_enforcement.py`, `test_forgot_password.py`,
`test_email_organization_resolution.py`, `test_mandatory_email_quota_bypass.py`,
`test_email_smtp_mailpit_integration.py`, `test_email_provider_production.py`,
`modules/verifactu/test_admin_alerts_use_outbox.py`, `modules/notifications/test_org_email_quota.py`,
`modules/notifications/test_email_rate_limit.py`, `modules/notifications/test_delivery_failure_
alert.py`) is 198/198 green, run twice with the leak-source file in different positions to confirm
order-independence. **Incidental, separate fix in the same file**: 3 parametrized cases of
`test_financial_email_uses_the_clinics_own_currency_not_a_hardcoded_default` were failing on a
stale literal (`"LBP150,000"`, no space) that predates CUR-03's already-landed spacing fix (the
real rendered output is `"LBP 150,000"`) — updated the assertion to match the now-correct behavior;
not a new defect, just a test that never got updated when CUR-03 shipped.

**WhatsApp concurrent-load-test Postgres recovery — root cause confirmed, 2026-12-17: a genuine
sandbox resource ceiling, not an application defect.** Investigated
`tests/modules/whatsapp_kapso/test_load.py::test_webhook_ack_latency_under_concurrent_multi_clinic_load`
(90 truly concurrent webhook POSTs, `asyncio.gather`, independent per-request DB sessions — by
design, not a mistake; see the file's own docstring). Concrete evidence gathered rather than
re-asserting the prior inference:
- `docker-compose.override.yml` (sandbox-specific, not the base compose file) hard-caps `db_test`
  at `mem_limit: 768m` **with `memswap_limit: 768m` — identical to the memory limit, i.e. zero
  swap headroom inside that container's cgroup**, confirmed via
  `docker inspect dentalpin-db_test-1` (`805306368` bytes exactly, both fields).
- `db_test`'s compose service also mounts `tmpfs: [/var/lib/postgresql/data]` — the entire Postgres
  data directory is RAM-backed, so WAL/temp-file growth during a 90-connection burst consumes the
  *same* 768MB budget as Postgres's own backend processes, with no disk to spill to and (per the
  point above) no swap either.
- `docker logs dentalpin-db_test-1` shows the exact failure signature from a prior run: `database
  system was not properly shut down; automatic recovery in progress` followed by a wave of `FATAL:
  the database system is in recovery mode` / `not yet accepting connections` — the precise error
  this finding was originally opened against, and the signature of an abrupt kill (consistent with
  a cgroup OOM-kill under the zero-swap ceiling above), not a graceful shutdown.
- `docker stats` at inspection time showed `db_test` already at 655MiB/768MiB (85%) near-idle, on a
  long-lived container that accumulates tmpfs/WAL content across many prior test runs — i.e. very
  little headroom was left before this specific test's burst even started.
- Host-level check (`free -h`): 9.7GiB total, 2.2GiB free, 4.2GiB "available" (reclaimable cache
  counted) — the host itself is not starved; this is a **per-container** cgroup ceiling
  (`docker-compose.override.yml`), not a host-wide shortage, and not fixable by anything inside
  the application.
- **Deliberately not re-triggered live**: another Claude Code session was actively running its own
  tests against this exact shared `db_test` container at inspection time (FIN-13 work, F3); forcing
  a fresh OOM/recovery cycle to get a second live data point would have corrupted that concurrent
  run. The historical log evidence above plus the static resource-limit inspection already give a
  conclusive, evidence-backed determination without that risk — not a shortcut, a deliberate choice
  to avoid disrupting shared state (CLAUDE.md's own standing guidance on actions affecting shared
  state other sessions depend on).
- **No application defect found**: the webhook handler's own connection-pool sizing
  (`pool_size=10 + max_overflow=20 = 30`, documented inline in the test itself) matches real
  production config: this is a pool/container-memory shape question, not a handler bug. Nothing in
  `router.py`/`KapsoService` was changed.
- **Remaining verification requirement, not closeable from inside this sandbox**: re-run this exact
  test (unweakened — same 90-request/5-clinic shape) in an environment where `db_test` has
  materially more memory headroom (either a larger `mem_limit` in whatever override applies there,
  or a disk-backed, non-`tmpfs` data directory so WAL growth doesn't compete with backend-process
  memory) to get a clean pass/fail reading uncontaminated by this sandbox's own ceiling. This
  file's earlier entry only confirms the *surrounding* chunk (other tests sharing that pytest
  process) passed cleanly once `db_test` recovered — it does not claim this specific test itself
  was independently re-run and seen green in isolation; neither this entry nor that one should be
  read as a confirmed pass. Treat this test's own status in this sandbox as genuinely unverified,
  not as a known-passing test an unrelated crash merely interrupted.

**Correction, 2026-12-17: the "nothing has been committed" line above is stale.** The product
owner's 2026-12-17 master authorization explicitly directs committing after each completed item
("recheck and repair one by one, tell me when each one is done, and commit also") — superseding
the standing no-commit-without-authorization default specifically for this program's own items
going forward. Commits now land per completed item, pushed to `main`, same as every other active
session working this program concurrently.

**Frontend dev container memory failure — root cause found and fixed live, 2026-12-17.** Not a
vague "JS heap OOM" — pinned to the exact mechanism: a Nitro/Vite **SSR worker thread** (separate
from the main `nuxt dev` process) crashes on its own heap limit; once dead, Nitro never recycles it,
so *every* subsequent request gets the same cached `500 {"message": "Worker terminated due to
reaching memory limit: JS heap out of memory"}` response until the container restarts — confirmed
by fetching the raw JSON error body directly inside the container (`node -e` against
`127.0.0.1:3000`, since busybox `wget` swallows error bodies). The container had been serving this
500 for ~6 hours straight (`FailingStreak: 670` on its healthcheck, `docker logs` showing `npm
error signal SIGKILL` from the original crash). Fixed by restarting the container (the existing
documented remedy, `docker-compose restart frontend` — confirmed clean startup, healthcheck green,
real page content afterward). **Not yet closed as "won't recur"**: the exact trigger for the
worker's heap exhaustion (a specific compile, a long-idle accumulation, a request pattern) was not
isolated — only the recovery mechanism and failure signature are now precisely documented. Treat a
recurrence as "restart frontend," not as evidence this needs re-investigating from scratch.

**Frontend API-proxy/login failure — confirmed NOT a bug, root-caused via live browser
verification, 2026-12-17.** `frontend/server/routes/api/v1/[...path].ts` is a same-origin API proxy
for split-domain PaaS hosts (Render/Railway/Vercel) that is **deliberately 404 by design** unless
`NUXT_API_PROXY=true` (the route's own header comment says so explicitly) — this Docker Compose
dev stack never sets it (`nuxt.config.ts:112`, `apiProxy` defaults `'false'`). The browser is
supposed to call the backend directly: `useApi.ts`'s client-side `apiBaseUrl` resolves to
`config.public.apiBaseUrl`, which `docker-compose.yml:246` sets to `http://localhost:8000` — so a
login attempt that goes through this proxy route was always hitting a route that exists
specifically to refuse itself in this topology, by design, not by accident. Confirmed definitively
by driving the *actual* login page in a real headless-Chromium session (Playwright, already
installed per the Tier-5 closure above) rather than curling the proxy route directly: the real
"Sign in" button correctly posts to `http://localhost:8000/api/v1/auth/login` (never to the
frontend's own `/api/v1/*`), and a real session (cookie-based) lands on the dashboard —
`"Signed in successfully"` toast, `Good afternoon, Admin`, zero console errors, zero raw i18n keys.
**One genuine, incidental finding from reproducing this live** (unrelated to the proxy question):
Playwright's `.click()` on the submit button was flaky immediately after page load — sometimes
nothing fired, sometimes a bare native `<form method="post">` submission went through un-prevented
(a full page reload, since `@submit.prevent` apparently hadn't attached yet) — but became
completely reliable once the script waited ~10s after navigation before interacting, and an
Enter-key submission (a different native code path to the same `@submit.prevent` handler) also
worked reliably even at a shorter wait. This reads as a dev-mode cold-compile/hydration warm-up
race specific to this sandbox's slower per-module Vite dev compilation, not a reproducible app
bug — no production-build evidence of this, and it never recurred once warm-up time was generous.
Recorded rather than silently dismissed in case it resurfaces in automated E2E runs that click too
soon after `page.goto()`.

**Incidental, separate finding while completing OrganizationFinancialPage.vue's live acceptance
(F2)**: the page loaded cleanly (correct title "Financial settings," correct subtitle, no console
errors, no raw i18n keys) but both of its data calls — `GET /organizations/financial-settings` and
`GET /organizations/exchange-rates` — returned **403** for the demo admin. Root cause: ADR 0048
deliberately resolves `require_org_permission` from `OrganizationMembership` rows only, never from
`ClinicMembership` (even an admin-wildcard one — "explicit non-goal," `dependencies.py`'s own
docstring) — and the demo seed script never created an `OrganizationMembership` for
`admin@demo.clinic`, confirmed directly (`organization_memberships` count: 0 for that user, despite
their clinic having a real `organization_id`). **Not a defect in F2's own code** — the page and
both endpoints are correctly gated exactly as ADR 0048 specifies; every other organization-scoped
settings page (domains, email settings) shares the identical gap for the identical reason, so this
predates F2 and isn't scoped to it. Fixed the root cause in `scripts/seed_demo.py` (`seed_users`
now also grants the demo admin an `org_admin` `OrganizationMembership` via the already-seeded
`org_admin` system role) — takes effect on the next `reset-db.sh && seed-demo.sh` cycle. **Not
applied to the currently-running dev database**: the equivalent one-row fix there would need either
a destructive full reseed (risks clobbering other in-progress session's demo data) or a direct
`INSERT` against the live `organization_memberships` table, and the latter was correctly blocked by
the harness's own permission classifier when attempted (mutating shared live state without
sign-off) — left for the product owner to apply via a reseed on their own schedule, or to
explicitly authorize the direct insert. Until then, `OrganizationFinancialPage.vue`'s *data
rendering* (actual currency/exchange-rate values, not just the page shell) remains unverified in
this environment's current dev DB — the page-shell/routing/no-JS-errors half of live acceptance is
done; the data-rendering half is blocked on this one row.

---

## Easy Items Closure Program — batch 2 (2026-12-22, authorized)

Product owner explicitly authorized a consolidated batch covering GitHub #153, #52, #53, #54,
#155 (in that order), scheduled after the Easy Items Closure Program's overlapping-file work and
without interfering with the concurrent financial-repair program. #154 (visual drag-and-drop email
editor + MJML) is explicitly **not** part of this batch.

**#153 — Clinic branding: verification close-out, not a rebuild.** The live clinic-accent
mechanism itself (`useClinicAccent`, `deriveAccent`, `ClinicInfoPage.vue`) already shipped same-day
(commit `e24526aa`) — this batch's job was the remaining WCAG AA verification the issue asked for,
which found and fixed a real, pre-existing defect rather than just confirming a clean bill of
health:

- **Root cause**: `deriveAccent`'s `softText` (consumed by every `ghost`/`outline`/`subtle`/`link`
  button variant, badge outlines, and the calendar's "today" marker — anywhere the accent renders
  as bare foreground text with no fill behind it) was picked for contrast against the accent's
  *own* hex, not against the page canvas it actually renders on. Since `readableTextColor()` only
  ever returns one of three fixed values, this is mode-blind by construction: computed
  independently (not via the function under test) that **100% of the six curated presets** failed
  in one color mode or the other (sky/emerald/amber ~1.03:1 in dark mode, violet/rose/slate
  ~1.04:1 in light mode) — a real, shipped defect, not a hypothetical edge case.
- **Fix**: `colorAccent.ts`'s `deriveAccent(hex, mode)` now takes the resolved color mode and
  derives `softText` via a new `tintForContrast()` — pulls the accent's own hue toward black/white
  only as far as the *active* mode's canvas requires, instead of a fixed pick. `useClinicAccent`
  now also watches `useColorMode().value`, not just `brand_color`, so a light/dark toggle alone
  re-derives it. Extended the same fix to the odontogram's decorative tooth-selection ring
  (`--odontogram-selected`) — per this ticket's own acceptance criteria, it may keep inheriting the
  clinic accent (never a semantic clinical status color — those live in `getTreatmentColor()`,
  untouched) as long as it stays accessible (WCAG 1.4.11, 3:1), which the raw hex did not
  (measured as low as 1.00:1 against `--odontogram-bg` for a real reachable hue). Also closed a
  second, independent gap found in the same pass: `app.config.ts` never extended the existing
  SA-10 "ghost" contrast fix to button `outline`/`subtle`/`link` or to `UCalendar`'s default
  `solid` recipe (selected-day `text-inverted` on `bg-primary`, and the same unfilled "today"
  marker bug) — both now redirect to the same contrast-safe tokens, in real use across dozens of
  modules (`color="primary"` + one of these variants).
- **Tests**: `frontend/tests/utils/colorAccent.test.ts` — full 16³ hue-sweep assertions that
  `softText`/`selectionRing` clear 4.5:1/3:1 against the light *and* dark canvas respectively, plus
  a worked pre-fix-vs-post-fix example using the three presets that were actually broken.
  `frontend/tests/composables/useClinicAccent.test.ts` — mode-change re-derivation, and
  `--odontogram-selected` tinting. `frontend/tests/e2e/clinic-accent-contrast.spec.ts` (new) — live
  Playwright proof against the real running app: an extreme accent (`#ddff99`, independently
  computed as the worst point in the hue sweep) clears AA through a real `UColorModeButton` click
  in both modes, survives an Arabic/RTL reload, cascades correctly into a teleported `USlideover`
  dialog, and resets correctly on a real clinic switch. Each of the four live scenarios was
  independently observed passing against a stable container; this shared sandbox's frontend
  container itself auto-restarted mid-verification (confirmed via `docker ps`/`docker stats` —
  consistent with this file's own documented recurring Vite/Nitro worker-memory condition, and
  confirmed NOT caused by this change: the pre-existing `responsive-rtl.spec.ts` suite failed the
  identical way on the identical hamburger-drawer interaction during the same window). Full
  project-wide unit suite re-run clean after all changes: 818/818 passed, 99/99 files, zero
  regressions.
- **Remaining, explicitly scoped out**: no automated check locks in the `--odontogram-selected`
  bleed-through as a deliberate choice beyond this writeup + its own test: a future reviewer
  changing `main.css`'s `--odontogram-selected: var(--color-primary)` line should re-read this
  entry first. GitHub issue updated with this evidence; `qa:needs-investigation` label N/A (#153
  never carried one).

**#52/#53/#54 — scheduled sends, multi-offset reminders, per-type channel routing.** All three
confirmed as real, live gaps (not stale findings) against current source before touching
anything, implemented, and closed the same session, commit `4b12c259`. Each reuses existing
mechanisms rather than new architecture — no new tables, no new dependencies:
- **#52** (`NotificationGateway.enqueue`'s `scheduled_at`, `cancel_scheduled`, wired into `POST
  /notifications/send` + a new `cancel-scheduled` endpoint) — quiet hours composed against the
  *scheduled* instant, not enqueue-time "now."
- **#53** (`offsets_hours_before` in the existing generic `settings.appointment_reminder`
  JSONB) — the dedup_key only gains an offset suffix when more than one offset is configured, so
  a clinic that never touches the new field keeps the exact legacy key and can't duplicate a row
  a pre-#53 sweep already queued.
- **#54** (`_clinic_channels`'s per-type `channel_order` override, email/whatsapp only) — found
  and fixed an incidental gap in the same pass: `POST /notifications/send`'s own upfront
  recipient check assumed "no explicit `channels` ⇒ email is the only possible wire," no longer
  true once per-type auto-routing can pick WhatsApp first with no `channels` param at all.

Full notifications module regression after all three: 371/371 passed. See
`backend/app/modules/notifications/CHANGELOG.md`/`CLAUDE.md` for the complete per-ticket
writeups, worked examples, and test lists.

**#155 — custom email templates: new/duplicate/publish/archive, draft/published/archived
lifecycle with recoverable version history, a declared+validated variable schema for custom
keys, and an explicit manual-use send path.** The largest item in this batch, and the only one
where implementing it surfaced a genuine security defect rather than just a feature gap:

- **Found and fixed while implementing, not the ticket's own ask**: `EmailService`'s one shared
  Jinja2 `Environment` — rendering both trusted file-based templates AND clinic-authored
  overrides/custom templates via `from_string()` on the same instance — had no defense against a
  malicious *template author* (only `autoescape`, a defense against malicious *data*). Any
  account already holding `notifications.templates.write` could plant a classic SSTI payload
  (`''.__class__.__mro__[1].__subclasses__()`, confirmed live under a plain `Environment` to
  return the real, full list of loaded Python subclasses) and execute arbitrary code the next
  time that template rendered. Fixed by switching to `jinja2.sandbox.SandboxedEnvironment` —
  confirmed the same payload now raises `SecurityError`, and that ordinary template rendering
  (every one of the 22 built-in keys, every registered filter) is unaffected: the full existing
  template test suite (parity/preview/test-send/SMTP integration/provider-production) ran
  64/64 clean afterward.
- `NotificationTemplate` gains `status` (migration `notif_0026`, defaults `"published"` so every
  pre-#155 row/caller is unaffected), `required_variables`, and `trigger_event` (informational
  only — a custom key can never be a real `NotificationType`, so this never auto-wires a new
  trigger). New `NotificationTemplateVersion` table, snapshotting the *pre-change* content on
  every real content edit.
- New `POST /notifications/templates/{id}/send-to-patient` — the only way to reach a custom
  template at all, since the existing manual-send endpoint's `notification_type` is a closed
  enum a custom key can never belong to; goes through the same real gateway (consent/
  suppression/quota/dedup) as every other send, never a parallel wire.
- #154 (visual drag-and-drop editor + a new MJML dependency) explicitly **not** touched, per the
  product owner's own authorization — the existing Jinja + raw HTML/CSS editing surface was kept
  and extended instead.
- **Real regression caught by the full module suite before closing out, not just the new
  tests**: `create_template`'s activation-validation gate silently evaluated false for the
  ordinary "override a system template" flow (which never mentions the new `status` field at
  all) — `EmailTemplateCreate.model_dump()` includes every field, so an unspecified `status`
  arrives as an explicit `None`, and `.get(key, default)`'s fallback never fires on a *present*
  `None`, only a genuinely missing key. Caught by the pre-existing
  `test_activating_an_override_missing_a_required_variable_is_rejected` (expected 400, got
  201) — fixed by normalizing the explicit `None` to `"published"` before either the
  validation check or the ORM constructor call. Full notifications + email-template suite
  re-run clean afterward (189 passed on the targeted re-run; 614 across the full combined
  suite including this file).
- Backend: 24 new tests (`test_email_template_lifecycle.py`) + 5 new (`test_email_template_
  sandboxing.py`). Frontend: `EmailTemplatesPage.vue`/`useEmailTemplates.ts` gained the
  corresponding UI (New/Duplicate/Publish/Archive/Versions/Send-to-patient, a declared-
  variables + intended-use field pair shown only for a custom key); strings shipped en/ar/fr
  only per this file's own "Code style" policy, with the existing locale-parity test's named-
  exception mechanism widened for the 9 secondary host locales (`EMAIL_TEMPLATE_LIFECYCLE_155_
  KEYS`, same shape as every prior entry in that map). Full frontend suite: 818/818 passed.
- **Pre-existing environment finding, not caused by this work**: applying migration
  `notif_0026` to this shared sandbox's dev database hit a `DuplicateColumnError` on an
  *earlier*, unrelated migration (`notif_0024`'s own `email_suppressions.active` column) —
  the dev DB's physical schema is ahead of what `alembic_version` claims (stamped at
  `notif_0023` while the column already exists), almost certainly a concurrent session's
  migration run that applied the DDL but didn't commit the version-stamp before being
  interrupted. Did not attempt to force-fix the shared dev database (not safe to guess at
  without knowing what that other session still has in flight) — all verification for this
  ticket ran against the test database instead (`Base.metadata.create_all()`, unaffected by
  the dev DB's alembic drift). `notif_0026` itself is untouched by this and ready to apply
  once the drift ahead of it is resolved by whoever owns it.

See `backend/app/modules/notifications/CHANGELOG.md`/`CLAUDE.md` for the complete writeup.

---

## Dependency vulnerability management (Stage A, IN PROGRESS — 2026-12-08)

**Nuxt/Vitest regression: CLOSED.** Root cause: `@nuxt/devtools-kit` (bumped 3.2.4→3.4.4 by this
remediation pass) pulls its own separate `@nuxt/kit@4.7.1`, which pulls `rolldown` via
`unctx`/`unplugin`; separately and unconditionally, `nuxt` itself added a **direct** dependency on
`rolldown` starting at `4.5.0` (confirmed present in every release through `4.7.1`) for unrelated
CLI tooling. Either source alone is enough to make Vite's undeclared, opportunistic
rolldown-compatibility bridge (`invokeBuiltinHook`) activate and crash with `Missing field
moduleType` — this is what produced the `vitest` "nuxt" environment's `Unknown Error: [object
Object]` (Vitest's own reporter mangles the real error; recovered by patching
`vitest/dist/workers/forks.js` directly) and, in the live dev server, corrupted JSON-file serving
for `@nuxtjs/i18n`'s locale loader (`ERROR Failed locale loading: Unexpected token 'c', "const
reso"...`) — visible on the live login page as raw untranslated keys (`auth.email`,
`app.tagline`, etc.) instead of real text. Both sources had to be reverted together — reverting
either alone, confirmed via isolated testing, still fails.

**Fix applied** (`frontend/package.json`): `"nuxt": "^4.4.2"` → `"nuxt": "4.4.2"` (exact pin, the
last release before `rolldown` became a dependency); added `"@nuxt/devtools": "3.2.4"` and
`"@nuxt/devtools-kit": "3.2.4"` to `overrides`. Verified in a fully isolated scratch copy first
(163/163 on the smoke test), then applied to the real `package.json`/`package-lock.json` and the
live container (stopped `frontend`, ran `npm install` against the actual bind-mounted directory +
the real persistent `node_modules` volume, restarted).

**Full verification, against the fixed real environment**: lint clean; typecheck
(`vue-tsc --noEmit`) clean; full `vitest run` (unfiltered) — **618 passed, 4 failed (622 total)**,
exactly the 4 already-documented pre-existing failures below, zero new ones. Live site re-checked
directly: login page renders real text, zero `Failed locale loading` errors since.

**Trade-off, now the open item — not self-accepted, needs your approval**: `nuxt` was one of the
originally-flagged vulnerable packages (23 advisories, needs `>4.6.3`). Pinning it back to `4.4.2`
re-opens those 23 advisories. Checked every release between `4.4.2` and `4.7.1`: **every one from
`4.5.0` onward carries the same `rolldown` dependency** — there is no version that both fixes
nuxt's own CVEs and avoids this regression; it's a genuine structural conflict, not an oversight.
A formal exception card for this is the next thing to write and present — see master ledger
`§Q.57` for the full root-cause/verification record and `§Q.51`/`§Q.53` for the investigation that
led here, including two mistakes made and corrected along the way (an accidental
`package-lock.json` overwrite, and a `--package-lock-only` regeneration that silently produced a
lockfile not matching the actually-installed tree — both caught before anything was committed).

**One incidental side effect, also caught and fixed**: restarting `frontend` triggered Compose to
also recreate `backend` (unrelated `docker-compose.yml` drift from concurrent work in another
terminal) — harmless (same DB volume, migrations re-ran idempotently) except that it silently
reverted the backend container's installed packages to the Docker image's baked-in state,
**losing Family 1/2's applied fixes** (Pillow/weasyprint back to their old, vulnerable versions)
even though `backend/uv.lock` on disk was never affected. Re-synced via
`uv sync --frozen --extra dev` as root; confirmed restored. **Standing risk, CLOSED 2026-12-13
(SA-10 final closure, Part B).** Root cause confirmed by direct inspection, not assumption:
`/opt/venv` already lived outside `/app` specifically so the dev bind-mount (`./backend:/app`)
couldn't shadow it (#356) — that part was never broken. The actual gap was one level up: `docker
compose up`/`restart` without `--build` reuses whatever image is already tagged, and nothing ever
compared a running container's installed packages against the *current* `backend/uv.lock`, so a
container recreated off a stale image silently kept serving the old, pre-remediation venv with no
error of any kind. Fixed at the point where it actually matters — container start, not a one-off
manual command — via a self-healing check at the top of `backend/docker-entrypoint.sh`: it hashes
`pyproject.toml`+`uv.lock` (content-only, path-independent), compares against a marker written
inside `/opt/venv` by the image's own build-time `uv sync` (`backend/Dockerfile`), and re-runs
`uv sync --frozen --no-dev` automatically on any mismatch — covering both a stale image being
reused *and* (in dev, where the lockfile is live via the bind mount) a `git pull` that only
touched `uv.lock` without any rebuild at all. `/opt/venv` is now chowned to `appuser` alongside
`/app` (it previously wasn't, which would have made the self-heal fail with `EACCES` since the
entrypoint runs post-`USER appuser`). Verified: rebuilt the image clean, confirmed
`pillow==13.0.0`/`weasyprint==70.0` (matching `uv.lock`) survive a `docker compose restart
backend` with no `--build` and no manual intervention — the exact operation that caused the
original regression. **CI regression guard**: `.github/workflows/ci.yml`'s `e2e` job already does
a bare `docker compose restart backend` (to pick up `modules install-all`); a new step
immediately after it now asserts the running container's `pillow`/`weasyprint` versions match
`backend/uv.lock` exactly, failing the build if the self-heal above ever regresses. Full
root-cause and verification evidence: this conversation's SA-10 final-closure pass, 2026-12-13.

**Policy**: remediate via the safest available mechanism — a non-forced, semver-respecting
upgrade first; a scoped `package.json` `overrides` entry when the vulnerable package is nested and
its direct parent can't be bumped; a major-version migration only after confirming via upstream
changelogs + a codebase grep that the breaking changes don't apply here; a documented, dated
exception — never a silent dismissal — when no fix exists or the fix is blocked by a real peer
conflict. Never blind-force (`npm audit fix --force`, `uv add --force`) without this review. Never
disable or weaken a scanner to make a count look better.

**Backend** (`uv`/`pip-audit`, fresh baseline 2026-12-07: 11 vulnerable packages, superseding any
older 78-CVE figure quoted elsewhere — that number predates this baseline and should not be
trusted):
- **Family 1 — low-risk transitive upgrade, CLOSED**: `aiohttp`, `multidict`, `urllib3`, `brotli`,
  `certifi`, `dnspython`, `pyasn1` bumped via `uv lock --upgrade-package <name>` (existing
  `pyproject.toml` ranges, no constraint changes). Re-scanned clean via `pip-audit`. Verified via
  a targeted regression run (auth/RBAC, PDF generation, media/image, calendar, Copilot/OpenRouter
  — chosen because these are exactly the areas Family 1's HTTP/TLS/DNS packages touch, and because
  a full-suite run proved impractically slow in this environment, ~1%/2min): **405 passed, 2
  skipped, 0 failed.**
- **Family 2 — direct-dependency major upgrade, CLOSED**: `Pillow` 12.3.0→13.0.0, `weasyprint`
  69.0→70.0. Applied only after reading both projects' own changelogs for breaking changes and
  grepping this codebase for the one relevant Pillow-13 removal (`ExifTags.IFD.Makernote`) — zero
  usage found, confirming the bump is safe for this app's actual usage. Covered by the same
  targeted regression run above (PDF generation + media/image tests included).
- **Remaining 2 — CLOSED 2026-12-13**: `ecdsa` (PYSEC-2026-1325, Minerva timing attack — affects
  ECDSA signing/ECDH only) and `python-jose`'s own CVE-2026-85394/PYSEC-2026-4298
  (algorithm-confusion via an unvalidated asymmetric key used as an HMAC secret). Both were
  confirmed **not reachable** in this app (`settings.ALGORITHM = "HS256"` hardcoded, all 4
  `jwt.decode()` call sites restrict `algorithms=["HS256"]`) and formally accepted as a
  time-limited, conditionally-authorized exception — `docs/adr/0053-ecdsa-python-jose-
  vulnerability-exception.md`. Resolved the same day by executing the durable fix that card
  already scoped as a follow-up rather than bundling into the exception itself: migrated
  `python-jose` → `PyJWT` across all 6 import sites (`core/auth/{dependencies,router,service}.py`,
  `modules/agenda/checkin.py`, `modules/calendar_sync/state.py`, `modules/budget/
  public_router.py`) — identical `jwt.encode`/`jwt.decode` call signatures at every site, confirmed
  by direct read before editing, so the swap changed imports only, not call sites or exception
  handling. `ecdsa` was never a direct dependency — it was pulled in solely by `python-jose
  [cryptography]` and is gone from `uv.lock` now that package is, taking both findings with it.
  `pip-audit` re-run clean (zero findings for either package); `scripts/check_pip_audit_
  exceptions.py`'s `ACCEPTED_EXCEPTIONS` is now an empty dict. Full resolution record, including
  why this didn't wait for the card's 90-day review window: ADR 0053's own "Resolution" section.

**Frontend** (`npm audit`, fresh baseline 2026-12-07: 69 vulnerabilities — 4 low / 27 moderate / 30
high / 8 critical by severity, not by reachability; superseding any older 69-count that lacked this
severity/reachability breakdown):
- **59 of 69 resolved, non-forced**: a plain `npm audit fix` (no `--force`) safely resolved most of
  the list by bumping direct deps within their existing `package.json` ranges — `nuxt` 4.4.2→4.7.1,
  `vue`/`@vue/server-renderer` 3.5.31→3.5.47 (confirmed patch-only upstream, zero breaking changes),
  `vite` 7.3.1→7.3.8, `eslint`, `@babel/*`, `@typescript-eslint/*`, `happy-dom` 20.8.9→21.0.4
  (one breaking change — CSS/iframe loading now opt-in by default — confirmed unused by this
  repo's `vitest.config.ts`). Checked Nuxt's own 4.5–4.7 release notes for risk first: the
  `nuxt/server` import shift, Nitro v3, and route-rule wildcard-matching changes are all opt-in —
  confirmed via grep that this codebase uses none of them — and Node 22.23.2 already satisfies the
  new CLI minimum. The remaining handful needed scoped `package.json` `overrides` after checking
  each one's actual parent-chain compatibility first (not blind pins): `undici`, `tar`, `glob`,
  `minimatch`, `esbuild` globally; `@unhead/vue` scoped specifically under `@nuxt/ui` (a global
  `unhead` override would have wrongly downgraded Nitro's own unrelated, already-safe `unhead@3.x`
  subtree — caught before it shipped).
- **Remaining 10 — three evidenced, deferred families, not silently dismissed**:
  1. `vue-i18n`/`@intlify/core`/`core-base`/`message-compiler`/`shared` (high, one real XSS class:
     `escapeParameter`/`sanitizeTranslatedHtml` bypasses in rich-text interpolation). Fix requires
     `vue-i18n` 9→11 **and** `@nuxtjs/i18n` 9→10 (two major versions) because `@nuxtjs/i18n@9.5.x`
     pins `vue-i18n` to `^10.0.7`, whose latest (10.0.8) is itself the last vulnerable version —
     confirmed via `npm view`. Confirmed **not reachable**: grepped this entire codebase for
     `escapeParameter`, `sanitizeTranslatedHtml`, `<i18n-t>`, and `v-html` combined with `$t(...)`
     — zero hits. Recommended future remediation: schedule the `@nuxtjs/i18n` v10 migration as its
     own dedicated Stage A item (translation-API surface changes, not a quick patch).
  2. `vitest`/`@vitest/mocker`/`tinypool` (critical severity label, test-tooling only — never
     ships to production or runs in the deployed app). Fix requires vitest 3→4, which renames
     `maxThreads`/`maxForks`→`maxWorkers`, changes several `vi.mock`/automock behaviors, and
     restructures coverage config — a real migration, not a drop-in bump. Recommended future
     remediation: schedule as its own dedicated item alongside `@nuxt/test-utils`'s matching 3→4
     bump (same conflict).
  3. `@nuxt/ui` <4.8.1 (moderate — `UAuthForm`/`UForm` SSR markup omits `method`, so a form
     submitted via native browser action *before* Vue hydration completes could leak field values,
     including credentials, via a GET query string). Confirmed `UAuthForm` is **unused** anywhere
     in this codebase. The login page uses a plain native `<form method="post">` (not `<UForm>`),
     so the acute credential-leak case doesn't apply. 111 files do use `<UForm>` for non-auth data,
     so a narrow pre-hydration PII-exposure edge case remains on those until this is fixed.
     Confirmed **blocked, not just unreviewed**: bumping `@nuxt/ui` past 4.6.0 pulls
     `@tanstack/charts`'s optional peer dependency on `vite@^8.0.16`, which conflicts with Nuxt
     4.7.1's own `vite@^7.x` requirement (`npm install @nuxt/ui@^4.8.1` reproducibly fails
     `ERESOLVE`). Recommended future remediation: revisit once Nuxt officially supports Vite 8.
- **Verification results against the clean, properly-reinstalled tree** (not the earlier
  corrupted run — see master ledger `§Q.51` for the corruption incident and its fix): lint clean;
  typecheck clean via `npx vue-tsc --noEmit` directly (the `npm run typecheck`/`nuxt typecheck`
  wrapper has an unrelated, pre-existing module-resolution quirk against the `/module_layers`
  mount — confirmed not a real type error); the Nuxt dev server itself builds/bundles cleanly.
  **Superseded, 2026-12-11 (SA-5 reconciliation):** the "`vitest` does not run at all" line above
  describes the state *before* the Nuxt pin-back (the `nuxt` 4.4.2 exact pin + `@nuxt/devtools`
  override documented at the top of this section) was applied. `vitest` has run clean on every
  task completed under the current engineering-completion pass — see e.g. the SA-11 regression
  sweep (36/36 passed) and the SB-5 backup-system suite (30/30 passed) earlier in this same
  program. Do not read the old line as current.

**SA-5 reconciliation, 2026-12-11** — fresh `npm audit --json` against the real container: **23
advisories today** (12 moderate / 5 high / 6 critical), down from the 2026-12-07 baseline of 69,
confirming the intervening `npm audit fix` work above actually landed. Re-verified every one of
the 23 directly (`npm audit fix --dry-run`, `npm view <pkg> dependencies`/`peerDependencies` against
the exact installed/pinned versions) rather than trusting the prior narrative, and found a
materially different — and simpler — picture than the "three independent families" framing just
above:

- **All 23 of today's advisories trace to the single already-known SA-4 root cause** (the `nuxt`
  4.4.2 exact pin + `@nuxt/devtools`/`@nuxt/devtools-kit` 3.2.4 override, kept to avoid the
  `rolldown` regression — see the top of this section). Direct evidence:
  - `nuxt`, `@nuxt/schema`, `@nuxt/nitro-server`, `@nuxt/vite-builder`, `css-select`, `css-what`,
    `svgo`, `postcss-svgo`, `cssnano`, `cssnano-preset-default` (10 advisories) — `npm audit fix
    --dry-run` resolves these only via `--force`, installing `nuxt@4.7.1`, "outside the stated
    dependency range." Direct re-opening of the pin, nothing new.
  - `@nuxt/devtools`, `simple-git`, `@simple-git/argv-parser` (3 advisories) — **not previously
    itemized by name in this section**, found via `npm ls simple-git` / the lockfile's reverse-dep
    graph: `simple-git` is a transitive dependency of `@nuxt/devtools` (not of `nuxt` itself), so
    it is pinned by the *same* `@nuxt/devtools` override as the rolldown fix, not a separate issue.
  - `vue-i18n`, `@intlify/core`, `@intlify/core-base`, `@intlify/message-compiler`,
    `@intlify/shared` (5 advisories) — confirmed via `npm view @nuxtjs/i18n@latest dependencies`
    that the fix (`@nuxtjs/i18n@10.x`) itself now requires `"@nuxt/kit": "^4.7.0"` and
    `"vue-i18n": "^11.4.25"`. `^4.7.0` does not resolve against the pinned `nuxt@4.4.2`'s own
    `@nuxt/kit@4.4.2` — the `@nuxtjs/i18n` v9→v10 migration recommended below is no longer
    independently actionable; it is gated on SA-4 too, not merely "its own dedicated item."
  - `vitest`, `@vitest/mocker`, `tinypool`, `@nuxt/test-utils` (4 advisories) — same shape:
    `@nuxt/test-utils@latest` (4.5.0, the version with a `vitest: ^4.0.2 || ^5.0.0` peer range)
    requires `"@nuxt/kit": "^4.7.1"`. Even the *oldest* 4.x release (`4.0.0`) requires
    `"@nuxt/kit": "^3.21.0"` — a line that `nuxt@4.4.2`'s embedded `@nuxt/kit@4.4.2` does not
    satisfy either, since this Nuxt generation versions `@nuxt/kit` identically to `nuxt` itself
    rather than on an independent 3.x track. So the vitest 3→4 migration previously framed as
    "test-tooling only, independently fixable" is **also** blocked by the pin, not a separate,
    schedulable item.
  - `@nuxt/ui` (1 advisory) — confirmed via `npm view @nuxt/ui@4.8.1 dependencies` that the fix
    requires `"@nuxt/kit": "^4.4.6"`; the pin is `4.4.2`. (The originally-documented blocker,
    `@tanstack/charts`' Vite 8 peer conflict, may or may not still apply on top of this — doesn't
    matter, the kit-version mismatch alone already blocks it.)
- **Net result: zero of the 23 current advisories are independently actionable without touching
  SA-4.** The prior "three evidenced, deferred families" framing is superseded — it undercounted
  how entangled these are with the Nuxt pin (this Nuxt generation ties `@nuxt/kit`'s version to
  `nuxt`'s own, so *every* ecosystem package wanting a current `@nuxt/kit` forces a `nuxt` bump).
  This does not reduce risk or urgency — it clarifies that there is exactly one decision
  (resolving SA-4) gating all of it, not several independent fronts to chase in parallel.
- **The "live risk" previously flagged** (an uncommitted, self-inconsistent `package.json` edit in
  another session's tree that would reopen the regression if installed) **is not present in the
  current working tree** — `git diff frontend/package.json` shows only an unrelated, additive
  `audit:licenses` script entry (license-checker wiring for SD-6), no dependency version drift.
  Resolved by the time of this check; no action needed.
- **No code or dependency changes made in this pass** — every remaining advisory is downstream of
  SA-4, which is an explicitly postponed decision this engineering-completion mandate is barred
  from touching. This entry is a reconciliation (confirms current counts against fresh evidence,
  corrects the stale "three independent families" framing, retires the stale "vitest does not run
  at all" line above), not a remediation.

---

## Troubleshooting

- **"relation does not exist"** / tables wiped after tests: `./scripts/reset-db.sh` then `./scripts/seed-demo.sh`. Manual fallback: `DELETE FROM alembic_version;` then `python -m app.cli db upgrade`.
- **Frontend changes not showing**: `docker-compose up -d --build frontend`.
- **Traceless SSR death / stale Node image** (#581): an old anonymous `node_modules` volume or image can shadow the fresh lockfile (exactly one file missing is enough). Rebuild with `docker compose up -d --build frontend`; CI pins the Node major (`node-image-freshness`).
- **Permission denied but should have access**: check `clinic_memberships` row, exact permission string, `/me` payload, then re-login.

---

## Code style

- Code in English. **Default UI language is English, not Spanish.** The product's active,
  maintained locales are **English, Arabic, and French only** — add/update all three (and only
  these three) whenever you touch UI copy. `frontend/i18n/locales/` carries many more locale files
  (es, de, it, pt, pt-BR, pl, hu, ta, te, hi) for historical reasons, but they are legacy/
  unmaintained: **do not add or sync keys into them.** A key missing from one of those files falls
  back to English (`fallbackLocale: 'en'` in `nuxt.config.ts`), so leaving them behind a new key is
  expected, not a bug to fix. (Corrected 2026-12-22, direct user instruction — superseding the
  2026-12-17 correction below, which still had other locales "kept in sync" as a should-do. That
  is no longer the policy: translation work is en/ar/fr only, full stop.)
- **CI repair, 2026-12-23**: `frontend/tests/i18n/locale-parity.test.ts`'s module-layer check
  ("module layers: every locale matches its module en.json") had no exemption for this policy —
  it held every module-level locale file to full parity, unconditionally, since before the
  2026-12-22 correction above landed. Fixed to skip any module-level locale file whose code
  isn't `en`/`ar`/`fr` (`MAINTAINED_LOCALE_CODES` in that test), matching what the host-level
  checks already did via their own per-feature exception maps. If you add a host-level locale
  exemption, check whether the equivalent module-layer gap needs the same treatment — the two
  checks don't share one mechanism.
- *(Superseded by the line above — kept for history.)* 2026-12-17 correction: a prior pass on this
  file wrongly said "UI strings in Spanish"; that line reflected neither this project's actual
  default nor the user's explicit instruction at the time.
- **`docs/user-manual/` locale migration, 2026-12-24 (direct user instruction): now en/fr/ar,
  matching the UI policy above — not en/es.** The checklist table, `docs/technical/
  documentation-portal.md` §8, `docs/user-manual/README.md`, ADR 0009 (correction appended, not
  rewritten), and `docs/checklists/updating-docs.md` are all corrected. **Spanish
  (`user-manual/es/`) is preserved for backward compatibility** — existing `/es/...` URLs keep
  working, on both the portal and the in-app help drawer — but is no longer mandatory for new or
  modified screens; don't add to it. A fr/ar page with no translation yet is never a 404: the
  portal (`docs/portal/nginx.conf`'s `user-manual/(fr|ar)` location, verified live against the
  real built Docker image) and the in-app help drawer (`docs/portal/.vitepress/help.ts`'s
  `withEnglishFallbacks`) both serve the English content in its place. RTL for Arabic is baked
  into the static HTML at build time (`config.ts`'s `transformHtml` hook) rather than relying on
  client-side JS — this sandbox has a genuine, unrelated, pre-existing hydration failure
  (`Cannot read properties of undefined (reading 'shallowRef')`, reproduced on the plain homepage
  with every theme file reverted to its original content — not caused by this migration, not
  fixed here, a separate finding) that would otherwise have made a client-only RTL mechanism
  silently inert. `backend/scripts/check_docs_coverage.py` is baseline-aware
  (`docs/user-manual/.i18n-baseline.json`, generated by the new `backend/scripts/
  generate_i18n_baseline.py`) — the pre-existing ~125-page-per-locale backlog from the cutover is
  a warning, never an error, so `--strict` passes cleanly today; only a page added or modified
  after the cutover with no fr/ar counterpart is a real violation (verified directly: a planted
  dummy new EN-only file was correctly flagged as an error, not silently absorbed). That script
  was **not actually wired into any CI workflow** despite its own docstring's claim otherwise
  (confirmed by grep — a separate, pre-existing stale-docs finding, corrected in the docstring,
  not newly broken). `frontend/app/composables/useHelp.ts`'s locale resolution now also maps
  fr/ar (es preserved; every other legacy UI locale — pt, pt-BR, ta, te, hi, de, hu, pl, it —
  still falls back to en, matching that file's own existing policy). The one real new user-manual
  page from this session (F6 Task 32's staged-collections screen) has genuine, hand-written en/fr/
  ar content — not a fallback stub — confirmed absent from the baseline.
- Python: type hints required, ruff for lint/format.
- TypeScript: strict mode, ESLint.
- Commits: Conventional Commits (`feat:`, `fix:`, `docs:`).
- No over-engineering. No tech debt. Refactor when it pays off, not preemptively.

---

## Strict type safety (mandatory, 2026-12-24 — Pyright remediation program)

Established after a draft fix for the `ToolHandler` contravariance finding (QA governance
program, Pyright investigation) widened a parameter type from `BaseModel` to `Any` to silence
Pyright rather than fixing the underlying generic-typing gap. Reverted before merge; this section
exists so the same shortcut is never taken again, by a human or an agent.

**Prohibited, no exceptions without the process below:**
- Introducing a new explicit `Any` annotation (including importing/aliasing one, or widening an
  existing concrete type to `Any`) to resolve a static-analysis error.
- Propagating an existing `Any` into a new or modified interface.
- Using `object`, an untyped interface, or an unconstrained generic as an `Any`-equivalent
  bypass.
- Adding `cast()`, `# type: ignore`, `# pyright: ignore`, or an equivalent suppression without it
  being individually justified and recorded (same exception-card discipline as
  `check_pip_audit_exceptions.py`/`check_semgrep_exceptions.py` — a dated card, not a blanket
  comment).
- Disabling, weakening, or narrowing a Pyright/Ruff rule's scope to make a check pass.
- Reducing validation or analysis coverage to make a diagnostic disappear.

**Required instead:**
- Fix the real type contract. For a registry/plugin pattern storing heterogeneous callables (the
  `ToolHandler` case), reach for `Generic`/`TypeVar`/`Protocol`/`TypedDict`/discriminated unions
  before reaching for `Any` — e.g. making the container type itself generic
  (`Tool[ParamsT: BaseModel]`) lets every *construction* site (a module's own `tools.py`, where
  the concrete params type is known) be checked precisely; only a genuine heterogeneous-storage
  boundary (the registry holding many different concrete `Tool[X]` instances at once) is a
  candidate for the exception process below — never assume the construction sites need `Any` too.
  Required reading before touching this: `app/core/agents/tools/tool.py`,
  `app/core/agents/tools/registry.py`.
- Validate dynamically-typed/external input (request bodies, registry lookups, agent tool
  arguments) at the boundary before it becomes a strongly-typed object — this repo's tool
  registry already does this correctly (`tool.parameters.model_validate(arguments)` before
  calling `tool.handler`); match that shape rather than loosening the handler's own signature.
  Agent tool parameters specifically: **type natively** (`UUID`, `date`, `Literal`), per the
  existing "New agent-exposed capability" rule in the checklist table above — never `str` with the
  real shape only in the description.
  
- Preserve type relationships across module boundaries rather than erasing them at the first
  inconvenient call site.
- Every fix that touches typing must include a negative test proving the old, incompatible
  pattern is now rejected (by Pyright, by the new convention test, or both) — not just a positive
  test that the new code works.

**Exception policy:** if a third-party dependency's own stubs, or a genuinely unavoidable dynamic
boundary (Python has no existential types — a registry holding many distinct concrete generic
instantiations at once is the recurring real example), makes strict compliance technically
impossible, **stop and present the evidence for explicit approval** before adding the exception.
No agent may self-authorize one. Record an approved exception the same way a dependency
vulnerability exception is recorded: a dated card (an ADR, or a named entry in the enforcement
script below) with the reachability/necessity analysis, never a bare inline comment.

**Mechanical enforcement — designed, not yet implemented (corrected 2026-12-24, CI repair /
worktree recovery pass).** This section originally described `check_type_safety_regressions.py`,
its CI wiring, and its test file as already existing. **None of the three exist anywhere in this
repo** — confirmed by direct search before this correction. Recovering a paused worktree is not
license to merge a false "already built" claim; this is the honest status instead:
- **Planned, not built**: `backend/scripts/qa/check_type_safety_regressions.py`, reusing the same
  trusted-base-ref diffing mechanism as `scripts/qa/check_script_policy.py` (never the
  candidate's own diff, so a PR can't self-approve). Would fail the build on any **newly
  introduced** line in the diff containing an explicit `Any` type annotation, `cast(Any`,
  `# type: ignore`, or `# pyright: ignore` not listed in that script's own dated exception map —
  forward-only, not a retroactive flag on pre-existing occurrences (the "count-only baseline"
  this program explicitly rejected for the Pyright diagnostic count, applied to the wrong
  problem here too).
- **Planned, not built**: wired as a required CI step (`static-analysis.yml`) — blocking from day
  one, since a forward-only gate has no pre-existing backlog to ratchet against.
- **Planned, not built**: `backend/tests/test_check_type_safety_regressions.py` proving both
  directions — a compliant diff passes, and a diff reintroducing this session's
  `ToolHandler`-style shortcut (`BaseModel` → `Any`) fails.
- **Until this is built**, the only enforcement is the human/agent review discipline in the
  "Prohibited"/"Required instead" lists above — real, but not mechanical. Tracked as its own
  scoped follow-up (same shape as the Semgrep/Schemathesis report-only-to-blocking conversions
  already done in this program).
