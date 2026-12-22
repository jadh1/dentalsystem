import { test, expect } from './_fixtures'

/**
 * "New quote" is a modal now (NewBudgetModal.vue), not a full-page
 * navigation to /budgets/new. Regression coverage for the conversion:
 * clicking the button must open a dialog over the current page (no
 * navigation away from /budgets), and a successful create must close
 * the modal and land on the new quote's own page.
 */

// Seed patient 0's name is locale-dependent (backend/app/seeds/demo_data.py
// PATIENTS_I18N[0]) — "Ethan Miller" only under the `en` seed locale. CI's
// e2e job seeds with `--lang es` (ci.yml's own "Seed demo data" step), which
// names this same patient "Pablo Fernández García" instead — this test
// hardcoded the `en` name regardless, so the search never matched anything
// under the locale CI actually seeds with.
const PATIENT_SEARCH = 'Fernández'
const PATIENT_RESULT_TEXT = 'Fernández García, Pablo'

test.describe('budget — new quote modal', () => {
  test.use({ role: 'admin' })

  test('admin creates a quote from the modal without leaving /budgets', async ({ loggedIn }) => {
    // /budgets + its modal chunk compile on demand on a cold dev-server
    // hit — same reasoning as agenda-quick-patient-create.spec.ts's own
    // 90s bump, not flakiness.
    test.setTimeout(90_000)
    await loggedIn.goto('/budgets', { timeout: 60_000 })
    await loggedIn.waitForURL(/\/budgets$/, { timeout: 15_000 })
    await loggedIn.waitForLoadState('networkidle', { timeout: 45_000 })

    const newQuoteBtn = loggedIn.getByRole('button', { name: /Nuevo presupuesto|New quote/i }).first()
    await expect(newQuoteBtn).toBeEnabled({ timeout: 10_000 })
    await newQuoteBtn.click()

    // Still on /budgets — this is a modal, not a page navigation.
    await expect(loggedIn).toHaveURL(/\/budgets$/)

    const dialog = loggedIn.getByRole('dialog')
    await expect(dialog).toBeVisible({ timeout: 10_000 })
    await expect(dialog.getByText(/Nuevo presupuesto|New quote/i).first()).toBeVisible()

    const searchInput = dialog.locator('input[data-testid="visual-selector-input"]').first()
    await expect(searchInput).toBeVisible({ timeout: 15_000 })
    await searchInput.fill(PATIENT_SEARCH)

    // Page-scoped, not dialog-scoped: the search-results dropdown
    // teleports to <body> (same pattern as every other Reka UI popover
    // in this app) to escape the modal's own overflow/z-index, so it
    // isn't a DOM descendant of the dialog despite rendering visually
    // over it.
    const result = loggedIn.getByText(PATIENT_RESULT_TEXT, { exact: false })
    await expect(result).toBeVisible({ timeout: 10_000 })
    await result.click()

    const submitBtn = dialog.getByRole('button', { name: /Crear y añadir tratamientos|Create and add treatments/i })
    await expect(submitBtn).toBeEnabled({ timeout: 5_000 })
    await submitBtn.click()

    // Success: modal closes and the app lands on the new quote's own page.
    await expect(dialog).not.toBeVisible({ timeout: 10_000 })
    await loggedIn.waitForURL(/\/budgets\/[0-9a-f-]{36}/, { timeout: 10_000 })
  })

  test('cancelling the modal closes it without navigating or submitting', async ({ loggedIn }) => {
    // Route is already warm from the previous test in this file, but
    // keep the same generous margin for a standalone run.
    test.setTimeout(90_000)
    await loggedIn.goto('/budgets', { timeout: 60_000 })
    await loggedIn.waitForLoadState('networkidle', { timeout: 45_000 })

    const newQuoteBtn = loggedIn.getByRole('button', { name: /Nuevo presupuesto|New quote/i }).first()
    await newQuoteBtn.click()

    const dialog = loggedIn.getByRole('dialog')
    await expect(dialog).toBeVisible({ timeout: 10_000 })

    const cancelBtn = dialog.getByRole('button', { name: /Cancelar|Cancel/i })
    await cancelBtn.click()

    await expect(dialog).not.toBeVisible({ timeout: 5_000 })
    await expect(loggedIn).toHaveURL(/\/budgets$/)
  })
})
