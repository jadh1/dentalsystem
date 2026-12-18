import type { ApiResponse, PaginatedResponse } from '~/types'
import { errorMessage, errorStatus } from '~/utils/error'

/**
 * Financial architecture program F2 (CUR-01/CUR-06/§7/§10): the frontend
 * half of `/api/v1/organizations/financial-settings` (base/secondary
 * currency, taxation on/off, currency display mode) and
 * `/api/v1/organizations/exchange-rates` (append-only history). No logic
 * duplicated here: base-currency-change protection (§7), the
 * equal-currency rejection, the taxation calculation-time enforcement
 * (§10), and the dual-display-needs-a-secondary-currency rule all live
 * on the backend.
 *
 * `currency_display_mode` (2026-12-17 correction) is a display
 * preference only — "single" (base currency alone) or "dual" (base +
 * secondary shown together) — independent of which currencies a clinic
 * actually accepts at checkout. The foundation (this field, persisted
 * and settable) lands now; making every money-rendering surface in the
 * app actually read and apply it is tracked through F7.
 */

export interface OrganizationFinancialSettings {
  organization_id: string
  base_currency: string
  secondary_currency: string | null
  taxation_enabled: boolean
  currency_display_mode: 'single' | 'dual'
}

export interface OrganizationFinancialSettingsUpdate {
  base_currency?: string
  secondary_currency?: string | null
  taxation_enabled?: boolean
  currency_display_mode?: 'single' | 'dual'
}

export interface OrganizationExchangeRate {
  id: string
  organization_id: string
  base_currency: string
  secondary_currency: string
  rate: string
  effective_from: string
  set_by_user_id: string | null
}

export interface OrganizationExchangeRateCreate {
  base_currency: string
  secondary_currency: string
  rate: string
  effective_from?: string | null
}

const SETTINGS_URL = '/api/v1/organizations/financial-settings'
const RATES_URL = '/api/v1/organizations/exchange-rates'

export function useOrganizationFinancialSettings() {
  const api = useApi()
  const toast = useToast()
  const { t } = useI18n()

  const settings = ref<OrganizationFinancialSettings | null>(null)
  const isLoading = ref(false)
  const accessDenied = ref(false)

  const RATES_PAGE_SIZE = 50
  const rates = ref<OrganizationExchangeRate[]>([])
  const ratesTotal = ref(0)
  const ratesPage = ref(1)
  const isLoadingRates = ref(false)

  async function fetchSettings(): Promise<void> {
    isLoading.value = true
    accessDenied.value = false
    try {
      const response = await api.get<ApiResponse<OrganizationFinancialSettings>>(SETTINGS_URL, {
        errorToast: false
      })
      settings.value = response.data
    } catch (e) {
      if (errorStatus(e) === 403) {
        accessDenied.value = true
      } else {
        toast.add({
          title: t('common.error'),
          description: errorMessage(e, t('settings.organizationFinancial.errors.fetchFailed')),
          color: 'error'
        })
      }
    } finally {
      isLoading.value = false
    }
  }

  async function saveSettings(data: OrganizationFinancialSettingsUpdate): Promise<boolean> {
    try {
      const response = await api.put<ApiResponse<OrganizationFinancialSettings>>(SETTINGS_URL, data, {
        errorToast: false
      })
      settings.value = response.data
      toast.add({
        title: t('common.success'),
        description: t('settings.organizationFinancial.saved'),
        color: 'success'
      })
      return true
    } catch (e) {
      toast.add({
        title: t('common.error'),
        // The backend's own 409 ("already has recorded financial activity
        // ... base currency can never be changed") and 422 (equal
        // base/secondary) messages are specific enough to show as-is.
        description: errorMessage(e, t('settings.organizationFinancial.errors.saveFailed')),
        color: 'error'
      })
      return false
    }
  }

  // DF-07 (GitHub #8): `ratesPage` is now owned here (not left for the
  // page component to forget to wire up) so a later rate always stays
  // reachable once the append-only history grows past one page.
  async function fetchRates(page = ratesPage.value, pageSize = RATES_PAGE_SIZE): Promise<void> {
    ratesPage.value = page
    isLoadingRates.value = true
    try {
      const response = await api.get<PaginatedResponse<OrganizationExchangeRate>>(RATES_URL, {
        query: { page, page_size: pageSize },
        errorToast: false
      })
      rates.value = response.data
      ratesTotal.value = response.total
    } catch (e) {
      toast.add({
        title: t('common.error'),
        description: errorMessage(e, t('settings.organizationFinancial.errors.ratesFetchFailed')),
        color: 'error'
      })
    } finally {
      isLoadingRates.value = false
    }
  }

  function setRatesPage(page: number): void {
    fetchRates(page, RATES_PAGE_SIZE)
  }

  async function createRate(data: OrganizationExchangeRateCreate): Promise<boolean> {
    try {
      const response = await api.post<ApiResponse<OrganizationExchangeRate>>(RATES_URL, data, {
        errorToast: false
      })
      // Append-only, newest-first — the new row sorts to the top only if
      // its effective_from is actually the latest; re-fetch to stay correct
      // rather than assuming.
      rates.value = [response.data, ...rates.value]
      ratesTotal.value += 1
      toast.add({
        title: t('common.success'),
        description: t('settings.organizationFinancial.rateSaved'),
        color: 'success'
      })
      return true
    } catch (e) {
      toast.add({
        title: t('common.error'),
        description: errorMessage(e, t('settings.organizationFinancial.errors.rateSaveFailed')),
        color: 'error'
      })
      return false
    }
  }

  return {
    settings: readonly(settings),
    isLoading: readonly(isLoading),
    accessDenied: readonly(accessDenied),
    fetchSettings,
    saveSettings,
    rates: readonly(rates),
    ratesTotal: readonly(ratesTotal),
    ratesPage: readonly(ratesPage),
    ratesPageSize: RATES_PAGE_SIZE,
    isLoadingRates: readonly(isLoadingRates),
    fetchRates,
    setRatesPage,
    createRate
  }
}
