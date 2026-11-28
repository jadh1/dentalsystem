import type { ApiResponse } from '~~/app/types'

export interface CalendarConnection {
  id: string
  provider: string
  status: 'connected' | 'error' | 'disconnected'
  external_calendar_id: string | null
  last_synced_at: string | null
  last_error: string | null
  created_at: string
}

export interface ProviderSettings {
  provider: 'google' | 'microsoft'
  configured: boolean
  connection: CalendarConnection | null
}

export interface CalendarSyncSettings {
  providers: ProviderSettings[]
}

const BASE = '/api/v1/calendar_sync'

export function buildCalendarConnectUrl(apiBaseUrl: string, provider: string): string {
  const base = apiBaseUrl.replace(/\/+$/, '')
  return `${base}${BASE}/${encodeURIComponent(provider)}/connect`
}

export function useCalendarSync() {
  const api = useApi()
  const config = useRuntimeConfig()
  const settings = useState<CalendarSyncSettings | null>('calendar_sync:settings', () => null)
  const loading = ref(false)
  const disconnecting = ref<string | null>(null)

  async function fetchSettings() {
    loading.value = true
    try {
      const res = await api.get<ApiResponse<CalendarSyncSettings>>(`${BASE}/settings`)
      settings.value = res.data
    } finally {
      loading.value = false
    }
  }

  function connectUrl(provider: string): string {
    // Full browser navigation (not an XHR via useApi): the backend route
    // 302/307-redirects straight to the provider's consent screen, which
    // only makes sense as a top-level navigation. The session cookie
    // (ADR 0023) rides along automatically on a same-origin navigation.
    const apiBaseUrl = String(config.public.apiBaseUrl || window.location.origin)
    return buildCalendarConnectUrl(apiBaseUrl, provider)
  }

  async function disconnect(provider: string) {
    disconnecting.value = provider
    try {
      await api.del(`${BASE}/${provider}/connection`, { errorToast: false })
      await fetchSettings()
    } finally {
      disconnecting.value = null
    }
  }

  return {
    settings,
    loading,
    disconnecting,
    fetchSettings,
    connectUrl,
    disconnect
  }
}
