/**
 * GitHub #152: the Dentisflow brand-color preset palette + hex
 * validation, factored out of `ClinicInfoPage.vue` so the pure logic
 * (which preset matches a given value, what counts as a valid color) is
 * unit-testable on its own, independent of mounting the full settings
 * page.
 */

export interface BrandColorPreset {
  hex: string
  labelKey: string
}

// All ten are saturated/dark enough for a white checkmark overlay to
// stay legible on every one — no per-swatch contrast branching needed.
export const BRAND_COLOR_PRESETS: BrandColorPreset[] = [
  { hex: '#2563EB', labelKey: 'settings.brandColorNames.blue' },
  { hex: '#0284C7', labelKey: 'settings.brandColorNames.sky' },
  { hex: '#0D9488', labelKey: 'settings.brandColorNames.teal' },
  { hex: '#059669', labelKey: 'settings.brandColorNames.emerald' },
  { hex: '#16A34A', labelKey: 'settings.brandColorNames.green' },
  { hex: '#7C3AED', labelKey: 'settings.brandColorNames.violet' },
  { hex: '#4F46E5', labelKey: 'settings.brandColorNames.indigo' },
  { hex: '#E11D48', labelKey: 'settings.brandColorNames.rose' },
  { hex: '#B45309', labelKey: 'settings.brandColorNames.amber' },
  { hex: '#334155', labelKey: 'settings.brandColorNames.slate' }
]

export const HEX_COLOR_RE = /^#[0-9A-Fa-f]{6}$/

export function isValidBrandColor(value: string): boolean {
  return HEX_COLOR_RE.test(value)
}

export function isSelectedBrandPreset(currentValue: string, presetHex: string): boolean {
  return !!currentValue && currentValue.toLowerCase() === presetHex.toLowerCase()
}

export function findBrandPreset(currentValue: string): BrandColorPreset | undefined {
  return BRAND_COLOR_PRESETS.find(p => isSelectedBrandPreset(currentValue, p.hex))
}
