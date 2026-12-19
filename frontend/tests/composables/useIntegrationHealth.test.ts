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
