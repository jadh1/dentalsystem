import { describe, expect, it } from 'vitest'
import { readableTextColor } from '~/composables/useReadableTextColor'

/**
 * GitHub #136 (QA-LIVE-4): the avatar-initials badge on /appointments
 * rendered near-black text (#0F1116) on a purple (#8b5cf6) background at
 * a measured 4.45:1 contrast — 0.05 short of WCAG AA's 4.5:1 for small
 * text. The old implementation fell back to the near-black token the
 * moment white failed, without checking that the near-black token
 * itself actually cleared 4.5:1 against this particular background.
 */
describe('readableTextColor', () => {
  it('returns white for a dark background', () => {
    expect(readableTextColor('#111827')).toBe('#fff')
  })

  it('returns the near-black token for a light background', () => {
    expect(readableTextColor('#fde68a')).toBe('#0F1116')
  })

  it('falls back to pure black, not the near-black token, for the exact purple that failed live', () => {
    // #8b5cf6: white only reaches ~4.23:1, and the near-black token only
    // ~4.46:1 — both below 4.5:1. Pure black clears it.
    expect(readableTextColor('#8b5cf6')).toBe('#000')
  })

  it('the chosen text colour always clears 4.5:1 against the given background, across a sweep of hues', () => {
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

    for (let r = 0; r < 256; r += 17) {
      for (let g = 0; g < 256; g += 17) {
        for (let b = 0; b < 256; b += 17) {
          const bg = `#${[r, g, b].map(c => c.toString(16).padStart(2, '0')).join('')}`
          const text = readableTextColor(bg)
          expect(contrast(bg, text), `bg=${bg} text=${text}`).toBeGreaterThanOrEqual(4.5)
        }
      }
    }
  })

  it('defaults to white when no colour is set, matching every call site\'s prior behavior', () => {
    expect(readableTextColor(undefined)).toBe('#fff')
    expect(readableTextColor(null)).toBe('#fff')
    expect(readableTextColor('')).toBe('#fff')
  })
})
