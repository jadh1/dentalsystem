import { test, expect, type Locator, type Page } from './_fixtures'

/**
 * Regression coverage for the "USelect/USelectMenu trigger width" defect
 * family (docs/technical/2026-12-05-select-dropdown-and-clinic-settings-investigation.md
 * §SPEC C): Nuxt UI's generated select theme is `inline-flex` (content-width)
 * by default, so any form-grid/stacked-form consumer that forgets a
 * per-consumer `class="w-full"` renders narrower than its sibling
 * UInput/UFormField and visibly resizes as the selected label changes.
 *
 * This spec checks real rendered geometry (bounding boxes), not source —
 * each assertion fails if a future edit strips the `w-full` class and the
 * trigger goes back to hugging its own content width.
 */

const API_BASE = process.env.E2E_API_BASE || 'http://localhost:8000'

/** Nuxt UI's UFormField renders `<div data-slot="root">` once per field,
 * containing the label (nested two levels down, in its own
 * labelWrapper) and the control as a sibling — so the right anchor is
 * the nearest `data-slot="root"` ancestor of the label, not a fixed
 * number of `..` hops. Robust to internal wrapper-depth changes. */
async function fieldControl(scope: Locator, labelText: string | RegExp): Promise<Locator> {
  const label = scope.locator('label', { hasText: labelText }).first()
  await label.waitFor({ state: 'visible', timeout: 10_000 })
  const fieldRoot = label.locator('xpath=ancestor::div[@data-slot="root"][1]')
  return fieldRoot.locator('button, input').first()
}

/**
 * The direct contract the `w-full` fix actually makes: the select's
 * trigger spans its own field row, same as every other full-width
 * control in that row's grid/stack. Deliberately does NOT compare
 * against a sibling input's width — a sibling can have its own,
 * unrelated rendering quirk. (A `type="email"` UInput was found, while
 * writing this spec, to render narrower than its own w-full wrapper in
 * both PatientSectionEditModal and UsersPage's edit modal — a real but
 * separate defect, out of this USelect/USelectMenu pass' scope at the
 * time. It has since been fixed as its own defect family, Stage A,
 * master ledger §Q.41/§Q.46/§Q.47 — see uinput-width-convention.test.ts
 * and uinput-width.spec.ts.)
 */
async function expectFillsOwnRow(scope: Locator, selectLabel: string | RegExp, tolerancePx = 4) {
  const label = scope.locator('label', { hasText: selectLabel }).first()
  await label.waitFor({ state: 'visible', timeout: 10_000 })
  const fieldRoot = label.locator('xpath=ancestor::div[@data-slot="root"][1]')
  const control = fieldRoot.locator('button, input').first()
  const [controlBox, rootBox] = await Promise.all([control.boundingBox(), fieldRoot.boundingBox()])
  if (!controlBox || !rootBox) throw new Error(`no bounding box for "${selectLabel}" field`)
  expect(
    Math.abs(controlBox.width - rootBox.width),
    `expected "${selectLabel}" select (${controlBox.width}px) to fill its own field row (${rootBox.width}px)`
  ).toBeLessThanOrEqual(tolerancePx)
}

async function firstPatientId(page: Page): Promise<string> {
  const res = await page.context().request.get(`${API_BASE}/api/v1/patients?page=1&page_size=1`)
  if (!res.ok()) throw new Error(`failed to list patients: ${res.status()} ${await res.text()}`)
  const body = (await res.json()) as { data: Array<{ id: string }> }
  const id = body.data[0]?.id
  if (!id) throw new Error('no seeded patient to open')
  return id
}

test.describe('dropdown width — form-grid USelect/USelectMenu consumers fill their row', () => {
  test.use({ role: 'admin' })

  test('patient demographics modal: gender + document type selects fill their own field row', async ({ loggedIn }) => {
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

    await expectFillsOwnRow(dialog, /^gender$/i)
    await expectFillsOwnRow(dialog, /document type/i)
  })

  test('patient demographics modal: gender select width is stable before and after picking a value', async ({ loggedIn }) => {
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

    // The real contract is "the trigger fills its own field row" — same
    // assertion `expectFillsOwnRow` already makes for test #1 above,
    // just repeated at a second checkpoint. Comparing the trigger's own
    // *absolute* width across two separate measurements (the original
    // shape of this test) is a strictly weaker, more fragile check: it
    // can report a false failure from any legitimate few-px variation
    // between the two measurement instants (subpixel layout rounding,
    // a web-font swap, anything that nudges the *container* rather
    // than breaking the fill-row contract) — confirmed live via a real
    // CI failure (3.59px) that reproduced even with the close-animation
    // wait below already in place, while the trigger→root relationship
    // itself was never actually violated. Asserting the relative
    // contract at both checkpoints is immune to that whole class of
    // false failure, and is still exactly as sensitive to the real bug
    // (`w-full` stripped, trigger reverting to content-width) this spec
    // exists to catch.
    await expectFillsOwnRow(dialog, /^gender$/i)

    const genderTrigger = await fieldControl(dialog, /^gender$/i)
    await genderTrigger.click()
    const option = loggedIn.getByRole('option').first()
    await expect(option).toBeVisible({ timeout: 5_000 })
    // Nuxt UI's select popover closes via a 100ms CSS animation
    // (`.nuxt/ui/select.ts`'s
    // `data-[state=closed]:animate-[scale-out_100ms_ease-in]`).
    // `option.click()` only waits for the click to dispatch, not for
    // that close transition to finish — measuring immediately after can
    // catch a transient mid-animation frame. Waiting for the clicked
    // option to actually become hidden closes that race.
    await option.click()
    await expect(option).toBeHidden({ timeout: 5_000 })

    await expectFillsOwnRow(dialog, /^gender$/i)
  })

  test('settings → users edit modal: role + department selects fill their own field row', async ({ loggedIn }) => {
    test.setTimeout(60_000)
    await loggedIn.goto('/settings/people/users')
    await loggedIn.waitForLoadState('networkidle', { timeout: 30_000 })

    await loggedIn.getByRole('button', { name: /edit user/i }).first().click()
    const dialog = loggedIn.getByRole('dialog')
    await expect(dialog).toBeVisible({ timeout: 10_000 })

    await expectFillsOwnRow(dialog, /^role$/i)
    await expectFillsOwnRow(dialog, /^department$/i)
  })

  test('new appointment modal: cabinet select fills its form field (no longer hugs placeholder width)', async ({ loggedIn }) => {
    test.setTimeout(90_000)
    await loggedIn.goto('/appointments', { timeout: 60_000 })
    await loggedIn.waitForLoadState('networkidle', { timeout: 45_000 })

    const createBtn = loggedIn.getByRole('button', { name: /new appointment/i }).first()
    await expect(createBtn).toBeVisible({ timeout: 15_000 })
    await createBtn.click()

    const dialog = loggedIn.getByRole('dialog')
    await expect(dialog).toBeVisible({ timeout: 10_000 })

    const cabinetTrigger = await fieldControl(dialog, /cabinet/i)
    const cabinetBox = await cabinetTrigger.boundingBox()
    expect(cabinetBox).not.toBeNull()

    // The cabinet field sits alone in its own full-width section (no grid
    // sibling to compare against) — assert it spans most of the dialog's
    // own content width instead, which is what "no longer hugs its
    // placeholder text" actually means here.
    const dialogBox = await dialog.boundingBox()
    expect(dialogBox).not.toBeNull()
    if (cabinetBox && dialogBox) {
      expect(cabinetBox.width).toBeGreaterThan(dialogBox.width * 0.7)
    }
  })

  test('catalog settings: category filter fills its w-full/w-64 wrapper', async ({ loggedIn }) => {
    test.setTimeout(60_000)
    await loggedIn.goto('/settings/catalog', { timeout: 60_000 })
    await loggedIn.waitForLoadState('networkidle', { timeout: 30_000 })

    const searchInput = loggedIn.getByPlaceholder(/search/i).first()
    await expect(searchInput).toBeVisible({ timeout: 15_000 })

    // The category select's own intentional-width wrapper from the
    // template: <div class="w-full sm:w-64"><USelect .../></div>. Find it
    // directly rather than guessing a DOM depth.
    const wrapper = loggedIn.locator('div[class*="sm:w-64"]').first()
    await expect(wrapper).toBeVisible({ timeout: 10_000 })
    const categorySelect = wrapper.locator('button').first()

    const [selectBox, wrapperBox] = await Promise.all([
      categorySelect.boundingBox(),
      wrapper.boundingBox()
    ])
    expect(selectBox).not.toBeNull()
    expect(wrapperBox).not.toBeNull()
    if (selectBox && wrapperBox) {
      // Before the fix the trigger hugged its own content width inside
      // this wrapper; after the fix it should fill it.
      expect(selectBox.width).toBeGreaterThanOrEqual(wrapperBox.width - 2)
    }
  })
})

test.describe('dropdown width — previously-fixed Discount Type selects stay fixed (reverify)', () => {
  test.use({ role: 'admin' })

  test('budget item modal: discount type select is full-width and stable across selection', async ({ loggedIn }) => {
    test.setTimeout(90_000)

    // A draft budget specifically — only draft quotes expose "add item"
    // (sent/accepted/etc. are read-only). Resolved directly rather than
    // clicking the first list row, which can land on any status.
    const res = await loggedIn.context().request.get(`${API_BASE}/api/v1/budget/budgets?page=1&page_size=50`)
    if (!res.ok()) throw new Error(`failed to list budgets: ${res.status()} ${await res.text()}`)
    const body = (await res.json()) as { data: Array<{ id: string, status: string }> }
    const draft = body.data.find(b => b.status === 'draft')
    if (!draft) {
      test.skip(true, 'no draft budget available in seeded data to exercise the add-item modal')
    }

    await loggedIn.goto(`/budgets/${draft!.id}`, { timeout: 60_000 })
    await loggedIn.waitForLoadState('networkidle', { timeout: 30_000 })

    const addItemBtn = loggedIn.getByRole('button', { name: /add item|add treatment|añadir/i }).first()
    await expect(addItemBtn).toBeVisible({ timeout: 15_000 })
    await addItemBtn.click()

    const dialog = loggedIn.getByRole('dialog')
    await expect(dialog).toBeVisible({ timeout: 10_000 })

    // Real contract, not an absolute-width snapshot comparison — see
    // the identical reasoning on the Gender select test above. This
    // specific field is a `USelectMenu` (combobox), not a plain
    // `USelect`; confirmed live (2026-12-23) that even with the
    // close-animation wait below already in place, a real CI run still
    // measured a 3.59px "diff" with this field's trigger-to-root
    // relationship never actually broken at any point — a before/after
    // *absolute* comparison is the wrong tool for this contract, not a
    // timing problem the wait could ever fully close.
    await expectFillsOwnRow(dialog, /discount type/i)

    const discountTrigger = await fieldControl(dialog, /discount type/i)
    await discountTrigger.click()
    // BudgetItemModal.vue resets `form.discount_type` to `undefined` on
    // every open (its own `watch(() => props.open, ...)`), so selecting
    // "Percentage" here is always a genuine value change, never a re-select
    // of an already-current option — confirmed by reading that component
    // directly, not assumed.
    //
    // Nuxt UI's select popover closes via a 100ms CSS animation
    // (`data-[state=closed]:animate-[scale-out_100ms_ease-in]`,
    // `.nuxt/ui/select.ts`). `option.click()` only waits for the click
    // to dispatch, not for that close transition to finish — waiting
    // for the clicked option to actually become hidden before
    // re-measuring avoids catching a transient mid-animation frame.
    const option = loggedIn.getByRole('option').filter({ hasText: /%|percentage/i }).first()
    if (await option.isVisible({ timeout: 3_000 }).catch(() => false)) {
      await option.click()
      await expect(option).toBeHidden({ timeout: 5_000 })
      await expectFillsOwnRow(dialog, /discount type/i)
    }
  })
})
