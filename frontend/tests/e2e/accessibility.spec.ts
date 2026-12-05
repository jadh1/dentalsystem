import AxeBuilder from '@axe-core/playwright'
import { test, expect } from './_fixtures'

/**
 * B46 (accessibility audit half; a11y testing, originally B20). An
 * audit-and-close-gaps pass across the main app shell and the settings
 * pages built this cycle — never a translation rewrite (B46's own
 * preservation rule, unrelated to this file, which touches no i18n
 * content at all).
 *
 * Scoped to WCAG 2.0/2.1 A+AA via axe-core's own tag filter — the same
 * floor most automated audits target. A violation here is a real,
 * automatically-detectable defect (missing label, insufficient
 * contrast, a landmark/heading-order problem); it is not a full manual
 * WCAG conformance review, which axe-core itself documents it cannot
 * provide (roughly a third of WCAG is only checkable by a human).
 */

const WCAG_TAGS = ['wcag2a', 'wcag2aa', 'wcag21a', 'wcag21aa']

async function scan(page: Parameters<typeof AxeBuilder>[0]['page']) {
  return new AxeBuilder({ page }).withTags(WCAG_TAGS).analyze()
}

function describeViolations(results: Awaited<ReturnType<typeof scan>>): string {
  return results.violations
    .map(v => `${v.id} (${v.impact}): ${v.help} — ${v.nodes.length} node(s)\n  ${v.helpUrl}`)
    .join('\n')
}

test.describe('accessibility (axe-core, WCAG 2.1 A/AA) @a11y', () => {
  test.use({ role: 'admin' })

  test('login page', async ({ page }) => {
    await page.goto('/login')
    await page.waitForLoadState('networkidle')
    const results = await scan(page)
    expect(results.violations, describeViolations(results)).toEqual([])
  })

  test('home dashboard', async ({ loggedIn }) => {
    await loggedIn.goto('/')
    await loggedIn.waitForLoadState('load')
    const results = await scan(loggedIn)
    expect(results.violations, describeViolations(results)).toEqual([])
  })

  test('settings → clinic info', async ({ loggedIn }) => {
    await loggedIn.goto('/settings/general/clinic')
    await loggedIn.waitForLoadState('networkidle')
    const results = await scan(loggedIn)
    expect(results.violations, describeViolations(results)).toEqual([])
  })

  test('settings → users', async ({ loggedIn }) => {
    await loggedIn.goto('/settings/people/users')
    await loggedIn.waitForLoadState('networkidle')
    const results = await scan(loggedIn)
    expect(results.violations, describeViolations(results)).toEqual([])
  })

  test('settings → agent approvals', async ({ loggedIn }) => {
    await loggedIn.goto('/settings/integrations/agent-approvals')
    await loggedIn.waitForLoadState('networkidle')
    const results = await scan(loggedIn)
    expect(results.violations, describeViolations(results)).toEqual([])
  })

  test('settings → integration health (B24)', async ({ loggedIn }) => {
    await loggedIn.goto('/settings/integrations/integration-health')
    await loggedIn.waitForLoadState('networkidle')
    const results = await scan(loggedIn)
    expect(results.violations, describeViolations(results)).toEqual([])
  })

  test('settings → notifications (templates + delivery log + quiet hours)', async ({ loggedIn }) => {
    await loggedIn.goto('/settings/notifications')
    await loggedIn.waitForLoadState('networkidle')
    const results = await scan(loggedIn)
    expect(results.violations, describeViolations(results)).toEqual([])
  })
})
