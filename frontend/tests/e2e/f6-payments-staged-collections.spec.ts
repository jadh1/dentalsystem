import { test, expect, type Page } from './_fixtures'

/**
 * F6 Task 43 (QA-08): Playwright E2E for the staged-collections lifecycle
 * (claim via Task 31's `CollectAmountModal`/`BudgetCollectModal`, list +
 * confirm/cancel via Task 32's `/payments/staged-collections` screen) —
 * E2E cluster 07 of the reconstructed mapping (see
 * f6-execution-ledger.md's own Task 43 row for why "E2E-01..17" is
 * reconstructed rather than copied from a lost original list).
 *
 * `bank_transfer`/`direct_debit` have no dedicated "New payment" entry
 * point — they are claimed from a budget's own "Collect" action
 * (payments/CLAUDE.md's "Staged collections" section). Rather than
 * building a budget from scratch through the UI, this spec reuses two
 * already-accepted demo-seed budgets as fixtures (stable, pre-existing
 * rows — `./scripts/seed-demo.sh`), the same "arrange via existing seed
 * data, act+assert via UI" approach the settlements cluster used for its
 * card_clearing account.
 *
 * Desktop + mobile viewport + Arabic/RTL, against the live dev stack.
 */

const BANK_TRANSFER_BUDGET_ID = 'aa00bc99-9c0b-4ef8-bb6d-6bb9bd380b02' // David Martín López, accepted
const DIRECT_DEBIT_BUDGET_ID = 'aa00bc99-9c0b-4ef8-bb6d-6bb9bd380b03' // Elena Ruiz Hernández, accepted

// DataListItem (the shared row wrapper) renders plain, role-less <div>s —
// never <li> — and renders BOTH a desktop "row" slot and a mobile "card"
// slot simultaneously in the DOM (toggled by a `hidden md:flex` /
// `md:hidden` CSS pair, not v-if), so a patient's name genuinely appears
// twice at any viewport. Scope to the visible one only, then to its
// outermost wrapper div so the row's own action buttons are reachable
// within the same scope.
function stagedRow(page: Page, patientText: string, statusText: string) {
  return page.locator('div')
    .filter({ hasText: patientText })
    .filter({ hasText: statusText })
    .filter({ visible: true })
    .last()
}

// The list defaults to status=pending (useListQuery's own `defaults`) —
// a row that just moved to confirmed/cancelled drops out of the fetched
// set entirely, not merely out of view. Switch the single-select status
// filter chip before checking for it.
async function filterByStatus(page: Page, statusLabel: string): Promise<void> {
  // FilterBar.vue hides the chips region entirely below `md` and
  // replaces it with a generic "Filters" trigger that opens the same
  // chips inside a USlideover — the "Status:" chip only exists directly
  // on a wide-enough viewport. That mobile trigger has no accessible
  // name at all when no filter is active ("pending" counts as the
  // default, not "active" — FilterBar.vue's own `activeCount > 0 ?
  // moreCount : more` label and the `{{ activeCount || '' }}` span both
  // render empty text in that state) — a real, minor a11y gap in a
  // widely-shared component well outside this task's scope to fix, so
  // target it by its icon instead of an accessible name.
  const statusChip = page.getByRole('button', { name: /^Status:/ })
  if (!(await statusChip.isVisible().catch(() => false))) {
    const mobileFilterIcon = page.locator('[class*="sliders-horizontal"]').first()
    await expect(async () => {
      await mobileFilterIcon.click()
      await expect(statusChip).toBeVisible({ timeout: 3_000 })
    }).toPass({ timeout: 30_000 })
  }

  const option = page.getByRole('button', { name: statusLabel, exact: true })
  // Every fresh page.goto() re-hydrates from scratch, even on a route
  // already visited earlier this test — a click right after can still
  // land before the UPopover's open handler is wired (the same
  // warm-up race hit throughout this program) — retry until the
  // popover's own option genuinely appears.
  await expect(async () => {
    await statusChip.click()
    await expect(option).toBeVisible({ timeout: 3_000 })
  }).toPass({ timeout: 30_000 })
  await option.click()
}

async function claimStagedCollection(page: Page, budgetId: string, methodLabel: string, amount: string): Promise<void> {
  await page.goto(`/budgets/${budgetId}`, { timeout: 60_000 })
  const collectBtn = page.getByRole('button', { name: 'Collect', exact: true })
  const dialog = page.getByRole('dialog')
  // First real hit on this route this run can land before @click is
  // wired up post-hydration (the same warm-up race hit in every other
  // F6 E2E cluster so far) — retry the click until the dialog opens.
  await expect(async () => {
    await collectBtn.click()
    await expect(dialog).toBeVisible({ timeout: 3_000 })
  }).toPass({ timeout: 30_000 })

  await dialog.locator('input[type="number"]').first().fill(amount)
  await dialog.getByRole('button', { name: methodLabel, exact: true }).click()

  await dialog.getByRole('button', { name: /Stage transfer/ }).click()
  await expect(dialog).not.toBeVisible({ timeout: 10_000 })
}

test.describe('payments — staged collections', () => {
  test.use({ role: 'admin' })

  test('desktop: claim a bank_transfer collection and confirm it', async ({ loggedIn }) => {
    test.setTimeout(90_000)
    await claimStagedCollection(loggedIn, BANK_TRANSFER_BUDGET_ID, 'Transfer', '50')

    await loggedIn.goto('/payments/staged-collections', { timeout: 60_000 })
    const row = stagedRow(loggedIn, 'Martín López', 'Pending')
    await expect(row).toBeVisible({ timeout: 15_000 })
    await row.getByRole('button', { name: 'Confirm', exact: true }).click()

    const dialog = loggedIn.getByRole('dialog')
    await expect(dialog).toBeVisible({ timeout: 10_000 })
    // Every field already has a valid default (target "on_account",
    // payment date today) — the modal's own docstring states this is
    // deliberate ("lock what's already decided"), so submitting
    // immediately is the real, intended flow, not a shortcut.
    await dialog.getByRole('button', { name: 'Confirm collection' }).click()
    await expect(dialog).not.toBeVisible({ timeout: 10_000 })

    await loggedIn.goto('/payments/staged-collections', { timeout: 60_000 })
    await filterByStatus(loggedIn, 'Confirmed')
    await expect(stagedRow(loggedIn, 'Martín López', 'Confirmed')).toBeVisible({ timeout: 15_000 })
  })

  test('desktop: claim a direct_debit collection and cancel it', async ({ loggedIn }) => {
    test.setTimeout(90_000)
    await claimStagedCollection(loggedIn, DIRECT_DEBIT_BUDGET_ID, 'Direct debit', '40')

    await loggedIn.goto('/payments/staged-collections', { timeout: 60_000 })
    const row = stagedRow(loggedIn, 'Ruiz Hernández', 'Pending')
    await expect(row).toBeVisible({ timeout: 15_000 })
    await row.getByRole('button', { name: 'Cancel' }).click()

    const confirmDialog = loggedIn.getByRole('dialog')
    await expect(confirmDialog).toBeVisible({ timeout: 10_000 })
    await expect(confirmDialog.getByText('Cancel this staged collection?')).toBeVisible()
    await confirmDialog.getByRole('button', { name: 'Confirm', exact: true }).click()
    await expect(confirmDialog).not.toBeVisible({ timeout: 10_000 })

    await loggedIn.goto('/payments/staged-collections', { timeout: 60_000 })
    await filterByStatus(loggedIn, 'Cancelled')
    await expect(stagedRow(loggedIn, 'Ruiz Hernández', 'Cancelled')).toBeVisible({ timeout: 15_000 })
  })

  test('mobile viewport: staged collections list remains usable', async ({ loggedIn }) => {
    await loggedIn.setViewportSize({ width: 375, height: 812 })
    await loggedIn.goto('/payments/staged-collections', { timeout: 60_000 })
    await expect(loggedIn.getByText('Staged collections', { exact: true })).toBeVisible({ timeout: 15_000 })
    // The list defaults to status=pending, which both desktop tests
    // above (single worker, sequential execution within this file)
    // have already fully resolved (confirmed/cancelled) by the time
    // this test runs — switch to "Confirmed" to land on the one
    // guaranteed-non-empty state instead of the now-empty default.
    await filterByStatus(loggedIn, 'Confirmed')
    await expect(loggedIn.getByText('No staged collections.')).toHaveCount(0)
  })
})

test.describe('payments — staged collections Arabic/RTL', () => {
  test.use({ role: 'admin' })

  test.beforeEach(async ({ loggedIn }) => {
    await loggedIn.context().addCookies([
      { name: 'dentisflow_locale', value: 'ar', url: loggedIn.url() || 'http://localhost:3000' }
    ])
  })

  test('staged collections page renders in Arabic with dir=rtl', async ({ loggedIn }) => {
    await loggedIn.goto('/payments/staged-collections', { timeout: 60_000 })
    await expect(loggedIn.locator('html')).toHaveAttribute('dir', 'rtl', { timeout: 10_000 })
    await expect(loggedIn.getByText('التحويلات المعلّقة')).toBeVisible({ timeout: 15_000 })
  })
})
