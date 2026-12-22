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

/** Moves each channel toward white by the given fraction (0-1). */
function lighten(hex: string, amount: number): string {
  const [r, g, b] = hexToRgb(hex)
  return rgbToHex(r + (255 - r) * amount, g + (255 - g) * amount, b + (255 - b) * amount)
}

function relativeLuminance(hex: string): number {
  const [r, g, b] = hexToRgb(hex).map(c => c / 255)
  const channel = (c: number) => (c <= 0.03928 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4)
  return 0.2126 * channel(r!) + 0.7152 * channel(g!) + 0.0722 * channel(b!)
}

function contrastRatio(a: string, b: string): number {
  const l1 = relativeLuminance(a)
  const l2 = relativeLuminance(b)
  const [hi, lo] = l1 > l2 ? [l1, l2] : [l2, l1]
  return (hi + 0.05) / (lo + 0.05)
}

/**
 * This app's own `main.css` `--color-canvas` tokens (`:root` / `.dark`) —
 * the page background that unfilled `text-primary` usage (ghost/outline/
 * link buttons, badge outlines, the calendar's "today" marker, …) sits
 * directly on top of. Duplicated here as plain constants rather than read
 * from the DOM: `useClinicAccent` applies these *before* anything else
 * can repaint, so there is no guaranteed-current computed style to read.
 */
const LIGHT_CANVAS = '#FBFAF8'
const DARK_CANVAS = '#161513'

/**
 * `main.css`'s `--color-surface-muted` (`:root` / `.dark`) — what
 * `--odontogram-bg` resolves to, i.e. what the odontogram's decorative
 * tooth-selection ring (`--odontogram-selected`) is actually drawn over.
 * A non-text UI boundary (WCAG SC 1.4.11) only needs 3:1, not 4.5:1.
 */
const LIGHT_ODONTOGRAM_BG = '#F4F2EF'
const DARK_ODONTOGRAM_BG = '#252320'

/**
 * Tints `hex` toward black or white — whichever direction `canvas` needs —
 * until it clears `minRatio` against `canvas`, preserving hue as far as
 * that direction allows. Returns `hex` unchanged once it already passes.
 * Converges by construction: pure black clears any light canvas and pure
 * white clears any dark canvas, so the loop always finds a passing step
 * on or before the last one.
 */
function tintForContrast(hex: string, canvas: string, minRatio: number): string {
  if (contrastRatio(hex, canvas) >= minRatio) return hex
  const canvasIsLight = relativeLuminance(canvas) > 0.5
  for (let step = 1; step <= 20; step++) {
    const candidate = canvasIsLight ? darken(hex, step / 20) : lighten(hex, step / 20)
    if (contrastRatio(candidate, canvas) >= minRatio) return candidate
  }
  return canvasIsLight ? '#000000' : '#ffffff'
}

export interface ClinicAccent {
  primary: string
  hover: string
  soft: string
  softText: string
  solidText: string
  selectionRing: string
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
 * `mode` is required, not inferred from `hex`: `solidText` (text painted
 * on top of a *solid* `bg-primary` fill, e.g. a CTA button) only ever
 * needs to clear contrast against the accent's own value, which is mode-
 * independent — the fill is identical in both themes. `softText` is the
 * opposite case: every consumer that renders it (`ghost`/`outline`/`link`
 * buttons, badge outlines, the calendar's "today" marker, …) paints it
 * directly on the page's own canvas with little or no accent tint behind
 * it, so its correct reference is *that canvas*, not the accent.
 *
 * GitHub #153 close-out (2026-12-22): the original implementation picked
 * `softText` the same way as `solidText` — contrast-safe against the raw
 * accent hex, not against either canvas. For roughly half of all
 * possible accent hues this is actively wrong, not just unverified:
 * `readableTextColor()` only ever returns one of three fixed values
 * (`#fff`, a near-black, or `#000`), so whichever one a given accent
 * picks is a *constant* irrespective of hue — and `contrast('#fff',
 * LIGHT_CANVAS)` is ~1.03 (effectively invisible) while `contrast('#fff',
 * DARK_CANVAS)` is ~17. A clinic picking any sufficiently dark accent
 * (confirmed on three of the six curated presets — violet, rose, slate)
 * got unreadable ghost-button/badge-outline/calendar text in *light*
 * mode; a sufficiently light accent got the identical failure in *dark*
 * mode. `tintForContrast` fixes this by deriving `softText` from the
 * accent's own hue, pulled only as far toward black/white as the active
 * mode's canvas actually requires — so it stays visually related to the
 * brand color (unlike a fixed canvas-only pick) while guaranteeing
 * WCAG AA in whichever mode is actually rendering.
 *
 * `selectionRing` is the odontogram's decorative tooth-selection outline
 * (`--odontogram-selected`) — intentionally still tied to the clinic
 * accent (GitHub #153's own acceptance criteria: "decorative selection
 * highlighting may inherit the clinic accent if accessibility and
 * clinical meaning remain intact"), never a clinical status/condition
 * color, so inheriting the brand color here is a product choice, not a
 * bug. But the raw hex, unmodified, measured as low as 1.00:1 against
 * `--odontogram-bg` for a real reachable hue in each mode (verified by
 * direct computation, not assumed) — tinted the same way as `softText`,
 * just against the odontogram surface and WCAG's lower 3:1 non-text bar
 * (SC 1.4.11) rather than 4.5:1.
 */
export function deriveAccent(hex: string, mode: 'light' | 'dark' = 'light'): ClinicAccent {
  const solidText = readableTextColor(hex)
  const softText = tintForContrast(hex, mode === 'dark' ? DARK_CANVAS : LIGHT_CANVAS, 4.5)
  const selectionRing = tintForContrast(hex, mode === 'dark' ? DARK_ODONTOGRAM_BG : LIGHT_ODONTOGRAM_BG, 3)
  return {
    primary: hex,
    hover: darken(hex, 0.15),
    soft: withAlpha(hex, 0.12),
    softText,
    solidText,
    selectionRing
  }
}
