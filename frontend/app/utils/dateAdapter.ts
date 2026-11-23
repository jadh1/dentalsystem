/**
 * Bridges the app's `YYYY-MM-DD` ISO-string date contract to the
 * `@internationalized/date` / reka-ui `CalendarDate` / `DateRange` types
 * that Nuxt UI's `UCalendar` requires. This is the only file allowed to
 * import `@internationalized/date` directly — every component stays on
 * plain strings, matching the shape the rest of the app (and the API)
 * already uses.
 *
 * Date-only values never touch `Date#toISOString()` (UTC-midnight, wrong
 * calendar day in every zone behind UTC — see `wallClock.ts`). `today()`
 * goes through `clinicToday()` instead of re-deriving the clinic day here.
 */
import { parseDate, parseTime } from '@internationalized/date'
import type { CalendarDate, DateValue, Time } from '@internationalized/date'
import type { DateRange, TimeValue } from 'reka-ui'
import { clinicToday } from '~/utils/wallClock'

export function isoToCalendarDate(iso: string | null | undefined): CalendarDate | undefined {
  if (!iso) return undefined
  return parseDate(iso)
}

export function calendarDateToISO(date: DateValue | null | undefined): string | null {
  if (!date) return null
  return date.toString()
}

export interface ISORange {
  from: string | null
  to: string | null
}

export function isoRangeToCalendarRange(range: ISORange): DateRange {
  return {
    start: isoToCalendarDate(range.from),
    end: isoToCalendarDate(range.to)
  }
}

export function calendarRangeToISORange(range: DateRange | null | undefined): ISORange {
  if (!range) return { from: null, to: null }
  return {
    from: calendarDateToISO(range.start),
    to: calendarDateToISO(range.end)
  }
}

export function clinicTodayCalendarDate(timeZone: string | null | undefined): CalendarDate {
  return parseDate(clinicToday(timeZone))
}

/**
 * The app's time fields are plain `HH:mm` (native `<input type="time">`
 * convention, e.g. `formData.startTime`). `Time.toString()` round-trips
 * through `HH:mm:ss`, so `timeToISO` re-pads to `HH:mm` rather than
 * handing callers a format they've never seen.
 */
export function isoToTime(value: string | null | undefined): Time | undefined {
  if (!value) return undefined
  return parseTime(/^\d{2}:\d{2}$/.test(value) ? `${value}:00` : value)
}

export function timeToISO(time: TimeValue | null | undefined): string | null {
  if (!time) return null
  return `${String(time.hour).padStart(2, '0')}:${String(time.minute).padStart(2, '0')}`
}
