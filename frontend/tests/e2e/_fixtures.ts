import { test as base, expect, type Cookie, type Page } from '@playwright/test'

/**
 * Credentials for the seeded demo users (`./scripts/seed-demo.sh`).
 * All share the password `demo1234`.
 */
export const ROLES = {
  admin: 'admin@demo.clinic',
  dentist: 'dentist@demo.clinic',
  hygienist: 'hygienist@demo.clinic',
  assistant: 'assistant@demo.clinic',
  receptionist: 'receptionist@demo.clinic',
  // Dedicated multi-clinic admin (admin in both of its two memberships) —
  // scripts/seed_second_demo_clinic.py. Deliberately NOT a second
  // membership on `admin@demo.clinic` itself: several other specs'
  // raw-API test helpers assume that account is unambiguously
  // single-clinic and never pass `clinic_id` explicitly, which
  // `get_clinic_context`'s multi-membership-ambiguity check (K-3) would
  // otherwise correctly reject. A dedicated account isolates the
  // precondition to only the specs that opt into it.
  multiclinic: 'multiclinic@demo.clinic',
  // Organization-scoped admin (ADR 0048) — holds an `OrganizationMembership`
  // with the `org_admin` system role, no `ClinicMembership` role implied by
  // it (deliberately separate accounts: see dependencies.py's own note that
  // a clinic role must never satisfy `require_org_permission`).
  // scripts/seed_org_admin_fixture.py's documented, explicit precondition —
  // same one-off-seed pattern as `multiclinic` above.
  orgAdmin: 'org-admin@demo.clinic'
} as const

export type Role = keyof typeof ROLES

const API_BASE = process.env.E2E_API_BASE || 'http://localhost:8000'

/**
 * One real `/login` call per role, per worker process, ever. The login
 * endpoint is rate-limited (`5/minute`, `core/auth/router.py`) outside
 * `TESTING=true` — a suite with many `loggedIn`-fixture tests (e.g. the
 * a11y sweep's ~100+ authenticated routes) calling `login()` fresh for
 * every single test trips that limiter well before the suite finishes,
 * which looks like mass test failure but is actually the login step
 * itself 429ing. Toggling `TESTING` on the shared dev backend is out of
 * scope here (other sessions may depend on its current behaviour), so
 * the fix lives entirely on this side: cache the session cookies the
 * first successful login for a role returns, and replay them into every
 * later `login()` call for that same role instead of posting again.
 *
 * SA-10 full-catalog pass (2026-12-12): `force` lets a caller bypass
 * the cache and re-run the real `/login` POST. Added as a defence
 * against the cached cookie set being a snapshot that could in
 * principle outlive `ACCESS_TOKEN_EXPIRE_MINUTES` (15) on a run this
 * long, surfacing as a 401 on `accessibility.spec.ts`'s raw API probes
 * (which bypass the app's own client-side refresh-on-401 flow). That
 * theory turned out not to be what was actually causing routes to skip
 * there — verified directly, the real cause was three wrong hardcoded
 * API paths in that file, fixed there — but `force` is still correct,
 * harmless insurance against a genuine expiry on a slower run.
 */
const sessionCookieCache = new Map<Role, Cookie[]>()

/**
 * Log in via direct API call + cookie set (cache permitting).
 *
 * We bypass the browser form for two reasons:
 * 1. Chromium's preflight interaction with Nuxt's client-side fetch
 *    flakes in Playwright (the form works fine in a real browser).
 * 2. Auth state is the HttpOnly session cookie set the backend returned
 *    on /login (ADR 0023) — the API request shares the page's cookie jar.
 *
 * After this, a regular ``page.goto(...)`` hits the auth middleware
 * with the token already present and skips the redirect to ``/login``.
 */
export async function login(page: Page, role: Role, force = false): Promise<void> {
  const ctx = page.context()
  const origin = page.url() !== 'about:blank' ? new URL(page.url()).origin : 'http://localhost:3000'

  const cached = force ? undefined : sessionCookieCache.get(role)
  if (cached) {
    await ctx.addCookies(cached)
  } else {
    const form = new URLSearchParams({
      username: ROLES[role],
      password: 'demo1234'
    })
    const response = await ctx.request.post(`${API_BASE}/api/v1/auth/login`, {
      data: form.toString(),
      headers: { 'content-type': 'application/x-www-form-urlencoded' }
    })
    if (!response.ok()) {
      throw new Error(`login failed: ${response.status()} ${await response.text()}`)
    }
  }

  await ctx.addCookies([
    {
      // Pin the UI language. SSR and hydration then agree from the
      // first paint, so text locators never race a post-hydration
      // language switch — the race that blocked prod-build e2e, where
      // lazy locale messages arrive as a hashed chunk after hydration
      // (#259). Pinned to `en` because the suite's locators are
      // authored against the English chrome (e.g. /New payment/i);
      // seeded *data* (patient and treatment names) stays Spanish
      // either way.
      name: 'dentisflow_locale',
      value: 'en',
      url: origin
    }
  ])

  // Prime the session by landing on the dashboard.
  await page.goto('/')
  // Cold boot (auth + redirect + hydration) legitimately takes longer
  // than interactive navigation on loaded CI runners: budget twice the
  // repo's 15s navigation timeout instead of the 10s that flaked under
  // memory pressure (#645).
  await page.waitForURL(url => url.pathname === '/', { timeout: 30_000 })

  // ADR 0023: the backend answered with HttpOnly session cookies. The
  // browser context's request client shares the context's cookie jar,
  // and cookies are host-scoped (not port-scoped), so the `localhost`
  // cookies set by the :8000 API are sent to the :3000 app as well —
  // nothing to copy by hand any more. (Re)cache them *after* the dashboard
  // load above, not right after the POST: the app's own access-token
  // refresh can rotate the session cookie during that first hydration, and
  // caching the pre-refresh value would hand every later `login()` call a
  // cookie the app itself already considers stale — sending each of them
  // through the client-side refresh flow instead (a *different*
  // rate-limited endpoint, `10/minute`), trading one 429 source for
  // another. Always refreshing the cache here keeps it on the latest
  // valid cookie regardless of which call (this one or a cached replay)
  // is what actually lands on this role next.
  sessionCookieCache.set(role, await ctx.cookies())
}

type RoleFixture = {
  role: Role
  loggedIn: Page
}

export const test = base.extend<RoleFixture>({
  role: ['admin', { option: true }],
  loggedIn: async ({ page, role }, use) => {
    await login(page, role)
    await use(page)
  }
})

export { expect }
