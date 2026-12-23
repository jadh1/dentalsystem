import { test, expect } from './_fixtures'

/**
 * CI repair #203/#204/#384: live verification of EmailTemplatesPage.vue's
 * `readonly()` cast (useEmailTemplates.ts wraps `templates` in `readonly()`,
 * the page casts `[...templates.value] as EmailTemplate[]` for its own
 * `sorted` computed). Static analysis already showed every actual write
 * path goes through an independently-constructed plain `editForm` ref,
 * never mutating a readonly-sourced object directly — this is the runtime
 * proof: editing and saving a template must never log Vue's "Set operation
 * on key ... failed: target is readonly" warning.
 *
 * The reload below is required, not decorative: the first paint of this
 * page races a real SSR/hydration mismatch on its permission-gated
 * `entry` — confirmed live (console: "Hydration completed but contains
 * mismatches"), the same race class this suite already works around
 * elsewhere (clinic-switcher aria-label, #259/#235/#202). Without it, the
 * settings-registry's `findPage()` can resolve to "no access" on the very
 * first client-side evaluation and never recover within this page's own
 * lifecycle.
 */
test('EmailTemplatesPage edit flow produces zero Vue readonly warnings', async ({ loggedIn }) => {
  const readonlyWarnings: string[] = []
  loggedIn.on('console', (msg) => {
    if (msg.text().toLowerCase().includes('readonly')) {
      readonlyWarnings.push(msg.text())
    }
  })

  await loggedIn.goto('/settings/communications/email-templates', { timeout: 60_000 })
  await loggedIn.waitForLoadState('networkidle', { timeout: 30_000 }).catch(() => {})
  await loggedIn.reload()
  await loggedIn.waitForLoadState('networkidle', { timeout: 30_000 }).catch(() => {})

  // Every seeded template is a system one -- its action button reads
  // "Customize" (an override), never "Edit".
  const customizeBtn = loggedIn.getByRole('button', { name: /customize/i }).first()
  await expect(customizeBtn).toBeVisible({ timeout: 10_000 })
  await customizeBtn.click()

  const dialog = loggedIn.getByRole('dialog')
  await expect(dialog).toBeVisible({ timeout: 5_000 })

  const subjectInput = dialog.getByLabel(/subject/i).first()
  await expect(subjectInput).toBeVisible({ timeout: 5_000 })
  await subjectInput.fill('Readonly verification subject ' + Date.now())

  const saveBtn = dialog.getByRole('button', { name: /save/i }).first()
  await saveBtn.click()
  await loggedIn.waitForTimeout(1500)

  expect(readonlyWarnings).toEqual([])
})
