import { test, expect, type Locator } from './_fixtures'

/**
 * Regression coverage for the UInput width defect family (Stage A of the
 * core-system-stabilization roadmap; master ledger §Q.41/§Q.46). Nuxt
 * UI's generated UInput theme wraps the control in
 * `slots.root: "relative inline-flex items-center"` — no width at all —
 * the same defect category as the already-fixed USelect/USelectMenu bug
 * covered by the sibling dropdown-width.spec.ts. This spec checks real
 * rendered geometry (bounding boxes), not source: each assertion fails
 * if a future edit strips the `w-full` class and the input goes back to
 * hugging the browser's intrinsic input size regardless of its
 * container.
 *
 * Covers the originally-identified email-input sites (the ones that
 * first surfaced this defect) plus a sample of the broader codebase-wide
 * fix, matching dropdown-width.spec.ts's own sampling approach rather
 * than exhaustively re-testing all 160 statically-guarded sites (that
 * job belongs to uinput-width-convention.test.ts).
 */

const API_BASE = process.env.E2E_API_BASE || 'http://localhost:8000'

/** Same UFormField anchor pattern as dropdown-width.spec.ts. */
async function fieldControl(scope: Locator, labelText: string | RegExp): Promise<Locator> {
  const label = scope.locator('label', { hasText: labelText }).first()
  await label.waitFor({ state: 'visible', timeout: 10_000 })
  const fieldRoot = label.locator('xpath=ancestor::div[@data-slot="root"][1]')
  return fieldRoot.locator('button, input').first()
}

async function expectFillsOwnRow(scope: Locator, fieldLabel: string | RegExp, tolerancePx = 4) {
  const label = scope.locator('label', { hasText: fieldLabel }).first()
  await label.waitFor({ state: 'visible', timeout: 10_000 })
  const fieldRoot = label.locator('xpath=ancestor::div[@data-slot="root"][1]')
  const control = fieldRoot.locator('input').first()
  const [controlBox, rootBox] = await Promise.all([control.boundingBox(), fieldRoot.boundingBox()])
  if (!controlBox || !rootBox) throw new Error(`no bounding box for "${fieldLabel}" field`)
  expect(
    Math.abs(controlBox.width - rootBox.width),
    `expected "${fieldLabel}" input (${controlBox.width}px) to fill its own field row (${rootBox.width}px)`
  ).toBeLessThanOrEqual(tolerancePx)
}

async function firstPatientId(page: import('./_fixtures').Page): Promise<string> {
  const res = await page.context().request.get(`${API_BASE}/api/v1/patients?page=1&page_size=1`)
  if (!res.ok()) throw new Error(`failed to list patients: ${res.status()} ${await res.text()}`)
  const body = (await res.json()) as { data: Array<{ id: string }> }
  const id = body.data[0]?.id
  if (!id) throw new Error('no seeded patient to open')
  return id
}

test.describe('UInput width — form-row consumers fill their row', () => {
  test.use({ role: 'admin' })

  test('patient demographics modal: email field fills its own field row (the originally-reported bug)', async ({ loggedIn }) => {
    test.setTimeout(60_000)
    const patientId = await firstPatientId(loggedIn)
    await loggedIn.goto(`/patients/${patientId}`)
    await loggedIn.waitForURL(/\/patients\/[0-9a-f-]+/, { timeout: 20_000 })
    await loggedIn.waitForLoadState('networkidle', { timeout: 20_000 })

    const editBtn = loggedIn.getByRole('button', { name: /edit patient/i })
    await expect(editBtn).toBeEnabled({ timeout: 10_000 })
    await editBtn.click()
    const dialog = loggedIn.getByRole('dialog')
    await expect(dialog).toBeVisible({ timeout: 10_000 })

    await expectFillsOwnRow(dialog, /^email$/i)
    await expectFillsOwnRow(dialog, /first name/i)
  })

  test('settings → users edit modal: email field fills its own field row (the other originally-reported bug)', async ({ loggedIn }) => {
    test.setTimeout(60_000)
    await loggedIn.goto('/settings/people/users')
    await loggedIn.waitForLoadState('networkidle', { timeout: 30_000 })

    await loggedIn.getByRole('button', { name: /edit user/i }).first().click()
    const dialog = loggedIn.getByRole('dialog')
    await expect(dialog).toBeVisible({ timeout: 10_000 })

    await expectFillsOwnRow(dialog, /^email$/i)
    await expectFillsOwnRow(dialog, /first name/i)
  })

  test('clinic info settings: name and tax ID fields fill their own field row', async ({ loggedIn }) => {
    test.setTimeout(60_000)
    await loggedIn.goto('/settings/general/clinic')
    await loggedIn.waitForLoadState('networkidle', { timeout: 30_000 })

    const editBtn = loggedIn.getByRole('button', { name: /edit/i }).first()
    if (await editBtn.isVisible({ timeout: 5_000 }).catch(() => false)) {
      await editBtn.click()
    }

    const form = loggedIn.locator('form').first()
    await expectFillsOwnRow(form, /clinic name|^name$/i)
    await expectFillsOwnRow(form, /tax id/i)
  })

  test('clinic info settings: email field width is stable before and after typing', async ({ loggedIn }) => {
    test.setTimeout(60_000)
    await loggedIn.goto('/settings/general/clinic')
    await loggedIn.waitForLoadState('networkidle', { timeout: 30_000 })

    const editBtn = loggedIn.getByRole('button', { name: /edit/i }).first()
    if (await editBtn.isVisible({ timeout: 5_000 }).catch(() => false)) {
      await editBtn.click()
    }

    const form = loggedIn.locator('form').first()
    const emailInput = await fieldControl(form, /^email$/i)
    const before = (await emailInput.boundingBox())?.width
    await emailInput.fill('test-regression@example.com')
    const after = (await emailInput.boundingBox())?.width
    expect(before).toBeDefined()
    expect(after).toBeDefined()
    if (before && after) {
      expect(Math.abs(after - before)).toBeLessThanOrEqual(2)
    }
  })
})
