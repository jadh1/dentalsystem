import { describe, expect, it } from 'vitest'
import {
  extractAdvisoryId,
  resolveAdvisoryIds,
  evaluateReport
} from '../scripts/npm-audit-exceptions/evaluate.mjs'

describe('extractAdvisoryId', () => {
  it('extracts the GHSA id from a real advisory URL', () => {
    expect(extractAdvisoryId('https://github.com/advisories/GHSA-82fw-gwwq-j7x9')).toBe(
      'GHSA-82fw-gwwq-j7x9'
    )
  })

  it('returns null for a URL with no GHSA id', () => {
    expect(extractAdvisoryId('https://example.com/not-an-advisory')).toBeNull()
  })
})

describe('resolveAdvisoryIds', () => {
  it('resolves a direct advisory object on the package itself', () => {
    const vulnerabilities = {
      leaf: {
        via: [{ url: 'https://github.com/advisories/GHSA-aaaa-bbbb-cccc' }]
      }
    }
    expect(resolveAdvisoryIds('leaf', vulnerabilities)).toEqual(
      new Set(['GHSA-aaaa-bbbb-cccc'])
    )
  })

  it('resolves a transitive-only package by following name-only via entries', () => {
    const vulnerabilities = {
      consumer: { via: ['root'] },
      root: { via: [{ url: 'https://github.com/advisories/GHSA-aaaa-bbbb-cccc' }] }
    }
    expect(resolveAdvisoryIds('consumer', vulnerabilities)).toEqual(
      new Set(['GHSA-aaaa-bbbb-cccc'])
    )
  })

  it('collects every advisory when a package carries more than one', () => {
    const vulnerabilities = {
      multi: {
        via: [
          { url: 'https://github.com/advisories/GHSA-aaaa-bbbb-cccc' },
          { url: 'https://github.com/advisories/GHSA-dddd-eeee-ffff' }
        ]
      }
    }
    expect(resolveAdvisoryIds('multi', vulnerabilities)).toEqual(
      new Set(['GHSA-aaaa-bbbb-cccc', 'GHSA-dddd-eeee-ffff'])
    )
  })

  it('does not infinite-loop on a dependency cycle', () => {
    const vulnerabilities = {
      a: { via: ['b', { url: 'https://github.com/advisories/GHSA-aaaa-bbbb-cccc' }] },
      b: { via: ['a'] }
    }
    expect(resolveAdvisoryIds('a', vulnerabilities)).toEqual(
      new Set(['GHSA-aaaa-bbbb-cccc'])
    )
  })

  it('throws on a malformed via entry (object with no usable url)', () => {
    const vulnerabilities = { broken: { via: [{ title: 'no url field' }] } }
    expect(() => resolveAdvisoryIds('broken', vulnerabilities)).toThrow()
  })

  it('throws when via is not an array', () => {
    const vulnerabilities = { broken: { via: 'not-an-array' } }
    expect(() => resolveAdvisoryIds('broken', vulnerabilities)).toThrow()
  })
})

const TODAY = '2026-12-19'
const FAMILIES = {
  'test-family': {
    reviewDate: '2027-03-13',
    justification: 'test justification',
    riskAssessment: 'test risk assessment',
    permanentRemediation: 'test remediation'
  },
  'expired-family': {
    reviewDate: '2026-01-01',
    justification: 'expired justification',
    riskAssessment: 'expired risk',
    permanentRemediation: 'expired remediation'
  }
}
const ADVISORIES = {
  'GHSA-aaaa-bbbb-cccc': { family: 'test-family', title: 'Accepted advisory' },
  'GHSA-dddd-eeee-ffff': { family: 'expired-family', title: 'Expired advisory' }
}

describe('evaluateReport', () => {
  it('accepts a package whose only advisory is in a current, non-expired family', () => {
    const vulnerabilities = {
      pkg: { via: [{ url: 'https://github.com/advisories/GHSA-aaaa-bbbb-cccc' }] }
    }
    const result = evaluateReport(vulnerabilities, { advisories: ADVISORIES, families: FAMILIES, today: TODAY })
    expect(result.blocking).toEqual([])
    expect(result.accepted.map(a => a.package)).toEqual(['pkg'])
  })

  it('blocks a package whose advisory is not in the accepted list at all (unknown advisory)', () => {
    const vulnerabilities = {
      pkg: { via: [{ url: 'https://github.com/advisories/GHSA-0000-0000-0000' }] }
    }
    const result = evaluateReport(vulnerabilities, { advisories: ADVISORIES, families: FAMILIES, today: TODAY })
    expect(result.accepted).toEqual([])
    expect(result.blocking).toHaveLength(1)
    expect(result.blocking[0].package).toBe('pkg')
    expect(result.blocking[0].reason).toMatch(/unknown advisory/i)
  })

  it('blocks a package whose accepted advisory belongs to an expired family', () => {
    const vulnerabilities = {
      pkg: { via: [{ url: 'https://github.com/advisories/GHSA-dddd-eeee-ffff' }] }
    }
    const result = evaluateReport(vulnerabilities, { advisories: ADVISORIES, families: FAMILIES, today: TODAY })
    expect(result.accepted).toEqual([])
    expect(result.blocking).toHaveLength(1)
    expect(result.blocking[0].reason).toMatch(/expired/i)
  })

  it('requires EVERY advisory on a package to be accepted — partial coverage still blocks', () => {
    const vulnerabilities = {
      pkg: {
        via: [
          { url: 'https://github.com/advisories/GHSA-aaaa-bbbb-cccc' }, // accepted
          { url: 'https://github.com/advisories/GHSA-0000-0000-0000' } // unknown
        ]
      }
    }
    const result = evaluateReport(vulnerabilities, { advisories: ADVISORIES, families: FAMILIES, today: TODAY })
    expect(result.accepted).toEqual([])
    expect(result.blocking).toHaveLength(1)
    expect(result.blocking[0].reason).toMatch(/unknown advisory/i)
  })

  it('blocks a brand-new unrelated advisory on a package that already has an accepted one — never grandfathered', () => {
    // Same shape as the previous test but framed explicitly against the
    // "previously accepted package" scenario: pkg's FIRST advisory is a
    // real, currently-accepted one; its SECOND is new and unlisted. The
    // package as a whole must still block.
    const vulnerabilities = {
      pkg: {
        via: [
          { url: 'https://github.com/advisories/GHSA-aaaa-bbbb-cccc' },
          { url: 'https://github.com/advisories/GHSA-9999-9999-9999' }
        ]
      }
    }
    const result = evaluateReport(vulnerabilities, { advisories: ADVISORIES, families: FAMILIES, today: TODAY })
    expect(result.blocking).toHaveLength(1)
    expect(result.blocking[0].package).toBe('pkg')
  })

  it('throws on a malformed report shape (vulnerabilities is not an object map)', () => {
    expect(() =>
      evaluateReport(null, { advisories: ADVISORIES, families: FAMILIES, today: TODAY })
    ).toThrow()
    expect(() =>
      evaluateReport('not-an-object', { advisories: ADVISORIES, families: FAMILIES, today: TODAY })
    ).toThrow()
  })
})
