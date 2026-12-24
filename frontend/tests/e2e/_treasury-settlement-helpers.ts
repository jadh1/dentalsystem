import { expect, type Page } from './_fixtures'

/**
 * F6 Task 43 (QA-08): shared fixture-setup helpers for the treasury
 * settlement flow — record a real card payment, then confirm a fresh
 * settlement against it. Used by both f6-treasury-settlements.spec.ts
 * (the settlements cluster itself) and f6-expenses.spec.ts (which needs
 * to guarantee a system-generated, source_ref-tagged expense row
 * exists — one of these posts automatically on a nonzero processor
 * fee — without assuming the settlements spec already ran).
 *
 * Deliberately a plain module, not a `.spec.ts` file: importing one
 * Playwright spec file from another would re-execute its top-level
 * `test.describe(...)` calls as a side effect of the import, silently
 * registering (and re-running) the settlements cluster's own tests
 * inside the expenses spec file's run too.
 *
 * No `card_clearing` account exists in the seed, and the "New account"
 * dialog itself only ever offers cash/bank (`treasury/CLAUDE.md`'s own
 * "Account routing" section — a card_clearing account is always created
 * just-in-time by the real routing code, never directly by a user). So
 * this records a real card payment through the Payments module's own UI
 * first (same flow `payments-new-patient-search.spec.ts` already
 * established, swapping the method button from Cash to Card) — this is
 * genuine application behaviour, not a backend shortcut, and is what
 * actually produces the pending clearing entry a settlement confirms.
 */

export async function recordCardPayment(page: Page, amount: string): Promise<void> {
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

export async function confirmFreshSettlement(page: Page, feeAmount: string): Promise<void> {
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
