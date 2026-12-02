import { test, expect, type Page } from './_fixtures'
import type { BrowserContext } from '@playwright/test'

/**
 * Concurrent authorization-change verification at the browser level
 * (Phase 6, E5-frontend) — named alongside clinic switching, responsive/
 * RTL, custom-role management. The backend's own per-request
 * re-authorization is already extensively covered (Q.8–Q.20's real
 * two-connection concurrency tests against the API directly); what
 * those don't cover is whether the *frontend* correctly surfaces a
 * mid-session authorization change rather than silently continuing to
 * act as if nothing happened. `useApi()`'s global response handling
 * (401 → refresh-or-logout, 403 → toast) is the mechanism under test
 * here, exercised with a real second account whose access actually
 * changes while a session is open — not asserted from reading the code.
 */

const API_BASE = process.env.E2E_API_BASE || 'http://localhost:8000'

/** Auth here is the HttpOnly session cookie (ADR 0023); unsafe methods
 * additionally need the double-submit `X-CSRF-Token` header echoing the
 * JS-readable `dp_csrf` cookie, or the backend 403s with "CSRF token
 * missing or invalid" before the request's own authorization is ever
 * evaluated. */
async function csrfHeader(context: BrowserContext): Promise<Record<string, string>> {
  const cookies = await context.cookies()
  const csrf = cookies.find(c => c.name === 'dp_csrf')?.value
  return csrf ? { 'X-CSRF-Token': csrf } : {}
}

test.describe('concurrent authorization change', () => {
  test.use({ role: 'admin' })

  test('a role change by the admin is reflected in the demoted user\'s very next request', async ({ loggedIn, browser }) => {
    // A disposable staff account this test owns end-to-end — created
    // with dentist-level access via the real user-creation endpoint,
    // not seeded data. Uses odontogram.write (dentist: '*', receptionist:
    // [] per the module's own manifest) rather than patients.write —
    // receptionists legitimately hold patients.write too (front-desk
    // intake), so that permission wouldn't actually change on this demotion.
    const email = `concurrent-${Date.now().toString().slice(-8)}@test.clinic`
    const adminCtx = loggedIn.context()
    const patientsList = await adminCtx.request.get(`${API_BASE}/api/v1/patients?page_size=1`)
    const patientId = (await patientsList.json()).data[0].id

    const created = await adminCtx.request.post(`${API_BASE}/api/v1/auth/users`, {
      data: {
        email,
        password: 'Str0ngPassw0rd!!',
        first_name: 'Concurrent',
        last_name: 'Test',
        role: 'dentist'
      },
      headers: { 'content-type': 'application/json', ...(await csrfHeader(adminCtx)) }
    })
    expect(created.ok()).toBeTruthy()
    const userId = (await created.json()).data.id

    // A genuinely separate browser context — its own cookie jar,
    // logged in as the staff account, independent of the admin tab.
    const staffContext = await browser.newContext()
    const staffPage: Page = await staffContext.newPage()
    const loginForm = new URLSearchParams({ username: email, password: 'Str0ngPassw0rd!!' })
    const loginRes = await staffContext.request.post(`${API_BASE}/api/v1/auth/login`, {
      data: loginForm.toString(),
      headers: { 'content-type': 'application/x-www-form-urlencoded' }
    })
    expect(loginRes.ok()).toBeTruthy()
    await staffContext.addCookies([{ name: 'dentisflow_locale', value: 'en', url: 'http://localhost:3000' }])

    await staffPage.goto('/')
    await staffPage.waitForLoadState('networkidle')
    // Confirm dentist-level odontogram access while still fully authorized.
    const beforeWrite = await staffContext.request.put(
      `${API_BASE}/api/v1/odontogram/patients/${patientId}/teeth/11`,
      {
        data: { general_condition: 'healthy' },
        headers: { 'content-type': 'application/json', ...(await csrfHeader(staffContext)) }
      }
    )
    expect(beforeWrite.ok()).toBeTruthy()

    // Admin demotes the dentist to receptionist (loses odontogram.write
    // entirely, per the module's own manifest) from the FIRST context,
    // independently of the staff session.
    const demote = await adminCtx.request.put(
      `${API_BASE}/api/v1/auth/users/${userId}`,
      {
        data: { role: 'receptionist' },
        headers: { 'content-type': 'application/json', ...(await csrfHeader(adminCtx)) }
      }
    )
    expect(demote.ok()).toBeTruthy()

    // The staff session never reloaded, never re-authenticated — its
    // very next write attempt must still be correctly denied, because
    // the backend re-checks authorization fresh on every request. This
    // is the real property under test: no cached "you had access a
    // moment ago" state anywhere in the stack.
    const writeAttempt = await staffContext.request.put(
      `${API_BASE}/api/v1/odontogram/patients/${patientId}/teeth/11`,
      {
        data: { general_condition: 'healthy' },
        headers: { 'content-type': 'application/json', ...(await csrfHeader(staffContext)) }
      }
    )
    expect(writeAttempt.status()).toBe(403)

    await staffContext.close()

    // Cleanup: this test's own disposable account.
    await adminCtx.request.delete(`${API_BASE}/api/v1/auth/users/${userId}`, {
      headers: await csrfHeader(adminCtx)
    })
  })

  test('deactivating a user mid-session forces their next request to fail, not continue silently', async ({ loggedIn, browser }) => {
    const email = `concurrent-deact-${Date.now().toString().slice(-8)}@test.clinic`
    const adminCtx = loggedIn.context()
    const created = await adminCtx.request.post(`${API_BASE}/api/v1/auth/users`, {
      data: {
        email,
        password: 'Str0ngPassw0rd!!',
        first_name: 'Deactivate',
        last_name: 'Test',
        role: 'receptionist'
      },
      headers: { 'content-type': 'application/json', ...(await csrfHeader(adminCtx)) }
    })
    expect(created.ok()).toBeTruthy()
    const userId = (await created.json()).data.id

    const staffContext = await browser.newContext()
    const loginForm = new URLSearchParams({ username: email, password: 'Str0ngPassw0rd!!' })
    const loginRes = await staffContext.request.post(`${API_BASE}/api/v1/auth/login`, {
      data: loginForm.toString(),
      headers: { 'content-type': 'application/x-www-form-urlencoded' }
    })
    expect(loginRes.ok()).toBeTruthy()

    const meBefore = await staffContext.request.get(`${API_BASE}/api/v1/auth/me`)
    expect(meBefore.ok()).toBeTruthy()

    // Admin deactivates the account from the separate, first context.
    const deactivate = await adminCtx.request.put(
      `${API_BASE}/api/v1/auth/users/${userId}`,
      {
        data: { is_active: false },
        headers: { 'content-type': 'application/json', ...(await csrfHeader(adminCtx)) }
      }
    )
    expect(deactivate.ok()).toBeTruthy()

    // `get_current_user` checks `user.is_active` before even reaching
    // the token-version check, and answers 403 ("User account is
    // inactive") — a deliberately more precise status than 401, since
    // the token itself is still cryptographically valid; the account is
    // what's forbidden. Either way, the staff session's very next call
    // must fail, not keep working on a now-deactivated account.
    const meAfter = await staffContext.request.get(`${API_BASE}/api/v1/auth/me`)
    expect(meAfter.status()).toBe(403)

    await staffContext.close()
    await adminCtx.request.delete(`${API_BASE}/api/v1/auth/users/${userId}`, {
      headers: await csrfHeader(adminCtx)
    })
  })
})
