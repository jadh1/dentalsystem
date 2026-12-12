/**
 * Format dates/times per the organization's configured display
 * preference, not the UI language (SA-1).
 *
 * `.toLocaleDateString(locale.value)` / `.toLocaleTimeString(locale.value)`
 * pick date order and the 12h/24h switch from the *UI language* —
 * so a US-English-speaking receptionist at a clinic the admin
 * configured as `DD/MM/YYYY`/`24h` sees the admin's chosen format
 * change depending on which language *they* picked, which is backwards:
 * display format is an organization setting (`useAuth().dateFormat` /
 * `timeFormat` / `timezone`, resolved server-side — see `MeResponse`),
 * language is a personal one (`useLocale()`). This composable reads
 * the former; callers needing locale-specific wording (month names,
 * "today"/"yesterday") still use `useLocale()`/`useI18n()` for that part.
 *
 * Two input shapes, matching `~/utils/wallClock.ts`'s existing
 * contract rather than duplicating it:
 * - `string` — a real ISO instant (has a time + offset) or a date-only
 *   `YYYY-MM-DD`. Instants are converted into the organization's IANA
 *   timezone before display; date-only values are never shifted
 *   (`parseDateOnly`'s own rule).
 * - `Date` — already resolved to the frame the caller wants rendered
 *   verbatim (e.g. `parseWallClock(iso)` for an appointment timestamp,
 *   which is clinic-local by construction, not a UTC instant to
 *   re-convert).
 */
import { parseDateOnly } from '~/utils/wallClock'

type DateInput = string | Date | null | undefined

function isDateOnly(value: string): boolean {
  return /^\d{4}-\d{2}-\d{2}$/.test(value)
}

/**
 * `applyTimeZone: false` means `date` is already the frame to render
 * verbatim (a `Date` the caller resolved itself, or a date-only value
 * that must never shift) — `true` means `date` is a real instant that
 * still needs converting into the organization's IANA timezone.
 */
function resolve(value: string | Date): { date: Date, applyTimeZone: boolean } {
  if (value instanceof Date) return { date: value, applyTimeZone: false }
  if (isDateOnly(value)) return { date: parseDateOnly(value), applyTimeZone: false }
  return { date: new Date(value), applyTimeZone: true }
}

export function useOrgDateTime() {
  const { timezone, dateFormat, timeFormat } = useAuth()
  const { locale } = useLocale()

  function dateParts(value: string | Date): { y: string, m: string, d: string } {
    const { date, applyTimeZone } = resolve(value)
    const opts: Intl.DateTimeFormatOptions = { year: 'numeric', month: '2-digit', day: '2-digit' }
    if (applyTimeZone) opts.timeZone = timezone.value
    const parts = new Intl.DateTimeFormat('en-US', opts).formatToParts(date)
    const get = (type: string) => parts.find(p => p.type === type)?.value ?? ''
    return { y: get('year'), m: get('month'), d: get('day') }
  }

  /** `date_format`-shaped: `DD/MM/YYYY`, `MM/DD/YYYY`, or `YYYY-MM-DD`. `null`/`undefined` → `'—'`. */
  function formatDate(value: DateInput): string {
    if (value === null || value === undefined) return '—'
    const { y, m, d } = dateParts(value)
    switch (dateFormat.value) {
      case 'MM/DD/YYYY': return `${m}/${d}/${y}`
      case 'YYYY-MM-DD': return `${y}-${m}-${d}`
      default: return `${d}/${m}/${y}`
    }
  }

  /** `time_format`-shaped: 12h (`06:30 PM`) or 24h (`18:30`). `null`/`undefined` → `'—'`. */
  function formatTime(value: DateInput): string {
    if (value === null || value === undefined) return '—'
    const { date, applyTimeZone } = resolve(value)
    const opts: Intl.DateTimeFormatOptions = {
      // `2-digit` (not `numeric`): ICU's padding of a single-digit
      // `numeric` hour is locale-dependent (`es` renders `6:00`, not
      // `06:00`, for both 12h and 24h), which would make the leading
      // zero flicker in and out depending on the *UI language* — the
      // one axis this composable exists to keep off of display format
      // (SA-1). `2-digit` always pads, in every locale.
      hour: '2-digit',
      minute: '2-digit',
      hour12: timeFormat.value === '12h'
    }
    if (applyTimeZone) opts.timeZone = timezone.value
    return new Intl.DateTimeFormat(locale.value, opts).format(date)
  }

  /** `null`/`undefined` → `'—'` (checked once here, not duplicated in `formatDate`+`formatTime`). */
  function formatDateTime(value: DateInput): string {
    if (value === null || value === undefined) return '—'
    return `${formatDate(value)} ${formatTime(value)}`
  }

  return { formatDate, formatTime, formatDateTime }
}
