import { describe, expect, it } from 'vitest'
import type { Appointment } from '~~/app/types'
import {
  detectNewArrivals,
  isArrivalRelevantTo
} from '#module-layers/agenda/frontend/composables/arrivalAlerts'

function apt(id: string, overrides: Partial<Appointment> = {}): Appointment {
  return {
    id,
    professional_id: 'dr-1',
    start_time: '2026-05-18T10:00:00Z',
    end_time: '2026-05-18T10:30:00Z',
    status: 'scheduled',
    cabinet: null,
    ...overrides
  } as Appointment
}

describe('detectNewArrivals', () => {
  it('flags an appointment that just transitioned into checked_in', () => {
    const previous = [apt('a', { status: 'confirmed' })]
    const next = [apt('a', { status: 'checked_in' })]
    expect(detectNewArrivals(previous, next).map(a => a.id)).toEqual(['a'])
  })

  it('ignores an appointment already checked_in in both snapshots (no re-fire)', () => {
    const previous = [apt('a', { status: 'checked_in' })]
    const next = [apt('a', { status: 'checked_in' })]
    expect(detectNewArrivals(previous, next)).toEqual([])
  })

  it('ignores an appointment with no previous snapshot (first load / different date range)', () => {
    const next = [apt('a', { status: 'checked_in' })]
    expect(detectNewArrivals([], next)).toEqual([])
  })

  it('ignores a transition into any other status', () => {
    const previous = [apt('a', { status: 'checked_in' })]
    const next = [apt('a', { status: 'in_treatment' })]
    expect(detectNewArrivals(previous, next)).toEqual([])
  })

  it('handles multiple simultaneous arrivals', () => {
    const previous = [apt('a', { status: 'confirmed' }), apt('b', { status: 'scheduled' })]
    const next = [apt('a', { status: 'checked_in' }), apt('b', { status: 'checked_in' })]
    expect(detectNewArrivals(previous, next).map(a => a.id).sort()).toEqual(['a', 'b'])
  })
})

describe('isArrivalRelevantTo', () => {
  it('is relevant to the assigned professional regardless of role', () => {
    const a = apt('a', { professional_id: 'dr-1' })
    expect(isArrivalRelevantTo(a, 'dr-1', 'hygienist')).toBe(true)
  })

  it('is not relevant to a different professional who is not front desk', () => {
    const a = apt('a', { professional_id: 'dr-1' })
    expect(isArrivalRelevantTo(a, 'dr-2', 'dentist')).toBe(false)
  })

  it('is relevant to any receptionist regardless of whose patient it is', () => {
    const a = apt('a', { professional_id: 'dr-1' })
    expect(isArrivalRelevantTo(a, 'front-desk-1', 'receptionist')).toBe(true)
  })

  it('is relevant to any admin regardless of whose patient it is', () => {
    const a = apt('a', { professional_id: 'dr-1' })
    expect(isArrivalRelevantTo(a, 'owner-1', 'admin')).toBe(true)
  })

  it('is not relevant with no signed-in user', () => {
    const a = apt('a', { professional_id: 'dr-1' })
    expect(isArrivalRelevantTo(a, null, 'admin')).toBe(false)
  })

  it('is not relevant to an assistant who is not the assigned professional', () => {
    const a = apt('a', { professional_id: 'dr-1' })
    expect(isArrivalRelevantTo(a, 'assistant-1', 'assistant')).toBe(false)
  })
})
