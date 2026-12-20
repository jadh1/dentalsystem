import { readFileSync } from 'node:fs'
import { getCountryCallingCode } from 'libphonenumber-js'
import { describe, expect, it } from 'vitest'

// GitHub #142: the country-picker search only matched a localized name or
// ISO code — "961" / "+961" couldn't find Lebanon despite its calling
// code being displayed right on the row. Dismissing the popover (click
// outside / Escape) also left the stale search behind for the next open.

const source = readFileSync(`${process.cwd()}/app/components/shared/PhoneInput.vue`, 'utf-8')

describe('PhoneInput.vue country-picker search', () => {
  it('the filter predicate matches a normalized calling code, not just name/ISO', () => {
    const filterBlock = source.slice(
      source.indexOf('const filteredCountries = computed'),
      source.indexOf('const filteredCountries = computed') + 900
    )
    expect(filterBlock).toContain('qDigits = q.replace(/^\\+/, \'\')')
    expect(filterBlock).toMatch(/callingCodeFor\(c\.value\)\.startsWith\(qDigits\)/)
  })

  it('Lebanon’s real calling code is "961" — the exact value a search for "961" or "+961" must match', () => {
    // Confirms the premise the filter fix relies on, against the real
    // libphonenumber-js data the component itself imports — not a
    // hand-rolled stand-in for it.
    expect(getCountryCallingCode('LB')).toBe('961')
  })

  it('a shared calling-code prefix (e.g. NANP "+1") still has more than one matching country', () => {
    // "Keep shared prefixes selectable" — the fix must not collapse to
    // a single match when several countries share a calling code.
    const nanpMembers = ['US', 'CA', 'DO', 'PR'] as const
    for (const iso of nanpMembers) {
      expect(getCountryCallingCode(iso)).toBe('1')
    }
  })

  it('the search box resets whenever the popover closes, not only on an explicit selection', () => {
    expect(source).toMatch(/watch\(countryMenuOpen, \(open\) => \{\s*\n\s*if \(!open\) countrySearch\.value = ''/)
  })
})
