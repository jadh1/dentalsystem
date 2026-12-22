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
    const block = source.slice(
      source.indexOf('t(\'settings.brandColorHelp\')'),
      // 900 -> 1000 (GitHub #152): the brandColorError :error binding
      // added just before this block pushed the native input/v-else
      // pair further from the :help prop.
      source.indexOf('t(\'settings.brandColorHelp\')') + 1000
    )
    expect(block).toMatch(/<input[^>]*v-if="form\.brand_color"[^>]*type="color"/s)
    expect(block).toContain('v-else')
  })
})
