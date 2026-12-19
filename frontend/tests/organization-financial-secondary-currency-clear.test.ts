import { readFileSync } from 'node:fs'
import { describe, expect, it } from 'vitest'

/**
 * Regression guard for GitHub #138: the secondary-currency `USelectMenu`
 * on OrganizationFinancialPage.vue specified `clear-icon` without the
 * `clear` prop — Nuxt UI's SelectMenu only mounts the actual clear
 * button (`ComboboxCancel`) when `clear` itself is truthy (see
 * `node_modules/@nuxt/ui/dist/runtime/components/SelectMenu.vue`:
 * `v-if="!!clear && !isModelValueEmpty(modelValue)"`) — `clear-icon`
 * alone just names which icon *would* render, it doesn't enable
 * clearing. A clinic switching back to a single currency had no way to
 * remove the secondary selection through this control.
 *
 * Static source check rather than a full component mount: this is a
 * single required-prop regression, the same shape (and same rationale)
 * as `dropdown-width-convention.test.ts`'s allowlist guards.
 */
describe('OrganizationFinancialPage secondary-currency clear button', () => {
  it('passes both `clear` and `clear-icon` on the secondary-currency select', () => {
    const source = readFileSync(
      `${process.cwd()}/app/components/settings/pages/OrganizationFinancialPage.vue`,
      'utf-8'
    )
    const secondaryCurrencyBlock = source.slice(
      source.indexOf('v-model="form.secondary_currency"'),
      source.indexOf('v-model="form.secondary_currency"') + 300
    )
    // `\bclear\b` alone would also match the "clear" inside "clear-icon"
    // (a hyphen is a non-word character, so a word boundary still forms
    // right before it) — the negative lookahead excludes that case, so
    // this only matches a genuinely standalone `clear` attribute.
    expect(secondaryCurrencyBlock).toMatch(/\bclear\b(?!-)/)
    expect(secondaryCurrencyBlock).toContain('clear-icon')
  })
})
