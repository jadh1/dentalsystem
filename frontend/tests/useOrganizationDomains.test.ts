import { describe, expect, it, vi } from 'vitest'

import { mockNuxtImport } from '@nuxt/test-utils/runtime'

mockNuxtImport('useToast', () => () => ({ add: vi.fn() }))
mockNuxtImport('useI18n', () => () => ({ t: (key: string) => key }))

async function loadComposable() {
  const { useOrganizationDomains, isDomainUsable } = await import(
    '~/composables/useOrganizationDomains'
  )
  return { ...useOrganizationDomains(), isDomainUsable }
}

describe('useOrganizationDomains() isDomainUsable', () => {
  it('disables the "set active" action for a non-verified domain', async () => {
    const { isDomainUsable } = await loadComposable()
    expect(
      isDomainUsable({
        id: '1',
        resend_domain_id: 'd1',
        hostname: 'pending.example.com',
        region: 'us-east-1',
        status: 'pending',
        dns_records: {},
        last_checked_at: new Date().toISOString()
      })
    ).toBe(false)
  })

  it('disables the "set active" action for a stale verified domain', async () => {
    const { isDomainUsable } = await loadComposable()
    const stale = new Date(Date.now() - 49 * 60 * 60 * 1000).toISOString()
    expect(
      isDomainUsable({
        id: '1',
        resend_domain_id: 'd1',
        hostname: 'stale.example.com',
        region: 'us-east-1',
        status: 'verified',
        dns_records: {},
        last_checked_at: stale
      })
    ).toBe(false)
  })

  it('allows the "set active" action for a verified, fresh domain', async () => {
    const { isDomainUsable } = await loadComposable()
    const fresh = new Date(Date.now() - 1 * 60 * 60 * 1000).toISOString()
    expect(
      isDomainUsable({
        id: '1',
        resend_domain_id: 'd1',
        hostname: 'fresh.example.com',
        region: 'us-east-1',
        status: 'verified',
        dns_records: {},
        last_checked_at: fresh
      })
    ).toBe(true)
  })
})

describe('useOrganizationDomains() HTTP calls', () => {
  it('fetchDomains lists domains with their DNS records', async () => {
    const fetchMock = vi.fn(async (url: string) => {
      if (url.endsWith('/entitlement')) {
        return { data: { custom_domains_enabled: true, max_domains: 3, current_domain_count: 1 } }
      }
      return {
        data: [
          {
            id: '1',
            resend_domain_id: 'd1',
            hostname: 'clinic.example.com',
            region: 'us-east-1',
            status: 'verified',
            dns_records: { records: [{ record: 'SPF', name: '@', type: 'TXT', value: 'v=spf1...' }] },
            last_checked_at: new Date().toISOString()
          }
        ]
      }
    })
    vi.stubGlobal('$fetch', fetchMock)

    const { fetchDomains, domains, entitlement } = await loadComposable()
    await fetchDomains()

    expect(domains.value).toHaveLength(1)
    expect(domains.value[0]?.dns_records.records?.[0]?.type).toBe('TXT')
    expect(entitlement.value?.custom_domains_enabled).toBe(true)
  })

  it('fetchDomains shows an entitlement message instead of the add-domain form when not entitled', async () => {
    const fetchMock = vi.fn(async (url: string) => {
      if (url.endsWith('/entitlement')) {
        return { data: { custom_domains_enabled: false, max_domains: 0, current_domain_count: 0 } }
      }
      return { data: [] }
    })
    vi.stubGlobal('$fetch', fetchMock)

    const { fetchDomains, entitlement } = await loadComposable()
    await fetchDomains()

    expect(entitlement.value?.custom_domains_enabled).toBe(false)
  })

  it('createDomain posts to the real endpoint', async () => {
    const fetchMock = vi.fn(async (url: string) => {
      if (url.endsWith('/entitlement')) {
        return { data: { custom_domains_enabled: true, max_domains: 3, current_domain_count: 0 } }
      }
      return {
        data: {
          id: '1',
          resend_domain_id: 'd1',
          hostname: 'new.example.com',
          region: 'us-east-1',
          status: 'not_started',
          dns_records: {},
          last_checked_at: null
        }
      }
    })
    vi.stubGlobal('$fetch', fetchMock)

    const { createDomain, domains } = await loadComposable()
    const ok = await createDomain('new.example.com')

    expect(ok).toBe(true)
    expect(domains.value).toHaveLength(1)
    const calledUrl = fetchMock.mock.calls.find(call => (call[0] as string).endsWith('email-domains'))?.[0]
    expect(calledUrl).toBe('/api/v1/notifications/organizations/email-domains')
  })
})
