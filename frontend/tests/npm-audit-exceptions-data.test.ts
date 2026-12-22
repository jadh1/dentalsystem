import { readFileSync } from 'node:fs'
import { describe, expect, it } from 'vitest'
import { evaluateReport, resolveAdvisoryIds } from '../scripts/npm-audit-exceptions/evaluate.mjs'
import { ADVISORIES, FAMILIES } from '../scripts/npm-audit-exceptions/data.mjs'

const FIXTURE = JSON.parse(
  readFileSync(`${process.cwd()}/tests/fixtures/npm-audit-report-2026-12-19.json`, 'utf8')
)

describe('the real npm-audit exception registry against the 2026-12-19 live report', () => {
  it('accepts every one of the 24 packages in the real report, including @vitest/coverage-v8', () => {
    const result = evaluateReport(FIXTURE.vulnerabilities, {
      advisories: ADVISORIES,
      families: FAMILIES,
      today: '2026-12-19'
    })
    expect(result.blocking).toEqual([])
    expect(result.accepted.map(a => a.package).sort()).toEqual(
      Object.keys(FIXTURE.vulnerabilities).sort()
    )
  })

  it('resolves @vitest/coverage-v8\'s advisories transitively through vitest (no direct advisory of its own)', () => {
    const ids = resolveAdvisoryIds('@vitest/coverage-v8', FIXTURE.vulnerabilities)
    expect(ids.size).toBeGreaterThan(0)
    for (const id of ids) {
      expect(ADVISORIES[id]).toBeDefined()
      expect(ADVISORIES[id].family).toBe('vitest')
    }
  })

  it('every advisory in the registry belongs to a family that exists in FAMILIES', () => {
    for (const [id, advisory] of Object.entries(ADVISORIES)) {
      expect(FAMILIES[advisory.family], `${id} references unknown family ${advisory.family}`).toBeDefined()
    }
  })

  it('every family\'s review date matches ADR 0054\'s own "Review date:" line (anti-drift guard)', () => {
    const adrText = readFileSync(
      `${process.cwd()}/../docs/adr/0054-nuxt-pin-vulnerability-exception.md`,
      'utf8'
    )
    const match = adrText.match(/Review date:\s*(\d{4}-\d{2}-\d{2})/)
    expect(match, 'ADR 0054 must have a "Review date: YYYY-MM-DD" line').not.toBeNull()
    const adrDate = match![1]
    expect(adrDate).toBe('2027-03-13') // the pre-existing date this task must preserve, never extend
    for (const [slug, family] of Object.entries(FAMILIES)) {
      expect(family.reviewDate, `family ${slug} must match ADR 0054's own date exactly`).toBe(adrDate)
    }
  })

  it('still blocks a hypothetical brand-new advisory on an already-accepted package (regression guard against re-grandfathering)', () => {
    const vulnerabilities = {
      ...FIXTURE.vulnerabilities,
      nuxt: {
        ...FIXTURE.vulnerabilities.nuxt,
        via: [
          ...FIXTURE.vulnerabilities.nuxt.via,
          { url: 'https://github.com/advisories/GHSA-0000-0000-0000' }
        ]
      }
    }
    const result = evaluateReport(vulnerabilities, { advisories: ADVISORIES, families: FAMILIES, today: '2026-12-19' })
    const nuxtResult = result.blocking.find(b => b.package === 'nuxt')
    expect(nuxtResult).toBeDefined()
    expect(nuxtResult?.reason).toMatch(/unknown advisory/i)
  })

  it('accepts GHSA-7356-3q55-jvxm, the 2026-12-22 sixth vue-i18n-intlify advisory, without extending its review date', () => {
    expect(ADVISORIES['GHSA-7356-3q55-jvxm']).toMatchObject({
      family: 'vue-i18n-intlify',
      originPackage: '@intlify/shared',
      range: '=10.0.8'
    })
    const vulnerabilities = {
      '@intlify/shared': {
        via: [{ url: 'https://github.com/advisories/GHSA-7356-3q55-jvxm' }]
      }
    }
    const result = evaluateReport(vulnerabilities, { advisories: ADVISORIES, families: FAMILIES, today: '2026-12-22' })
    expect(result.blocking).toEqual([])
    expect(result.accepted.map(a => a.package)).toEqual(['@intlify/shared'])
    expect(FAMILIES['vue-i18n-intlify'].reviewDate).toBe('2027-03-13')
  })

  it('blocks every package once the review date has passed (expiration is enforced, not decorative)', () => {
    const result = evaluateReport(FIXTURE.vulnerabilities, {
      advisories: ADVISORIES,
      families: FAMILIES,
      today: '2027-03-14'
    })
    expect(result.accepted).toEqual([])
    expect(result.blocking.length).toBe(Object.keys(FIXTURE.vulnerabilities).length)
    expect(result.blocking.every(b => /expired/i.test(b.reason))).toBe(true)
  })
})
