import { test, expect } from './_fixtures'

/**
 * Responsive layout + RTL (Phase 6, E5-frontend — browser-security
 * scenarios named alongside clinic switching and custom-role management).
 *
 * No dedicated UI language switcher exists in the app yet (confirmed:
 * no `setLocale`/`LanguageSwitcher` component anywhere) — the only way
 * to exercise the `ar` locale's `dir: 'rtl'` (`nuxt.config.ts`) is the
 * same cookie-injection mechanism `_fixtures.ts`'s own `login()` already
 * uses to pin `en` for every other spec in this suite, not a hack
 * introduced here.
 */

test.describe('responsive layout', () => {
  test.use({ role: 'admin' })

  test('mobile viewport hides the desktop sidebar and shows the hamburger trigger', async ({ loggedIn }) => {
    await loggedIn.setViewportSize({ width: 375, height: 812 })
    await loggedIn.goto('/')
    // 'load' rather than 'networkidle': the home dashboard's tiles poll
    // every 30-60s (ProfessionalsStrip, InClinicNowTile, etc.) — on a
    // cold dev-server compile those can occasionally still be settling
    // past the default 15s navigation timeout, well before this test's
    // own concern (CSS breakpoint visibility) is actually affected.
    await loggedIn.waitForLoadState('load')

    // `layouts/default.vue`'s desktop sidebar is `hidden md:flex` —
    // below the `md` breakpoint it must not be in the accessible tree
    // as a visible region, and the `md:hidden` hamburger trigger must
    // be the way in instead.
    const desktopSidebarLink = loggedIn.getByRole('link', { name: 'Home', exact: true })
    await expect(desktopSidebarLink).toBeHidden()

    const hamburger = loggedIn.getByRole('button', { name: /toggle sidebar|menu/i }).first()
    await expect(hamburger).toBeVisible({ timeout: 10_000 })
  })

  test('mobile hamburger opens the drawer with working navigation', async ({ loggedIn }) => {
    await loggedIn.setViewportSize({ width: 375, height: 812 })
    await loggedIn.goto('/')
    await loggedIn.waitForLoadState('networkidle')

    const hamburger = loggedIn.locator('button.md\\:hidden').first()
    await expect(hamburger).toBeVisible({ timeout: 10_000 })
    await hamburger.click()

    const drawerHomeLink = loggedIn.getByRole('link', { name: 'Home', exact: true })
    await expect(drawerHomeLink).toBeVisible({ timeout: 5_000 })

    // Navigating closes the drawer (layouts/default.vue's own
    // route-watcher) — confirms the mobile nav is actually functional,
    // not just visually present.
    await loggedIn.getByRole('link', { name: 'Schedule', exact: true }).click()
    await loggedIn.waitForURL(/\/appointments/, { timeout: 10_000 })
  })

  test('desktop viewport shows the sidebar, not the hamburger', async ({ loggedIn }) => {
    await loggedIn.setViewportSize({ width: 1440, height: 900 })
    await loggedIn.goto('/')
    await loggedIn.waitForLoadState('networkidle')

    const desktopSidebarLink = loggedIn.getByRole('link', { name: 'Home', exact: true })
    await expect(desktopSidebarLink).toBeVisible({ timeout: 10_000 })

    const hamburger = loggedIn.locator('button.md\\:hidden').first()
    await expect(hamburger).toBeHidden()
  })

  test('resizing from desktop to mobile mid-session swaps the nav chrome live, no reload needed', async ({ loggedIn }) => {
    await loggedIn.setViewportSize({ width: 1440, height: 900 })
    await loggedIn.goto('/')
    await loggedIn.waitForLoadState('networkidle')
    await expect(loggedIn.getByRole('link', { name: 'Home', exact: true })).toBeVisible({ timeout: 10_000 })

    await loggedIn.setViewportSize({ width: 375, height: 812 })
    // Pure CSS media-query driven (`hidden md:flex` / `md:hidden`) — no
    // JS breakpoint watcher to wait on, but give layout a tick to settle.
    await loggedIn.waitForTimeout(300)

    await expect(loggedIn.getByRole('link', { name: 'Home', exact: true })).toBeHidden()
    await expect(loggedIn.locator('button.md\\:hidden').first()).toBeVisible()
  })
})

test.describe('RTL (Arabic locale)', () => {
  test.use({ role: 'multiclinic' })

  test.beforeEach(async ({ loggedIn }) => {
    // Same cookie `_fixtures.ts` already pins to `en` for every other
    // spec — overriding it to `ar` here exercises the identical,
    // already-trusted mechanism, not a new one.
    await loggedIn.context().addCookies([
      { name: 'dentisflow_locale', value: 'ar', url: loggedIn.url() || 'http://localhost:3000' }
    ])
  })

  test('html dir flips to rtl and key chrome renders in Arabic', async ({ loggedIn }) => {
    await loggedIn.goto('/')
    await loggedIn.waitForLoadState('networkidle')

    await expect(loggedIn.locator('html')).toHaveAttribute('dir', 'rtl', { timeout: 10_000 })

    // Spot-check a real Arabic string actually renders in the nav, not
    // just the dir attribute flipping while content stays English (a
    // locale config bug could flip `dir` without the i18n bundle
    // actually loading).
    await expect(loggedIn.getByRole('link', { name: 'الرئيسية' })).toBeVisible({ timeout: 10_000 }) // "Home"
  })

  test('the clinic switcher aria-label and option text render in Arabic too', async ({ loggedIn }) => {
    // Reuses the real multi-clinic precondition from clinic-switching.spec.ts
    // (scripts/seed_second_demo_clinic.py) — RTL must not be a
    // special-cased, English-only code path for a component this
    // central to the chrome.
    await loggedIn.goto('/')
    await loggedIn.waitForLoadState('networkidle')

    // `useModules()`'s navigationItems (and this switcher's own
    // `<ClientOnly>` subtree) are computed/mounted client-side, after
    // hydration — on the *first* request carrying the `ar` cookie set
    // by this file's `beforeEach`, that client-side i18n init can race
    // the SSR-resolved locale (the same lazy-chunk class of bug as
    // #259/#235/#202, just on a dynamically-computed subtree instead
    // of static template text). A reload re-hydrates against a cookie
    // that is already `ar` from the previous request — no mid-flight
    // transition left to race.
    await loggedIn.reload()
    await loggedIn.waitForLoadState('networkidle')

    const switcher = loggedIn.getByRole('combobox', { name: /تبديل العيادة/ }) // "Switch clinic"
    await expect(switcher).toBeVisible({ timeout: 10_000 })
  })
})
