import type { ApiResponse } from '~/types'
import { errorMessage, errorStatus } from '~/utils/error'

/**
 * Tier 2 item 12 (master ledger backlog): the frontend half of
 * `/api/v1/notifications/organizations/email-settings` — sender identity
 * (from_name/from_email/reply_to) and an optional SMTP-connection override,
 * plus the `allow_clinic_smtp_override` policy toggle. No logic duplicated
 * here: domain validation, quota exclusion (Review Focus #1) and the
 * org-vs-global resolution order all live on the backend.
 */

export interface OrganizationEmailSettings {
  from_name: string | null
  from_email: string | null
  reply_to: string | null
  smtp_provider: string | null
  smtp_host: string | null
  smtp_port: number
  smtp_username: string | null
  has_smtp_password: boolean
  smtp_use_tls: boolean
  smtp_use_ssl: boolean
  allow_clinic_smtp_override: boolean
}

export interface OrganizationEmailSettingsUpdate {
  from_name?: string | null
  from_email?: string | null
  reply_to?: string | null
  smtp_host?: string | null
  smtp_port?: number | null
  smtp_username?: string | null
  smtp_password?: string | null
  smtp_use_tls?: boolean | null
  smtp_use_ssl?: boolean | null
  allow_clinic_smtp_override?: boolean | null
}

const BASE_URL = '/api/v1/notifications/organizations/email-settings'

export function useOrganizationEmailSettings() {
  const api = useApi()
  const toast = useToast()
  const { t } = useI18n()

  const settings = ref<OrganizationEmailSettings | null>(null)
  const isLoading = ref(false)
  const accessDenied = ref(false)

  async function fetchSettings(): Promise<void> {
    isLoading.value = true
    accessDenied.value = false
    try {
      const response = await api.get<ApiResponse<OrganizationEmailSettings>>(BASE_URL, {
        errorToast: false
      })
      settings.value = response.data
    } catch (e) {
      if (errorStatus(e) === 403) {
        accessDenied.value = true
      } else {
        toast.add({
          title: t('common.error'),
          description: errorMessage(e, t('settings.organizationEmail.errors.fetchFailed')),
          color: 'error'
        })
      }
    } finally {
      isLoading.value = false
    }
  }

  async function saveSettings(data: OrganizationEmailSettingsUpdate): Promise<boolean> {
    try {
      const response = await api.put<ApiResponse<OrganizationEmailSettings>>(BASE_URL, data, {
        errorToast: false
      })
      settings.value = response.data
      toast.add({
        title: t('common.success'),
        description: t('settings.organizationEmail.saved'),
        color: 'success'
      })
      return true
    } catch (e) {
      toast.add({
        title: t('common.error'),
        description: errorMessage(e, t('settings.organizationEmail.errors.saveFailed')),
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
    saveSettings
  }
}
