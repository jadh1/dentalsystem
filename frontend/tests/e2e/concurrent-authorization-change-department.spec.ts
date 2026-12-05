import { test, expect, type Page } from './_fixtures'
import type { BrowserContext } from '@playwright/test'

/**
 * Department-scoped concurrent authorization change (E5-dep extended,
 * Phase 4 Batch 6 / ADR 0046). Same property as
 * `concurrent-authorization-change.spec.ts`'s clinic-level tests — a
 * mid-session authorization change must be reflected on the affected
 * user's very next request, never cached — but for a department-scoped
 * custom role instead of a clinic-wide one. The backend's own
 * department-scope guards (`_refuse_department_scoped_role_outside_
 * department`, `_validate_department_scope`) are already covered at the
 * API level; this is the browser-level gap that file's own scope never
 * covered (it predates Batch 6's department-scoped roles entirely).
 *
 * Entirely disposable fixtures, created and torn down by the test
 * itself — no seed script needed, unlike the organization-scoped
 * sibling spec (there is no analogous "department" concept pre-seeded
 * for `admin@demo.clinic`, but creating one is a normal admin action
 * `admin@demo.clinic` already has clinic-wide permission for).
 */

const API_BASE = process.env.E2E_API_BASE || 'http://localhost:8000'

async function csrfHeader(context: BrowserContext): Promise<Record<string, string>> {
  const cookies = await context.cookies()
  const csrf = cookies.find(c => c.name === 'dp_csrf')?.value
  return csrf ? { 'X-CSRF-Token': csrf } : {}
}

test.describe('concurrent authorization change — department-scoped role', () => {
  test.use({ role: 'admin' })

  test('revoking a department-scoped role mid-session is reflected on the very next request', async ({
    loggedIn,
    browser
  }) => {
    const adminCtx = loggedIn.context()
    const suffix = Date.now().toString().slice(-8)

    const patientsList = await adminCtx.request.get(`${API_BASE}/api/v1/patients?page_size=1`)
    const patientId = (await patientsList.json()).data[0].id

    // A disposable department this test owns end-to-end.
    const deptRes = await adminCtx.request.post(`${API_BASE}/api/v1/departments`, {
      data: { name: `E5-dep Dept ${suffix}` },
      headers: { 'content-type': 'application/json', ...(await csrfHeader(adminCtx)) }
    })
    expect(deptRes.ok()).toBeTruthy()
    const departmentId = (await deptRes.json()).data.id

    // A custom role scoped to that department (ADR 0046) — grants
    // odontogram.write, the same concrete permission the clinic-level
    // sibling spec uses, for the same reason (receptionist legitimately
    // holds patients.write too, so that permission wouldn't actually
    // change on revocation).
    const roleRes = await adminCtx.request.post(`${API_BASE}/api/v1/roles`, {
      data: {
        name: `dept-role-${suffix}`,
        permissions: ['odontogram.write'],
        department_id: departmentId
      },
      headers: { 'content-type': 'application/json', ...(await csrfHeader(adminCtx)) }
    })
    expect(roleRes.ok()).toBeTruthy()
    const role = (await roleRes.json()).data
    const roleName: string = role.name
    const roleId: string = role.id

    // A disposable staff account, created plain (no department-scoped
    // role can be assigned at creation time — UserCreate has no
    // department_id field, same documented two-step path update_user's
    // own docstring describes), then assigned both role + department in
    // the same PUT.
    const email = `dept-concurrent-${suffix}@test.clinic`
    const created = await adminCtx.request.post(`${API_BASE}/api/v1/auth/users`, {
      data: {
        email,
        password: 'Str0ngPassw0rd!!',
        first_name: 'DeptConcurrent',
        last_name: 'Test',
        role: 'receptionist'
      },
      headers: { 'content-type': 'application/json', ...(await csrfHeader(adminCtx)) }
    })
    expect(created.ok()).toBeTruthy()
    const userId = (await created.json()).data.id

    const assign = await adminCtx.request.put(`${API_BASE}/api/v1/auth/users/${userId}`, {
      data: { role: roleName, department_id: departmentId },
      headers: { 'content-type': 'application/json', ...(await csrfHeader(adminCtx)) }
    })
    expect(assign.ok()).toBeTruthy()

    // A genuinely separate browser context for the staff account.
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

    const beforeWrite = await staffContext.request.put(
      `${API_BASE}/api/v1/odontogram/patients/${patientId}/teeth/12`,
      {
        data: { general_condition: 'healthy' },
        headers: { 'content-type': 'application/json', ...(await csrfHeader(staffContext)) }
      }
    )
    expect(beforeWrite.ok()).toBeTruthy()

    // Admin revokes the department-scoped role from the FIRST context,
    // independently of the staff session — back to plain receptionist,
    // which has no odontogram.write.
    const revoke = await adminCtx.request.put(`${API_BASE}/api/v1/auth/users/${userId}`, {
      data: { role: 'receptionist', department_id: null },
      headers: { 'content-type': 'application/json', ...(await csrfHeader(adminCtx)) }
    })
    expect(revoke.ok()).toBeTruthy()

    // The staff session never reloaded — its very next write attempt
    // must be denied, because authorization is re-checked fresh on
    // every request (same property the clinic-level spec proves, now
    // for a department-scoped role specifically).
    const writeAttempt = await staffContext.request.put(
      `${API_BASE}/api/v1/odontogram/patients/${patientId}/teeth/12`,
      {
        data: { general_condition: 'healthy' },
        headers: { 'content-type': 'application/json', ...(await csrfHeader(staffContext)) }
      }
    )
    expect(writeAttempt.status()).toBe(403)

    await staffContext.close()

    // Cleanup: this test's own disposable fixtures only.
    await adminCtx.request.delete(`${API_BASE}/api/v1/auth/users/${userId}`, {
      headers: await csrfHeader(adminCtx)
    })
    await adminCtx.request.delete(`${API_BASE}/api/v1/roles/${roleId}`, {
      headers: await csrfHeader(adminCtx)
    })
    await adminCtx.request.delete(`${API_BASE}/api/v1/departments/${departmentId}`, {
      headers: await csrfHeader(adminCtx)
    })
  })
})
