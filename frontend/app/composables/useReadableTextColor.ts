/**
 * SA-10 a11y sweep (2026-12-11): picks readable text for an arbitrary
 * background colour — a professional's or cabinet's own clinic-assigned
 * swatch, not one of this app's semantic/theme tokens, so it can't be
 * audited once the way `--color-primary-solid-text` etc. were. A fixed
 * `color: '#fff'` on top of it renders unreadable for any swatch whose
 * own luminance is too high (measured live down to 1.77:1 on one real
 * page). WCAG's own relative-luminance formula (the same one axe-core
 * uses to compute `contrastRatio`) picks whichever of black/white
 * actually clears 4.5:1 against *this* swatch. Originally written
 * inline in `FilterChip.vue`; pulled out here once more call sites
 * (`UAvatar`s with an arbitrary `backgroundColor` style) needed the
 * identical logic rather than a second hand-rolled copy.
 */
function relativeLuminance(hex: string): number {
  const m = /^#?([0-9a-f]{2})([0-9a-f]{2})([0-9a-f]{2})$/i.exec(hex)
  if (!m) return 1 // unparsable input: fall back to the dark-text side
  const [r, g, b] = m.slice(1) as [string, string, string]
  const channel = (hexPair: string) => {
    const c = parseInt(hexPair, 16) / 255
    return c <= 0.03928 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4
  }
  return 0.2126 * channel(r) + 0.7152 * channel(g) + 0.0722 * channel(b)
}

/** Dark near-black text, the same shade `--color-primary-solid-text` uses. */
export const READABLE_DARK_TEXT = '#0F1116'

/**
 * `bg` — a hex colour string. Returns `'#fff'` when white clears 4.5:1
 * against it, `READABLE_DARK_TEXT` otherwise. Pass `undefined`/empty to
 * get the white default (matches every call site's prior behaviour
 * when no colour is set at all).
 *
 * GitHub #136 (QA-LIVE-4): the old version fell back to
 * `READABLE_DARK_TEXT` the moment white failed, without checking that
 * the near-black token actually clears 4.5:1 itself. For a background
 * luminance in the narrow band just above white's own cutoff (~0.1833),
 * `READABLE_DARK_TEXT` (deliberately near-black, not pure black, to
 * match `--color-primary-solid-text`) can undershoot too — confirmed
 * live on a purple (#8b5cf6) avatar badge at exactly 4.45:1. Pure black
 * (luminance 0) provably clears 4.5:1 in that entire band: contrast
 * against black is `20 * bgLum + 1`, which is already >= 4.666 at the
 * exact luminance where white's own contrast drops to 4.5 — so this
 * never needs to go past pure black. Checking before falling back (not
 * assuming) also means a future change to `READABLE_DARK_TEXT`'s shade
 * can't silently reopen this gap.
 */
export function readableTextColor(bg: string | null | undefined): string {
  if (!bg) return '#fff'
  const bgLum = relativeLuminance(bg)
  const contrastWithWhite = (1 + 0.05) / (bgLum + 0.05)
  if (contrastWithWhite >= 4.5) return '#fff'
  const contrastWithDarkText = (bgLum + 0.05) / (relativeLuminance(READABLE_DARK_TEXT) + 0.05)
  if (contrastWithDarkText >= 4.5) return READABLE_DARK_TEXT
  return '#000'
}
