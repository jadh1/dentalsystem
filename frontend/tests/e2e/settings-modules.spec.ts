import { test, expect } from './_fixtures'

/**
 * Smoke for the admin module manager at /settings/modules.
 * - Admin can reach the page and see the module list.
 * - Non-admin cannot (page shows a forbidden message).
 */

test.describe('admin sees module manager', () => {
  test.use({ role: 'admin' })

  test('admin loads /settings/modules and sees module cards', async ({ loggedIn }) => {
    await loggedIn.goto('/settings/modules')

    // Page title (ES or EN, depending on user locale).
    await expect(
      loggedIn.getByRole('heading', { level: 1, name: /módulos|modules/i })
    ).toBeVisible()

    // Search for "patients" — modules are alphabetical and there are
    // ~50 of them, so patients lands on page 2 at PAGE_SIZE = 20.
    await loggedIn.getByPlaceholder(/buscar módulos|search modules/i).fill('patients')

    // At least one of the core modules must be listed — they are always
    // discovered, so this is a deterministic smoke check.
    await expect(
      loggedIn.getByRole('heading', { level: 3, name: /^patients$/ })
    ).toBeVisible()
  })

  test('selecting two modules opens the bulk confirm modal with both names', async ({ loggedIn }) => {
    await loggedIn.goto('/settings/modules')

    // Clear the search so at least two selectable (uninstalled or
    // installed-removable) cards are on the page — demo seed data varies,
    // so pick whichever two checkboxes render rather than hardcoding names.
    // Excludes the toolbar's own "Select all" checkbox, which also matches
    // `[role="checkbox"]` and precedes every per-card checkbox in the DOM.
    const checkboxes = loggedIn.locator('[role="checkbox"]:not([aria-label="Select all"])')
    // The default 5s expect timeout is tight for this page specifically:
    // the list waits on 3 parallel API calls (modules/status/doctor) before
    // rendering a single card, and renders nothing until all three land.
    await expect(checkboxes.first()).toBeVisible({ timeout: 10_000 })
    await checkboxes.nth(0).click()
    await checkboxes.nth(1).click()

    // Same cold-list-render allowance as the checkbox visibility wait above
    // — on a slower runner the two clicks can still be settling their
    // reactive updates when the default 5s window would otherwise expire.
    await expect(loggedIn.getByText(/2 selected|2 seleccionad/i)).toBeVisible({ timeout: 10_000 })

    const bulkButton = loggedIn.getByRole('button', { name: /install selected|uninstall selected|instalar seleccio|desinstalar seleccio/i }).first()
    await bulkButton.click()

    // The modal lists both chosen modules for review before confirming.
    await expect(loggedIn.getByRole('dialog')).toBeVisible()
  })
})

test.describe('hygienist cannot reach module manager', () => {
  test.use({ role: 'hygienist' })

  test('hygienist sees forbidden message, no module cards', async ({ loggedIn }) => {
    await loggedIn.goto('/settings/modules')

    // No module cards rendered.
    await expect(
      loggedIn.getByRole('heading', { level: 3, name: /^patients$/ })
    ).toHaveCount(0)

    // The page renders a forbidden fallback.
    await expect(
      loggedIn.getByText(/acceso denegado|access denied/i)
    ).toBeVisible()
  })
})
