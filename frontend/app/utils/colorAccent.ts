import { readableTextColor } from '~/composables/useReadableTextColor'

/** Mirrors backend/app/core/auth/schemas.py's `validate_brand_color` pattern. */
const HEX_COLOR_PATTERN = /^#[0-9a-f]{6}$/i

export function isValidHexColor(value: string): boolean {
  return HEX_COLOR_PATTERN.test(value)
}

function clamp255(n: number): number {
  return Math.min(255, Math.max(0, Math.round(n)))
}

function hexToRgb(hex: string): [number, number, number] {
  const m = /^#([0-9a-f]{2})([0-9a-f]{2})([0-9a-f]{2})$/i.exec(hex)!
  return [parseInt(m[1]!, 16), parseInt(m[2]!, 16), parseInt(m[3]!, 16)]
}

function rgbToHex(r: number, g: number, b: number): string {
  const toHex = (c: number) => clamp255(c).toString(16).padStart(2, '0')
  return `#${toHex(r)}${toHex(g)}${toHex(b)}`
}

/** Moves each channel toward black by the given fraction (0-1). */
function darken(hex: string, amount: number): string {
  const [r, g, b] = hexToRgb(hex)
  return rgbToHex(r * (1 - amount), g * (1 - amount), b * (1 - amount))
}

function withAlpha(hex: string, alpha: number): string {
  const [r, g, b] = hexToRgb(hex)
  return `rgba(${r}, ${g}, ${b}, ${alpha})`
}

export interface ClinicAccent {
  primary: string
  hover: string
  soft: string
  softText: string
  solidText: string
}

/**
 * Derives the handful of CSS custom properties this app's own semantic
 * token layer needs from a single clinic-chosen hex (GitHub #153).
 * `--color-primary` is the only one Nuxt UI's stock component recipes
 * consume (`bg-primary`/`text-primary`/`ring-primary`, always as this one
 * value with an opacity modifier — confirmed against the compiled theme,
 * no recipe references a numbered shade) — overriding it alone re-themes
 * every button/link/focus-ring/tab in the app. The other four match this
 * app's own `main.css` token names, consumed directly by `app.config.ts`'s
 * a11y compound-variant overrides.
 *
 * `softText` reuses the same contrast pick as `solidText` rather than a
 * hue-matched tone: the soft background is a 12% alpha tint, so it reads
 * close to whatever surface sits under it (near-white in light mode,
 * near-black in dark) — the same binary choice already covers both.
 */
export function deriveAccent(hex: string): ClinicAccent {
  const solidText = readableTextColor(hex)
  return {
    primary: hex,
    hover: darken(hex, 0.15),
    soft: withAlpha(hex, 0.12),
    softText: solidText,
    solidText
  }
}
