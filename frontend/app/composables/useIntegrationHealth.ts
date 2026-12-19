import type { ApiResponse } from '~/types'
import { errorMessage } from '~/utils/error'

/**
 * B24 — frontend for GET /api/v1/integrations/health, which aggregates
 * every active module's own integration-health answer (email, WhatsApp,
 * SMS, telephony, calendar sync, AI copilot) instead of email alone.
 */

export type IntegrationHealthState = 'ok' | 'degraded' | 'not_configured' | 'error'

export interface IntegrationHealthStatus {
  channel: string
  display_name: string
  state: IntegrationHealthState
  configured: boolean
  verified: boolean | null
  detail: string
  last_activity_at: string | null
  counts: Record<string, number> | null
}

export function useIntegrationHealth() {
  const api = useApi()
  const toast = useToast()
  const { t } = useI18n()

  const statuses = ref<IntegrationHealthStatus[]>([])
  const isLoading = ref(false)
  // GitHub #35 (DF-34): a failed fetch used to just toast and stop
  // loading, leaving `statuses` exactly as it was — green indicators
  // from a prior successful fetch kept rendering as if still current,
  // and a failure on the very first load looked identical to "nothing
  // configured yet". `hasLoaded` distinguishes "never fetched" from
  // "fetched, but the data may now be stale because the last attempt
  // failed" (`isStale`).
  const hasLoaded = ref(false)
  const isStale = ref(false)

  async function fetchHealth(): Promise<void> {
    isLoading.value = true
    try {
      const response = await api.get<ApiResponse<IntegrationHealthStatus[]>>(
        '/api/v1/integrations/health',
        { errorToast: false }
      )
      statuses.value = response.data
      isStale.value = false
    } catch (e) {
      isStale.value = true
      toast.add({
        title: t('common.error'),
        description: errorMessage(e, t('settings.integrationHealth.errors.fetchFailed')),
        color: 'error'
      })
    } finally {
      isLoading.value = false
      hasLoaded.value = true
    }
  }

  return {
    statuses: readonly(statuses),
    isLoading: readonly(isLoading),
    hasLoaded: readonly(hasLoaded),
    isStale: readonly(isStale),
    fetchHealth
  }
}
