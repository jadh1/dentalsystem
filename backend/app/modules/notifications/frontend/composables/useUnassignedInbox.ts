/**
 * GitHub #119 (DF-116) — the unassigned-communications inbox. An inbound
 * reply never attributed to a patient (either no match at all, or
 * ambiguous across more than one patient sharing the sending address)
 * lands here instead of being guessed onto a chart. Mirrors
 * useEmailLogs.ts's shape.
 */

import { errorMessage } from '~~/app/utils/error'
import type { ApiResponse, PaginatedResponse } from '~~/app/types'

export interface UnassignedCandidate {
  id: string
  first_name: string
  last_name: string
}

export interface UnassignedMessage {
  id: string
  clinic_id: string
  channel: string
  to_address: string
  body_text: string | null
  is_opt_out_keyword: boolean
  candidates: UnassignedCandidate[]
  created_at: string
  sent_at: string | null
}

export interface PatientSearchResult {
  id: string
  first_name: string
  last_name: string
  phone: string | null
}

export function useUnassignedInbox() {
  const api = useApi()
  const toast = useToast()
  const { t } = useI18n()

  const messages = useState<UnassignedMessage[]>('notifications:unassigned:messages', () => [])
  const total = useState<number>('notifications:unassigned:total', () => 0)
  const isLoading = useState<boolean>('notifications:unassigned:loading', () => false)
  const isResolving = useState<boolean>('notifications:unassigned:resolving', () => false)

  async function fetchUnassigned(opts: { page?: number, pageSize?: number } = {}) {
    isLoading.value = true
    try {
      const response = await api.get<PaginatedResponse<UnassignedMessage>>(
        '/api/v1/notifications/unassigned',
        {
          query: {
            page: opts.page ?? 1,
            page_size: opts.pageSize ?? 20
          },
          errorToast: false
        }
      )
      messages.value = response.data
      total.value = response.total
    } catch (e) {
      toast.add({
        title: t('common.error'),
        description: errorMessage(e, t('notifications.unassignedPage.errors.fetchFailed')),
        color: 'error'
      })
    } finally {
      isLoading.value = false
    }
  }

  async function assignMessage(messageId: string, patientId: string): Promise<boolean> {
    isResolving.value = true
    try {
      await api.post<ApiResponse<unknown>>(
        `/api/v1/notifications/unassigned/${messageId}/assign`,
        { patient_id: patientId },
        { errorToast: false }
      )
      toast.add({ title: t('notifications.unassignedPage.assigned'), color: 'success' })
      return true
    } catch (e) {
      toast.add({
        title: t('common.error'),
        description: errorMessage(e, t('notifications.unassignedPage.errors.assignFailed')),
        color: 'error'
      })
      return false
    } finally {
      isResolving.value = false
    }
  }

  async function dismissMessage(messageId: string): Promise<boolean> {
    isResolving.value = true
    try {
      await api.post<ApiResponse<unknown>>(
        `/api/v1/notifications/unassigned/${messageId}/dismiss`,
        {},
        { errorToast: false }
      )
      toast.add({ title: t('notifications.unassignedPage.dismissed'), color: 'success' })
      return true
    } catch (e) {
      toast.add({
        title: t('common.error'),
        description: errorMessage(e, t('notifications.unassignedPage.errors.dismissFailed')),
        color: 'error'
      })
      return false
    } finally {
      isResolving.value = false
    }
  }

  async function searchPatients(search: string): Promise<PatientSearchResult[]> {
    if (!search.trim()) return []
    const res = await api.get<PaginatedResponse<PatientSearchResult>>(
      '/api/v1/patients',
      { query: { search, page: 1, page_size: 10 }, errorToast: false }
    )
    return res.data
  }

  return {
    messages: readonly(messages),
    total: readonly(total),
    isLoading: readonly(isLoading),
    isResolving: readonly(isResolving),
    fetchUnassigned,
    assignMessage,
    dismissMessage,
    searchPatients
  }
}
