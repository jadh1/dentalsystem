import type { ApiResponse } from '~~/app/types'

/**
 * Phase 7 ("fully managed WhatsApp" mandate): the doctor-facing
 * connection contract. Deliberately narrow — it only ever reads the
 * fields `GET /whatsapp_kapso/connection` actually returns, so a raw
 * provider identifier, credential, or technical diagnostic can never
 * end up rendered here even by accident (there is no field to read).
 * `useKapso.ts` (the old, technical settings composable) stays
 * untouched for whatever still needs it.
 */
export type KapsoConnectionStatus
  = | 'not_connected'
    | 'awaiting_authorization'
    | 'action_required'
    | 'processing_issue'
    | 'connected_preparing'
    | 'operational'
    | 'limited'
    | 'temporarily_unavailable'
    | 'disconnected'

export interface KapsoQuota {
  available: boolean
  allowance: number | null
  used: number | null
  remaining: number | null
  reset_at: string | null
}

export interface KapsoConnection {
  status: KapsoConnectionStatus
  business_name: string | null
  display_phone_number: string | null
  connection_type: 'dedicated' | 'coexistence' | null
  can_reconnect: boolean
  can_disconnect: boolean
  central_onboarding_available: boolean
  quota: KapsoQuota
}

const BASE = '/api/v1/whatsapp_kapso'

// Connection statuses that mean "an authorization window is open
// somewhere and we're waiting to hear back" — the only ones worth
// polling for, mirroring the old page's own 5s pending-poll.
const POLLING_STATUSES: readonly KapsoConnectionStatus[] = [
  'awaiting_authorization',
  'processing_issue'
]

export function useKapsoConnection() {
  const api = useApi()
  const connection = useState<KapsoConnection | null>('kapso:connection', () => null)
  const loading = ref(false)
  const connecting = ref(false)
  const disconnecting = ref(false)
  const requestingAssisted = ref(false)

  async function fetchConnection() {
    loading.value = true
    try {
      const res = await api.get<ApiResponse<KapsoConnection>>(`${BASE}/connection`)
      connection.value = res.data
      return res.data
    } finally {
      loading.value = false
    }
  }

  async function connect(connectionType: 'dedicated' | 'coexistence' = 'dedicated') {
    connecting.value = true
    try {
      const res = await api.post<ApiResponse<{ setup_url: string }>>(
        `${BASE}/onboard`,
        {
          success_redirect_url: window.location.href,
          failure_redirect_url: window.location.href,
          connection_type: connectionType
        },
        { errorToast: false }
      )
      return res.data.setup_url
    } finally {
      connecting.value = false
    }
  }

  async function disconnect() {
    disconnecting.value = true
    try {
      const res = await api.post<ApiResponse<KapsoConnection>>(
        `${BASE}/onboard/disconnect`,
        {},
        { errorToast: false }
      )
      connection.value = res.data
      return res.data
    } finally {
      disconnecting.value = false
    }
  }

  async function requestAssistedOnboarding() {
    requestingAssisted.value = true
    try {
      await api.post(`${BASE}/assisted-onboarding-request`, {}, { errorToast: false })
    } finally {
      requestingAssisted.value = false
    }
  }

  function shouldPoll(status: KapsoConnectionStatus | undefined) {
    return !!status && POLLING_STATUSES.includes(status)
  }

  return {
    connection,
    loading,
    connecting,
    disconnecting,
    requestingAssisted,
    fetchConnection,
    connect,
    disconnect,
    requestAssistedOnboarding,
    shouldPoll
  }
}
