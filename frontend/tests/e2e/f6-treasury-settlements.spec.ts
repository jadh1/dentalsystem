import { test, expect, type Page } from './_fixtures'

/**
 * F6 Task 43 (QA-08): Playwright E2E for the treasury settlement surfaces
 * (Task 15 confirm, Task 18 reverse, Task 33 UI) — E2E cluster 05/06 of the
 * reconstructed mapping (see f6-execution-ledger.md's own Task 43 row for
 * why "E2E-01..17" is reconstructed rather than copied from a lost
 * original list).
 *
 * No `card_clearing` account exists in the seed, and the "New account"
 * dialog itself only ever offers cash/bank (`treasury/CLAUDE.md`'s own
 * "Account routing" section — a card_clearing account is always created
 * just-in-time by the real routing code, never directly by a user). So
 * each test records a real card payment through the Payments module's own
 * UI first (same flow `payments-new-patient-search.spec.ts` already
 * established, swapping the method button from Cash to Card) — this is
 * genuine application behaviour, not a backend shortcut, and is what
 * actually produces the pending clearing entry a settlement confirms.
 *
 * Desktop + mobile viewport + Arabic/RTL, against the live dev stack
 * (seeded demo data — `./scripts/seed-demo.sh`).
 */

async function recordCardPayment(page: Page, amount: string): Promise<void> {
  // A cold first hit on a route can exceed the repo's 15s navigationTimeout
  // default (the same cold-route-compile race root CLAUDE.md documents
  // elsewhere) — generous per-call override rather than relying on test
  // ordering to have already warmed this route up.
  await page.goto('/payments', { timeout: 60_000 })
  const newPaymentBtn = page.getByRole('button', { name: /New payment/i }).first()
  await expect(newPaymentBtn).toBeVisible({ timeout: 15_000 })

  const suffix = `${Date.now()}${Math.floor(Math.random() * 1000)}`
  const firstName = 'E2ECard'
  const lastName = `Patient ${suffix}`

  const searchInput = page.locator('input[data-testid="visual-selector-input"]').first()
  // First real click on this route this run can land before @click is
  // wired up post-hydration (the same warm-up race root CLAUDE.md
  // documents for the login form, already hit once in this program for
  // the accounts cluster's "New account" button) — retry the click
  // itself until the modal genuinely opens.
  await expect(async () => {
    await newPaymentBtn.click()
    await expect(searchInput).toBeVisible({ timeout: 3_000 })
  }).toPass({ timeout: 30_000 })
  await searchInput.fill(`${firstName} ${lastName}`)

  const createRow = page.locator('[data-testid="patient-selector-create-row"]')
  await expect(createRow).toBeVisible({ timeout: 5_000 })
  await createRow.click()

  const createForm = page.locator('[data-testid="patient-selector-create-form"]')
  await expect(createForm).toBeVisible()
  await createForm.locator('[data-testid="patient-selector-create-submit"]').click()

  await expect(page.getByText(`${lastName}, ${firstName}`, { exact: false })).toBeVisible({ timeout: 5_000 })

  const amountInput = page.locator('input[type="number"]').first()
  await amountInput.fill(amount)
  await page.getByRole('button', { name: /^Card$/i }).click()

  const postDone = page.waitForResponse(r =>
    r.url().includes('/api/v1/payments') && r.request().method() === 'POST')
  await page.getByRole('button', { name: new RegExp(`${amount}|record`, 'i') }).last().click()
  expect((await postDone).ok(), 'POST /payments (card) should succeed').toBeTruthy()
  await expect(page.getByText(/Could not record the payment/i)).toHaveCount(0)
}

async function confirmFreshSettlement(page: Page, feeAmount: string): Promise<void> {
  await page.goto('/treasury', { timeout: 60_000 })
  await expect(page.getByRole('heading', { name: 'Treasury' })).toBeVisible({ timeout: 15_000 })

  const confirmBtn = page.getByRole('button', { name: 'Confirm settlement' })
  const dialog = page.getByRole('dialog')
  await expect(async () => {
    await confirmBtn.click()
    await expect(dialog).toBeVisible({ timeout: 3_000 })
  }).toPass({ timeout: 30_000 })

  // Unlike the transfer modal's selects, ConfirmSettlementModal sets no
  // `:placeholder` on either USelectMenu, so there is no accessible name
  // to target pre-selection — both fall back to a generic "Show popup"
  // label, in DOM order (card clearing account first, then bank
  // account). Always re-query `.first()` after each selection rather
  // than indexing by position: once a trigger's own value is picked,
  // its accessible name changes away from "Show popup" to the selected
  // account's name, so the *remaining* unselected trigger naturally
  // becomes the new `.first()` match.
  const unselectedTrigger = dialog.getByRole('button', { name: 'Show popup' })
  await unselectedTrigger.first().click()
  // Exactly one card_clearing account exists (the one the just-recorded
  // card payment auto-created via routing's just-in-time default-account
  // creation) — select whichever single option the dropdown offers
  // rather than hardcoding its currency-suffixed name. Read its label
  // (e.g. "Default card_clearing (EUR)") before clicking — the trigger's
  // own accessible name changes away from "Show popup" the instant it's
  // selected, so re-querying by that name afterward would silently
  // resolve to the *other*, still-unselected trigger instead.
  const clearingOption = page.getByRole('option').first()
  const clearingLabel = await clearingOption.innerText()
  await clearingOption.click()
  await expect(clearingOption).toBeHidden({ timeout: 5_000 })

  // `confirm_settlement` requires both accounts to share one currency
  // (treasury/CLAUDE.md's own "Validation" section) — the seed's "Main
  // checking" predates the currency column and has none set, so it is
  // never a valid pairing here. Derive the required currency from the
  // clearing account's own label instead of hardcoding one, and pick the
  // bank option sharing that same code — "Default bank (<code>)" by the
  // same just-in-time-creation naming convention `routing.py` uses.
  const currencyMatch = clearingLabel.match(/\(([A-Z]{3})\)/)
  if (!currencyMatch) throw new Error(`could not read currency from clearing account label: "${clearingLabel}"`)
  const currencyCode = currencyMatch[1]

  await unselectedTrigger.first().click()
  const bankOption = page.getByRole('option', { name: new RegExp(`\\(${currencyCode}\\)`) })
  await bankOption.click()
  await expect(bankOption).toBeHidden({ timeout: 5_000 })

  // The newly-posted pending entry from the card payment just recorded.
  const pendingCheckbox = dialog.getByRole('checkbox').first()
  await expect(pendingCheckbox).toBeVisible({ timeout: 10_000 })
  await pendingCheckbox.click()

  await dialog.locator('input[inputmode="decimal"]').fill(feeAmount)
  await dialog.getByRole('button', { name: 'Confirm settlement', exact: true }).click()
  await expect(dialog).not.toBeVisible({ timeout: 10_000 })
}

test.describe('treasury — settlements', () => {
  test.use({ role: 'admin' })

  test('desktop: confirm a card settlement and see it in the list', async ({ loggedIn }) => {
    test.setTimeout(90_000)
    await recordCardPayment(loggedIn, '100')
    await confirmFreshSettlement(loggedIn, '5')

    const settlementsList = loggedIn.locator('li', { hasText: 'Confirmed' })
    await expect(settlementsList.first()).toBeVisible({ timeout: 10_000 })
  })

  test('desktop: reverse a settlement with reversal_type=correction', async ({ loggedIn }) => {
    test.setTimeout(90_000)
    await recordCardPayment(loggedIn, '80')
    await confirmFreshSettlement(loggedIn, '4')

    // Settlements list is most-recent-first — the one just confirmed is
    // the first row.
    const settlementsCard = loggedIn.locator('li', { hasText: 'Confirmed' }).first()
    await expect(settlementsCard).toBeVisible({ timeout: 10_000 })
    await settlementsCard.getByRole('button', { name: 'Reverse' }).click()

    const dialog = loggedIn.getByRole('dialog')
    await expect(dialog).toBeVisible({ timeout: 10_000 })

    await dialog.getByRole('button', { name: 'Reversal type' }).click()
    const correctionOption = loggedIn.getByRole('option', { name: /Correction/i })
    await correctionOption.click()
    await expect(correctionOption).toBeHidden({ timeout: 5_000 })

    await dialog.getByRole('button', { name: 'Was the processor fee actually charged?' }).click()
    const noOption = loggedIn.getByRole('option', { name: 'No' })
    await noOption.click()
    await expect(noOption).toBeHidden({ timeout: 5_000 })

    await dialog.getByRole('textbox').last().fill('e2e correction reversal — recorded wrong')
    await dialog.getByRole('button', { name: 'Reverse', exact: true }).click()
    await expect(dialog).not.toBeVisible({ timeout: 10_000 })

    await expect(loggedIn.locator('li', { hasText: 'Reversed' }).first()).toBeVisible({ timeout: 10_000 })
  })

  test('desktop: reverse a settlement with reversal_type=processor_reversal', async ({ loggedIn }) => {
    test.setTimeout(90_000)
    await recordCardPayment(loggedIn, '60')
    await confirmFreshSettlement(loggedIn, '3')

    const settlementsCard = loggedIn.locator('li', { hasText: 'Confirmed' }).first()
    await expect(settlementsCard).toBeVisible({ timeout: 10_000 })
    await settlementsCard.getByRole('button', { name: 'Reverse' }).click()

    const dialog = loggedIn.getByRole('dialog')
    await expect(dialog).toBeVisible({ timeout: 10_000 })

    await dialog.getByRole('button', { name: 'Reversal type' }).click()
    const processorOption = loggedIn.getByRole('option', { name: /Processor reversal/i })
    await processorOption.click()
    await expect(processorOption).toBeHidden({ timeout: 5_000 })

    // Fee-waived amount left blank on purpose (defaults to 0 — "sunk
    // cost unless staff confirm an actual waiver," treasury/CLAUDE.md's
    // own documented default).
    await dialog.getByRole('textbox').last().fill('e2e processor reversal — processor clawed it back')
    await dialog.getByRole('button', { name: 'Reverse', exact: true }).click()
    await expect(dialog).not.toBeVisible({ timeout: 10_000 })

    await expect(loggedIn.locator('li', { hasText: 'Reversed' }).first()).toBeVisible({ timeout: 10_000 })
  })

  test('mobile viewport: settlements list remains usable', async ({ loggedIn }) => {
    await loggedIn.setViewportSize({ width: 375, height: 812 })
    await loggedIn.goto('/treasury')
    await expect(loggedIn.getByRole('heading', { name: 'Treasury' })).toBeVisible({ timeout: 15_000 })
    await expect(loggedIn.getByText('Settlements', { exact: true })).toBeVisible()
    // At least one settlement exists from the desktop tests above (single
    // worker, sequential execution within this file). The settlements
    // list loads asynchronously after the page shell renders — before
    // that resolves there's a brief, legitimate flash of the
    // "No settlements yet." empty state (settlementsLoading defaults
    // false, settlements defaults []) that a bare toHaveCount(0) check
    // can catch mid-flash. Wait for a real settlement row instead.
    await expect(loggedIn.getByText('Confirmed').or(loggedIn.getByText('Reversed')).first()).toBeVisible({ timeout: 10_000 })
    await expect(loggedIn.getByText('No settlements yet.')).toHaveCount(0)
  })
})

test.describe('treasury — settlements Arabic/RTL', () => {
  test.use({ role: 'admin' })

  test.beforeEach(async ({ loggedIn }) => {
    await loggedIn.context().addCookies([
      { name: 'dentisflow_locale', value: 'ar', url: loggedIn.url() || 'http://localhost:3000' }
    ])
  })

  test('settlements card renders in Arabic with dir=rtl', async ({ loggedIn }) => {
    await loggedIn.goto('/treasury')
    await expect(loggedIn.locator('html')).toHaveAttribute('dir', 'rtl', { timeout: 10_000 })
    await expect(loggedIn.getByRole('heading', { name: 'الخزينة' })).toBeVisible({ timeout: 15_000 })
    await expect(loggedIn.getByText('التسويات')).toBeVisible()
  })
})
