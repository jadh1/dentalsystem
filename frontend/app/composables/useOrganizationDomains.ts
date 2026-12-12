import type { ApiResponse } from '~/types'
import { errorMessage, errorStatus } from '~/utils/error'

/**
 * SUB-K task 8: the frontend half of
 * `/api/v1/notifications/organizations/email-domains`. Wraps the
 * endpoints 1:1 — no logic duplicated here (the write-time domain
 * validation, entitlement checks, and freshness gate all live on the
 * backend; this composable only reflects what it returns).
 */

export type OrganizationEmailDomainStatus
  = | 'not_started'
    | 'pending'
    | 'verified'
    | 'failed'
    | 'creating'
    | 'deleting'

export interface OrganizationEmailDomainRecord {
  record: string
  name: string
  type: string
  ttl?: string | number
  value?: string
  priority?: number
}

export interface OrganizationEmailDomain {
  id: string
  resend_domain_id: string | null
  hostname: string
  region: string
  status: OrganizationEmailDomainStatus
  dns_records: { records?: OrganizationEmailDomainRecord[] }
  last_checked_at: string | null
}

export interface OrganizationDomainEntitlement {
  custom_domains_enabled: boolean
  max_domains: number
  current_domain_count: number
}

// Mirrors EmailService's own freshness ceiling (SUB-K task 7) — a
// "verified" domain the UI itself can no longer vouch for as fresh is
// shown as stuck/unusable rather than a green checkmark that would be
// rejected the moment it was actually used.
const MAX_DOMAIN_STALENESS_HOURS = 48

export function isDomainUsable(domain: OrganizationEmailDomain): boolean {
  if (domain.status !== 'verified') return false
  if (!domain.last_checked_at) return false
  const ageMs = Date.now() - new Date(domain.last_checked_at).getTime()
  return ageMs <= MAX_DOMAIN_STALENESS_HOURS * 60 * 60 * 1000
}

const BASE_URL = '/api/v1/notifications/organizations/email-domains'

export function useOrganizationDomains() {
  const api = useApi()
  const toast = useToast()
  const { t } = useI18n()

  const domains = ref<OrganizationEmailDomain[]>([])
  const entitlement = ref<OrganizationDomainEntitlement | null>(null)
  const isLoading = ref(false)
  const accessDenied = ref(false)

  async function fetchEntitlement(): Promise<void> {
    try {
      const response = await api.get<ApiResponse<OrganizationDomainEntitlement>>(
        `${BASE_URL}/entitlement`,
        { errorToast: false }
      )
      entitlement.value = response.data
    } catch (e) {
      if (errorStatus(e) === 403) {
        accessDenied.value = true
      }
    }
  }

  async function fetchDomains(): Promise<void> {
    isLoading.value = true
    accessDenied.value = false
    try {
      await fetchEntitlement()
      const response = await api.get<ApiResponse<OrganizationEmailDomain[]>>(BASE_URL, {
        errorToast: false
      })
      domains.value = response.data
    } catch (e) {
      if (errorStatus(e) === 403) {
        accessDenied.value = true
      } else {
        toast.add({
          title: t('common.error'),
          description: errorMessage(e, t('settings.organizationDomains.errors.fetchFailed')),
          color: 'error'
        })
      }
    } finally {
      isLoading.value = false
    }
  }

  async function createDomain(hostname: string, region = 'us-east-1'): Promise<boolean> {
    try {
      const response = await api.post<ApiResponse<OrganizationEmailDomain>>(
        BASE_URL,
        { hostname, region },
        { errorToast: false }
      )
      domains.value = [...domains.value, response.data]
      await fetchEntitlement()
      toast.add({
        title: t('common.success'),
        description: t('settings.organizationDomains.added'),
        color: 'success'
      })
      return true
    } catch (e) {
      toast.add({
        title: t('common.error'),
        description: errorMessage(e, t('settings.organizationDomains.errors.addFailed')),
        color: 'error'
      })
      return false
    }
  }

  async function verifyDomain(domainId: string): Promise<boolean> {
    try {
      const response = await api.post<ApiResponse<OrganizationEmailDomain>>(
        `${BASE_URL}/${domainId}/verify`,
        {},
        { errorToast: false }
      )
      domains.value = domains.value.map(d => (d.id === domainId ? response.data : d))
      return true
    } catch (e) {
      toast.add({
        title: t('common.error'),
        description: errorMessage(e, t('settings.organizationDomains.errors.verifyFailed')),
        color: 'error'
      })
      return false
    }
  }

  async function removeDomain(domainId: string): Promise<boolean> {
    try {
      await api.del(`${BASE_URL}/${domainId}`, { errorToast: false })
      domains.value = domains.value.filter(d => d.id !== domainId)
      await fetchEntitlement()
      toast.add({
        title: t('common.success'),
        description: t('settings.organizationDomains.removed'),
        color: 'success'
      })
      return true
    } catch (e) {
      toast.add({
        title: t('common.error'),
        description: errorMessage(e, t('settings.organizationDomains.errors.removeFailed')),
        color: 'error'
      })
      return false
    }
  }

  return {
    domains: readonly(domains),
    entitlement: readonly(entitlement),
    isLoading: readonly(isLoading),
    accessDenied: readonly(accessDenied),
    fetchDomains,
    createDomain,
    verifyDomain,
    removeDomain
  }
}
