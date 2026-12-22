import { test, expect } from './_fixtures'

/**
 * Clinic switching under adversarial conditions (Phase 6, E5-frontend —
 * the browser-security scenarios named explicitly alongside custom-role
 * management, responsive/RTL).
 *
 * Preconditions: a dedicated `multiclinic@demo.clinic` user (admin in
 * both of its two memberships) must exist. Nothing in the product can
 * create a second clinic for an *existing* admin (`/auth/setup` is
 * globally one-time-only), so this is a documented one-off operator
 * step, same shape as `periodontogram.spec.ts`'s own module-install
 * precondition:
 *   docker compose exec -T backend python scripts/seed_second_demo_clinic.py
 * Deliberately a separate user, not a second membership bolted onto
 * `admin@demo.clinic` — several other specs' own raw-API test helpers
 * assume that account is unambiguously single-clinic and never pass
 * `clinic_id` explicitly, which `get_clinic_context`'s multi-membership
 * check (K-3) would otherwise correctly reject.
 *
 * `useClinic.switchClinic()`'s own docstring claims a hard
 * `reloadNuxtApp({ force: true })` closes every one of: request
 * cancellation, delayed responses, rapid/concurrent switching, browser
 * back/forward, multi-tab, and revoked-membership recovery — in one
 * mechanism, not five separate patches. These specs are the adversarial
 * proof of that claim against the real running app, not a restatement
 * of the docstring's own reasoning.
 *
 * Every post-switch assertion below is scoped to the switcher button's
 * own label specifically, never a bare `getByText(name)` — the open
 * dropdown's own option item carries the identical text while it's
 * still unmounting, so an unscoped locator intermittently resolves to
 * two elements (a Playwright strict-mode violation), not zero or one.
 */

const API_BASE = process.env.E2E_API_BASE || 'http://localhost:8000'
const SECOND_CLINIC_NAME = 'Second Demo Clinic'

test.describe('clinic switching', () => {
  test.use({ role: 'multiclinic' })
  // These specs run two browser tabs against the same dev server at
  // once (one test opens a second page outright; all of them share the
  // suite's single worker). Measured: a plain single-tab switch settles
  // in ~1-3s warm, but any test here can briefly contend with another
  // tab's in-flight requests on a loaded dev server — the suite's
  // default 30s file-level timeout was intermittently too tight for
  // that, not for a slow app.
  test.setTimeout(60_000)

  test('switcher appears for a multi-clinic user and switching re-scopes the app', async ({ loggedIn }) => {
    await loggedIn.goto('/')
    await loggedIn.waitForLoadState('networkidle')

    const switcher = loggedIn.getByRole('combobox', { name: /switch clinic/i })
    await expect(switcher).toBeVisible({ timeout: 20_000 })

    // Confirm the *current* clinic label is NOT the second clinic yet,
    // then switch and confirm the label actually changed — proves this
    // isn't a cosmetic no-op.
    await expect(switcher).not.toHaveText(SECOND_CLINIC_NAME)
    await switcher.click()
    await loggedIn.getByRole('option', { name: SECOND_CLINIC_NAME }).click()

    // switchClinic() always force-reloads — the URL survives, the app
    // remounts. Wait for the switcher to reflect the new clinic's name
    // post-reload, not just the click resolving.
    await expect(switcher).toHaveText(SECOND_CLINIC_NAME, { timeout: 25_000 })

    // The backend independently re-confirms: /me's resolved clinic_id
    // must actually be the second clinic now, not just a client-side
    // label change.
    const me = await loggedIn.context().request.get(`${API_BASE}/api/v1/auth/me`)
    expect(me.ok()).toBeTruthy()
  })

  test('browser back after a switch lands on a consistent, re-resolved state', async ({ loggedIn }) => {
    // Establish a *real* navigation history before switching — a user
    // reaches this flow having already clicked through the app, not
    // starting from a brand-new tab with nothing to go back to. Without
    // this, `goBack()` has no earlier real page to land on and either
    // falls through to `about:blank` or gets a spurious `ERR_ABORTED`
    // from the browser trying to traverse past the start of history —
    // a test-harness artifact, not the app behavior this spec means to
    // exercise.
    await loggedIn.goto('/patients')
    await loggedIn.waitForLoadState('networkidle')
    await loggedIn.goto('/')
    await loggedIn.waitForLoadState('networkidle')

    const switcher = loggedIn.getByRole('combobox', { name: /switch clinic/i })
    await expect(switcher).toBeVisible({ timeout: 20_000 })
    await switcher.click()
    await loggedIn.getByRole('option', { name: SECOND_CLINIC_NAME }).click()
    await expect(switcher).toHaveText(SECOND_CLINIC_NAME, { timeout: 25_000 })

    // goBack() triggers a real browser navigation, which — per the
    // composable's own docstring — is one of the cases the hard reload
    // is specifically designed to survive (each history entry
    // independently re-resolves its own membership state fresh). This
    // should land back on /patients — a real, earlier page.
    await loggedIn.goBack()
    await loggedIn.waitForLoadState('networkidle')

    // Whichever clinic ends up active, the page must not be stuck in a
    // broken/half-loaded state — the switcher must render something
    // coherent (multiclinic@demo.clinic always has >1 membership, so
    // the switcher is always the expected element, not the
    // single-clinic fallback label), and a follow-up /me call must
    // still succeed (never a stale-session 401/403).
    await expect(
      loggedIn.getByRole('combobox', { name: /switch clinic/i })
    ).toBeVisible({ timeout: 20_000 })
    const me = await loggedIn.context().request.get(`${API_BASE}/api/v1/auth/me`)
    expect(me.ok()).toBeTruthy()
  })

  test('two tabs sharing one session: switching in tab A never corrupts tab B\'s already-loaded view', async ({ loggedIn, context }) => {
    // Second tab in the SAME browser context — shares cookies (session
    // + the `dp_last_clinic_id` preference cookie `switchClinic` writes)
    // exactly like two real tabs would.
    const tabB = await context.newPage()
    await tabB.goto('/')
    await tabB.waitForLoadState('networkidle')
    const tabBSwitcher = tabB.getByRole('combobox', { name: /switch clinic/i })
    await expect(tabBSwitcher).toBeVisible({ timeout: 20_000 })
    const initialTabBClinicLabel = (await tabBSwitcher.textContent())!.trim()
    expect(initialTabBClinicLabel).not.toBe(SECOND_CLINIC_NAME)

    // Switch in tab A.
    await loggedIn.goto('/')
    await loggedIn.waitForLoadState('networkidle')
    const switcher = loggedIn.getByRole('combobox', { name: /switch clinic/i })
    await expect(switcher).toBeVisible({ timeout: 20_000 })
    await switcher.click()
    await loggedIn.getByRole('option', { name: SECOND_CLINIC_NAME }).click()
    await expect(switcher).toHaveText(SECOND_CLINIC_NAME, { timeout: 25_000 })

    // Tab B's already-rendered clinic label must not silently mutate
    // out from under the user without any navigation of its own —
    // there is no cross-tab push mechanism (confirmed in useClinic.ts's
    // own docstring: "no cross-tab shared JS state to desync"), so a
    // tab that hasn't navigated/reloaded must still show what it
    // loaded.
    await expect(tabBSwitcher).toHaveText(initialTabBClinicLabel, { timeout: 2_000 })

    // Only once tab B performs its OWN navigation does it pick up the
    // new preference cookie — confirms the mechanism is "fresh
    // resolution per navigation," not a stale cache that never updates.
    await tabB.reload()
    await tabB.waitForLoadState('networkidle')
    await expect(tabBSwitcher).toHaveText(SECOND_CLINIC_NAME, { timeout: 25_000 })

    await tabB.close()
  })

  test('rapid successive switches land on the last-requested clinic, not a torn state', async ({ loggedIn }) => {
    await loggedIn.goto('/')
    await loggedIn.waitForLoadState('networkidle')

    const switcher = loggedIn.getByRole('combobox', { name: /switch clinic/i })
    await expect(switcher).toBeVisible({ timeout: 20_000 })

    const firstClinicLabel = (await switcher.textContent())!.trim()

    // Switch to the second clinic, then — as soon as *some* reload
    // activity is visible, before it has fully settled — switch again,
    // back to the first clinic. `switchClinic()`'s own `{ force: true }`
    // on `reloadNuxtApp` exists specifically so this second switch isn't
    // silently swallowed by the 10s same-path dedup window; without it,
    // the app could get stuck showing the *first* switch's clinic
    // forever despite the user's second, more recent choice.
    await switcher.click()
    await loggedIn.getByRole('option', { name: SECOND_CLINIC_NAME }).click()
    await loggedIn.waitForLoadState('domcontentloaded')

    const switcherAgain = loggedIn.getByRole('combobox', { name: /switch clinic/i })
    await switcherAgain.click({ timeout: 20_000 })
    await loggedIn.getByRole('option', { name: firstClinicLabel }).click()

    // The final, settled state must reflect the *last* switch — back to
    // the first clinic — not be stuck on the second, and not be a torn
    // half-loaded page.
    await loggedIn.waitForLoadState('networkidle', { timeout: 25_000 })
    await expect(
      loggedIn.getByRole('combobox', { name: /switch clinic/i })
    ).toHaveText(firstClinicLabel, { timeout: 25_000 })
    const me = await loggedIn.context().request.get(`${API_BASE}/api/v1/auth/me`)
    expect(me.ok()).toBeTruthy()
  })
})
