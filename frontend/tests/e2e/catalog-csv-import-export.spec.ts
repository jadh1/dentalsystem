import { test, expect } from './_fixtures'

/**
 * Catalog CSV/XLSX round trip (GitHub #51, DF-50 · B11) —
 * /settings/catalog/import-export.
 * - Export downloads a real CSV file.
 * - Reimporting a file with one new row previews it as "to create", then
 *   committing actually creates it and reports it in the done state.
 */

test.describe('admin exports and reimports the catalog', () => {
  test.use({ role: 'admin' })

  test('export downloads a CSV file', async ({ loggedIn }) => {
    // /settings/catalog/import-export compiles on demand on a cold
    // dev-server hit — same reasoning as agenda-quick-patient-create
    // .spec.ts's own 90s bump, not flakiness.
    test.setTimeout(90_000)
    await loggedIn.goto('/settings/catalog/import-export')
    await expect(
      loggedIn.getByRole('heading', { level: 1, name: /import.*export/i })
    ).toBeVisible()

    // See catalog-bundles.spec.ts: Vue's @click handler attaches only
    // after hydration completes, so a click right after goto() can reach
    // the button DOM without ever invoking the handler. networkidle
    // narrows the window but doesn't close it, so retry the click
    // itself (idempotent — re-downloading the same export is harmless)
    // until a real download event actually arrives.
    await loggedIn.waitForLoadState('networkidle', { timeout: 45_000 })

    let download: Awaited<ReturnType<typeof loggedIn.waitForEvent<'download'>>> | undefined
    await expect(async () => {
      const [d] = await Promise.all([
        loggedIn.waitForEvent('download', { timeout: 3_000 }),
        loggedIn.getByTestId('export-csv-button').click()
      ])
      download = d
    }).toPass({ timeout: 30_000 })
    expect(download?.suggestedFilename()).toBe('catalog_items.csv')
  })

  test('reimporting a new row previews then creates it', async ({ loggedIn }) => {
    test.setTimeout(90_000)
    await loggedIn.goto('/settings/catalog/import-export')
    await loggedIn.waitForLoadState('networkidle', { timeout: 45_000 })

    const code = `E2E-IMP-${Date.now()}`
    const csv = `id,internal_code,category_key,name_en,default_price\n,${code},diagnostico,E2E import row,42.00\n`

    // Same cold-compile/hydration race as the export test above: the
    // native file input's change event can fire before Vue's @change
    // listener is attached, leaving `file` unset and the button stuck
    // disabled. Retrying the upload is idempotent (same buffer each
    // time) so it's safe to redo until the button actually enables.
    await expect(async () => {
      await loggedIn.getByTestId('import-file-input').setInputFiles({
        name: 'items.csv',
        mimeType: 'text/csv',
        buffer: Buffer.from(csv)
      })
      await expect(loggedIn.getByTestId('check-file-button')).toBeEnabled({ timeout: 3_000 })
    }).toPass({ timeout: 30_000 })

    await loggedIn.getByTestId('check-file-button').click()
    await expect(loggedIn.getByTestId('import-report')).toBeVisible({ timeout: 10_000 })
    await expect(loggedIn.getByTestId('import-report')).toContainText('1')

    await loggedIn.getByTestId('commit-import-button').click()
    await expect(loggedIn.getByTestId('import-result')).toBeVisible({ timeout: 10_000 })
    await expect(loggedIn.getByTestId('import-result')).toContainText(/created.*1/i)
  })
})
