import { test, expect } from './_fixtures'

// Seed patient 0's name is locale-dependent (backend/app/seeds/demo_data.py
// PATIENTS_I18N[0]) — "Ethan Miller" only under the `en` seed locale. CI's
// e2e job seeds with `--lang es` (ci.yml's own "Seed demo data" step), which
// names this same patient "Pablo Fernández García" instead — this test
// hardcoded the `en` name regardless, so the search never matched anything
// under the locale CI actually seeds with.
const PATIENT_SEARCH = 'Fernández'
const PATIENT_RESULT_TEXT = 'Fernández García, Pablo'

test.describe('invoice — new invoice modal', () => {
  test.use({ role: 'admin' })

  test('admin opens the New Invoice modal without leaving /invoices', async ({ loggedIn }) => {
    test.setTimeout(90_000)
    await loggedIn.goto('/invoices', { timeout: 60_000 })
    await loggedIn.waitForLoadState('networkidle', { timeout: 45_000 })

    const newInvoiceBtn = loggedIn.getByRole('button', { name: /Nueva factura|New invoice/i }).first()
    await expect(newInvoiceBtn).toBeEnabled({ timeout: 10_000 })
    await newInvoiceBtn.click()

    await expect(loggedIn).toHaveURL(/\/invoices$/)

    const dialog = loggedIn.getByRole('dialog')
    await expect(dialog).toBeVisible({ timeout: 10_000 })
    await expect(dialog.getByText(/Nueva factura|New invoice/i).first()).toBeVisible()

    const searchInput = dialog.locator('input[data-testid="visual-selector-input"]').first()
    await expect(searchInput).toBeVisible({ timeout: 15_000 })
    await searchInput.fill(PATIENT_SEARCH)

    const result = loggedIn.getByText(PATIENT_RESULT_TEXT, { exact: false })
    await expect(result).toBeVisible({ timeout: 10_000 })
    await result.click()

    const addItemBtn = dialog.getByRole('button', { name: /Añadir|Add item/i }).first()
    await expect(addItemBtn).toBeVisible({ timeout: 5_000 })

    const cancelBtn = dialog.getByRole('button', { name: /Cancelar|Cancel/i })
    await expect(cancelBtn).toBeVisible()
    const createBtn = dialog.getByRole('button', { name: /Crear borrador|Create draft/i })
    await expect(createBtn).toBeVisible()
    await expect(createBtn).toBeDisabled()

    // Add a line item through the nested item modal.
    await addItemBtn.click()
    const itemDialog = loggedIn.getByRole('dialog').last()
    await expect(itemDialog).toBeVisible({ timeout: 10_000 })

    const treatmentSearch = itemDialog.locator('input[data-testid="visual-selector-input"]').first()
    await expect(treatmentSearch).toBeVisible({ timeout: 15_000 })
    await treatmentSearch.fill('Follow-up')

    const treatmentResult = loggedIn.getByText('Follow-up', { exact: false }).last()
    await expect(treatmentResult).toBeVisible({ timeout: 10_000 })
    await treatmentResult.click()

    const addItemConfirmBtn = itemDialog.getByRole('button', { name: /Añadir|Add item/i }).last()
    await expect(addItemConfirmBtn).toBeEnabled({ timeout: 5_000 })
    await addItemConfirmBtn.click()

    await expect(dialog.getByText('Follow-up', { exact: false })).toBeVisible({ timeout: 10_000 })
    await expect(createBtn).toBeEnabled({ timeout: 5_000 })

    // Create the draft and confirm navigation to the new invoice.
    await createBtn.click()
    await expect(loggedIn).toHaveURL(/\/invoices\/[0-9a-f-]+$/, { timeout: 15_000 })
    await expect(loggedIn.getByRole('dialog')).toHaveCount(0)
  })
})
