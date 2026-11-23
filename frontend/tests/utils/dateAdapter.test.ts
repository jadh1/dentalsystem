import { CalendarDate, Time } from '@internationalized/date'
import { describe, expect, it } from 'vitest'
import {
  calendarDateToISO,
  calendarRangeToISORange,
  clinicTodayCalendarDate,
  isoRangeToCalendarRange,
  isoToCalendarDate,
  isoToTime,
  timeToISO
} from '~/utils/dateAdapter'
import { clinicToday } from '~/utils/wallClock'

describe('isoToCalendarDate', () => {
  it('parses a YYYY-MM-DD string into the matching CalendarDate', () => {
    const d = isoToCalendarDate('2026-03-05')
    expect(d).toEqual(new CalendarDate(2026, 3, 5))
  })

  it('returns undefined for null, undefined and empty string', () => {
    expect(isoToCalendarDate(null)).toBeUndefined()
    expect(isoToCalendarDate(undefined)).toBeUndefined()
    expect(isoToCalendarDate('')).toBeUndefined()
  })
})

describe('calendarDateToISO', () => {
  it('round-trips back to the same YYYY-MM-DD string', () => {
    expect(calendarDateToISO(new CalendarDate(2026, 3, 5))).toBe('2026-03-05')
  })

  it('pads single-digit month and day', () => {
    expect(calendarDateToISO(new CalendarDate(2026, 1, 1))).toBe('2026-01-01')
  })

  it('returns null for undefined and null', () => {
    expect(calendarDateToISO(undefined)).toBeNull()
    expect(calendarDateToISO(null)).toBeNull()
  })
})

describe('isoRangeToCalendarRange', () => {
  it('converts both bounds when present', () => {
    const r = isoRangeToCalendarRange({ from: '2026-01-01', to: '2026-01-31' })
    expect(r).toEqual({ start: new CalendarDate(2026, 1, 1), end: new CalendarDate(2026, 1, 31) })
  })

  it('leaves a bound undefined when its ISO value is null', () => {
    expect(isoRangeToCalendarRange({ from: null, to: null })).toEqual({ start: undefined, end: undefined })
    expect(isoRangeToCalendarRange({ from: '2026-01-01', to: null })).toEqual({
      start: new CalendarDate(2026, 1, 1),
      end: undefined
    })
  })
})

describe('calendarRangeToISORange', () => {
  it('converts both bounds when present', () => {
    const r = calendarRangeToISORange({ start: new CalendarDate(2026, 1, 1), end: new CalendarDate(2026, 1, 31) })
    expect(r).toEqual({ from: '2026-01-01', to: '2026-01-31' })
  })

  it('maps a null range (UCalendar cleared) to both bounds null', () => {
    expect(calendarRangeToISORange(null)).toEqual({ from: null, to: null })
  })

  it('maps an undefined bound to a null ISO value', () => {
    expect(calendarRangeToISORange({ start: new CalendarDate(2026, 1, 1), end: undefined })).toEqual({
      from: '2026-01-01',
      to: null
    })
  })
})

describe('clinicTodayCalendarDate', () => {
  it('matches clinicToday() for the same timezone, converted', () => {
    for (const tz of ['Asia/Tokyo', 'America/Lima', null]) {
      expect(calendarDateToISO(clinicTodayCalendarDate(tz))).toBe(clinicToday(tz))
    }
  })
})

describe('isoToTime', () => {
  it('parses a plain HH:mm string (the app convention, no seconds)', () => {
    expect(isoToTime('09:30')).toEqual(new Time(9, 30))
  })

  it('returns undefined for null, undefined and empty string', () => {
    expect(isoToTime(null)).toBeUndefined()
    expect(isoToTime(undefined)).toBeUndefined()
    expect(isoToTime('')).toBeUndefined()
  })
})

describe('timeToISO', () => {
  it('round-trips back to HH:mm, not HH:mm:ss', () => {
    expect(timeToISO(new Time(9, 30))).toBe('09:30')
  })

  it('pads single-digit hour and minute', () => {
    expect(timeToISO(new Time(1, 5))).toBe('01:05')
  })

  it('returns null for undefined and null', () => {
    expect(timeToISO(undefined)).toBeNull()
    expect(timeToISO(null)).toBeNull()
  })
})
