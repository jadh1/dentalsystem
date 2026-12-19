import { describe, expect, it, vi } from 'vitest'

import { mockNuxtImport } from '@nuxt/test-utils/runtime'

/**
 * GitHub #35 (DF-34): a failed fetch used to just toast and stop loading,
 * leaving `statuses` exactly as it was — an administrator could read a
 * stale green indicator as current, or read a first-load failure as
 * "nothing configured yet". `hasLoaded`/`isStale` must distinguish all
 * three cases: never-fetched, fetched-and-fresh, fetched-but-now-stale.
 */
mockNuxtImport('useAuth', () => () => ({ refresh: vi.fn(async () => true), logout: vi.fn() }))
mockNuxtImport('useToast', () => () => ({ add: vi.fn() }))
mockNuxtImport('useI18n', () => () => ({ t: (key: string, fallback?: string) => fallback ?? key }))

async function loadComposable() {
  const { useIntegrationHealth } = await import('~/composables/useIntegrationHealth')
  return useIntegrationHealth()
}

describe('useIntegrationHealth', () => {
  it('starts with hasLoaded=false and isStale=false before any fetch', async () => {
    const { statuses, hasLoaded, isStale } = await loadComposable()
    expect(statuses.value).toEqual([])
    expect(hasLoaded.value).toBe(false)
    expect(isStale.value).toBe(false)
  })

  it('a successful fetch sets hasLoaded=true, isStale=false, and populates statuses', async () => {
    vi.stubGlobal('$fetch', vi.fn(async () => ({
      data: [{ channel: 'email', display_name: 'Email', state: 'ok', configured: true, verified: true, detail: '', last_activity_at: null, counts: null }]
    })))

    const { statuses, hasLoaded, isStale, fetchHealth } = await loadComposable()
    await fetchHealth()

    expect(hasLoaded.value).toBe(true)
    expect(isStale.value).toBe(false)
    expect(statuses.value).toHaveLength(1)
  })

  it('a failed first fetch sets isStale=true while statuses stays empty — distinct from a genuine empty result', async () => {
    vi.stubGlobal('$fetch', vi.fn(async () => {
      throw new Error('network error')
    }))

    const { statuses, hasLoaded, isStale, fetchHealth } = await loadComposable()
    await fetchHealth()

    expect(hasLoaded.value).toBe(true)
    expect(isStale.value).toBe(true)
    expect(statuses.value).toEqual([])
  })

  it('a failed refresh after a successful load keeps the old data but marks it stale', async () => {
    const fetchMock = vi.fn()
    fetchMock.mockResolvedValueOnce({
      data: [{ channel: 'email', display_name: 'Email', state: 'ok', configured: true, verified: true, detail: '', last_activity_at: null, counts: null }]
    })
    fetchMock.mockRejectedValueOnce(new Error('network error'))
    vi.stubGlobal('$fetch', fetchMock)

    const { statuses, isStale, fetchHealth } = await loadComposable()
    await fetchHealth()
    expect(isStale.value).toBe(false)

    await fetchHealth()
    expect(isStale.value).toBe(true)
    // the previously-successful data must still be there, just flagged stale
    expect(statuses.value).toHaveLength(1)
  })

  it('a successful refresh after a failure clears isStale again', async () => {
    const fetchMock = vi.fn()
    fetchMock.mockRejectedValueOnce(new Error('network error'))
    fetchMock.mockResolvedValueOnce({
      data: [{ channel: 'email', display_name: 'Email', state: 'ok', configured: true, verified: true, detail: '', last_activity_at: null, counts: null }]
    })
    vi.stubGlobal('$fetch', fetchMock)

    const { statuses, isStale, fetchHealth } = await loadComposable()
    await fetchHealth()
    expect(isStale.value).toBe(true)

    await fetchHealth()
    expect(isStale.value).toBe(false)
    expect(statuses.value).toHaveLength(1)
  })
})

/**
 * GitHub #112 (DF-111): channel title / reason description / count-badge
 * label used to render whatever raw English/key prose the backend built,
 * regardless of UI language. These three resolvers are pure functions
 * (translate/exists passed in, same convention as activity_journal's
 * resolveEventLabel) so they're testable without mocking Nuxt's i18n
 * plugin at all.
 */
describe('resolveChannelName / resolveReasonDetail / resolveCountLabel', () => {
  async function loadResolvers() {
    return await import('~/composables/useIntegrationHealth')
  }

  it('resolveChannelName translates a known channel', async () => {
    const { resolveChannelName } = await loadResolvers()
    const t = (key: string) => (key === 'settings.integrationHealth.channel.email' ? 'Email' : key)
    const te = (key: string) => key === 'settings.integrationHealth.channel.email'
    expect(resolveChannelName({ channel: 'email', display_name: 'Email' }, t, te)).toBe('Email')
  })

  it('resolveChannelName falls back to display_name for an unrecognized channel', async () => {
    const { resolveChannelName } = await loadResolvers()
    const t = (key: string) => key
    const te = () => false
    expect(
      resolveChannelName({ channel: 'carrier_pigeon', display_name: 'Carrier Pigeon' }, t, te)
    ).toBe('Carrier Pigeon')
  })

  it('resolveReasonDetail translates and interpolates reason_params', async () => {
    const { resolveReasonDetail } = await loadResolvers()
    const t = (key: string, params?: Record<string, unknown>) =>
      key === 'settings.integrationHealth.reasons.email_failed_none_sent'
        ? `${params?.failed} message(s) failed, none sent.`
        : key
    const te = (key: string) => key === 'settings.integrationHealth.reasons.email_failed_none_sent'
    const row = {
      reason_code: 'email.failed_none_sent',
      reason_params: { failed: 3 },
      detail: 'raw fallback'
    }
    expect(resolveReasonDetail(row, t, te)).toBe('3 message(s) failed, none sent.')
  })

  it('resolveReasonDetail falls back to detail for an unrecognized reason_code', async () => {
    const { resolveReasonDetail } = await loadResolvers()
    const t = (key: string) => key
    const te = () => false
    const row = { reason_code: 'some_future_channel.new_state', reason_params: null, detail: 'Plain English fallback.' }
    expect(resolveReasonDetail(row, t, te)).toBe('Plain English fallback.')
  })

  it('resolveCountLabel translates a known count key', async () => {
    const { resolveCountLabel } = await loadResolvers()
    const t = (key: string) => (key === 'settings.integrationHealth.counts.needs_manual_review' ? 'Needs review' : key)
    const te = (key: string) => key === 'settings.integrationHealth.counts.needs_manual_review'
    expect(resolveCountLabel('needs_manual_review', t, te)).toBe('Needs review')
  })

  it('resolveCountLabel falls back to the raw key for an unrecognized count key', async () => {
    const { resolveCountLabel } = await loadResolvers()
    const t = (key: string) => key
    const te = () => false
    expect(resolveCountLabel('dead_lettered_inbound_events', t, te)).toBe('dead_lettered_inbound_events')
  })
})
