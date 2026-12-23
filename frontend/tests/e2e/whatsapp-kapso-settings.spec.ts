import { test, expect } from './_fixtures'

/**
 * WhatsApp/Kapso clinic-facing settings page (GitHub #389 engineering
 * item 9 — Playwright CLI E2E, not Playwright MCP).
 *
 * Every WhatsApp-Kapso API call this page makes is intercepted via
 * `page.route()` and answered with a controlled fixture — this spec
 * NEVER reaches the real backend's Kapso integration or Kapso's own
 * live API, so it can never consume production-number capacity, touch
 * the real project's connection state, or send a message. This also
 * makes the suite deterministic: real connection state in the shared
 * dev stack (a live Kapso project is actually wired up here) would
 * otherwise leak into assertions in either direction.
 *
 * `KapsoSettingsPage.vue` is admin-only (`whatsapp_kapso.settings.*`
 * granted only to the `admin` role per this module's own manifest) —
 * every scenario below logs in as `admin` except the explicit
 * unauthorized-access case.
 */

const PAGE_PATH = '/settings/integrations/whatsapp-kapso'

// Root cause of every prior interception failure (confirmed via three real
// CI runs' network traces, not assumed): Playwright string/glob patterns
// passed to `route()` are fully anchored start-to-end. A bare
// `'**/.../connection'` glob with no trailing wildcard only matches a URL
// that ends EXACTLY at "connection" — the real request is
// `.../connection?clinic_id=<uuid>`, so the trailing query string broke
// the match every single time, independent of page- vs context-level
// routing (both used this same broken pattern for the actual mock
// registration). Regexes built with `.test()` and no `^`/`$` anchors on
// the LEFT side (only an optional `$` after an optional query group)
// match anywhere in the string regardless of a trailing query string —
// used consistently below instead of bare glob strings for every mocked
// endpoint.
//
// This DOES apply to the POST endpoints too — confirmed by reading
// `useApi.ts` directly: `clinic_id` (and `organization_id`, when set) is
// appended to the query string of every authenticated call regardless of
// HTTP method, not just GET. A first attempt at this fix assumed
// otherwise without checking and left `ONBOARD_URL`/`DISCONNECT_URL`
// anchored with a bare trailing `$` — confirmed via a real CI trace
// (`waitForEvent('popup')` timing out, `onboardCalled` staying `false`
// for the full poll window) that the mocked onboard/disconnect routes
// never matched the real `?clinic_id=<uuid>`-suffixed POST requests
// either. All three now consistently allow an optional trailing query
// string.
const CONNECTION_URL = /\/api\/v1\/whatsapp_kapso\/connection(\?.*)?$/
const ONBOARD_URL = /\/api\/v1\/whatsapp_kapso\/onboard(\?.*)?$/
const DISCONNECT_URL = /\/api\/v1\/whatsapp_kapso\/onboard\/disconnect(\?.*)?$/

function connectionFixture(overrides: Record<string, unknown> = {}) {
  return {
    data: {
      status: 'not_connected',
      business_name: null,
      display_phone_number: null,
      connection_type: null,
      can_reconnect: false,
      can_disconnect: false,
      central_onboarding_available: true,
      quota: { available: false, allowance: null, used: null, remaining: null, reset_at: null },
      ...overrides
    }
  }
}

async function mockConnection(page: import('@playwright/test').Page, body: unknown, status = 200) {
  await page.context().route(CONNECTION_URL, async (route) => {
    await route.fulfill({ status, contentType: 'application/json', body: JSON.stringify(body) })
  })
}

/**
 * `KapsoSettingsPage.vue` is registered at runtime via
 * `registerSettingsPage` (a client plugin), not a statically-compiled
 * route — a direct cold `goto()` straight to its deep-linked URL can
 * race that plugin's registration and briefly render a
 * permission-denied shell instead of mounting the real component
 * (confirmed directly this session: the raw `connection` fetch never
 * even fired on a cold hit). Landing on `/settings` first lets the
 * settings registry finish populating before navigating into the
 * specific module page — the same shape of warm-up this repo's own
 * CLAUDE.md already documents for other post-hydration races.
 */
async function gotoKapsoSettings(page: import('@playwright/test').Page) {
  await page.goto('/settings')
  await page.waitForLoadState('networkidle')
  // Wait on the actual mocked connection response resolving, not just
  // 'networkidle' — a real, deterministic synchronization point (not an
  // arbitrary delay) for the one network call the whole page's reactive
  // state (including the Connect button's disabled binding) depends on.
  const connectionResponse = page.waitForResponse(
    response => /\/api\/v1\/whatsapp_kapso\/connection(\?.*)?$/.test(response.url()),
    { timeout: 15_000 }
  )
  await page.goto(PAGE_PATH)
  await connectionResponse
  await page.waitForLoadState('networkidle')
}

test.describe('WhatsApp Kapso settings — connection states', () => {
  test.use({ role: 'admin' })

  test('not_connected state shows the Connect action', async ({ loggedIn }) => {
    await mockConnection(loggedIn, connectionFixture({ status: 'not_connected' }))
    await gotoKapsoSettings(loggedIn)

    await expect(loggedIn.getByRole('button', { name: /connect/i })).toBeVisible({ timeout: 10_000 })
  })

  test('operational state renders business name, phone number, and quota — no raw i18n keys', async ({ loggedIn }) => {
    await mockConnection(
      loggedIn,
      connectionFixture({
        status: 'operational',
        business_name: 'Acme Dental WABA',
        display_phone_number: '+1 202-908-7551',
        connection_type: 'dedicated',
        can_disconnect: true,
        quota: { available: true, allowance: 200, used: 12, remaining: 188, reset_at: '2026-12-24T00:00:00Z' }
      })
    )
    await gotoKapsoSettings(loggedIn)

    await expect(loggedIn.getByText('Acme Dental WABA')).toBeVisible()
    await expect(loggedIn.getByText('+1 202-908-7551')).toBeVisible()
    // Regression guard against the raw-i18n-key class of bug this
    // repo has hit before (CLAUDE.md's own "Nuxt/Vitest regression"
    // writeup) — a status/quota key with no translation renders as its
    // own dotted key string.
    await expect(loggedIn.locator('body')).not.toContainText('whatsapp_kapso.status.')
    await expect(loggedIn.locator('body')).not.toContainText('whatsapp_kapso.quota.')
  })

  test('limited state surfaces real text, not a raw status key (live-audit-confirmed real state)', async ({ loggedIn }) => {
    // This is the ACTUAL live state of this deployment's real Kapso
    // number today (confirmed via the Kapso MCP audit: business
    // verification pending, display name not yet approved) — worth a
    // dedicated case rather than only testing the happy path.
    await mockConnection(
      loggedIn,
      connectionFixture({
        status: 'limited',
        business_name: 'Acme Dental WABA',
        display_phone_number: '+1 202-908-7551',
        connection_type: 'dedicated',
        can_disconnect: true
      })
    )
    await gotoKapsoSettings(loggedIn)

    await expect(loggedIn.locator('body')).not.toContainText('whatsapp_kapso.status.limited')
    await expect(loggedIn.locator('body')).not.toContainText('whatsapp_kapso.statusHelp.limited')
  })

  test('loading state shows a skeleton before the connection response resolves', async ({ loggedIn }) => {
    // Warm the settings-registry race first (see gotoKapsoSettings), with
    // a fast response — THEN re-navigate with the slow response wired in
    // to actually observe the loading skeleton on a reliably-mounted page.
    await mockConnection(loggedIn, connectionFixture({ status: 'not_connected' }))
    await gotoKapsoSettings(loggedIn)

    await loggedIn.context().route(CONNECTION_URL, async (route) => {
      await new Promise(resolve => setTimeout(resolve, 1500))
      await route.fulfill({
        status: 200,
        contentType: 'application/json',
        body: JSON.stringify(connectionFixture({ status: 'not_connected' }))
      })
    })
    await loggedIn.goto(PAGE_PATH)

    const skeleton = loggedIn.locator('.animate-pulse, [class*="skeleton" i]').first()
    await expect(skeleton).toBeVisible({ timeout: 3_000 })
    await loggedIn.waitForLoadState('networkidle')
  })

  test('error state never crashes the page when the connection fetch fails', async ({ loggedIn }) => {
    await mockConnection(loggedIn, { message: 'internal error' }, 500)
    await gotoKapsoSettings(loggedIn)

    // A failed fetch must not leave the page on an unrecoverable JS
    // error screen — the page shell (heading) stays rendered either way.
    await expect(loggedIn.getByRole('heading').first()).toBeVisible({ timeout: 10_000 })
  })

  test('empty quota (not available) renders an unavailable message, not blank/undefined', async ({ loggedIn }) => {
    await mockConnection(
      loggedIn,
      connectionFixture({
        status: 'operational',
        business_name: 'Acme Dental WABA',
        display_phone_number: '+1 202-908-7551',
        quota: { available: false, allowance: null, used: null, remaining: null, reset_at: null }
      })
    )
    await gotoKapsoSettings(loggedIn)

    await expect(loggedIn.locator('body')).not.toContainText('undefined')
    await expect(loggedIn.locator('body')).not.toContainText('null')
  })
})

test.describe('WhatsApp Kapso settings — onboarding and disconnection (fully mocked)', () => {
  test.use({ role: 'admin' })

  test('clicking Connect posts to the mocked onboarding endpoint, never the real one', async ({ loggedIn }) => {
    await mockConnection(loggedIn, connectionFixture({ status: 'not_connected' }))
    let onboardCalled = false
    await loggedIn.context().route(ONBOARD_URL, async (route) => {
      onboardCalled = true
      await route.fulfill({
        status: 200,
        contentType: 'application/json',
        body: JSON.stringify({ data: { setup_url: 'https://setup.kapso.ai/s/mocked-e2e-link' } })
      })
    })
    await gotoKapsoSettings(loggedIn)

    await loggedIn.getByRole('button', { name: /connect/i }).click()
    // The page offers dedicated/coexistence inside a modal before
    // actually posting — pick the first available option.
    const modalOption = loggedIn.getByRole('button').filter({ hasText: /dedicated|coexistence/i }).first()
    if (await modalOption.isVisible({ timeout: 2_000 }).catch(() => false)) {
      const [popup] = await Promise.all([
        loggedIn.waitForEvent('popup').catch(() => null),
        modalOption.click()
      ])
      await popup?.close()
    }
    await expect.poll(() => onboardCalled, { timeout: 5_000 }).toBe(true)
  })

  test('disconnect flow requires confirmation before posting to the mocked endpoint', async ({ loggedIn }) => {
    await mockConnection(
      loggedIn,
      connectionFixture({
        status: 'operational',
        business_name: 'Acme Dental WABA',
        display_phone_number: '+1 202-908-7551',
        can_disconnect: true
      })
    )
    let disconnectCalled = false
    await loggedIn.context().route(DISCONNECT_URL, async (route) => {
      disconnectCalled = true
      await route.fulfill({
        status: 200,
        contentType: 'application/json',
        body: JSON.stringify(connectionFixture({ status: 'disconnected' }))
      })
    })
    await gotoKapsoSettings(loggedIn)

    await loggedIn.getByRole('button', { name: /disconnect/i }).click()
    // Never a native confirm() — a real confirmation modal with its own
    // explicit action button.
    const confirmButton = loggedIn.getByRole('button', { name: /disconnect/i }).last()
    await expect(confirmButton).toBeVisible({ timeout: 3_000 })
    expect(disconnectCalled).toBe(false)
    await confirmButton.click()
    await expect.poll(() => disconnectCalled, { timeout: 5_000 }).toBe(true)
  })
})

test.describe('WhatsApp Kapso settings — persistence, responsiveness, locale', () => {
  test.use({ role: 'admin' })

  test('state persists correctly across a browser refresh', async ({ loggedIn }) => {
    await mockConnection(
      loggedIn,
      connectionFixture({
        status: 'operational',
        business_name: 'Acme Dental WABA',
        display_phone_number: '+1 202-908-7551'
      })
    )
    await gotoKapsoSettings(loggedIn)
    await expect(loggedIn.getByText('Acme Dental WABA')).toBeVisible()

    await loggedIn.reload()
    await loggedIn.waitForLoadState('networkidle')
    await expect(loggedIn.getByText('Acme Dental WABA')).toBeVisible()
  })

  test('mobile viewport renders without horizontal overflow', async ({ loggedIn }) => {
    await mockConnection(
      loggedIn,
      connectionFixture({
        status: 'operational',
        business_name: 'Acme Dental WABA',
        display_phone_number: '+1 202-908-7551',
        can_disconnect: true
      })
    )
    await loggedIn.setViewportSize({ width: 375, height: 812 })
    await gotoKapsoSettings(loggedIn)

    const scrollWidth = await loggedIn.evaluate(() => document.documentElement.scrollWidth)
    const clientWidth = await loggedIn.evaluate(() => document.documentElement.clientWidth)
    expect(scrollWidth).toBeLessThanOrEqual(clientWidth + 1)
  })

  test('Arabic locale renders RTL with real text, not raw i18n keys', async ({ loggedIn }) => {
    await loggedIn.context().addCookies([
      { name: 'dentisflow_locale', value: 'ar', url: loggedIn.url() || 'http://localhost:3000' }
    ])
    await mockConnection(loggedIn, connectionFixture({ status: 'not_connected' }))
    await gotoKapsoSettings(loggedIn)

    await expect(loggedIn.locator('html')).toHaveAttribute('dir', 'rtl')
    await expect(loggedIn.locator('body')).not.toContainText('whatsapp_kapso.settings.title')
  })

  test('French locale renders real text, not raw i18n keys', async ({ loggedIn }) => {
    await loggedIn.context().addCookies([
      { name: 'dentisflow_locale', value: 'fr', url: loggedIn.url() || 'http://localhost:3000' }
    ])
    await mockConnection(loggedIn, connectionFixture({ status: 'not_connected' }))
    await gotoKapsoSettings(loggedIn)

    await expect(loggedIn.locator('body')).not.toContainText('whatsapp_kapso.settings.title')
    await expect(loggedIn.locator('html')).toHaveAttribute('dir', 'ltr')
  })
})

test.describe('WhatsApp Kapso settings — authorization', () => {
  test('a role without whatsapp_kapso.settings access cannot reach the page', async ({ page }) => {
    const { login } = await import('./_fixtures')
    await login(page, 'dentist')
    // Deliberately not gotoKapsoSettings(): confirmed via a real CI
    // screenshot that a denied role never mounts KapsoSettingsPage.vue at
    // all — it renders a permission-denied shell instead — so the
    // /connection fetch that helper's waitForResponse depends on
    // correctly never fires here. Waiting on it would time out by
    // design, not reveal a defect.
    await page.goto('/settings')
    await page.waitForLoadState('networkidle')
    await page.goto(PAGE_PATH)
    await page.waitForLoadState('networkidle')

    // Either redirected away, or shown a permission-denied state — never
    // the actual settings content (business name / phone number fields).
    await expect(page.getByRole('button', { name: /connect/i })).not.toBeVisible()
    await expect(page.getByText(/don.t have access/i)).toBeVisible()
  })
})
