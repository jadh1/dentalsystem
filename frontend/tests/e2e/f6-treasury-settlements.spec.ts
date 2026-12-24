import { test, expect } from './_fixtures'
import { recordCardPayment, confirmFreshSettlement } from './_treasury-settlement-helpers'

/**
 * F6 Task 43 (QA-08): Playwright E2E for the treasury settlement surfaces
 * (Task 15 confirm, Task 18 reverse, Task 33 UI) — E2E cluster 05/06 of the
 * reconstructed mapping (see f6-execution-ledger.md's own Task 43 row for
 * why "E2E-01..17" is reconstructed rather than copied from a lost
 * original list).
 *
 * `recordCardPayment`/`confirmFreshSettlement` live in
 * `_treasury-settlement-helpers.ts` (not inline here) — see that file's
 * own docstring for why, and for the full account-routing/currency
 * reasoning behind them. f6-expenses.spec.ts's system-generated-row
 * test reuses the same two helpers to guarantee its own fixture data
 * independently of this file.
 *
 * Desktop + mobile viewport + Arabic/RTL, against the live dev stack
 * (seeded demo data — `./scripts/seed-demo.sh`).
 */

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
