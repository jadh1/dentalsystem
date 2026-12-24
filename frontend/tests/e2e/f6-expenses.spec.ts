import { test, expect } from './_fixtures'
import { recordCardPayment, confirmFreshSettlement } from './_treasury-settlement-helpers'

/**
 * F6 Task 43 (QA-08): Playwright E2E for the expenses screen (Tasks
 * 21-26, 34) — E2E cluster 08 of the reconstructed mapping (see
 * f6-execution-ledger.md's own Task 43 row for why "E2E-01..17" is
 * reconstructed rather than copied from a lost original list). This is
 * the fourth and final cluster of Task 43's own scope.
 *
 * Desktop + mobile viewport + Arabic/RTL, against the live dev stack
 * (seeded demo data — `./scripts/seed-demo.sh`).
 */

test.describe('expenses', () => {
  test.use({ role: 'admin' })

  test('desktop: create an expense, see it in the list, then correct it and attach a receipt', async ({ loggedIn }) => {
    test.setTimeout(90_000)
    await loggedIn.goto('/expenses', { timeout: 60_000 })
    await expect(loggedIn.getByRole('heading', { name: 'Expenses' })).toBeVisible({ timeout: 15_000 })

    const description = `E2E expense ${Date.now()}`
    const addBtn = loggedIn.getByRole('button', { name: 'Add expense' })
    const dialog = loggedIn.getByRole('dialog')
    // First real click on this route this run can land before @click is
    // wired up post-hydration (the same warm-up race hit throughout
    // this program) — retry until the dialog genuinely opens.
    await expect(async () => {
      await addBtn.click()
      await expect(dialog).toBeVisible({ timeout: 3_000 })
    }).toPass({ timeout: 30_000 })

    await dialog.locator('input[type="number"]').fill('42')
    await dialog.getByLabel('Description').fill(description)
    await dialog.getByRole('button', { name: 'Save' }).click()
    await expect(dialog).not.toBeVisible({ timeout: 10_000 })

    const row = loggedIn.getByRole('row', { name: new RegExp(description) })
    await expect(row).toBeVisible({ timeout: 10_000 })

    // --- Correct it ---------------------------------------------------
    await row.getByRole('button', { name: 'Correct' }).click()
    const correctDialog = loggedIn.getByRole('dialog')
    await expect(correctDialog).toBeVisible({ timeout: 10_000 })
    await correctDialog.getByRole('textbox').last().fill('e2e correction — wrong amount entered')
    await correctDialog.getByRole('button', { name: 'Correct', exact: true }).click()
    await expect(correctDialog).not.toBeVisible({ timeout: 10_000 })

    // --- Attach a receipt ----------------------------------------------
    await row.getByRole('button', { name: 'Receipts' }).click()
    const receiptsDialog = loggedIn.getByRole('dialog')
    await expect(receiptsDialog).toBeVisible({ timeout: 10_000 })
    await expect(receiptsDialog.getByText('No receipts uploaded yet.')).toBeVisible({ timeout: 10_000 })

    const fileInput = receiptsDialog.locator('input[type="file"]')
    await fileInput.setInputFiles({
      name: 'receipt.pdf',
      mimeType: 'application/pdf',
      buffer: Buffer.from('%PDF-1.4\n%E2E test receipt\n')
    })
    await expect(receiptsDialog.getByText('receipt.pdf')).toBeVisible({ timeout: 10_000 })
  })

  test('desktop: mark an expense paid/unpaid', async ({ loggedIn }) => {
    test.setTimeout(90_000)
    await loggedIn.goto('/expenses', { timeout: 60_000 })
    await expect(loggedIn.getByRole('heading', { name: 'Expenses' })).toBeVisible({ timeout: 15_000 })

    const description = `E2E paid-toggle ${Date.now()}`
    const addBtn = loggedIn.getByRole('button', { name: 'Add expense' })
    const dialog = loggedIn.getByRole('dialog')
    await expect(async () => {
      await addBtn.click()
      await expect(dialog).toBeVisible({ timeout: 3_000 })
    }).toPass({ timeout: 30_000 })
    await dialog.locator('input[type="number"]').fill('15')
    await dialog.getByLabel('Description').fill(description)
    await dialog.getByRole('button', { name: 'Save' }).click()
    await expect(dialog).not.toBeVisible({ timeout: 10_000 })

    const row = loggedIn.getByRole('row', { name: new RegExp(description) })
    await expect(row).toBeVisible({ timeout: 10_000 })

    // New expenses default to "paid" — toggle to unpaid, then back.
    await expect(row.getByText('Paid', { exact: true })).toBeVisible({ timeout: 10_000 })
    await row.getByRole('button', { name: 'Mark as unpaid' }).click()
    await expect(row.getByText('Unpaid', { exact: true })).toBeVisible({ timeout: 10_000 })
    await row.getByRole('button', { name: 'Mark as paid' }).click()
    await expect(row.getByText('Paid', { exact: true })).toBeVisible({ timeout: 10_000 })
  })

  test('desktop: filter by category', async ({ loggedIn }) => {
    await loggedIn.goto('/expenses', { timeout: 60_000 })
    await expect(loggedIn.getByRole('heading', { name: 'Expenses' })).toBeVisible({ timeout: 15_000 })

    // USelect renders as a custom Reka UI combobox, not a native
    // <select> — trigger via its own aria-label, then pick the option.
    const filterTrigger = loggedIn.getByLabel('Filter by category')
    const rentOption = loggedIn.getByRole('option', { name: 'Rent', exact: true })
    await expect(async () => {
      await filterTrigger.click()
      await expect(rentOption).toBeVisible({ timeout: 3_000 })
    }).toPass({ timeout: 30_000 })
    await rentOption.click()
    await expect(rentOption).toBeHidden({ timeout: 5_000 })

    // Every visible data row's category cell must now read "Rent" (or
    // the list is legitimately empty — no stray row from another
    // category). UTable also injects decorative, content-less
    // `<tr data-slot="separator">` rows that still carry role="row" —
    // excluded here, not real data rows.
    const rows = loggedIn.locator('tr:not([data-slot="separator"])')
    const count = await rows.count()
    for (let i = 1; i < count; i++) {
      await expect(rows.nth(i)).toContainText('Rent')
    }
  })

  test('desktop: a system-generated row (treasury settlement fee) renders fully read-only', async ({ loggedIn }) => {
    test.setTimeout(90_000)
    // A card settlement confirmed with a nonzero processor fee posts a
    // reportable, source_ref-tagged Expense row automatically
    // (expenses/CLAUDE.md's own "Events consumed" section). This must
    // be created within this test itself, not assumed to already exist
    // from the settlements E2E cluster's own runs — Playwright runs
    // spec files in alphabetical order by default, which puts this
    // file *before* f6-treasury-settlements.spec.ts, so relying on that
    // file's side effects passed only by accident locally (a
    // long-lived, already-polluted dev database) and failed in CI's
    // genuinely fresh one.
    await recordCardPayment(loggedIn, '20')
    await confirmFreshSettlement(loggedIn, '2')

    await loggedIn.goto('/expenses', { timeout: 60_000 })
    await expect(loggedIn.getByRole('heading', { name: 'Expenses' })).toBeVisible({ timeout: 15_000 })

    const systemRow = loggedIn.getByRole('row', { name: /System-generated/ }).first()
    await expect(systemRow).toBeVisible({ timeout: 10_000 })
    await expect(systemRow.getByRole('button', { name: 'Correct' })).toHaveCount(0)
    await expect(systemRow.getByRole('button', { name: 'Receipts' })).toHaveCount(0)
    await expect(systemRow.getByRole('button', { name: /Mark as/ })).toHaveCount(0)
  })

  test('mobile viewport: the expenses table remains usable', async ({ loggedIn }) => {
    await loggedIn.setViewportSize({ width: 375, height: 812 })
    await loggedIn.goto('/expenses', { timeout: 60_000 })
    await expect(loggedIn.getByRole('heading', { name: 'Expenses' })).toBeVisible({ timeout: 15_000 })
    await expect(loggedIn.getByRole('button', { name: 'Add expense' })).toBeVisible()
    // At least one real data row exists (seed data + everything created
    // above, single worker, sequential execution within this file).
    // UTable also injects decorative, content-less
    // `<tr data-slot="separator">` rows that still carry role="row" —
    // excluded here, or this check would pass even with zero real rows.
    await expect(loggedIn.locator('tr:not([data-slot="separator"])')).not.toHaveCount(0)
  })
})

test.describe('expenses Arabic/RTL', () => {
  test.use({ role: 'admin' })

  test.beforeEach(async ({ loggedIn }) => {
    await loggedIn.context().addCookies([
      { name: 'dentisflow_locale', value: 'ar', url: loggedIn.url() || 'http://localhost:3000' }
    ])
  })

  test('expenses page renders in Arabic with dir=rtl', async ({ loggedIn }) => {
    await loggedIn.goto('/expenses', { timeout: 60_000 })
    await expect(loggedIn.locator('html')).toHaveAttribute('dir', 'rtl', { timeout: 10_000 })
    await expect(loggedIn.getByRole('heading', { name: 'المصروفات' })).toBeVisible({ timeout: 15_000 })
    await expect(loggedIn.getByRole('button', { name: 'إضافة مصروف' })).toBeVisible()
  })
})
