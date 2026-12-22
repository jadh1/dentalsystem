import { describe, expect, it } from 'vitest'
import {
  BRAND_COLOR_PRESETS,
  findBrandPreset,
  isSelectedBrandPreset,
  isValidBrandColor
} from '~/utils/brandColorPresets'

describe('brandColorPresets (GitHub #152)', () => {
  it('has ten presets, each with a unique hex and a distinct i18n label key', () => {
    expect(BRAND_COLOR_PRESETS).toHaveLength(10)
    const hexes = BRAND_COLOR_PRESETS.map(p => p.hex)
    expect(new Set(hexes).size).toBe(hexes.length)
    const labelKeys = BRAND_COLOR_PRESETS.map(p => p.labelKey)
    expect(new Set(labelKeys).size).toBe(labelKeys.length)
    for (const preset of BRAND_COLOR_PRESETS) {
      expect(preset.hex).toMatch(/^#[0-9A-F]{6}$/)
      expect(preset.labelKey.startsWith('settings.brandColorNames.')).toBe(true)
    }
  })

  it('validates strict #RRGGBB and rejects everything else', () => {
    expect(isValidBrandColor('#2563EB')).toBe(true)
    expect(isValidBrandColor('#2563eb')).toBe(true)
    expect(isValidBrandColor('#000000')).toBe(true) // black is a legitimate, distinct choice
    expect(isValidBrandColor('2563EB')).toBe(false) // missing '#'
    expect(isValidBrandColor('#2563E')).toBe(false) // too short
    expect(isValidBrandColor('#2563EBB')).toBe(false) // too long
    expect(isValidBrandColor('#GGGGGG')).toBe(false) // not hex digits
    expect(isValidBrandColor('blue')).toBe(false) // named CSS color, not accepted
    expect(isValidBrandColor('')).toBe(false)
  })

  it('matches a preset case-insensitively and only the exact one', () => {
    const teal = BRAND_COLOR_PRESETS.find(p => p.labelKey.endsWith('teal'))!
    expect(isSelectedBrandPreset(teal.hex, teal.hex)).toBe(true)
    expect(isSelectedBrandPreset(teal.hex.toLowerCase(), teal.hex)).toBe(true)
    expect(isSelectedBrandPreset(teal.hex.toUpperCase(), teal.hex)).toBe(true)

    const other = BRAND_COLOR_PRESETS.find(p => p !== teal)!
    expect(isSelectedBrandPreset(other.hex, teal.hex)).toBe(false)
  })

  it('never matches an empty/unset value against any preset', () => {
    for (const preset of BRAND_COLOR_PRESETS) {
      expect(isSelectedBrandPreset('', preset.hex)).toBe(false)
    }
    expect(findBrandPreset('')).toBeUndefined()
  })

  it('a custom hex that happens to equal a preset is found by findBrandPreset', () => {
    const rose = BRAND_COLOR_PRESETS.find(p => p.labelKey.endsWith('rose'))!
    expect(findBrandPreset(rose.hex.toLowerCase())).toBe(rose)
  })

  it('a custom hex that matches no preset is not found', () => {
    expect(findBrandPreset('#123456')).toBeUndefined()
  })
})
