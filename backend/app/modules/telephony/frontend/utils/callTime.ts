/**
 * Call-log timestamp formatting — locale-aware, clinic-timezone-aware,
 * no seconds in the primary label (issue: call log date/time repair).
 *
 * `CallLog.started_at` / `.created_at` are true UTC-instant timestamps
 * (`DateTime(timezone=True)` columns, not the clinic-local-offset
 * convention `~/utils/wallClock.ts` documents for appointments/issue
 * #161) — so bucketing and formatting both read them through an explicit
 * `timeZone`, never the browser's implicit default. That explicit
 * timeZone + explicit locale is also what keeps SSR and client render
 * identical (no hydration mismatch): neither call ever falls back to
 * "whatever this runtime's default happens to be".
 */

function partsInZone(date: Date, timeZone: string | undefined) {
  const fmt = new Intl.DateTimeFormat('en-US', {
    timeZone,
    year: 'numeric',
    month: 'numeric',
    day: 'numeric'
  })
  const get = (type: string) => Number(fmt.formatToParts(date).find(p => p.type === type)?.value)
  return { year: get('year'), month: get('month'), day: get('day') }
}

function sameDay(a: Date, b: Date, timeZone: string | undefined): boolean {
  const pa = partsInZone(a, timeZone)
  const pb = partsInZone(b, timeZone)
  return pa.year === pb.year && pa.month === pb.month && pa.day === pb.day
}

function addDays(date: Date, days: number): Date {
  return new Date(date.getTime() + days * 86_400_000)
}

export interface CallTimeLabel {
  /** Short label for the list row — never includes seconds. */
  primary: string
  /** Full localized date + time, for the detail view / tooltip. */
  full: string
}

/**
 * `iso` — a UTC-instant timestamp (`CallLog.started_at` / `.created_at`).
 * `timeZone` — the clinic's IANA zone (`Clinic.timezone`); falls back to
 * the viewer's own zone when the clinic record hasn't loaded yet.
 * `hour12` — the organization's configured 12h/24h preference
 * (`useAuth().timeFormat === '12h'`, SA-1); the hour cycle is a display
 * setting, not a function of `locale`, same principle as `useOrgDateTime`.
 */
export function formatCallTime(
  iso: string,
  locale: string,
  timeZone: string | null | undefined,
  hour12: boolean
): CallTimeLabel {
  const date = new Date(iso)
  const now = new Date()
  const zone = timeZone || undefined

  const timeOnly = new Intl.DateTimeFormat(locale, {
    timeZone: zone,
    hour: 'numeric',
    minute: '2-digit',
    hour12
  }).format(date)

  let primary: string
  if (sameDay(date, now, zone)) {
    primary = timeOnly
  } else if (sameDay(date, addDays(now, -1), zone)) {
    primary = `${new Intl.RelativeTimeFormat(locale, { numeric: 'auto' }).format(-1, 'day')} · ${timeOnly}`
  } else {
    const { year: callYear } = partsInZone(date, zone)
    const { year: nowYear } = partsInZone(now, zone)
    const dayMonth = new Intl.DateTimeFormat(locale, {
      timeZone: zone,
      month: 'short',
      day: 'numeric',
      year: callYear === nowYear ? undefined : 'numeric'
    }).format(date)
    primary = `${dayMonth} · ${timeOnly}`
  }

  const full = new Intl.DateTimeFormat(locale, {
    timeZone: zone,
    dateStyle: 'full',
    timeStyle: 'medium',
    hour12
  }).format(date)

  return { primary, full }
}

/** `247` → `4m 07s`; `38` → `38s`; `null` → `—` (no answered/ended duration yet). */
export function formatCallDuration(seconds: number | null | undefined): string {
  if (seconds == null) return '—'
  const m = Math.floor(seconds / 60)
  const s = seconds % 60
  return m > 0 ? `${m}m ${String(s).padStart(2, '0')}s` : `${s}s`
}
