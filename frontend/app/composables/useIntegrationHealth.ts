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
  // GitHub #112 (DF-111): a stable, namespaced identifier
  // (`<channel>.<reason>`, e.g. `"email.ok"`) resolved to a translated
  // string client-side, with `reason_params` interpolated in. `detail`
  // (plain English) is the fallback for a code the frontend doesn't
  // recognize.
  reason_code: string
  reason_params: Record<string, string | number> | null
  last_activity_at: string | null
  counts: Record<string, number> | null
}

/**
 * GitHub #112 (DF-111): the three label-resolution helpers below are
 * pure functions (translate/exists passed in, same convention as
 * activity_journal's `resolveEventLabel`) so they're testable without a
 * Nuxt context and so `IntegrationHealthPage.vue` and any future
 * consumer resolve labels identically.
 */

export function channelNameKey(channel: string): string {
  return `settings.integrationHealth.channel.${channel}`
}

/** Translated generic channel name (e.g. "Email"), falling back to the
 * backend's own `display_name` for a channel this frontend build
 * doesn't recognize yet. */
export function resolveChannelName(
  row: Pick<IntegrationHealthStatus, 'channel' | 'display_name'>,
  translate: (key: string) => string,
  exists: (key: string) => boolean
): string {
  const key = channelNameKey(row.channel)
  return exists(key) ? translate(key) : row.display_name
}

export function reasonKey(reasonCode: string): string {
  return `settings.integrationHealth.reasons.${reasonCode.replace(/\./g, '_')}`
}

/** Translated, interpolated status description, falling back to the
 * backend's plain-English `detail` for a reason_code this frontend
 * build doesn't recognize yet (an older build, a typo, a future code
 * added backend-only — never a raw untranslated key or blank line). */
export function resolveReasonDetail(
  row: Pick<IntegrationHealthStatus, 'reason_code' | 'reason_params' | 'detail'>,
  translate: (key: string, params?: Record<string, unknown>) => string,
  exists: (key: string) => boolean
): string {
  const key = reasonKey(row.reason_code)
  return exists(key) ? translate(key, row.reason_params ?? undefined) : row.detail
}

export function countLabelKey(countKey: string): string {
  return `settings.integrationHealth.counts.${countKey}`
}

/** Translated count-badge label (e.g. "Failed"), falling back to the
 * raw backend key (e.g. "needs_manual_review") for one this frontend
 * build doesn't recognize yet. */
export function resolveCountLabel(
  countKey: string,
  translate: (key: string) => string,
  exists: (key: string) => boolean
): string {
  const key = countLabelKey(countKey)
  return exists(key) ? translate(key) : countKey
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
