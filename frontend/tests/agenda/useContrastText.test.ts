import { describe, expect, it } from 'vitest'
import { useContrastText } from '#module-layers/agenda/frontend/composables/useContrastText'

/**
 * GitHub #133 (DF-129): this used to be an independent, hand-rolled copy
 * of the same relative-luminance math as the host's `readableTextColor`,
 * but picked "whichever of white/dark-token wins" instead of "whichever
 * actually clears 4.5:1" — with no further fallback once neither did. A
 * purple professional colour (#8b5cf6) on the real Schedule page measured
 * 4.45:1 (axe-core, serious) because BOTH white (~4.23:1) and the dark
 * token (~4.46:1) undershoot 4.5:1, and the old code returned the dark
 * token anyway since it was merely the larger of the two numbers. Fixed
 * by delegating to the host's already-correct `readableTextColor`
 * (GitHub #136, QA-LIVE-4), which falls through to pure black in exactly
 * this band.
 */
describe('useContrastText', () => {
  it('falls back to pure black, not the dark token, for the exact purple that failed live on /appointments', () => {
    expect(useContrastText('#8b5cf6')).toBe('#000')
  })

  it('returns white for a dark background', () => {
    expect(useContrastText('#111827')).toBe('#fff')
  })

  it('returns the near-black token for a light background', () => {
    expect(useContrastText('#fde68a')).toBe('#0F1116')
  })

  it('defaults to white when no colour is set, matching every call site\'s prior behavior', () => {
    expect(useContrastText(undefined)).toBe('#fff')
    expect(useContrastText(null)).toBe('#fff')
  })
})
