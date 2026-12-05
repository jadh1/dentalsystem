import type { ApiResponse, PaginatedResponse } from '~/types'
import { errorMessage } from '~/utils/error'

/**
 * B12 — frontend for the existing, already-built
 * ``AgentApprovalQueue``/``ApprovalService`` backend (``agents.supervise``).
 * Wraps the 3 endpoints 1:1 — no logic duplicated here. The queue has no
 * live caller yet (no agent runs in ``SUPERVISED`` mode today), so this
 * page will show empty until something populates it — that's a separate,
 * later decision (which agent/tool category should route through review),
 * not something this frontend build decides.
 */

export type ApprovalStatus = 'pending' | 'approved' | 'rejected' | 'executed' | 'failed'

export interface AgentApproval {
  id: string
  agent_id: string
  session_id: string
  tool_name: string
  arguments: Record<string, unknown>
  reason: string | null
  status: ApprovalStatus
  reviewed_by: string | null
  reviewed_at: string | null
  review_notes: string | null
  created_at: string
  error?: string | null
}

export function useAgentApprovals() {
  const api = useApi()
  const toast = useToast()
  const { t } = useI18n()

  const approvals = ref<AgentApproval[]>([])
  const isLoading = ref(false)

  async function fetchApprovals(status: ApprovalStatus = 'pending'): Promise<void> {
    isLoading.value = true
    try {
      const response = await api.get<PaginatedResponse<AgentApproval>>(
        '/api/v1/agents/approvals',
        { query: { status }, errorToast: false }
      )
      approvals.value = response.data
    } catch (e) {
      toast.add({
        title: t('common.error'),
        description: errorMessage(e, t('settings.agentApprovals.errors.fetchFailed')),
        color: 'error'
      })
    } finally {
      isLoading.value = false
    }
  }

  async function approve(requestId: string, notes?: string): Promise<AgentApproval | null> {
    try {
      const response = await api.post<ApiResponse<AgentApproval>>(
        `/api/v1/agents/approvals/${requestId}/approve`,
        { notes: notes || null },
        { errorToast: false }
      )
      toast.add({
        title: response.data.status === 'executed'
          ? t('settings.agentApprovals.executed')
          : t('settings.agentApprovals.failedAfterApproval'),
        color: response.data.status === 'executed' ? 'success' : 'error'
      })
      return response.data
    } catch (e) {
      toast.add({
        title: t('common.error'),
        description: errorMessage(e, t('settings.agentApprovals.errors.approveFailed')),
        color: 'error'
      })
      return null
    }
  }

  async function reject(requestId: string, notes?: string): Promise<AgentApproval | null> {
    try {
      const response = await api.post<ApiResponse<AgentApproval>>(
        `/api/v1/agents/approvals/${requestId}/reject`,
        { notes: notes || null },
        { errorToast: false }
      )
      toast.add({ title: t('settings.agentApprovals.rejected'), color: 'neutral' })
      return response.data
    } catch (e) {
      toast.add({
        title: t('common.error'),
        description: errorMessage(e, t('settings.agentApprovals.errors.rejectFailed')),
        color: 'error'
      })
      return null
    }
  }

  return {
    approvals: readonly(approvals),
    isLoading: readonly(isLoading),
    fetchApprovals,
    approve,
    reject
  }
}
