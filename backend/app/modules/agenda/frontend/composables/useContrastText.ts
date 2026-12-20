/**
 * Picks a WCAG AA-safe text colour for an arbitrary background.
 *
 * Professional/cabinet colours are clinic-admin-chosen (a colour
 * picker, not a design token) — `white` was hardcoded on top of them
 * in 4 places (AppointmentCalendar/DailyView/MobileTimeline,
 * ProfessionalsStrip), so any admin-picked colour lighter than mid-tone
 * (axe-core measured 3.67:1 on one seeded professional colour, a
 * Tailwind blue-500) fails contrast.
 *
 * GitHub #133 (DF-129): this used to be an independent, hand-rolled
 * copy of the same relative-luminance math as the host's
 * `readableTextColor` (`~~/app/composables/useReadableTextColor`), but
 * picked "whichever of white/dark-token wins" rather than "whichever
 * actually clears 4.5:1" — with no further fallback once neither did.
 * For a purple professional colour (`#8b5cf6`), BOTH white (4.23:1) and
 * the dark token (4.46:1) undershoot 4.5:1, so the old "pick the
 * winner" logic returned the dark token anyway, still failing
 * (confirmed live: axe-core measured 4.45:1 on the Schedule page's
 * professional-initials avatar). The host's helper already fixed this
 * exact bug class for a different call site (GitHub #136, QA-LIVE-4):
 * fall through to pure black, which provably clears 4.5:1 across the
 * entire luminance band where both white and the near-black token
 * undershoot. Delegating here instead of re-deriving the fix keeps the
 * two copies from drifting apart again.
 */
export function useContrastText(bgHex: string | null | undefined): string {
  return readableTextColor(bgHex)
}
