import { describe, expect, it } from 'vitest'
import { deriveAccent, isValidHexColor } from '~/utils/colorAccent'

function relativeLuminance(hex: string): number {
  const normalized = /^#?([0-9a-f])([0-9a-f])([0-9a-f])$/i.test(hex)
    ? hex.replace('#', '').split('').map(c => c + c).join('')
    : hex.replace('#', '')
  const m = /^([0-9a-f]{2})([0-9a-f]{2})([0-9a-f]{2})$/i.exec(normalized)!
  const [r, g, b] = m.slice(1) as [string, string, string]
  const channel = (hexPair: string) => {
    const c = parseInt(hexPair, 16) / 255
    return c <= 0.03928 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4
  }
  return 0.2126 * channel(r) + 0.7152 * channel(g) + 0.0722 * channel(b)
}

function contrast(a: string, b: string): number {
  const l1 = relativeLuminance(a)
  const l2 = relativeLuminance(b)
  const [hi, lo] = l1 > l2 ? [l1, l2] : [l2, l1]
  return (hi + 0.05) / (lo + 0.05)
}

describe('isValidHexColor', () => {
  it('accepts a 6-digit hex color, matching backend/app/core/auth/schemas.py\'s pattern', () => {
    expect(isValidHexColor('#2563eb')).toBe(true)
    expect(isValidHexColor('#2563EB')).toBe(true)
  })

  it('rejects anything that is not exactly #RRGGBB', () => {
    expect(isValidHexColor('')).toBe(false)
    expect(isValidHexColor('not-a-color')).toBe(false)
    expect(isValidHexColor('#fff')).toBe(false)
    expect(isValidHexColor('2563eb')).toBe(false)
    expect(isValidHexColor('#2563ebff')).toBe(false)
  })
})

describe('deriveAccent', () => {
  it('echoes the input hex as the primary value', () => {
    expect(deriveAccent('#2563eb').primary).toBe('#2563eb')
  })

  it('darkens the hover shade relative to the primary color', () => {
    const { primary, hover } = deriveAccent('#2563eb')
    expect(relativeLuminance(hover)).toBeLessThan(relativeLuminance(primary))
  })

  it('keeps the hover shade a well-formed hex color even for a near-black input', () => {
    const { hover } = deriveAccent('#0a0a0a')
    expect(hover).toMatch(/^#[0-9a-f]{6}$/i)
  })

  it('renders the soft background as a low-alpha tint of the primary color', () => {
    const { soft } = deriveAccent('#2563eb')
    expect(soft).toBe('rgba(37, 99, 235, 0.12)')
  })

  it('the chosen solid text color always clears 4.5:1 against the accent itself, across a sweep of hues', () => {
    for (let r = 0; r < 256; r += 17) {
      for (let g = 0; g < 256; g += 17) {
        for (let b = 0; b < 256; b += 17) {
          const hex = `#${[r, g, b].map(c => c.toString(16).padStart(2, '0')).join('')}`
          const { solidText } = deriveAccent(hex)
          expect(contrast(hex, solidText), `hex=${hex} text=${solidText}`).toBeGreaterThanOrEqual(4.5)
        }
      }
    }
  })

  // GitHub #153 close-out (2026-12-22): softText used to just reuse
  // solidText — contrast-safe against the accent's own fill, not against
  // either canvas. Since `readableTextColor` only ever returns one of
  // three fixed values, whichever one a given hue picks is mode-blind: it
  // either clears the light canvas or the dark one, never reliably both.
  // Confirmed concretely on the app's own curated presets before this
  // fix (computed independently, not via this function): sky/emerald/
  // amber failed dark mode (~1.03:1) and violet/rose/slate failed light
  // mode (~1.04:1) — i.e. 100% of the preset palette broke in one mode
  // or the other. These two sweeps are the regression guard.
  const LIGHT_CANVAS = '#FBFAF8'
  const DARK_CANVAS = '#161513'

  it('softText clears 4.5:1 against the light canvas in light mode, across a sweep of hues', () => {
    for (let r = 0; r < 256; r += 17) {
      for (let g = 0; g < 256; g += 17) {
        for (let b = 0; b < 256; b += 17) {
          const hex = `#${[r, g, b].map(c => c.toString(16).padStart(2, '0')).join('')}`
          const { softText } = deriveAccent(hex, 'light')
          expect(contrast(softText, LIGHT_CANVAS), `hex=${hex} softText=${softText}`).toBeGreaterThanOrEqual(4.5)
        }
      }
    }
  })

  it('softText clears 4.5:1 against the dark canvas in dark mode, across a sweep of hues', () => {
    for (let r = 0; r < 256; r += 17) {
      for (let g = 0; g < 256; g += 17) {
        for (let b = 0; b < 256; b += 17) {
          const hex = `#${[r, g, b].map(c => c.toString(16).padStart(2, '0')).join('')}`
          const { softText } = deriveAccent(hex, 'dark')
          expect(contrast(softText, DARK_CANVAS), `hex=${hex} softText=${softText}`).toBeGreaterThanOrEqual(4.5)
        }
      }
    }
  })

  it('fails this exact way before the fix — documented as a worked example, not re-derived from the function under test', () => {
    // Pre-fix behavior: softText === solidText === readableTextColor(hex),
    // a single value picked against the accent's own luminance, applied
    // identically in both modes.
    function readableTextColorLegacy(hex: string): string {
      const relLum = (h: string) => {
        const m = /^#([0-9a-f]{2})([0-9a-f]{2})([0-9a-f]{2})$/i.exec(h)!
        const [r, g, b] = m.slice(1).map(c => parseInt(c, 16) / 255)
        const ch = (c: number) => (c <= 0.03928 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4)
        return 0.2126 * ch(r!) + 0.7152 * ch(g!) + 0.0722 * ch(b!)
      }
      const bgLum = relLum(hex)
      if ((1.05) / (bgLum + 0.05) >= 4.5) return '#fff'
      return '#0F1116'
    }
    for (const hex of ['#7C3AED', '#DC2626', '#475569']) { // violet, rose, slate presets
      const legacySoftText = readableTextColorLegacy(hex)
      expect(legacySoftText).toBe('#fff')
      expect(contrast(legacySoftText, LIGHT_CANVAS)).toBeLessThan(1.1) // was effectively invisible
      // the fixed function, on the same inputs, now clears AA in light mode:
      const { softText } = deriveAccent(hex, 'light')
      expect(contrast(softText, LIGHT_CANVAS)).toBeGreaterThanOrEqual(4.5)
    }
  })

  it('leaves softText unchanged when the raw accent already clears 4.5:1 against that mode\'s canvas', () => {
    // sky-500 already clears the dark canvas comfortably (~6.1:1) without
    // any tinting — tintForContrast must be a true no-op here, not just
    // "close enough".
    const { softText } = deriveAccent('#0EA5E9', 'dark')
    expect(softText).toBe('#0EA5E9')
  })

  it('defaults to light mode when mode is omitted', () => {
    expect(deriveAccent('#0EA5E9').softText).toEqual(deriveAccent('#0EA5E9', 'light').softText)
  })

  // GitHub #153 acceptance criteria: "decorative selection highlighting
  // may inherit the clinic accent if accessibility ... remain intact."
  // The raw accent, unmodified, measured as low as 1.00:1 against
  // `--odontogram-bg` (#F4F2EF light / #252320 dark) for a real reachable
  // hue in each mode — computed independently before writing this fix,
  // not derived from `selectionRing` itself. WCAG's non-text UI-boundary
  // floor (SC 1.4.11) is 3:1, not 4.5:1.
  const LIGHT_ODONTOGRAM_BG = '#F4F2EF'
  const DARK_ODONTOGRAM_BG = '#252320'

  it('selectionRing clears 3:1 against the odontogram background in light mode, across a sweep of hues', () => {
    for (let r = 0; r < 256; r += 17) {
      for (let g = 0; g < 256; g += 17) {
        for (let b = 0; b < 256; b += 17) {
          const hex = `#${[r, g, b].map(c => c.toString(16).padStart(2, '0')).join('')}`
          const { selectionRing } = deriveAccent(hex, 'light')
          expect(contrast(selectionRing, LIGHT_ODONTOGRAM_BG), `hex=${hex} selectionRing=${selectionRing}`).toBeGreaterThanOrEqual(3)
        }
      }
    }
  })

  it('selectionRing clears 3:1 against the odontogram background in dark mode, across a sweep of hues', () => {
    for (let r = 0; r < 256; r += 17) {
      for (let g = 0; g < 256; g += 17) {
        for (let b = 0; b < 256; b += 17) {
          const hex = `#${[r, g, b].map(c => c.toString(16).padStart(2, '0')).join('')}`
          const { selectionRing } = deriveAccent(hex, 'dark')
          expect(contrast(selectionRing, DARK_ODONTOGRAM_BG), `hex=${hex} selectionRing=${selectionRing}`).toBeGreaterThanOrEqual(3)
        }
      }
    }
  })

  it('leaves selectionRing equal to the raw accent when it already clears 3:1', () => {
    // sky-500 already clears the light odontogram background (~2.9:1 is
    // the pre-fix number for white; recompute live rather than assume) —
    // pick a color independently known to pass without tinting.
    expect(deriveAccent('#146B64', 'light').selectionRing).toBe('#146B64')
  })
})
