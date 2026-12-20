import { test, expect } from './_fixtures'

/**
 * Custom-role management end-to-end (Phase 6, E5-frontend — named
 * alongside clinic switching, responsive/RTL).
 *
 * Covers the real browser flow through `RolesPage.vue` (B19): create a
 * custom role with specific permissions, see it listed, edit its
 * permissions, delete it. Role *assignment* to a user is deliberately
 * NOT exercised here — `UsersPage.vue`'s role dropdown still only
 * offers the 5 hardcoded system roles (`useUsers.ts`'s `availableRoles`,
 * confirmed not yet widened — tracked separately as "dynamic custom-role
 * employee assignment," a distinct, not-yet-built capability). Testing
 * assignment through that UI today would be testing a capability that
 * doesn't exist yet, not this one's actual scope.
 */

test.describe('custom role management', () => {
  test.use({ role: 'admin' })

  test('create, edit permissions, and delete a custom role end-to-end', async ({ loggedIn }) => {
    await loggedIn.goto('/settings/people/roles')
    await loggedIn.waitForLoadState('networkidle')

    await expect(loggedIn.getByRole('button', { name: /new role/i })).toBeVisible({ timeout: 10_000 })

    const roleName = `e2e_role_${Date.now().toString().slice(-8)}`

    // --- Create ---
    await loggedIn.getByRole('button', { name: /new role/i }).click()
    const dialog = loggedIn.getByRole('dialog')
    await expect(dialog).toBeVisible({ timeout: 5_000 })
    await dialog.getByLabel(/^name$/i).fill(roleName)
    // Grant exactly one real, known-to-exist permission so the role is
    // meaningfully scoped, not an empty no-op role. Each checkbox's
    // accessible name resolves to the UFormField's own outer
    // "Permissions" label, not the individual permission code (Nuxt
    // UI's checkbox-in-a-list accessible-name computation), so the
    // reliable way to target one specific permission is its own
    // `<label>` text, clicking which toggles the paired checkbox
    // (standard label/input association) — not `getByRole('checkbox',
    // { name })`, which can't disambiguate between them.
    await dialog.locator('label', { hasText: /^patients\.read$/ }).click()
    await dialog.getByRole('button', { name: /^save$/i }).click()
    await expect(dialog).toBeHidden({ timeout: 10_000 })

    // --- Listed ---
    // Each role's row is one `.flex.items-center.justify-between` div in
    // the list (RolesPage.vue's own `v-for`) — scoping to that specific
    // class combination, not a bare `div` with matching text, since an
    // unscoped filter also matches high-level page-wrapper divs that
    // happen to contain both the role name and the word "custom"
    // (the page's own subtitle mentions "custom roles").
    const roleRow = loggedIn.locator('div.flex.items-center.justify-between', { hasText: roleName }).first()
    await expect(roleRow).toBeVisible({ timeout: 10_000 })
    await expect(roleRow.getByText('Custom', { exact: true })).toBeVisible()

    // --- Edit: add a second permission ---
    await roleRow.getByRole('button', { name: /edit/i }).click()
    const editDialog = loggedIn.getByRole('dialog')
    await expect(editDialog).toBeVisible({ timeout: 5_000 })
    await editDialog.locator('label', { hasText: /^patients\.write$/ }).click()
    await editDialog.getByRole('button', { name: /^save$/i }).click()
    await expect(editDialog).toBeHidden({ timeout: 10_000 })

    // Permission count label reflects the edit (2 permissions now).
    await expect(roleRow.getByText(/2 permissions/i)).toBeVisible({ timeout: 10_000 })

    // --- Delete ---
    await roleRow.getByRole('button', { name: /delete/i }).click()
    const confirmDialog = loggedIn.getByRole('dialog')
    await expect(confirmDialog).toBeVisible({ timeout: 5_000 })
    await confirmDialog.getByRole('button', { name: /delete/i }).click()
    await expect(confirmDialog).toBeHidden({ timeout: 10_000 })
    await expect(loggedIn.getByText(roleName, { exact: true })).toHaveCount(0, { timeout: 10_000 })
  })

  test('a rejected save (system-role name collision) keeps the editor open with the draft intact', async ({ loggedIn }) => {
    // GitHub #143 (DF-142): this test used to be titled as covering
    // "a non-admin role manager cannot grant a permission they do not
    // themselves hold" (E5-dep.role_grant_confinement) but never
    // actually exercised that — admin@demo.clinic holds '*' and can
    // grant anything, so no permission-confinement rejection is
    // reachable from this session at all. What it really drove was a
    // role-name collision (409), which is a real, useful rejection
    // path in its own right — retitled to describe that accurately.
    // Permission-confinement itself already has backend-level coverage
    // in test_rbac_privilege_escalation.py; a genuine browser-level
    // version of it needs a second, lesser-privileged login, which
    // this fixture doesn't provide today — tracked separately, not
    // silently claimed here.
    await loggedIn.goto('/settings/people/roles')
    await loggedIn.waitForLoadState('networkidle')
    await expect(loggedIn.getByRole('button', { name: /new role/i })).toBeVisible({ timeout: 10_000 })

    await loggedIn.getByRole('button', { name: /new role/i }).click()
    const dialog = loggedIn.getByRole('dialog')
    await dialog.getByLabel(/^name$/i).fill('admin')
    await dialog.getByRole('button', { name: /^save$/i }).click()

    // 'admin' is a system role name — the backend's own 409 "system
    // role name; choose another" must surface as a real, visible error
    // toast (`useRoles.ts`'s `createRole` catches and toasts, then
    // returns null — it never re-throws).
    await expect(
      loggedIn.locator('[role="alert"]', { hasText: /system role/i })
    ).toBeVisible({ timeout: 5_000 })

    // GitHub #143's actual fix: `RolesPage.vue`'s `saveRole()` used to
    // close the editor unconditionally, discarding the draft on every
    // rejection — including this one. A rejected save (a null return
    // from `createRole`) must now leave the dialog open, with the
    // offending name still in the field, so the admin can correct it
    // in place instead of having to start over.
    await expect(dialog).toBeVisible()
    await expect(dialog.getByLabel(/^name$/i)).toHaveValue('admin')

    // Confirm no duplicate "admin" role was actually created — only the
    // one real system role's row exists (its label is the translated
    // "Administrator", not the raw string "admin"; a second, rejected
    // custom role would have shown up literally as "admin").
    await dialog.getByRole('button', { name: /^cancel$/i }).click()
    await expect(dialog).toBeHidden({ timeout: 5_000 })
    await expect(loggedIn.getByText('admin', { exact: true })).toHaveCount(0)
  })
})
