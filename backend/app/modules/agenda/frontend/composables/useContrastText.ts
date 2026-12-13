/**
 * Picks a WCAG AA-safe text colour for an arbitrary background.
 *
 * Professional/cabinet colours are clinic-admin-chosen (a colour
 * picker, not a design token) — `white` was hardcoded on top of them
 * in 4 places (AppointmentCalendar/DailyView/MobileTimeline,
 * ProfessionalsStrip), so any admin-picked colour lighter than mid-tone
 * (axe-core measured 3.67:1 on one seeded professional colour, a
 * Tailwind blue-500) fails contrast. Computes WCAG relative luminance
 * for both white and this app's established dark token
 * (`--color-primary-solid-text`, already proven ≥6.8:1 against every
 * brand colour) and returns whichever wins against the given
 * background — same approach browsers' own devtools contrast checkers
 * use, not a guess.
 */
function relativeLuminance(hex: string): number | null {
  const m = /^#?([0-9a-f]{6}|[0-9a-f]{3})$/i.exec(hex.trim())
  if (!m) return null
  let value = m[1]!
  if (value.length === 3) {
    value = value.split('').map(c => c + c).join('')
  }
  const r = Number.parseInt(value.slice(0, 2), 16) / 255
  const g = Number.parseInt(value.slice(2, 4), 16) / 255
  const b = Number.parseInt(value.slice(4, 6), 16) / 255
  const channel = (c: number) => (c <= 0.03928 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4)
  return 0.2126 * channel(r) + 0.7152 * channel(g) + 0.0722 * channel(b)
}

const WHITE_LUMINANCE = 1
const DARK_TOKEN_LUMINANCE = 0.005606 // --color-primary-solid-text, #0F1116

function contrastRatio(l1: number, l2: number): number {
  const [lighter, darker] = l1 > l2 ? [l1, l2] : [l2, l1]
  return (lighter + 0.05) / (darker + 0.05)
}

/** Returns the CSS colour value (white or the dark token) to use as text over `bgHex`. */
export function useContrastText(bgHex: string | null | undefined): string {
  const bgLuminance = bgHex ? relativeLuminance(bgHex) : null
  if (bgLuminance === null) return '#ffffff' // unparseable — keep prior behaviour
  const whiteContrast = contrastRatio(WHITE_LUMINANCE, bgLuminance)
  const darkContrast = contrastRatio(DARK_TOKEN_LUMINANCE, bgLuminance)
  return darkContrast > whiteContrast ? 'var(--color-primary-solid-text)' : '#ffffff'
}
