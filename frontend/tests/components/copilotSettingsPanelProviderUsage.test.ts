import { flushPromises } from '@vue/test-utils'
import { mockNuxtImport, mountSuspended } from '@nuxt/test-utils/runtime'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import CopilotSettingsPanel from '../../module_layers/copilot/frontend/components/CopilotSettingsPanel.vue'

const api = vi.hoisted(() => ({
  get: vi.fn(),
  patch: vi.fn(),
  post: vi.fn(),
  put: vi.fn(),
  del: vi.fn(),
  raw: vi.fn()
}))

mockNuxtImport('useApi', () => () => api)
mockNuxtImport('useToast', () => () => ({ add: vi.fn() }))
mockNuxtImport('useI18n', () => () => ({ t: (key: string) => key, locale: { value: 'en' } }))

const SETTINGS = {
  provider: 'openrouter',
  model: 'gpt-4o-mini',
  has_api_key: true,
  redaction_enabled: true,
  digest_enabled: false,
  digest_hour: 8,
  digest_recipient_user_ids: []
}
const PROVIDERS = [
  { name: 'openrouter', label: 'OpenRouter', default_model: 'gpt-4o-mini', configured: true }
]

function usage(overrides: Record<string, unknown> = {}) {
  return {
    provider: 'openrouter',
    applicable: true,
    has_key: true,
    usage_usd: 4.2,
    limit_usd: 50,
    limit_remaining_usd: 45.8,
    is_unlimited: false,
    synced_at: '2026-11-24T00:00:00Z',
    sync_error: null,
    ...overrides
  }
}

function mockGetFor(usagePayload: Record<string, unknown>) {
  api.get.mockImplementation(async (url: string) => {
    if (url === '/api/v1/copilot/settings') return { data: SETTINGS }
    if (url === '/api/v1/copilot/providers') return { data: PROVIDERS }
    if (url === '/api/v1/auth/users') return { data: [] }
    if (url === '/api/v1/copilot/provider-usage') return { data: usagePayload }
    if (url.startsWith('/api/v1/copilot/metrics')) throw new Error('forbidden')
    throw new Error(`unexpected GET ${url}`)
  })
}

describe('CopilotSettingsPanel — OpenRouter provider usage', () => {
  beforeEach(() => {
    api.get.mockReset()
    api.post.mockReset()
  })
  afterEach(() => vi.clearAllMocks())

  it('renders usage, limit and remaining from the live OpenRouter check', async () => {
    mockGetFor(usage())
    const wrapper = await mountSuspended(CopilotSettingsPanel)
    await flushPromises()

    const text = wrapper.text()
    expect(text).toContain('$4.20')
    expect(text).toContain('$50.00')
    expect(text).toContain('$45.80')
    // Must never call it the account's total credit balance.
    expect(text.toLowerCase()).not.toContain('account balance')
  })

  it('shows "unlimited" and no remaining figure for an unlimited key', async () => {
    mockGetFor(usage({ limit_usd: null, limit_remaining_usd: null, is_unlimited: true }))
    const wrapper = await mountSuspended(CopilotSettingsPanel)
    await flushPromises()

    expect(wrapper.text()).toContain('copilot.settings.providerUsage.unlimited')
    expect(wrapper.text()).toContain('$4.20')
  })

  it('hides the whole panel when the provider is not openrouter', async () => {
    mockGetFor(usage({ applicable: false, has_key: false, usage_usd: null, limit_usd: null, limit_remaining_usd: null, is_unlimited: null, synced_at: null }))
    const wrapper = await mountSuspended(CopilotSettingsPanel)
    await flushPromises()

    expect(wrapper.text()).not.toContain('copilot.settings.providerUsage.title')
  })

  it('shows the no-key message and disables refresh when no key resolves', async () => {
    mockGetFor(usage({ has_key: false, usage_usd: null, limit_usd: null, limit_remaining_usd: null, is_unlimited: null, synced_at: null }))
    const wrapper = await mountSuspended(CopilotSettingsPanel)
    await flushPromises()

    expect(wrapper.text()).toContain('copilot.settings.providerUsage.noKey')
    const refreshButton = wrapper.findAll('button').find(b => b.text().includes('copilot.settings.providerUsage.refresh'))
    expect(refreshButton?.attributes('disabled')).not.toBeUndefined()
  })

  it('refresh button posts to the refresh endpoint and updates the numbers', async () => {
    mockGetFor(usage())
    api.post.mockResolvedValue({ data: usage({ usage_usd: 9.9, limit_remaining_usd: 40.1 }) })
    const wrapper = await mountSuspended(CopilotSettingsPanel)
    await flushPromises()

    const refreshButton = wrapper.findAll('button').find(b => b.text().includes('copilot.settings.providerUsage.refresh'))
    await refreshButton?.trigger('click')
    await flushPromises()

    expect(api.post).toHaveBeenCalledWith(
      '/api/v1/copilot/provider-usage/refresh', {}, expect.objectContaining({ errorToast: false })
    )
    expect(wrapper.text()).toContain('$9.90')
    expect(wrapper.text()).toContain('$40.10')
  })

  it('shows the provider error without erasing the last-known numbers', async () => {
    mockGetFor(usage())
    api.post.mockResolvedValue({ data: usage({ sync_error: 'OpenRouter rejected this API key (401)' }) })
    const wrapper = await mountSuspended(CopilotSettingsPanel)
    await flushPromises()

    const refreshButton = wrapper.findAll('button').find(b => b.text().includes('copilot.settings.providerUsage.refresh'))
    await refreshButton?.trigger('click')
    await flushPromises()

    expect(wrapper.text()).toContain('OpenRouter rejected this API key (401)')
    expect(wrapper.text()).toContain('$4.20') // last-known usage, not wiped
  })
})
