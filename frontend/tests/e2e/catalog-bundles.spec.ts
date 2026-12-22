import { test, expect } from './_fixtures'

/**
 * Treatment bundles (GitHub #50, DF-49 · B10) — /settings/catalog/bundles.
 * - Admin can create a bundle with two members and an independently-set
 *   price, and sees the resulting savings reflected in the list.
 * - Hygienist (read-only) can view the page but not create a bundle.
 */

test.describe('admin manages treatment bundles', () => {
  test.use({ role: 'admin' })

  test('creating a bundle shows it in the list with a savings badge', async ({ loggedIn }) => {
    // /settings/catalog/bundles compiles on demand on a cold dev-server
    // hit (same reasoning as agenda-quick-patient-create.spec.ts's own
    // 90s bump) — not flakiness.
    test.setTimeout(90_000)
    await loggedIn.goto('/settings/catalog/bundles')

    await expect(
      loggedIn.getByRole('heading', { level: 1, name: /treatment bundles/i })
    ).toBeVisible()

    // Vue's @click handlers attach only once hydration completes; on a
    // cold dev-server container clicking before that lets the click reach
    // the button DOM but the listener never runs, so the modal silently
    // never opens. networkidle narrows the window but doesn't close it —
    // the route's own JS chunk can still be transforming after network
    // activity has quieted down — so retry the click itself (idempotent:
    // it only ever flips a ref to `true`) until the dialog is actually up.
    await loggedIn.waitForLoadState('networkidle', { timeout: 45_000 })

    await expect(async () => {
      await loggedIn.getByTestId('new-bundle-button').click()
      await expect(loggedIn.getByRole('dialog')).toBeVisible({ timeout: 2_000 })
    }).toPass({ timeout: 30_000 })

    const bundleName = `E2E Bundle ${Date.now()}`
    await loggedIn.getByTestId('bundle-name-input').fill(bundleName)

    // Pick two *distinct* catalog items the seeded demo clinic has — the
    // picker list isn't filtered as members are added, so re-picking the
    // same "first option" twice correctly merges into one row at
    // quantity 2 (BundlesPage.vue's addPickedMember dedupes by
    // catalog_item_id, matching the unique (bundle_id, catalog_item_id)
    // constraint) rather than producing two rows — use nth(0)/nth(1).
    const picker = loggedIn.getByTestId('member-picker')
    await picker.click()
    await loggedIn.getByRole('option').nth(0).click()
    await loggedIn.getByTestId('add-member-button').click()

    await picker.click()
    await loggedIn.getByRole('option').nth(1).click()
    await loggedIn.getByTestId('add-member-button').click()

    await expect(loggedIn.getByTestId('bundle-member-row')).toHaveCount(2)

    // Set a price below the members' total so the server validation
    // (bundle_price <= members subtotal) passes and a real discount shows.
    const membersTotalText = await loggedIn.getByTestId('bundle-savings-preview').textContent()
    expect(membersTotalText).toBeTruthy()

    const priceInput = loggedIn.getByTestId('bundle-price-input')
    // Read the members' total from the page itself rather than
    // hardcoding a seeded price — the demo catalog's exact prices are
    // not this test's concern, only that a valid price is accepted.
    const totalLabel = await loggedIn.locator('text=/Members total/i').textContent()
    const totalMatch = totalLabel?.match(/[\d.,]+/)
    const total = totalMatch ? Number(totalMatch[0].replace(/,/g, '')) : 0
    expect(total).toBeGreaterThan(0)
    await priceInput.fill(String(Math.max(1, Math.floor(total * 0.9))))

    await loggedIn.getByTestId('save-bundle-button').click()
    await expect(loggedIn.getByRole('dialog')).not.toBeVisible({ timeout: 10_000 })

    await expect(loggedIn.getByText(bundleName)).toBeVisible()
    const row = loggedIn.getByTestId('bundle-row').filter({ hasText: bundleName })
    await expect(row.getByTestId('bundle-savings')).toBeVisible()
  })
})

test.describe('hygienist cannot create a bundle', () => {
  test.use({ role: 'hygienist' })

  test('read-only role sees the list but not the create button', async ({ loggedIn }) => {
    await loggedIn.goto('/settings/catalog/bundles')
    await expect(
      loggedIn.getByRole('heading', { level: 1, name: /treatment bundles/i })
    ).toBeVisible()
    await expect(loggedIn.getByTestId('new-bundle-button')).toHaveCount(0)
  })
})
