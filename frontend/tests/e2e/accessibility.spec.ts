import { mkdirSync, writeFileSync } from 'node:fs'
import AxeBuilder from '@axe-core/playwright'
import { test, expect, type Page } from './_fixtures'
import {
  activeModuleNames,
  fetchJson,
  firstId,
  mintCheckinToken,
  mintPushSubscribeToken
} from './_discovery'
import { ROUTE_CATALOG, type RouteEntry } from './route-catalog'

/**
 * B46 (accessibility audit half; a11y testing, originally B20).
 *
 * SA-10: this used to hand-pick 7 routes. It now drives every real
 * screen in the app via `route-catalog.ts` (129 entries, kept fresh by
 * `scripts/check-route-catalog-freshness.mjs` in CI) — one shared
 * mechanism instead of ad hoc per-route test blocks, so a newly added
 * page can't silently go unscanned the way the other 122 previously
 * did.
 *
 * Scoped to WCAG 2.0/2.1 A+AA via axe-core's own tag filter — the same
 * floor most automated audits target. A violation here is a real,
 * automatically-detectable defect (missing label, insufficient
 * contrast, a landmark/heading-order problem); it is not a full manual
 * WCAG conformance review, which axe-core itself documents it cannot
 * provide (roughly a third of WCAG is only checkable by a human).
 */

const WCAG_TAGS = ['wcag2a', 'wcag2aa', 'wcag21a', 'wcag21aa']
const API_BASE = process.env.E2E_API_BASE || 'http://localhost:8000'

/**
 * Excludes the two invisible focus-sentinel spans Reka UI's own Toast
 * viewport renders (`reka-ui/dist/Toast/FocusProxy.js`, wrapping
 * `VisuallyHidden` with `tabindex="0"`) only while a toast is visible
 * (`hasToasts.value` gates them — confirmed by a pre/post-scan DOM diff
 * during the SA-10 final-closure investigation: absent before `scan()`,
 * present after, on a page whose only toast source is a legitimate
 * `toast.add(...)` call elsewhere on the same navigation, e.g.
 * `invoices/[id]/edit.vue`'s "cannot edit" redirect toast).
 *
 * Confirmed dependency-generated, not application code: the markup and
 * the default `aria-label="Notifications ({hotkey})"` (hotkey `F8`)
 * come straight from `reka-ui`'s stock `ToastViewport`/`FocusProxy`
 * components, unmodified by this app. They exist specifically to loop
 * keyboard focus back into the toast region when it leaves — a
 * deliberate focus-trap-sentinel pattern (aria-hidden + focusable on
 * purpose) that axe-core's generic `aria-hidden-focus` rule cannot
 * distinguish from a real defect. Scoped to exactly these two sentinel
 * spans — the toast viewport's actual message/action content is still
 * fully scanned.
 */
const TOAST_FOCUS_PROXY_SELECTOR = '[role="region"][aria-label*="Notifications"] > span[aria-hidden="true"]'

async function scan(page: Parameters<typeof AxeBuilder>[0]['page']) {
  return new AxeBuilder({ page })
    .withTags(WCAG_TAGS)
    .exclude(TOAST_FOCUS_PROXY_SELECTOR)
    .analyze()
}

function describeViolations(results: Awaited<ReturnType<typeof scan>>): string {
  return results.violations
    .map(v => `${v.id} (${v.impact}): ${v.help} — ${v.nodes.length} node(s)\n  ${v.helpUrl}`)
    .join('\n')
}

/**
 * `public`/`public-token` routes bypass the module-gate middleware by
 * design — it only gates once an active list has loaded, which never
 * happens for an unauthenticated navigation (see the middleware's own
 * "Unauthenticated navigation ... passes untouched" comment) — so
 * they're always reachable regardless of backend install state.
 * `authenticated`/`dynamic` routes ARE gated, so their reachability
 * must reflect the real backend state above, not a build-time file.
 *
 * GitHub #131 (DF-127): `activeModuleNames` (see `_discovery.ts`) now
 * throws rather than silently returning an empty set on a discovery
 * failure (401/429/500/malformed payload) — so this function, and
 * every test awaiting it, fails loudly with the real cause instead of
 * `test.skip`ing every authenticated/dynamic route as "not installed."
 */
async function isReachable(route: RouteEntry, page: Page): Promise<boolean> {
  if (route.module === 'host' || route.kind === 'public' || route.kind === 'public-token') return true
  return (await activeModuleNames(page, API_BASE)).has(route.module)
}

/**
 * Resolves the one dynamic segment each `kind: 'dynamic'` route needs,
 * by prefix — these 7 routes are few enough that an explicit mapping
 * is clearer than a generic "guess the resource from the path" rule.
 */
async function resolveDynamicPath(page: Page, route: RouteEntry): Promise<string | undefined> {
  if (route.path.startsWith('/patients/')) {
    const id = await firstId(page, API_BASE, '/api/v1/patients')
    return id && route.path.replace(':id', id)
  }
  if (route.path.startsWith('/budgets/') || route.path.startsWith('/invoices/from-budget/')) {
    // Module-prefixed: the budget module mounts at /api/v1/budget
    // (singular), not /api/v1/budgets — confirmed live (curl + login),
    // the actual root cause of these 5 routes silently skipping on
    // every full-catalog run rather than a session/auth issue.
    const id = await firstId(page, API_BASE, '/api/v1/budget/budgets')
    return id && route.path.replace(':id', id).replace(':budgetId', id)
  }
  if (route.path.startsWith('/invoices/')) {
    const id = await firstId(page, API_BASE, '/api/v1/billing/invoices')
    return id && route.path.replace(':id', id)
  }
  if (route.path.startsWith('/treatment-plans/')) {
    const id = await firstId(page, API_BASE, '/api/v1/treatment_plan/treatment-plans')
    return id && route.path.replace(':id', id)
  }
  if (route.path.startsWith('/payroll/periods/')) {
    const id = await firstId(page, API_BASE, '/api/v1/payroll/periods')
    return id && route.path.replace(':id', id)
  }
  return undefined
}

/**
 * GitHub #45 (DF-44): a clean run of the suites below can leave a
 * module-not-installed route or a no-seeded-row dynamic route
 * entirely unexamined, and `test.skip()` alone leaves no trace of
 * that in the result — a green run and a run that silently scanned
 * 40 fewer routes than it should have look identical. Every skip in
 * this file now goes through this wrapper instead of calling
 * `test.skip` directly, so the full list of what was skipped and why
 * is written out by the `afterAll` below regardless of whether the
 * run otherwise looks clean.
 */
type SkippedRoute = { suite: string, path: string, reason: string }
const skippedRoutes: SkippedRoute[] = []

function skipAndRecord(suite: string, path: string, condition: boolean, reason: string): void {
  if (condition) skippedRoutes.push({ suite, path, reason })
  test.skip(condition, reason)
}

/**
 * GitHub #45 (DF-44): the `public-token` suite below only ever drove
 * these three pages with a deliberately INVALID token — the real,
 * populated "successful token" screen an actual patient link lands on
 * (a patient who scanned a QR, opened a budget link, or opened a push
 * opt-in link) was never scanned by anything. This mints a real,
 * live token per route via the same staff-facing mechanism the app
 * itself uses to generate these links (see `mintCheckinToken`/
 * `mintPushSubscribeToken` in `_discovery.ts` for the no-side-effect
 * reasoning), so that state gets coverage too.
 *
 * `undefined` means "no seeded fixture to mint from" (e.g. zero
 * appointments/patients in this environment) — the caller records
 * and skips exactly like `resolveDynamicPath`'s callers do, rather
 * than inventing a full synthetic appointment/patient/budget here
 * (that would duplicate business rules this file has no business
 * owning — CLAUDE.md's "reuse the canonical service" rule).
 */
async function resolvePopulatedPublicTokenPath(page: Page, route: RouteEntry): Promise<string | undefined> {
  if (route.path.startsWith('/p/check-in/')) {
    const appointmentId = await firstId(page, API_BASE, '/api/v1/agenda/appointments')
    if (!appointmentId) return undefined
    const token = await mintCheckinToken(page, API_BASE, appointmentId)
    return route.path.replace(':token', token)
  }
  if (route.path.startsWith('/p/budget/')) {
    // No minting needed: every budget gets a permanent `public_token`
    // at creation (budget/CLAUDE.md, ADR 0006) — just read an existing
    // one's. The list endpoint's own `BudgetListResponse` doesn't carry
    // `public_token` (only the detail `BudgetResponse`/
    // `BudgetDetailResponse` does), so this resolves an id first, then
    // fetches the detail. Note: with the default `public_auth_method`
    // of "phone_last4", this real token lands on the verification-code
    // screen, not the full budget detail — still a materially
    // different, real populated state than the invalid-token 404.
    const budgetId = await firstId(page, API_BASE, '/api/v1/budget/budgets')
    if (!budgetId) return undefined
    const budget = await fetchJson<{ public_token?: string }>(
      page,
      `${API_BASE}/api/v1/budget/budgets/${budgetId}`
    )
    return budget.public_token ? route.path.replace(':token', budget.public_token) : undefined
  }
  if (route.path.startsWith('/p/push/')) {
    const patientId = await firstId(page, API_BASE, '/api/v1/patients')
    if (!patientId) return undefined
    const token = await mintPushSubscribeToken(page, API_BASE, patientId)
    return route.path.replace(':token', token)
  }
  return undefined
}

/**
 * GitHub #132 (DF-128): `runScan` used to navigate, wait for network
 * idle, and run axe straight away — with no check that the navigation
 * actually landed on the requested screen. A login redirect, a shared
 * Nuxt/Nitro error page, or an unexpected 404 could therefore acquire
 * the requested screen's test name and be scanned (or silently pass)
 * in its place. #133's own investigation found exactly this: 42
 * "contrast failure" reports that were actually the Nitro dev-time
 * error page (rendered via Youch — `nitropack/dist/runtime/internal/
 * error/dev.mjs` → `youch`), not 42 independent Dentisflow defects.
 *
 * This establishes page identity *before* counting a scan as valid:
 * - the navigation response's HTTP status (never >= 400 — a real
 *   error response is never "the intended screen", for any route
 *   kind, including `public-token`'s deliberately-invalid-token case,
 *   which this app resolves with a 200 + an in-page graceful error,
 *   never a transport-level error),
 * - the final route (no silent redirect away — e.g. to `/login`),
 * - the absence of Youch's own DOM signature (`.metadata-group` /
 *   the default title "An error has occurred" — see `youch/build/src/
 *   templates/error_metadata/main.js` and `index.js`'s own default),
 * - the absence of Nuxt's default fatal-error page (`error-404.vue`/
 *   `error-500.vue` — both render a unique `h1.tabular-nums` status
 *   code heading found in no real Dentisflow screen).
 *
 * A failure here throws with a `BLOCKED:` prefix — a distinct failure
 * category from a genuine accessibility violation (`describeViolations`
 * below, unprefixed) — so report tooling can separate "coverage never
 * established" from "the intended screen has a real a11y defect"
 * (acceptance criterion: count blocked scans separately).
 */
const YOUCH_ERROR_TITLE = 'An error has occurred'

class BlockedScanError extends Error {
  constructor(reason: string) {
    super(`BLOCKED: ${reason}`)
    this.name = 'BlockedScanError'
  }
}

async function assertPageIdentity(
  page: Page,
  path: string,
  response: Awaited<ReturnType<Page['goto']>>
): Promise<void> {
  const status = response?.status()
  if (status === undefined || status >= 400) {
    throw new BlockedScanError(`navigation to ${path} returned HTTP ${status ?? '(no response)'}`)
  }

  const finalPath = new URL(page.url()).pathname
  if (finalPath !== path) {
    throw new BlockedScanError(`navigating to ${path} landed on ${finalPath} instead (redirected away)`)
  }

  const title = await page.title()
  const youchMarker = await page.locator('.metadata-group').count()
  if (title === YOUCH_ERROR_TITLE || youchMarker > 0) {
    throw new BlockedScanError(
      `${path} rendered the Nitro/Youch dev-time error page instead of the real screen`
    )
  }

  const nuxtErrorMarker = await page.locator('h1.tabular-nums').count()
  if (nuxtErrorMarker > 0) {
    throw new BlockedScanError(`${path} rendered Nuxt's default error page instead of the real screen`)
  }
}

async function runScan(page: Page, path: string) {
  const response = await page.goto(path)
  await page.waitForLoadState('networkidle')
  await assertPageIdentity(page, path, response)
  const results = await scan(page)
  expect(results.violations, describeViolations(results)).toEqual([])
}

test.describe('accessibility (axe-core, WCAG 2.1 A/AA) @a11y', () => {
  /**
   * GitHub #133 (DF-129), repair priority #2: Nuxt DevTools' own
   * floating overlay (a third-party dev tool, not application code)
   * renders a "ms" timing label at a measured 3.54:1 contrast — a real
   * axe `color-contrast` failure, but on `nuxt-devtools-panel`, never
   * on any real Dentisflow screen. `nuxt.config.ts` already documents
   * the fix (`NUXT_DEVTOOLS=false`) as a required pre-step for a
   * "stable e2e run", but — unlike the `TESTING` env var, which
   * `scripts/e2e.sh` hard-checks (#125) — nothing ever enforced it, so
   * a run against a frontend started without that override silently
   * scans the overlay instead of catching the misconfiguration. One
   * check, once per suite run, against whichever route loads first —
   * the overlay is a fixed element always present once devtools is on,
   * regardless of route.
   */
  test.beforeAll(async ({ browser }) => {
    const page = await browser.newPage()
    try {
      await page.goto('/login')
      // DevTools mounts its floating-panel custom element asynchronously,
      // well after the initial document load — the same reason runScan's
      // own `networkidle` wait exists before anything else inspects the
      // page.
      await page.waitForLoadState('networkidle')
      const devtoolsPresent = await page.locator('nuxt-devtools-frame').count()
      if (devtoolsPresent > 0) {
        throw new Error(
          'Nuxt DevTools is enabled on the running frontend — its own overlay fails '
          + 'axe color-contrast checks (GitHub #133), contaminating every scan in this '
          + 'suite. Fix: NUXT_DEVTOOLS=false docker compose up -d --force-recreate frontend'
        )
      }
    } finally {
      await page.close()
    }
  })

  test.describe('public', () => {
    for (const route of ROUTE_CATALOG.filter(r => r.kind === 'public')) {
      test(`${route.module} ${route.path}`, async ({ page }) => {
        skipAndRecord(
          'public', route.path,
          !(await isReachable(route, page)), `${route.module} is not installed in this environment`
        )
        await runScan(page, route.path)
      })
    }
  })

  test.describe('public token (invalid token — the graceful error state is a real screen too)', () => {
    for (const route of ROUTE_CATALOG.filter(r => r.kind === 'public-token')) {
      test(`${route.module} ${route.path}`, async ({ page }) => {
        skipAndRecord(
          'public-token-invalid', route.path,
          !(await isReachable(route, page)), `${route.module} is not installed in this environment`
        )
        await runScan(page, route.path.replace(':token', 'e2e-invalid-token'))
      })
    }
  })

  test.describe('public token (valid — minted live by the test, the populated/successful state)', () => {
    test.use({ role: 'admin' })

    for (const route of ROUTE_CATALOG.filter(r => r.kind === 'public-token')) {
      test(`${route.module} ${route.path}`, async ({ loggedIn, browser }) => {
        // Unlike `isReachable` (which treats every `public-token` route as
        // always reachable — true for the error-state scan above, since it
        // needs no backend state at all), minting a real token DOES require
        // the owning module to actually be installed, so this checks the
        // real active-module list directly instead.
        const active = await activeModuleNames(loggedIn, API_BASE)
        skipAndRecord(
          'public-token-valid', route.path,
          !active.has(route.module), `${route.module} is not installed in this environment`
        )
        const resolved = await resolvePopulatedPublicTokenPath(loggedIn, route)
        skipAndRecord(
          'public-token-valid', route.path,
          !resolved, `no seeded row available to mint a real token for ${route.path}`
        )
        // axe-core's own Playwright integration requires a page created
        // from an explicit `browser.newContext()` (`browser.newPage()`
        // alone throws "Please use browser.newContext()") — and a fresh
        // context is what we want anyway: scanning with no admin
        // session, like a real patient opening the link.
        const anonContext = await browser.newContext()
        try {
          const anonPage = await anonContext.newPage()
          await runScan(anonPage, resolved!)
        } finally {
          await anonContext.close()
        }
      })
    }
  })

  test.describe('authenticated', () => {
    test.use({ role: 'admin' })

    for (const route of ROUTE_CATALOG.filter(r => r.kind === 'authenticated')) {
      test(`${route.module} ${route.path}`, async ({ loggedIn }) => {
        skipAndRecord(
          'authenticated', route.path,
          !(await isReachable(route, loggedIn)), `${route.module} is not installed in this environment`
        )
        await runScan(loggedIn, route.path)
      })
    }

    for (const route of ROUTE_CATALOG.filter(r => r.kind === 'dynamic')) {
      test(`${route.module} ${route.path}`, async ({ loggedIn }) => {
        skipAndRecord(
          'dynamic', route.path,
          !(await isReachable(route, loggedIn)), `${route.module} is not installed in this environment`
        )
        const resolved = await resolveDynamicPath(loggedIn, route)
        skipAndRecord('dynamic', route.path, !resolved, `no seeded row available to resolve ${route.path}`)
        await runScan(loggedIn, resolved!)
      })
    }
  })

  test.afterAll(() => {
    // GitHub #45 (DF-44): make every skip in this run auditable instead
    // of invisible — written unconditionally (even an empty list) so a
    // missing file always means the suite never got this far, never
    // "there happened to be nothing to report."
    mkdirSync('test-results', { recursive: true })
    writeFileSync(
      'test-results/a11y-skipped-routes.json',
      JSON.stringify({ generatedAt: new Date().toISOString(), skipped: skippedRoutes }, null, 2)
    )
  })
})
