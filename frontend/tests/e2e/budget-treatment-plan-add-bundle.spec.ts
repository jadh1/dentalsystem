import { test, expect } from './_fixtures'
import type { Page } from '@playwright/test'

/**
 * "Add bundle" entry points (GitHub #50, DF-49 · B10) — the budget
 * editor (POST /budgets/{id}/bundle-items) and the treatment-plan
 * editor (POST /treatment-plans/{id}/items/bundle). Discount math and
 * server-side expansion are already covered by backend integration
 * tests (test_budget_bundles.py, test_treatment_plan_bundles.py); this
 * spec only proves the UI entry points are wired end to end.
 *
 * Setup (bundle, patient lookup, budget/plan creation) goes through the
 * raw API — same convention as `_fixtures.ts`'s own login() — so the
 * test focuses on the one thing worth driving through the browser: the
 * "Add bundle" button, picker and resulting line items.
 */

const API_BASE = process.env.E2E_API_BASE || 'http://localhost:8000'

/**
 * Double-submit CSRF (ADR 0023): mutating requests must echo the
 * JS-readable ``dp_csrf`` cookie back as ``X-CSRF-Token``. ``useApi()``
 * does this automatically in the app itself; raw `context.request`
 * calls from test setup need it attached by hand or every POST here
 * 403s with "CSRF token missing or invalid".
 */
async function csrfHeaders(page: Page): Promise<{ 'X-CSRF-Token': string }> {
  const cookies = await page.context().cookies()
  const token = cookies.find(c => c.name === 'dp_csrf')?.value ?? ''
  return { 'X-CSRF-Token': token }
}

test.describe('add bundle entry points', () => {
  test.use({ role: 'admin' })

  test('budget editor: adding a bundle creates grouped line items', async ({ loggedIn }) => {
    test.setTimeout(90_000)
    const req = loggedIn.context().request

    const patientsRes = await req.get(`${API_BASE}/api/v1/patients?page_size=1`)
    expect(patientsRes.ok()).toBeTruthy()
    const patientId = (await patientsRes.json()).data[0].id

    const itemsRes = await req.get(`${API_BASE}/api/v1/catalog/items?page_size=2&is_active=true`)
    expect(itemsRes.ok()).toBeTruthy()
    const items = (await itemsRes.json()).data
    expect(items.length).toBeGreaterThanOrEqual(2)

    const membersSubtotal = items.reduce((acc: number, i: { default_price: string }) => acc + Number(i.default_price), 0)
    const bundleName = `E2E Budget Bundle ${Date.now()}`
    const headers = await csrfHeaders(loggedIn)
    const bundleRes = await req.post(`${API_BASE}/api/v1/catalog/bundles`, {
      headers,
      data: {
        names: { en: bundleName },
        bundle_price: Math.max(1, Math.floor(membersSubtotal * 0.9)),
        members: items.map((i: { id: string }) => ({ catalog_item_id: i.id, quantity: 1 }))
      }
    })
    expect(bundleRes.ok()).toBeTruthy()

    const budgetRes = await req.post(`${API_BASE}/api/v1/budget/budgets`, {
      headers,
      data: { patient_id: patientId }
    })
    expect(budgetRes.ok()).toBeTruthy()
    const budgetId = (await budgetRes.json()).data.id

    await loggedIn.goto(`/budgets/${budgetId}`, { timeout: 60_000 })
    await loggedIn.waitForLoadState('networkidle', { timeout: 45_000 })

    await loggedIn.getByTestId('add-bundle-button').click()
    await expect(loggedIn.getByRole('dialog')).toBeVisible()

    await loggedIn.getByTestId('budget-bundle-picker').click()
    await loggedIn.getByText(bundleName, { exact: false }).first().click()
    await expect(loggedIn.getByTestId('budget-bundle-preview')).toBeVisible()

    await loggedIn.getByTestId('budget-add-bundle-submit').click()
    await expect(loggedIn.getByRole('dialog')).not.toBeVisible({ timeout: 10_000 })

    // Both members now appear as grouped line items on the budget.
    for (const item of items) {
      const name = item.names?.en || item.internal_code
      await expect(loggedIn.getByText(name, { exact: false }).first()).toBeVisible({ timeout: 10_000 })
    }
  })

  test('treatment plan editor: adding a bundle expands into independent treatments', async ({ loggedIn }) => {
    test.setTimeout(90_000)
    const req = loggedIn.context().request

    const patientsRes = await req.get(`${API_BASE}/api/v1/patients?page_size=1`)
    expect(patientsRes.ok()).toBeTruthy()
    const patientId = (await patientsRes.json()).data[0].id

    const itemsRes = await req.get(`${API_BASE}/api/v1/catalog/items?page_size=2&is_active=true`)
    expect(itemsRes.ok()).toBeTruthy()
    const items = (await itemsRes.json()).data
    expect(items.length).toBeGreaterThanOrEqual(2)

    const membersSubtotal = items.reduce((acc: number, i: { default_price: string }) => acc + Number(i.default_price), 0)
    const bundleName = `E2E Plan Bundle ${Date.now()}`
    const headers = await csrfHeaders(loggedIn)
    const bundleRes = await req.post(`${API_BASE}/api/v1/catalog/bundles`, {
      headers,
      data: {
        names: { en: bundleName },
        bundle_price: Math.max(1, Math.floor(membersSubtotal * 0.9)),
        members: items.map((i: { id: string }) => ({ catalog_item_id: i.id, quantity: 1 }))
      }
    })
    expect(bundleRes.ok()).toBeTruthy()

    const planRes = await req.post(`${API_BASE}/api/v1/treatment_plan/treatment-plans`, {
      headers,
      data: { patient_id: patientId }
    })
    expect(planRes.ok()).toBeTruthy()
    const planId = (await planRes.json()).data.id

    await loggedIn.goto(`/treatment-plans/${planId}`, { timeout: 60_000 })
    await loggedIn.waitForLoadState('networkidle', { timeout: 45_000 })

    await loggedIn.getByTestId('plan-add-bundle-button').click()
    await expect(loggedIn.getByRole('dialog')).toBeVisible()

    await loggedIn.getByTestId('plan-bundle-picker').click()
    await loggedIn.getByText(bundleName, { exact: false }).first().click()
    await expect(loggedIn.getByTestId('plan-bundle-preview')).toBeVisible()

    await loggedIn.getByTestId('plan-add-bundle-submit').click()
    await expect(loggedIn.getByRole('dialog')).not.toBeVisible({ timeout: 10_000 })

    // Scoped to the plan's own item rows (PlanTreatmentList.vue's
    // `.plan-item`) — a page-wide getByText(name) also matches the same
    // catalog item's name inside the odontogram tooth-treatment picker's
    // hidden option list, which Playwright's toBeVisible() correctly
    // rejects but which the previous unscoped locator could still race
    // against (14 matches for one name observed in CI).
    const planItems = loggedIn.locator('.plan-item')
    for (const item of items) {
      const name = item.names?.en || item.internal_code
      await expect(planItems.filter({ hasText: name }).first()).toBeVisible({ timeout: 10_000 })
    }
  })
})
