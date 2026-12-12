import { existsSync, readFileSync } from 'node:fs'
import { fileURLToPath } from 'node:url'
import AxeBuilder from '@axe-core/playwright'
import { test, expect, type Page } from './_fixtures'
import { ROUTE_CATALOG, type RouteEntry } from './route-catalog'

const HERE = fileURLToPath(new URL('.', import.meta.url))

/**
 * B46 (accessibility audit half; a11y testing, originally B20).
 *
 * SA-10: this used to hand-pick 7 routes. It now drives every real
 * screen in the app via `route-catalog.ts` (128 entries, kept fresh by
 * `scripts/check-route-catalog-freshness.mjs` in CI) — one shared
 * mechanism instead of ad hoc per-route test blocks, so a newly added
 * page can't silently go unscanned the way the other 121 previously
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

async function scan(page: Parameters<typeof AxeBuilder>[0]['page']) {
  return new AxeBuilder({ page }).withTags(WCAG_TAGS).analyze()
}

function describeViolations(results: Awaited<ReturnType<typeof scan>>): string {
  return results.violations
    .map(v => `${v.id} (${v.impact}): ${v.help} — ${v.nodes.length} node(s)\n  ${v.helpUrl}`)
    .join('\n')
}

/**
 * Which module layers are actually mounted right now. Read directly —
 * the live file, not git history — because this is exactly the
 * "which denominator" question CLAUDE.md's modules.json caution is
 * about: a dev environment commonly has only a subset of modules
 * installed, and a route belonging to an uninstalled module 404s by
 * design (the module-gate route middleware, #326) — that is not an
 * accessibility defect in that page, there's no page to scan yet.
 */
function installedModules(): Set<string> | null {
  const path = `${HERE}../../modules.json`
  if (!existsSync(path)) return null
  const data = JSON.parse(readFileSync(path, 'utf8')) as { modules: Array<{ name: string }> }
  return new Set(data.modules.map(m => m.name))
}

const INSTALLED = installedModules()

function isReachable(route: RouteEntry): boolean {
  if (route.module === 'host') return true
  if (INSTALLED === null) return true // can't tell — assume reachable, let the test itself fail loudly if not
  return INSTALLED.has(route.module)
}

async function firstId(page: Page, path: string): Promise<string | undefined> {
  const res = await page.context().request.get(`${API_BASE}${path}?page=1&page_size=1`)
  if (!res.ok()) return undefined
  const body = (await res.json()) as { data?: Array<{ id: string }> }
  return body.data?.[0]?.id
}

/**
 * Resolves the one dynamic segment each `kind: 'dynamic'` route needs,
 * by prefix — these 7 routes are few enough that an explicit mapping
 * is clearer than a generic "guess the resource from the path" rule.
 */
async function resolveDynamicPath(page: Page, route: RouteEntry): Promise<string | undefined> {
  if (route.path.startsWith('/patients/')) {
    const id = await firstId(page, '/api/v1/patients')
    return id && route.path.replace(':id', id)
  }
  if (route.path.startsWith('/budgets/') || route.path.startsWith('/invoices/from-budget/')) {
    const id = await firstId(page, '/api/v1/budgets')
    return id && route.path.replace(':id', id).replace(':budgetId', id)
  }
  if (route.path.startsWith('/invoices/')) {
    const id = await firstId(page, '/api/v1/invoices')
    return id && route.path.replace(':id', id)
  }
  if (route.path.startsWith('/treatment-plans/')) {
    const id = await firstId(page, '/api/v1/treatment-plans')
    return id && route.path.replace(':id', id)
  }
  if (route.path.startsWith('/payroll/periods/')) {
    const id = await firstId(page, '/api/v1/payroll/periods')
    return id && route.path.replace(':id', id)
  }
  return undefined
}

async function runScan(page: Page, path: string) {
  await page.goto(path)
  await page.waitForLoadState('networkidle')
  const results = await scan(page)
  expect(results.violations, describeViolations(results)).toEqual([])
}

test.describe('accessibility (axe-core, WCAG 2.1 A/AA) @a11y', () => {
  test.describe('public', () => {
    for (const route of ROUTE_CATALOG.filter(r => r.kind === 'public')) {
      test(`${route.module} ${route.path}`, async ({ page }) => {
        test.skip(!isReachable(route), `${route.module} is not installed in this environment`)
        await runScan(page, route.path)
      })
    }
  })

  test.describe('public token (invalid token — the graceful error state is a real screen too)', () => {
    for (const route of ROUTE_CATALOG.filter(r => r.kind === 'public-token')) {
      test(`${route.module} ${route.path}`, async ({ page }) => {
        test.skip(!isReachable(route), `${route.module} is not installed in this environment`)
        await runScan(page, route.path.replace(':token', 'e2e-invalid-token'))
      })
    }
  })

  test.describe('authenticated', () => {
    test.use({ role: 'admin' })

    for (const route of ROUTE_CATALOG.filter(r => r.kind === 'authenticated')) {
      test(`${route.module} ${route.path}`, async ({ loggedIn }) => {
        test.skip(!isReachable(route), `${route.module} is not installed in this environment`)
        await runScan(loggedIn, route.path)
      })
    }

    for (const route of ROUTE_CATALOG.filter(r => r.kind === 'dynamic')) {
      test(`${route.module} ${route.path}`, async ({ loggedIn }) => {
        test.skip(!isReachable(route), `${route.module} is not installed in this environment`)
        const resolved = await resolveDynamicPath(loggedIn, route)
        test.skip(!resolved, `no seeded row available to resolve ${route.path}`)
        await runScan(loggedIn, resolved!)
      })
    }
  })
})
