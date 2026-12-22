import { readFileSync } from 'node:fs'
import { describe, expect, it } from 'vitest'

/**
 * GitHub #152: a preset swatch picker for the clinic brand color, reusing
 * colors already themed/audited elsewhere in this app (main.css's own
 * --color-*-accent tokens) rather than inventing new, unaudited ones.
 *
 * Static source check, same rationale as the existing #151 regression
 * test in clinic-brand-color.test.ts and
 * organization-financial-secondary-currency-clear.test.ts: a full mount
 * of this component pulls in a heavy composable graph (permissions,
 * phone input, country/currency option builders, logo upload) for a
 * single-component structural guard.
 */
describe('GitHub #152: clinic brand color preset swatches', () => {
  const source = readFileSync(
    `${process.cwd()}/app/components/settings/pages/ClinicInfoPage.vue`,
    'utf-8'
  )

  it('defines a named preset palette reusing this app\'s own themed accent colors', () => {
    expect(source).toContain('BRAND_COLOR_PRESETS')
    // main.css's own --color-success-accent/--color-warning-accent/
    // --color-danger-accent/--color-secondary-accent — already audited
    // for contrast elsewhere in this app, not new unaudited hexes.
    for (const hex of ['#0EA5E9', '#7C3AED', '#0F9D58', '#D97706', '#DC2626']) {
      expect(source).toContain(hex)
    }
  })

  it('renders each preset as an accessible, labeled swatch button', () => {
    expect(source).toMatch(/v-for="preset in BRAND_COLOR_PRESETS"/)
    expect(source).toMatch(/:aria-label="t\(preset\.labelKey\)"/)
  })

  it('shows a checkmark on the swatch matching the current brand_color', () => {
    const block = source.slice(
      source.indexOf('v-for="preset in BRAND_COLOR_PRESETS"'),
      source.indexOf('v-for="preset in BRAND_COLOR_PRESETS"') + 600
    )
    expect(block).toMatch(/i-lucide-check/)
    // Case-insensitive both ways: the backend lowercases brand_color on
    // save (schemas.py's validate_brand_color), so a reloaded clinic's
    // value won't match an uppercase preset literally without this.
    expect(block).toMatch(/form\.brand_color\.toLowerCase\(\)\s*===\s*preset\.hex\.toLowerCase\(\)/)
  })

  it('shows an inline error on the brand color field when the typed hex is invalid', () => {
    expect(source).toMatch(/:error="brandColorError \|\| undefined"/)
    expect(source).toContain('t(\'settings.brandColorInvalid\')')
  })

  it('blocks save() while the typed hex is invalid', () => {
    const block = source.slice(source.indexOf('async function save()'), source.indexOf('async function save()') + 400)
    expect(block).toMatch(/if\s*\(brandColorError\.value\)\s*return/)
  })
})
