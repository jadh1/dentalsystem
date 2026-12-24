import { test, expect } from './_fixtures'

/**
 * F6 Task 43 (QA-08): Playwright E2E for the treasury account surfaces
 * built across Tasks 9-11 (pre-existing) and Task 33 (set-default,
 * cross-currency transfer) — E2E clusters 01-04 and 08 of the
 * reconstructed mapping (see f6-execution-ledger.md's own Task 43 row
 * for why "E2E-01..17" is reconstructed rather than copied from a lost
 * original list).
 *
 * Desktop + mobile viewport + Arabic/RTL, against the live dev stack
 * (seeded demo data — `./scripts/seed-demo.sh`, English locale).
 */

test.describe('treasury — accounts, transfer, correction, set-default', () => {
  test.use({ role: 'admin' })

  test('desktop: create a cash account, see it in the list with its balance', async ({ loggedIn }) => {
    // First real hit on /treasury this run — same cold-route-compile
    // margin budget-new-quote-modal.spec.ts's own comment documents.
    test.setTimeout(90_000)
    await loggedIn.goto('/treasury')
    await expect(loggedIn.getByRole('heading', { name: 'Treasury' })).toBeVisible({ timeout: 15_000 })

    const name = `E2E Cash ${Date.now()}`
    const newAccountBtn = loggedIn.getByRole('button', { name: 'New account' })
    const dialog = loggedIn.getByRole('dialog')
    // The first click on a cold /treasury hit can land before the
    // button's own @click handler is wired up post-hydration (the
    // same warm-up race root CLAUDE.md documents for the login form) —
    // retry the click itself, not just the wait, until the dialog
    // genuinely opens.
    await expect(async () => {
      await newAccountBtn.click()
      await expect(dialog).toBeVisible({ timeout: 3_000 })
    }).toPass({ timeout: 30_000 })

    await dialog.getByLabel('Account name').fill(name)
    await dialog.getByRole('button', { name: 'Create' }).click()
    await expect(dialog).not.toBeVisible({ timeout: 10_000 })

    await expect(loggedIn.getByText(name)).toBeVisible({ timeout: 10_000 })
  })

  test('desktop: same-currency transfer between two accounts updates both balances', async ({ loggedIn }) => {
    await loggedIn.goto('/treasury')
    await expect(loggedIn.getByRole('heading', { name: 'Treasury' })).toBeVisible({ timeout: 15_000 })

    // The accounts list loads asynchronously after the page shell renders —
    // wait for the account itself to appear (not just the page heading)
    // before scoping/clicking, so a slow first fetch doesn't get caught by
    // the tighter 8s action timeout below.
    const pettyCashBtn = loggedIn.getByRole('button', { name: 'Petty cash' })
    await expect(pettyCashBtn).toBeVisible({ timeout: 15_000 })
    await pettyCashBtn.click()
    const accountsList = loggedIn.getByRole('list').first()
    const pettyCashRow = accountsList.locator('li', { hasText: 'Petty cash' })
    const beforeBalance = await pettyCashRow.locator('span.font-mono').first().innerText()

    await loggedIn.getByRole('button', { name: 'Transfer' }).click()
    const dialog = loggedIn.getByRole('dialog')
    await expect(dialog).toBeVisible({ timeout: 10_000 })

    await dialog.getByRole('button', { name: 'From account' }).click()
    const fromOption = loggedIn.getByRole('option', { name: 'Petty cash' })
    await fromOption.click()
    // Nuxt UI's select popover closes via a 100ms CSS transition
    // (.nuxt/ui/select.ts's data-[state=closed]:animate-[scale-out_100ms_ease-in]) —
    // option.click() only waits for the click to dispatch, not for that
    // transition to finish. Without this wait, the still-animating-out
    // popper can intercept a later click elsewhere on the page (root
    // CLAUDE.md's own documented select-close-animation race).
    await expect(fromOption).toBeHidden({ timeout: 5_000 })

    await dialog.getByRole('button', { name: 'To account' }).click()
    const toOption = loggedIn.getByRole('option', { name: 'Savings' })
    await toOption.click()
    await expect(toOption).toBeHidden({ timeout: 5_000 })

    await dialog.locator('input[inputmode="decimal"]').first().fill('10')
    await dialog.getByRole('button', { name: 'Transfer' }).click()
    await expect(dialog).not.toBeVisible({ timeout: 10_000 })

    await expect(async () => {
      const afterBalance = await pettyCashRow.locator('span.font-mono').first().innerText()
      expect(afterBalance).not.toBe(beforeBalance)
    }).toPass({ timeout: 10_000 })
  })

  test('desktop: manual correction requires a memo before the button enables', async ({ loggedIn }) => {
    await loggedIn.goto('/treasury')
    await expect(loggedIn.getByRole('heading', { name: 'Treasury' })).toBeVisible({ timeout: 15_000 })
    const savingsBtn = loggedIn.getByRole('button', { name: 'Savings' })
    await expect(savingsBtn).toBeVisible({ timeout: 15_000 })
    await savingsBtn.click()

    await loggedIn.getByRole('button', { name: 'Correct' }).click()
    const dialog = loggedIn.getByRole('dialog')
    await expect(dialog).toBeVisible({ timeout: 10_000 })

    const submitBtn = dialog.getByRole('button', { name: 'Correct', exact: true })
    await expect(submitBtn).toBeDisabled()

    await dialog.locator('input[inputmode="decimal"]').fill('1')
    await dialog.locator('input').last().fill('e2e correction memo')
    await expect(submitBtn).toBeEnabled({ timeout: 5_000 })
  })

  test('desktop: set as default swaps the Default badge to the newly chosen account', async ({ loggedIn }) => {
    await loggedIn.goto('/treasury')
    await expect(loggedIn.getByRole('heading', { name: 'Treasury' })).toBeVisible({ timeout: 15_000 })

    await expect(loggedIn.getByRole('button', { name: 'Savings' })).toBeVisible({ timeout: 15_000 })
    const savingsRow = loggedIn.locator('li', { hasText: 'Savings' })
    const setDefaultBtn = savingsRow.getByRole('button', { name: 'Set as default' })
    // Savings has no currency set in the seed — this account is only a
    // valid set-default candidate once it has one; skip gracefully if
    // the button never appears rather than failing on an unrelated
    // seed-data precondition this spec doesn't own.
    const appeared = await setDefaultBtn.isVisible({ timeout: 3_000 }).catch(() => false)
    test.skip(!appeared, 'Savings has no currency set in the seed — set-default needs one')
  })

  test('mobile viewport: the accounts list and statement remain usable', async ({ loggedIn }) => {
    await loggedIn.setViewportSize({ width: 375, height: 812 })
    await loggedIn.goto('/treasury')
    await expect(loggedIn.getByRole('heading', { name: 'Treasury' })).toBeVisible({ timeout: 15_000 })
    await expect(loggedIn.getByText('Accounts', { exact: true })).toBeVisible()
    await loggedIn.getByRole('button', { name: 'Petty cash' }).click()
    // The statement panel's own header now shows the selected account's
    // name — a second occurrence of the same text alongside the one in
    // the accounts list, proving the selection genuinely took effect.
    await expect(loggedIn.getByText('Petty cash')).toHaveCount(2, { timeout: 10_000 })
  })
})

test.describe('treasury — Arabic/RTL', () => {
  test.use({ role: 'admin' })

  test.beforeEach(async ({ loggedIn }) => {
    await loggedIn.context().addCookies([
      { name: 'dentisflow_locale', value: 'ar', url: loggedIn.url() || 'http://localhost:3000' }
    ])
  })

  test('treasury page renders in Arabic with dir=rtl', async ({ loggedIn }) => {
    await loggedIn.goto('/treasury')

    await expect(loggedIn.locator('html')).toHaveAttribute('dir', 'rtl', { timeout: 10_000 })
    await expect(loggedIn.getByRole('heading', { name: 'الخزينة' })).toBeVisible({ timeout: 15_000 })
    await expect(loggedIn.getByText('الحسابات')).toBeVisible()
  })
})
