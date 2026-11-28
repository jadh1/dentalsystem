# Hide Country-Specific Modules from Frontend Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Hide `nav_online`, `sdi_it`, `sistema_ts`, and `verifactu` from every frontend module-discovery surface (admin list, cards, search, counts) without touching backend registration, manifests, or module source.

**Architecture:** Add one centralized `HIDDEN_MODULE_IDS` constant in `frontend/app/config/`, and filter the admin module list by it at the single point where `useModuleAdmin` ingests the backend response (`refresh()`). Every consumer of `admin.modules` — `/settings/modules` page, `ModuleCard`, search, state filter, pagination, pending/apply banner, detail modal — already derives from that one reactive array, so filtering it once propagates everywhere with no duplicated logic.

**Tech Stack:** Vue 3 / Nuxt 4 composable (`useModuleAdmin.ts`), Vitest unit tests, existing Playwright e2e suite (`tests/e2e/settings-modules.spec.ts`).

**Spec:** Supplied inline in the user's task description (no separate file) — "Dentisflow — Hide Country-Specific Modules from Frontend Without Removing Code".

## Investigation findings (frontend-only path confirmed feasible)

- Module admin UI lives entirely under `frontend/app/pages/settings/modules/index.vue`, driven by `useModuleAdmin()` (`frontend/app/composables/useModuleAdmin.ts`), which is the **only** consumer of `GET /api/v1/modules` on the frontend. `useModuleAdmin` is used nowhere else except `ModuleDetailModal.vue` (which only destructures `operations`, not `modules`).
- `admin.modules` (the raw list from the backend) is the single upstream source for: `filteredModules` (search/state filter), `paginatedModules`, `totalPages`/pagination counts, `pendingModules` (apply banner), `viewDetails` lookup, and `computeInstallPreview`'s dependency-chain preview. Filtering at this one point covers every downstream surface named in the spec.
- No dynamic per-module detail route exists (`frontend/app/pages/settings/modules/` contains only `index.vue`) — module details open via an in-page modal (`ModuleDetailModal`) populated from the already-filtered `admin.modules` array, driven only by `viewDetails(name)` calls that originate from rendered `ModuleCard`s. So there is no separate "direct navigation" bypass to guard — hiding the four modules from the list already prevents reaching their detail modal through the ordinary UI.
- `useModules` (`/api/v1/modules/-/active`, sidebar navigation) is a separate composable/endpoint unrelated to the admin/discovery surfaces named in the spec (installed-module *feature* navigation, not module *management*); out of scope.
- Backend manifest check: none of `nav_online`, `sdi_it`, `sistema_ts`, `verifactu` is declared in any other module's `manifest.depends` (`backend/app/modules/*/__init__.py`) — they are leaf modules. So excluding them from the admin list's reactive array cannot break `computeInstallPreview`'s dependency-walk for any other module.
- `setup.vue`'s `suggested_modules: string[]` field is an unused type declaration (not rendered anywhere) — out of scope, no change needed.
- Existing tests to follow as convention: `frontend/tests/composables/useModuleAdmin.test.ts` (mocks `useApi`, tests `refresh()`/polling), `frontend/tests/e2e/settings-modules.spec.ts` (Playwright smoke), `frontend/tests/config/multiTooth.test.ts` (plain config-file unit test pattern).

## Global Constraints

- Do not delete, comment out, or otherwise modify any file under `backend/app/modules/{nav_online,sdi_it,sistema_ts,verifactu}/`.
- Do not modify `backend/` at all (routers, services, manifests, migrations, permissions).
- Do not modify module manifests, `depends`, or `role_permissions` for any module.
- Do not introduce a global/backend filter — the exclusion lives only in the frontend admin composable.
- Keep all four hidden IDs in exactly one frontend constant so re-enabling them is a one-line-removal change per ID.
- The filtered admin array must be a new array (never mutate objects/array returned by the backend response).
- No unrelated refactors, dependency bumps, or formatting sweeps.
- Do not commit, push, or deploy unless the user separately authorizes it (spec §7) — each task's "Commit" step below stages the change but waits for that go-ahead before running `git commit`.

## Review Focus

- A hidden module ID with no corresponding entry in the current backend response (future removal/rename) must not crash the filter — `Array.prototype.filter` against a `Set.has` already degrades safely to "no match found, nothing hidden", so this needs no extra code, only a test pinning that `admin.modules.value` stays a valid (possibly all-visible) array when none of the four IDs are present in the mocked response.
- Pagination/page-count must reflect the filtered list, not the raw backend count, even when a hidden module would have landed on the active page — covered by asserting `admin.modules.value.length` excludes hidden entries right after `refresh()`, since `totalPages`/`paginatedModules` in the page component derive from that array.
- The apply/pending banner (`pendingModules`) must not list a hidden module even if the backend reports it as `to_install`/`to_upgrade`/`to_remove` — covered by including a hidden module with `state: 'to_install'` in the mocked backend response and asserting it's absent from `admin.modules.value`.
- Case-sensitivity / substring collisions in `HIDDEN_MODULE_IDS` (e.g. a future module literally named `nav_online_v2`) must not be accidentally hidden by a loose match — covered by using exact `Set.has(name)` equality (not substring/regex) and a test asserting a near-name module (e.g. `nav_online_v2`) stays visible.
- The original backend response object/array must remain unmutated after `refresh()` (spec explicitly requires "Backend-provided module data is not mutated") — covered by asserting the mocked response array (and its module objects) are unchanged after `refresh()` runs.

---

### Task 1: Centralized hidden-module-IDs constant

**Files:**
- Create: `frontend/app/config/hiddenModules.ts`
- Test: `frontend/tests/config/hiddenModules.test.ts`

**Interfaces:**
- Produces: `HIDDEN_MODULE_IDS: ReadonlySet<string>` and `isHiddenModule(name: string): boolean`, both exported from `~/config/hiddenModules` — consumed by Task 2.

- [ ] **Step 1: Write the failing test**

```ts
import { describe, expect, it } from 'vitest'
import { HIDDEN_MODULE_IDS, isHiddenModule } from '~/config/hiddenModules'

describe('hiddenModules', () => {
  it('hides exactly the four country-specific modules', () => {
    expect(Array.from(HIDDEN_MODULE_IDS).sort()).toEqual(
      ['nav_online', 'sdi_it', 'sistema_ts', 'verifactu'].sort()
    )
  })

  it.each(['nav_online', 'sdi_it', 'sistema_ts', 'verifactu'])(
    'isHiddenModule(%s) is true',
    (name) => {
      expect(isHiddenModule(name)).toBe(true)
    }
  )

  it.each(['patients', 'billing', 'nav_online_v2', 'NAV_ONLINE'])(
    'isHiddenModule(%s) is false (no substring/case match)',
    (name) => {
      expect(isHiddenModule(name)).toBe(false)
    }
  )
})
```

- [ ] **Step 2: Run test to verify it fails**

Run: `cd frontend && npx vitest run tests/config/hiddenModules.test.ts`
Expected: FAIL with "Cannot find module '~/config/hiddenModules'"

- [ ] **Step 3: Implement `HIDDEN_MODULE_IDS` and `isHiddenModule(name: string): boolean` in `frontend/app/config/hiddenModules.ts`**

Follow the file-header comment style used in `frontend/app/config/severity.ts`. Include one short comment stating this is an intentional product-visibility decision (not a removal) and that restoring a module means deleting its line from this Set. Exact IDs, verbatim from the spec: `nav_online`, `sdi_it`, `sistema_ts`, `verifactu`. `isHiddenModule` does exact `Set.has` equality — no substring/regex matching.

- [ ] **Step 4: Run test to verify it passes**

Run: `cd frontend && npx vitest run tests/config/hiddenModules.test.ts`
Expected: PASS

- [ ] **Step 5: Stage (commit only once the user authorizes it — spec §7)**

```bash
git add frontend/app/config/hiddenModules.ts frontend/tests/config/hiddenModules.test.ts
# git commit -m "feat: add centralized hidden-module-ids config"   # run only with explicit authorization
```

---

### Task 2: Filter hidden modules out of `useModuleAdmin`'s reactive list

**Files:**
- Modify: `frontend/app/composables/useModuleAdmin.ts:81` (inside `refresh()`, the `modules.value = listResp.data` assignment)
- Test: `frontend/tests/composables/useModuleAdmin.test.ts` (add a new `describe` block)

**Interfaces:**
- Consumes: `isHiddenModule` from `~/config/hiddenModules` (Task 1).
- Produces: no change to `useModuleAdmin()`'s public return shape — `modules` (`Ref<ModuleInfo[]>`) now always excludes hidden IDs; every existing consumer (`filteredModules`, `pendingModules`, `paginatedModules`, `totalPages`, `viewDetails`, `computeInstallPreview` in `frontend/app/pages/settings/modules/index.vue`) is unaffected in signature, only in the data that flows through it.

- [ ] **Step 1: Write the failing tests**

```ts
import { isHiddenModule } from '~/config/hiddenModules'
import type { ModuleInfo } from '~/types'

function moduleInfo(overrides: Partial<ModuleInfo>): ModuleInfo {
  return {
    name: 'x', version: '1.0.0', installed_version: null, state: 'uninstalled',
    category: 'official', removable: true, auto_install: false, installed_at: null,
    last_state_change: '2026-01-01T00:00:00Z', base_revision: null, applied_revision: null,
    error_message: null, error_at: null, summary: '', depends: [], in_disk: true,
    installable: true, upgrade_available: false, ...overrides
  }
}

describe('useModuleAdmin — hidden country-specific modules', () => {
  beforeEach(() => { getMock.mockReset() })

  it('excludes all four hidden module IDs from modules.value after refresh()', async () => {
    const { useModuleAdmin } = await import('~/composables/useModuleAdmin')
    const backendModules = [
      moduleInfo({ name: 'patients' }),
      moduleInfo({ name: 'nav_online' }),
      moduleInfo({ name: 'sdi_it' }),
      moduleInfo({ name: 'sistema_ts', state: 'to_install' }),
      moduleInfo({ name: 'verifactu' })
    ]
    getMock
      .mockResolvedValueOnce({ data: backendModules, message: '' })
      .mockResolvedValueOnce({ data: { by_state: {}, pending: ['sistema_ts'], errored: [], total: 1 }, message: '' })
      .mockResolvedValueOnce({ data: { ok: true, orphans: [], missing_dependencies: [], manifest_errors: [], errored_modules: [] }, message: '' })

    const admin = useModuleAdmin()
    await admin.refresh()

    expect(admin.modules.value.map(m => m.name)).toEqual(['patients'])
    expect(admin.modules.value.some(m => isHiddenModule(m.name))).toBe(false)
  })

  it('does not mutate the backend response array or its module objects', async () => {
    const { useModuleAdmin } = await import('~/composables/useModuleAdmin')
    const backendModules = [moduleInfo({ name: 'patients' }), moduleInfo({ name: 'verifactu' })]
    const snapshot = JSON.parse(JSON.stringify(backendModules))
    getMock
      .mockResolvedValueOnce({ data: backendModules, message: '' })
      .mockResolvedValueOnce({ data: { by_state: {}, pending: [], errored: [], total: 1 }, message: '' })
      .mockResolvedValueOnce({ data: { ok: true, orphans: [], missing_dependencies: [], manifest_errors: [], errored_modules: [] }, message: '' })

    const admin = useModuleAdmin()
    await admin.refresh()

    expect(backendModules).toEqual(snapshot)
    expect(backendModules).toHaveLength(2)
  })
})
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `cd frontend && npx vitest run tests/composables/useModuleAdmin.test.ts`
Expected: FAIL — `admin.modules.value` still contains `nav_online`/`sdi_it`/`sistema_ts`/`verifactu`.

- [ ] **Step 3: Implement the filter in `refresh()`**

In `frontend/app/composables/useModuleAdmin.ts`, change the `modules.value = listResp.data` line to assign a filtered copy: `modules.value = listResp.data.filter(m => !isHiddenModule(m.name))`. Import `isHiddenModule` from `~/config/hiddenModules`. Add the one-line comment required by the spec (intentional product-visibility exclusion, not a removal — see `~/config/hiddenModules` to restore). `.filter` already returns a new array and never touches `listResp.data`'s elements, satisfying the no-mutation constraint.

- [ ] **Step 4: Run tests to verify they pass**

Run: `cd frontend && npx vitest run tests/composables/useModuleAdmin.test.ts`
Expected: PASS (all tests, including the pre-existing ones in this file).

- [ ] **Step 5: Stage (commit only once the user authorizes it — spec §7)**

```bash
git add frontend/app/composables/useModuleAdmin.ts frontend/tests/composables/useModuleAdmin.test.ts
# git commit -m "feat: hide country-specific modules from the module admin UI"   # run only with explicit authorization
```

---

### Task 3: E2E coverage + full verification pass

**Files:**
- Modify: `frontend/tests/e2e/settings-modules.spec.ts` (add one test to the existing `admin sees module manager` describe block)

**Interfaces:**
- Consumes: the running `/settings/modules` page from Task 2 (no new interface — this is black-box UI verification).

- [ ] **Step 1: Write the new e2e test**

```ts
test('hidden country-specific modules do not appear in the list or search', async ({ loggedIn }) => {
  await loggedIn.goto('/settings/modules')

  for (const hidden of ['nav_online', 'sdi_it', 'sistema_ts', 'verifactu']) {
    await loggedIn.getByPlaceholder(/buscar módulos|search modules/i).fill(hidden)
    await expect(
      loggedIn.getByRole('heading', { level: 3, name: new RegExp(`^${hidden}$`) })
    ).toHaveCount(0)
    await expect(loggedIn.getByText(/no.*result|sin resultados/i)).toBeVisible()
  }

  // A real, unrelated module must still be findable after the above searches.
  await loggedIn.getByPlaceholder(/buscar módulos|search modules/i).fill('patients')
  await expect(
    loggedIn.getByRole('heading', { level: 3, name: /^patients$/ })
  ).toBeVisible()
})
```

Adjust the empty-state text matcher to whatever `t('lists.empty.description')` actually renders in the running locale if the placeholder regex above doesn't match — check `frontend/i18n/locales/*.json` for the exact key if the test fails on that assertion alone.

- [ ] **Step 2: Run the e2e test**

Run: `cd frontend && npx playwright test tests/e2e/settings-modules.spec.ts`
Expected: PASS (all tests in the file, including the two pre-existing ones).

- [ ] **Step 3: Run full frontend verification**

Run, in order, from `frontend/`:
```bash
npx vitest run
npm run lint
npm run typecheck:layers
```
Expected: all three succeed (pre-existing failures unrelated to this change, if any, must be confirmed pre-existing by checking against a clean checkout before attributing them elsewhere).

- [ ] **Step 4: Stage (commit only once the user authorizes it — spec §7)**

```bash
git add frontend/tests/e2e/settings-modules.spec.ts
# git commit -m "test: cover hidden country-specific modules in settings/modules e2e"   # run only with explicit authorization
```

---

## Final report (produce after Task 3 completes)

After all tasks are done and verified, report back to the user with:
1. Exact files touched (should be exactly: `frontend/app/config/hiddenModules.ts`, `frontend/app/composables/useModuleAdmin.ts`, `frontend/tests/config/hiddenModules.test.ts`, `frontend/tests/composables/useModuleAdmin.test.ts`, `frontend/tests/e2e/settings-modules.spec.ts`).
2. Root cause confirmation: all module-admin UI surfaces trace back to `useModuleAdmin().modules`, which is populated solely from `GET /api/v1/modules` inside `refresh()`.
3. The centralized mechanism: `HIDDEN_MODULE_IDS` / `isHiddenModule()` in `frontend/app/config/hiddenModules.ts`, applied once in `useModuleAdmin.refresh()`.
4. Confirmation the four modules are hidden from list/search/counts/pending-banner/detail-modal access.
5. Confirmation backend code, manifests, and module source under `backend/app/modules/{nav_online,sdi_it,sistema_ts,verifactu}/` are untouched (e.g. `git diff --stat` shows no backend paths).
6. Actual test commands run and their actual pass/fail output (per `superpowers:verification-before-completion` — never claim a result without having run it).
7. Remaining limitations: the four modules remain fully reachable via their backend API endpoints and via direct DB/API module-state inspection — this is a frontend visibility change only, not an access-control change, exactly as the spec requires.
8. Reversal steps: delete the module's ID from `HIDDEN_MODULE_IDS` in `frontend/app/config/hiddenModules.ts` (one line per module) and redeploy the frontend — no backend change needed.
