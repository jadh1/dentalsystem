import { describe, expect, it, vi } from 'vitest'

import { mockNuxtImport } from '@nuxt/test-utils/runtime'

mockNuxtImport('useAuth', () => () => ({ refresh: vi.fn(async () => true), logout: vi.fn() }))
mockNuxtImport('useToast', () => () => ({ add: vi.fn() }))

async function loadComposable() {
  const { useKapsoConnection } = await import(
    '#module-layers/whatsapp_kapso/frontend/composables/useKapsoConnection'
  )
  return useKapsoConnection()
}

describe('useKapsoConnection().shouldPoll', () => {
  it('polls only while an authorization window is pending or a dropped event is being recovered', async () => {
    const { shouldPoll } = await loadComposable()
    expect(shouldPoll('awaiting_authorization')).toBe(true)
    expect(shouldPoll('processing_issue')).toBe(true)
  })

  it('never polls a terminal or already-decided state', async () => {
    const { shouldPoll } = await loadComposable()
    for (const status of [
      'not_connected', 'action_required', 'connected_preparing',
      'operational', 'limited', 'temporarily_unavailable', 'disconnected'
    ] as const) {
      expect(shouldPoll(status)).toBe(false)
    }
  })

  it('never polls an unknown/undefined status', async () => {
    const { shouldPoll } = await loadComposable()
    expect(shouldPoll(undefined)).toBe(false)
  })
})

describe('useKapsoConnection() HTTP calls', () => {
  it('fetchConnection reads the clinic-safe /connection endpoint', async () => {
    const fetchMock = vi.fn(async () => ({
      data: {
        status: 'operational',
        business_name: 'Acme Dental',
        display_phone_number: '+1 555 0100',
        connection_type: 'dedicated',
        can_reconnect: false,
        can_disconnect: true,
        central_onboarding_available: true,
        quota: { available: false, allowance: null, used: null, remaining: null, reset_at: null }
      }
    }))
    vi.stubGlobal('$fetch', fetchMock)

    const { fetchConnection, connection } = await loadComposable()
    await fetchConnection()

    const calledUrl = fetchMock.mock.calls[0]?.[0] as string
    expect(calledUrl).toBe('/api/v1/whatsapp_kapso/connection')
    expect(connection.value?.status).toBe('operational')
    // The clinic-safe contract must never carry a raw provider identifier.
    expect(connection.value).not.toHaveProperty('phone_number_id')
    expect(connection.value).not.toHaveProperty('business_account_id')
    expect(connection.value).not.toHaveProperty('api_key')
  })

  it('connect() posts the chosen connection_type to /onboard', async () => {
    const fetchMock = vi.fn(async () => ({ data: { setup_url: 'https://kapso.example/setup/abc' } }))
    vi.stubGlobal('$fetch', fetchMock)

    const { connect } = await loadComposable()
    const setupUrl = await connect('coexistence')

    expect(setupUrl).toBe('https://kapso.example/setup/abc')
    const [calledUrl, options] = fetchMock.mock.calls[0] as [string, { body?: unknown }]
    expect(calledUrl).toBe('/api/v1/whatsapp_kapso/onboard')
    expect((options.body as { connection_type: string }).connection_type).toBe('coexistence')
  })
})
