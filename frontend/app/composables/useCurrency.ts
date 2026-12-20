// Single source of truth for rendering money in the frontend.
// - Currency comes from `currentClinic.currency` (one clinic = one currency).
// - Locale follows the user's UI language (Intl handles separators/symbols).
//
// Components that render money should call `format()` (or use the `<Money>`
// component, which delegates here). No callsite should hardcode a currency
// literal or inline `Intl.NumberFormat`. The fallback below is 'USD', not
// 'EUR' -- this product's default market is Lebanon (see backend
// country_presets.py, which defaults "LB" to USD, not the locally unstable
// LBP); never reach for EUR as a generic default anywhere in this codebase.

// GitHub #6 (DF-05, CUR-03 completed 2026-12-18): in the 'en' locale,
// Intl.NumberFormat puts a letter-code currency with no dedicated
// glyph (LBP, AED, ...) BEFORE the digits -- "LBP 9,000,000" -- while
// 'es'/'fr'/'ar' all put the same code AFTER the digits --
// "9.000.000 LBP" / "9 000 000 £LB" / "٩٬٠٠٠٬٠٠٠ ل.ل." -- confirmed
// directly against this runtime's Intl data, same inconsistency as
// (and independent of) the backend's babel-based formatter. Matches
// only a leading ASCII letter-code (2-5 letters, optionally after a
// minus sign) immediately followed by the separator Intl itself
// inserted and the digits -- never a real currency symbol ($, €, £),
// which Intl already positions correctly per locale.
const PREFIX_CODE_PATTERN = /^(-?)([A-Z]{2,5})(\s)(.*)$/

export function useCurrency() {
  const { currentClinic } = useClinic()
  const { currentLocale } = useLocale()

  function format(amount: number | string | null | undefined): string {
    if (amount == null || amount === '') return '—'
    const value = typeof amount === 'string' ? Number(amount) : amount
    if (Number.isNaN(value)) return '—'
    const currency = currentClinic.value?.currency ?? 'USD'
    const text = new Intl.NumberFormat(currentLocale.value, {
      style: 'currency',
      currency
    }).format(value)
    return text.replace(PREFIX_CODE_PATTERN, '$1$4$3$2')
  }

  function symbol(): string {
    const currency = currentClinic.value?.currency ?? 'USD'
    const parts = new Intl.NumberFormat(currentLocale.value, {
      style: 'currency',
      currency,
      currencyDisplay: 'narrowSymbol'
    }).formatToParts(0)
    return parts.find(p => p.type === 'currency')?.value ?? currency
  }

  // DF-06 (GitHub #7): the number of fraction digits a currency
  // actually has — 0 for LBP, 2 for USD/EUR, 3 for currencies like
  // KWD/BHD/OMR. Read from Intl's own resolved options (same source
  // `format()` itself uses), never hardcoded — a shortcut/step/rounding
  // computation that assumes two decimals silently proposes fractional
  // amounts for whole-unit currencies and truncates a real third decimal
  // elsewhere.
  function decimals(): number {
    const currency = currentClinic.value?.currency ?? 'USD'
    try {
      // TS2322 (recorded in docs/technical/qa-known-application-defects.md):
      // TypeScript's own lib.es5.d.ts types maximumFractionDigits as
      // `number | undefined`, even though Intl only ever omits it when
      // `style` isn't 'currency'/'percent' — never the case here. The `?? 2`
      // matches this function's own existing catch-all fallback exactly.
      return (
        new Intl.NumberFormat(currentLocale.value, { style: 'currency', currency })
          .resolvedOptions().maximumFractionDigits ?? 2
      )
    } catch {
      return 2
    }
  }

  // The smallest representable increment for the current currency —
  // the right value for a numeric `<input step>` and for rounding a
  // computed amount (e.g. a 50% shortcut) before it's offered back.
  function step(): number {
    return 1 / 10 ** decimals()
  }

  return {
    format,
    symbol,
    decimals,
    step,
    currency: computed(() => currentClinic.value?.currency ?? 'USD')
  }
}
