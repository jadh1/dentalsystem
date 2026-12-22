import { test, expect } from './_fixtures'

/**
 * GitHub #153 close-out — live-browser proof that the clinic accent
 * mechanism (`useClinicAccent`, `deriveAccent`) actually clears WCAG AA
 * contrast end-to-end, across real color-mode toggling, a real RTL
 * locale, a real teleported dialog, and a real clinic switch.
 *
 * Why this can't be fully covered by the unit suite: the jsdom-based
 * Vitest "nuxt" environment has no working `window.__NUXT_COLOR_MODE__`
 * head-script helper, so `@nuxtjs/color-mode`'s own client plugin
 * throws on a real `colorMode.value` transition there (see
 * `tests/setup.ts`'s stub and `tests/composables/useClinicAccent.test.ts`
 * for the unit-level mode-awareness proof this spec complements, not
 * duplicates). This spec exercises the real plugin, the real
 * `UColorModeButton`, and real rendered computed styles instead.
 *
 * Extreme hue chosen deliberately: `#ddff99` (pale yellow-green) was
 * computed, independently of any app code, to be the worst real point
 * in a 16^3 hue sweep — ~1.00:1 against both the light canvas and the
 * odontogram surface. If the fix holds here, it holds for every less
 * extreme accent a clinic could plausibly choose.
 */

const API_BASE = process.env.E2E_API_BASE || 'http://localhost:8000'
const EXTREME_HEX = '#ddff99'

function relativeLuminance(hex: string): number {
  const h = hex.replace('#', '')
  const m = /^([0-9a-f]{2})([0-9a-f]{2})([0-9a-f]{2})$/i.exec(h)!
  const [r, g, b] = m.slice(1).map(c => parseInt(c, 16) / 255)
  const ch = (c: number) => (c <= 0.03928 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4)
  return 0.2126 * ch(r!) + 0.7152 * ch(g!) + 0.0722 * ch(b!)
}

function contrast(a: string, b: string): number {
  const l1 = relativeLuminance(a)
  const l2 = relativeLuminance(b)
  const [hi, lo] = l1 > l2 ? [l1, l2] : [l2, l1]
  return (hi + 0.05) / (lo + 0.05)
}

// ADR 0023 double-submit CSRF: any unsafe method needs the `dp_csrf`
// cookie echoed back as `X-CSRF-Token`, or the backend 403s it — same
// helper shape as periodontogram.spec.ts's own `csrfHeader`.
async function csrfHeader(page: import('@playwright/test').Page): Promise<Record<string, string>> {
  const cookies = await page.context().cookies()
  const csrf = cookies.find(c => c.name === 'dp_csrf')?.value
  return csrf ? { 'X-CSRF-Token': csrf } : {}
}

async function setBrandColor(page: import('@playwright/test').Page, hex: string | null, clinicId?: string): Promise<void> {
  // `get_clinic_context` 400s a multi-membership account with no
  // explicit `clinic_id` (K-3 ambiguity gate) — the real app's
  // `useApi` client always attaches `currentClinic.value.id` as a query
  // param (see `useApi.ts`), so a raw API call must do the same.
  const url = clinicId
    ? `${API_BASE}/api/v1/auth/clinics?clinic_id=${clinicId}`
    : `${API_BASE}/api/v1/auth/clinics`
  const res = await page.context().request.put(url, {
    data: { brand_color: hex },
    headers: await csrfHeader(page)
  })
  if (!res.ok()) throw new Error(`failed to set brand_color: ${res.status()} ${await res.text()}`)
}

/**
 * Reads the *inline* style on `documentElement` — what `useClinicAccent`
 * itself writes via `root.setProperty(...)` — not `getComputedStyle()`.
 * A computed value always resolves to `main.css`'s own `:root`/`.dark`
 * fallback (e.g. `#0EA5E9`) even with no clinic override active, so it
 * can't distinguish "the default theme is rendering" from "the clinic's
 * own color happens to equal the default" — exactly the distinction
 * the "reset" test below needs. Matches the convention already proven
 * in `tests/composables/useClinicAccent.test.ts`.
 */
async function readAccentVars(page: import('@playwright/test').Page) {
  return page.evaluate(() => {
    const style = document.documentElement.style
    return {
      primary: style.getPropertyValue('--color-primary').trim(),
      softText: style.getPropertyValue('--color-primary-soft-text').trim(),
      solidText: style.getPropertyValue('--color-primary-solid-text').trim(),
      selectionRing: style.getPropertyValue('--odontogram-selected').trim()
    }
  })
}

/**
 * `fetchClinic()` (`useClinic.ts`) runs client-side, after hydration —
 * `waitForLoadState('networkidle')` can resolve a tick before that
 * fetch's own result has flushed into `useClinicAccent`'s watcher and
 * on into `documentElement`'s inline style. Poll instead of asserting
 * once immediately after navigation, so this spec verifies the real
 * eventual state rather than racing it.
 *
 * `switchClinic()`'s own `reloadNuxtApp({ force: true })` can still be
 * mid-flight when a poll tick fires, destroying the execution context
 * `page.evaluate` runs in — a transient condition, not a real mismatch,
 * so it's swallowed here rather than failing the poll outright.
 */
async function waitForPrimary(page: import('@playwright/test').Page, expectedLowercaseOrEmpty: string): Promise<void> {
  await expect.poll(
    async () => {
      try {
        return (await readAccentVars(page)).primary.toLowerCase()
      } catch {
        return '<navigating>'
      }
    },
    { timeout: 10_000 }
  ).toBe(expectedLowercaseOrEmpty)
}

test.describe('clinic accent — live WCAG AA contrast', () => {
  test.use({ role: 'admin' })

  test.afterEach(async ({ loggedIn }) => {
    // Never leave the shared demo clinic branded for other specs/sessions.
    await setBrandColor(loggedIn, null)
  })

  test('extreme accent clears AA in both light and dark mode, toggled via the real UColorModeButton', async ({ loggedIn }) => {
    await setBrandColor(loggedIn, EXTREME_HEX)
    await loggedIn.goto('/')
    await loggedIn.waitForLoadState('networkidle')

    // Confirm the extreme accent is actually live before checking anything.
    await waitForPrimary(loggedIn, EXTREME_HEX)
    const lightVars = await readAccentVars(loggedIn)
    expect(contrast(lightVars.softText, '#FBFAF8'), `light softText=${lightVars.softText}`).toBeGreaterThanOrEqual(4.5)
    expect(contrast(lightVars.selectionRing, '#F4F2EF'), `light selectionRing=${lightVars.selectionRing}`).toBeGreaterThanOrEqual(3)

    const toggle = loggedIn.getByRole('button', { name: /switch to dark mode/i })
    await expect(toggle).toBeVisible({ timeout: 10_000 })
    await toggle.click()
    await expect(loggedIn.locator('html')).toHaveClass(/dark/, { timeout: 5_000 })

    const darkVars = await readAccentVars(loggedIn)
    expect(contrast(darkVars.softText, '#161513'), `dark softText=${darkVars.softText}`).toBeGreaterThanOrEqual(4.5)
    expect(contrast(darkVars.selectionRing, '#252320'), `dark selectionRing=${darkVars.selectionRing}`).toBeGreaterThanOrEqual(3)
    // The mode flip must actually change the derived value, not reuse light's.
    expect(darkVars.softText).not.toBe(lightVars.softText)

    // solidText (text on the solid accent fill) is mode-independent by
    // design — same value in both modes, still AA-safe against the fill.
    expect(contrast(EXTREME_HEX, darkVars.solidText)).toBeGreaterThanOrEqual(4.5)
    // No restore-click needed: `loggedIn` is a fresh page/context per
    // test (Playwright's default `page` fixture scope), so this toggle
    // never leaks into a later test.
  })

  test('extreme accent survives an Arabic RTL reload without losing contrast', async ({ loggedIn }) => {
    await setBrandColor(loggedIn, EXTREME_HEX)
    await loggedIn.context().addCookies([
      { name: 'dentisflow_locale', value: 'ar', url: loggedIn.url() || 'http://localhost:3000' }
    ])
    await loggedIn.goto('/')
    await loggedIn.waitForLoadState('networkidle')

    await expect(loggedIn.locator('html')).toHaveAttribute('dir', 'rtl', { timeout: 10_000 })

    await waitForPrimary(loggedIn, EXTREME_HEX)
    const vars = await readAccentVars(loggedIn)
    expect(contrast(vars.softText, '#FBFAF8')).toBeGreaterThanOrEqual(4.5)

    await loggedIn.context().addCookies([
      { name: 'dentisflow_locale', value: 'en', url: loggedIn.url() || 'http://localhost:3000' }
    ])
  })

  test('accent custom properties cascade correctly into a teleported dialog', async ({ loggedIn }) => {
    await setBrandColor(loggedIn, EXTREME_HEX)
    await loggedIn.setViewportSize({ width: 375, height: 812 })
    await loggedIn.goto('/')
    await loggedIn.waitForLoadState('networkidle')

    const hamburger = loggedIn.locator('button.md\\:hidden').first()
    await expect(hamburger).toBeVisible({ timeout: 10_000 })
    await hamburger.click()

    // Same wait target `responsive-rtl.spec.ts`'s own drawer test already
    // trusts (robust to the open animation) — querying `[role="dialog"]`
    // immediately after `.click()` raced the slideover's own transition.
    const drawerHomeLink = loggedIn.getByRole('link', { name: 'Home', exact: true })
    await expect(drawerHomeLink).toBeVisible({ timeout: 5_000 })

    // USlideover teleports its #content to document.body — confirm the
    // custom properties (set on documentElement) are still resolvable
    // from inside that teleported subtree, not scoped out by the portal.
    const insideDialog = await loggedIn.evaluate(() => {
      const dialogContent = document.querySelector('[role="dialog"]')
      if (!dialogContent) return null
      return getComputedStyle(dialogContent).getPropertyValue('--color-primary-soft-text').trim()
    })
    expect(insideDialog).not.toBeNull()
    expect(insideDialog).not.toBe('')
    expect(contrast(insideDialog!, '#FBFAF8')).toBeGreaterThanOrEqual(4.5)
  })

  test('switching to a clinic with no brand_color resets the accent to the default theme', async ({ browser }) => {
    // Independent of the `admin` role fixture above — needs the
    // dedicated multi-clinic admin (see clinic-switching.spec.ts's own
    // precondition note) so switching clinics is possible at all.
    const context = await browser.newContext()
    const page = await context.newPage()
    const { login } = await import('./_fixtures')
    await login(page, 'multiclinic')
    await page.goto('/')
    await page.waitForLoadState('networkidle')

    // Resolve the id behind whichever clinic the switcher is *actually*
    // showing right now (by name — `/me`'s own membership order has no
    // guaranteed relationship to `useClinic`'s resolved "current" one),
    // not a guess about which membership login happened to land on.
    const switcher = page.getByRole('combobox', { name: /cambiar de clínica|switch clinic/i }).first()
    await expect(switcher).toBeVisible({ timeout: 10_000 })
    const currentClinicName = (await switcher.textContent())?.trim()
    const me = await page.context().request.get(`${API_BASE}/api/v1/auth/me`)
    const meBody = (await me.json()) as { data: { clinics: Array<{ id: string, name: string }> } }
    if (meBody.data.clinics.length !== 2) throw new Error('multiclinic fixture must have exactly 2 memberships')
    const currentClinicId = meBody.data.clinics.find(c => c.name === currentClinicName)?.id
    if (!currentClinicId) throw new Error(`could not resolve id for current clinic "${currentClinicName}"`)

    await setBrandColor(page, EXTREME_HEX, currentClinicId)
    await page.reload()
    await page.waitForLoadState('networkidle')
    await waitForPrimary(page, EXTREME_HEX)

    await switcher.click()
    const otherOption = page.getByRole('option').filter({ hasNotText: currentClinicName ?? '' }).first()
    await otherOption.click()
    await page.waitForLoadState('networkidle')

    await waitForPrimary(page, '') // the other clinic has no brand_color — no inline override applies

    await setBrandColor(page, null, currentClinicId)
    await context.close()
  })
})
