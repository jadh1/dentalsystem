import { describe, expect, it } from 'vitest'
import { formatPatientDate } from '#module-layers/patients/frontend/utils/medicalSnapshot'

describe('formatPatientDate (SA-11)', () => {
  it('formats per the organization date_format, not a hardcoded locale', () => {
    expect(formatPatientDate('1990-05-20', 'DD/MM/YYYY')).toBe('20/05/1990')
    expect(formatPatientDate('1990-05-20', 'MM/DD/YYYY')).toBe('05/20/1990')
    expect(formatPatientDate('1990-05-20', 'YYYY-MM-DD')).toBe('1990-05-20')
  })

  it('defaults to DD/MM/YYYY when no format is passed', () => {
    expect(formatPatientDate('1990-05-20')).toBe('20/05/1990')
  })

  it('extracts the date portion from a full timestamp without shifting it', () => {
    expect(formatPatientDate('1990-05-20T23:00:00Z', 'YYYY-MM-DD')).toBe('1990-05-20')
  })

  it('returns null for missing or unparseable input', () => {
    expect(formatPatientDate(null)).toBeNull()
    expect(formatPatientDate(undefined)).toBeNull()
    expect(formatPatientDate('not-a-date')).toBeNull()
  })
})
