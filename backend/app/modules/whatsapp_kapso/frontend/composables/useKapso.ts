import type { ApiResponse } from '~~/app/types'

export interface KapsoSettings {
  // Phase 7 final-acceptance audit (2026-12-10) reduced these two raw
  // provider-internal identifiers to booleans ("has a value, never the
  // value itself", the same convention has_api_key/has_webhook_secret
  // already used) — see backend router.py's _settings_response.
  has_phone_number: boolean
  has_business_account: boolean
  display_phone_number: string | null
  has_api_key: boolean
  has_webhook_secret: boolean
  is_active: boolean
  is_verified: boolean
  last_verified_at: string | null
  last_template_sync_at: string | null
  // Central-credential architecture (2026-12-07).
  credential_mode: 'self_managed' | 'centrally_managed' | 'unconfigured'
  connection_status: 'unconfigured' | 'pending' | 'connected' | 'error' | 'disconnected'
  connection_type: string | null
  has_kapso_customer: boolean
  central_onboarding_available: boolean
}

export interface KapsoTemplate {
  name: string
  language: string
  status: string
  category: string | null
  synced_at: string | null
}

const BASE = '/api/v1/whatsapp_kapso'

export function useKapso() {
  const api = useApi()
  const settings = useState<KapsoSettings | null>('kapso:settings', () => null)
  const templates = useState<KapsoTemplate[]>('kapso:templates', () => [])
  const loading = ref(false)
  const saving = ref(false)
  const syncing = ref(false)

  async function fetchSettings() {
    loading.value = true
    try {
      const res = await api.get<ApiResponse<KapsoSettings>>(`${BASE}/settings`)
      settings.value = res.data
    } finally {
      loading.value = false
    }
  }

  async function saveSettings(payload: Record<string, unknown>) {
    saving.value = true
    try {
      // The settings page toasts errorDetail(e) in its own catch.
      const res = await api.put<ApiResponse<KapsoSettings>>(`${BASE}/settings`, payload, { errorToast: false })
      settings.value = res.data
      return true
    } finally {
      saving.value = false
    }
  }

  async function syncTemplates() {
    syncing.value = true
    try {
      const res = await api.post<ApiResponse<KapsoTemplate[]>>(`${BASE}/templates/sync`, {}, { errorToast: false })
      templates.value = res.data
      return res.data
    } finally {
      syncing.value = false
    }
  }

  async function mapTemplate(notificationType: string, locale: string, templateName: string) {
    await api.post(`${BASE}/templates/map`, {
      notification_type: notificationType,
      locale,
      template_name: templateName
    }, { errorToast: false })
  }

  async function testConnection(toNumber: string, templateName: string, language = 'es') {
    const res = await api.post<ApiResponse<{ success: boolean, error: string | null }>>(
      `${BASE}/test`,
      { to_number: toNumber, template_name: templateName, language },
      { errorToast: false }
    )
    return res.data
  }

  const onboarding = ref(false)

  async function onboard() {
    onboarding.value = true
    try {
      const res = await api.post<ApiResponse<{ setup_url: string, connection_status: string }>>(
        `${BASE}/onboard`,
        {
          success_redirect_url: window.location.href,
          failure_redirect_url: window.location.href
        },
        { errorToast: false }
      )
      return res.data
    } finally {
      onboarding.value = false
    }
  }

  async function disconnectCentral() {
    saving.value = true
    try {
      const res = await api.post<ApiResponse<KapsoSettings>>(`${BASE}/onboard/disconnect`, {}, { errorToast: false })
      settings.value = res.data
      return res.data
    } finally {
      saving.value = false
    }
  }

  return {
    settings,
    templates,
    loading,
    saving,
    syncing,
    onboarding,
    fetchSettings,
    saveSettings,
    syncTemplates,
    mapTemplate,
    testConnection,
    onboard,
    disconnectCentral
  }
}
