import { readFileSync } from 'node:fs'
import { describe, expect, it } from 'vitest'

/**
 * Regression guard for GitHub #146: OrganizationMembersPage.vue's role
 * selectors used the raw API values (`org_admin`, `org_reporting_viewer`)
 * as both the stored value AND the displayed label — a French or Arabic
 * admin saw the literal English snake_case string, not a translation.
 *
 * Static source check (same shape as #138's guard): asserts the raw
 * literal label is gone and the translated-label lookup is present.
 */
describe('OrganizationMembersPage role option labels', () => {
  it('never hardcodes the raw role value as a label literal', () => {
    const source = readFileSync(
      `${process.cwd()}/app/components/settings/pages/OrganizationMembersPage.vue`,
      'utf-8'
    )
    expect(source).not.toMatch(/label:\s*['"]org_admin['"]/)
    expect(source).not.toMatch(/label:\s*['"]org_reporting_viewer['"]/)
    expect(source).toContain('t(\'settings.organization.roleName.org_admin\')')
    expect(source).toContain('t(\'settings.organization.roleName.org_reporting_viewer\')')
  })
})
