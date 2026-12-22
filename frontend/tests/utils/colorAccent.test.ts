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

  it('picks the same contrast-safe color for solid and soft text', () => {
    const { softText, solidText } = deriveAccent('#2563eb')
    expect(softText).toBe(solidText)
  })

  it('the chosen text color always clears 4.5:1 against the accent itself, across a sweep of hues', () => {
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
})
