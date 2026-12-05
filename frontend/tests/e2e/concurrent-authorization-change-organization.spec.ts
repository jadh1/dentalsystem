import { test, expect, type Page } from './_fixtures'
import type { Browser, BrowserContext } from '@playwright/test'

/**
 * Organization-scoped concurrent authorization change (E5-dep extended,
 * Phase 4 Batch 10 / ADR 0048). Same property as
 * `concurrent-authorization-change.spec.ts`'s clinic-level tests — a
 * mid-session authorization change must be reflected on the affected
 * user's very next request, never cached — now for an organization-
 * scoped role (`org_reporting_viewer`) instead of a clinic one.
 * `require_org_permission` is a deliberately separate code path from
 * `require_permission` (ADR 0048 §4: a clinic role, even admin's `*`,
 * must never satisfy it) — this file is the browser-level proof that
 * revocation on *that* path is just as immediate, which predates this
 * spec entirely (it postdates the original E5-frontend scope).
 *
 * Needs `org-admin@demo.clinic`, a dedicated fixture with no equivalent
 * in the base seed data (`/setup` never creates an `OrganizationMembership`
 * — ADR 0048's org layer is additive/opt-in). Precondition:
 *   docker compose exec -T backend python scripts/seed_org_admin_fixture.py
 */

const API_BASE = process.env.E2E_API_BASE || 'http://localhost:8000'

async function csrfHeader(context: BrowserContext): Promise<Record<string, string>> {
  const cookies = await context.cookies()
  const csrf = cookies.find(c => c.name === 'dp_csrf')?.value
  return csrf ? { 'X-CSRF-Token': csrf } : {}
}

async function loginAs(browser: Browser, email: string, password: string): Promise<BrowserContext> {
  const context = await browser.newContext()
  const form = new URLSearchParams({ username: email, password })
  const res = await context.request.post(`${API_BASE}/api/v1/auth/login`, {
    data: form.toString(),
    headers: { 'content-type': 'application/x-www-form-urlencoded' }
  })
  expect(res.ok()).toBeTruthy()
  await context.addCookies([{ name: 'dentisflow_locale', value: 'en', url: 'http://localhost:3000' }])
  return context
}

test.describe('concurrent authorization change — organization-scoped role', () => {
  test.use({ role: 'admin' })

  test('revoking an organization membership mid-session is reflected on the very next request', async ({
    loggedIn,
    browser
  }) => {
    const adminCtx = loggedIn.context()
    const suffix = Date.now().toString().slice(-8)

    // A disposable clinic user (plain receptionist — clinic role is
    // irrelevant here; only the org-level grant below matters) that
    // `org-admin@demo.clinic` will grant/revoke organization access for.
    const email = `org-concurrent-${suffix}@test.clinic`
    const created = await adminCtx.request.post(`${API_BASE}/api/v1/auth/users`, {
      data: {
        email,
        password: 'Str0ngPassw0rd!!',
        first_name: 'OrgConcurrent',
        last_name: 'Test',
        role: 'receptionist'
      },
      headers: { 'content-type': 'application/json', ...(await csrfHeader(adminCtx)) }
    })
    expect(created.ok()).toBeTruthy()
    const userId = (await created.json()).data.id

    // A genuinely separate context for the dedicated org-admin fixture.
    const orgAdminCtx = await loginAs(browser, 'org-admin@demo.clinic', 'demo1234')

    const grant = await orgAdminCtx.request.post(`${API_BASE}/api/v1/organizations/members`, {
      data: { email, role: 'org_reporting_viewer' },
      headers: { 'content-type': 'application/json', ...(await csrfHeader(orgAdminCtx)) }
    })
    expect(grant.ok()).toBeTruthy()
    const membershipId = (await grant.json()).data.membership_id

    // A third, genuinely separate context for the disposable user itself.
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

    const reportQuery = 'date_from=2026-01-01&date_to=2026-12-31'
    const beforeRead = await staffContext.request.get(
      `${API_BASE}/api/v1/reports/organization/billing-summary?${reportQuery}`
    )
    expect(beforeRead.ok()).toBeTruthy()

    // org-admin revokes the organization membership from its OWN
    // context, independently of the staff session.
    const revoke = await orgAdminCtx.request.delete(
      `${API_BASE}/api/v1/organizations/members/${membershipId}`,
      { headers: await csrfHeader(orgAdminCtx) }
    )
    expect(revoke.status()).toBe(204)

    // The staff session never reloaded — its very next read attempt
    // must be denied. `get_organization_context` 403s with zero
    // memberships, proving `require_org_permission`'s revocation is as
    // immediate as the clinic-level `require_permission` path the
    // sibling spec already covers.
    const readAttempt = await staffContext.request.get(
      `${API_BASE}/api/v1/reports/organization/billing-summary?${reportQuery}`
    )
    expect(readAttempt.status()).toBe(403)

    await staffContext.close()
    await orgAdminCtx.close()

    // Cleanup: this test's own disposable user only.
    await adminCtx.request.delete(`${API_BASE}/api/v1/auth/users/${userId}`, {
      headers: await csrfHeader(adminCtx)
    })
  })
})
