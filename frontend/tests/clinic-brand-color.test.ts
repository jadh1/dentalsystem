import { readFileSync } from 'node:fs'
import { describe, expect, it } from 'vitest'

describe('GitHub #151: brand color help text and unset-vs-black distinction', () => {
  it('brandColorHelp no longer promises PDF styling anywhere brand_color is not actually consumed', () => {
    // backend/app/core/pdf_branding.py (every module's shared PDF-branding
    // helper) only ever renders the clinic logo — no PDF generator reads
    // brand_color at all; only core/email/service.py does.
    for (const locale of ['en', 'fr', 'ar']) {
      const data = JSON.parse(readFileSync(`${process.cwd()}/i18n/locales/${locale}.json`, 'utf-8'))
      expect(data.settings.brandColorHelp.toLowerCase()).not.toMatch(/pdf/)
    }
  })

  it('ClinicInfoPage.vue never binds the native color input directly to an empty brand_color', () => {
    // A native <input type="color"> always holds a real color — the
    // browser coerces an empty bound value to black, making "unset"
    // visually identical to "admin chose black". The real color input
    // must only render once a value exists; unset gets its own
    // v-else affordance.
    const source = readFileSync(
      `${process.cwd()}/app/components/settings/pages/ClinicInfoPage.vue`,
      'utf-8'
    )
    // GitHub #152 inserted the preset-swatch grid between the field's
    // opening and this native-input block, pushing it well past the
    // original 900-char window — widened accordingly.
    const block = source.slice(
      source.indexOf('t(\'settings.brandColorHelp\')'),
      source.indexOf('t(\'settings.brandColorHelp\')') + 2500
    )
    expect(block).toMatch(/<input[^>]*v-if="form\.brand_color"[^>]*type="color"/s)
    expect(block).toContain('v-else')
  })

  it('GitHub #152: the preset swatch grid exposes an accessible group, name and pressed-state per swatch', () => {
    const source = readFileSync(
      `${process.cwd()}/app/components/settings/pages/ClinicInfoPage.vue`,
      'utf-8'
    )
    const block = source.slice(
      source.indexOf('t(\'settings.brandColorHelp\')'),
      source.indexOf('t(\'settings.brandColorHelp\')') + 2500
    )
    expect(block).toMatch(/role="group"/)
    expect(block).toMatch(/:aria-label="t\('settings\.brandColorPresets'\)"/)
    expect(block).toMatch(/v-for="preset in brandColorPresets"/)
    expect(block).toMatch(/:aria-label="t\(preset\.labelKey\)"/)
    expect(block).toMatch(/:aria-pressed="isSelectedPreset\(preset\.hex\)"/)
  })
})
