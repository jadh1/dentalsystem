/**
 * SUB-G — frontend wiring for the existing, backend-complete delivery
 * log endpoints (`/api/v1/notifications/logs`). Wraps them 1:1.
 */

import { errorMessage } from '~~/app/utils/error'
import type { ApiResponse, PaginatedResponse } from '~~/app/types'

export type EmailLogStatus = 'queued' | 'sending' | 'sent' | 'simulated' | 'failed' | 'delivery_failed' | 'skipped' | 'delivered' | 'read' | 'needs_manual_review' | 'received'

export interface EmailLog {
  id: string
  clinic_id: string
  channel: string
  to_address: string
  patient_id: string | null
  template_key: string
  subject: string | null
  status: EmailLogStatus
  attempts: number
  provider: string | null
  provider_message_id: string | null
  error_message: string | null
  resolved_by_user_id: string | null
  resolved_at: string | null
  resolution_action: string | null
  created_at: string
  sent_at: string | null
  delivered_at: string | null
  triggered_by_event: string | null
}

export type ManualReviewAction = 'confirmed_sent' | 'confirmed_not_sent_requeued'

export function useEmailLogs() {
  const api = useApi()
  const toast = useToast()
  const { t } = useI18n()

  const logs = useState<EmailLog[]>('notifications:logs', () => [])
  const total = useState<number>('notifications:logs:total', () => 0)
  const isLoading = useState<boolean>('notifications:logs:loading', () => false)
  const isResolving = useState<boolean>('notifications:logs:resolving', () => false)

  async function fetchLogs(opts: {
    page?: number
    pageSize?: number
    status?: string
    templateKey?: string
    patientId?: string
  } = {}) {
    isLoading.value = true
    try {
      const response = await api.get<PaginatedResponse<EmailLog>>(
        '/api/v1/notifications/logs',
        {
          query: {
            page: opts.page ?? 1,
            page_size: opts.pageSize ?? 25,
            status: opts.status,
            template_key: opts.templateKey,
            patient_id: opts.patientId
          },
          errorToast: false
        }
      )
      logs.value = response.data
      total.value = response.total
    } catch (e) {
      toast.add({
        title: t('common.error'),
        description: errorMessage(e, t('notifications.logsPage.errors.fetchFailed')),
        color: 'error'
      })
    } finally {
      isLoading.value = false
    }
  }

  async function resolveManualReview(messageId: string, action: ManualReviewAction): Promise<boolean> {
    isResolving.value = true
    try {
      await api.post<ApiResponse<EmailLog>>(
        `/api/v1/notifications/logs/${messageId}/resolve`,
        { action },
        { errorToast: false }
      )
      toast.add({ title: t('notifications.logsPage.resolved'), color: 'success' })
      return true
    } catch (e) {
      toast.add({
        title: t('common.error'),
        description: errorMessage(e, t('notifications.logsPage.errors.resolveFailed')),
        color: 'error'
      })
      return false
    } finally {
      isResolving.value = false
    }
  }

  return {
    logs: readonly(logs),
    total: readonly(total),
    isLoading: readonly(isLoading),
    isResolving: readonly(isResolving),
    fetchLogs,
    resolveManualReview
  }
}
