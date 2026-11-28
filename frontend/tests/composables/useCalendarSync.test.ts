import { describe, expect, it } from 'vitest'

import { buildCalendarConnectUrl } from '#module-layers/calendar_sync/frontend/composables/useCalendarSync'

describe('calendar sync OAuth connect URL', () => {
  it('uses the configured backend origin in local development', () => {
    expect(buildCalendarConnectUrl('http://localhost:8000', 'google')).toBe(
      'http://localhost:8000/api/v1/calendar_sync/google/connect'
    )
  })

  it('preserves a same-origin proxy deployment and removes a trailing slash', () => {
    expect(buildCalendarConnectUrl('https://app.example.com/', 'google')).toBe(
      'https://app.example.com/api/v1/calendar_sync/google/connect'
    )
  })
})
