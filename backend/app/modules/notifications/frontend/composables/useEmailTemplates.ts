/**
 * SUB-G — frontend wiring for the existing, backend-complete email
 * template CRUD endpoints (`/api/v1/notifications/templates`). Wraps
 * them 1:1, same shape as `useNotificationSettings.ts`.
 */

import { errorMessage, errorStatus } from '~~/app/utils/error'
import type { ApiResponse, PaginatedResponse } from '~~/app/types'

export interface EmailTemplate {
  id: string | null
  clinic_id: string | null
  template_key: string
  channel: string
  locale: string
  subject: string | null
  body_html: string | null
  body_text: string | null
  provider_template_name: string | null
  variables: Record<string, unknown> | null
  description: string | null
  is_active: boolean
  is_system: boolean
  /** "file" = a real template with no DB row yet (Communications Repair
   *  Program Stage 1 catalog); "db_system" = a legacy system DB row (none
   *  exist today); "override" = this clinic's own customization. */
  source: 'file' | 'db_system' | 'override'
  /** GitHub #155: draft/published/archived lifecycle. */
  status: 'draft' | 'published' | 'archived'
  /** GitHub #155: declared variable schema for a custom (non-catalog) key. */
  required_variables: string[] | null
  /** GitHub #155: informational manual-use/event-mapping intent, never
   *  an automatic trigger by itself. */
  trigger_event: string | null
  created_at: string | null
  updated_at: string | null
}

export interface EmailTemplateUpdate {
  subject?: string | null
  body_html?: string | null
  body_text?: string | null
  description?: string | null
  is_active?: boolean
  required_variables?: string[] | null
  trigger_event?: string | null
}

export interface EmailTemplateCreate {
  template_key: string
  channel?: string
  locale?: string
  subject?: string | null
  body_html?: string | null
  body_text?: string | null
  description?: string | null
  is_active?: boolean
  /** Omit to keep the existing "override a system template, live
   *  immediately" behaviour. Pass "draft" from the New/Duplicate flows. */
  status?: 'draft' | 'published' | 'archived'
  required_variables?: string[] | null
  trigger_event?: string | null
}

export interface EmailTemplateVersion {
  id: string
  subject: string | null
  body_html: string | null
  body_text: string | null
  description: string | null
  required_variables: string[] | null
  created_at: string
  created_by_user_id: string | null
}

/** Communications Repair Program Stage 2. */
export interface EmailTemplatePreviewRequest {
  template_key: string
  locale: string
  context?: Record<string, unknown> | null
  unsaved_subject?: string | null
  unsaved_html?: string | null
  unsaved_text?: string | null
}

export interface EmailTemplatePreviewResult {
  template_key: string
  locale: string
  subject: string
  html: string
  text: string | null
  missing_variables: string[]
}

export interface EmailTemplateTestSendRequest {
  template_key: string
  locale: string
  to_email: string
  context?: Record<string, unknown> | null
}

export interface EmailTemplateTestSendResult {
  success: boolean
  message: string
  provider: string
  message_id: string
}

export function useEmailTemplates() {
  const api = useApi()
  const toast = useToast()
  const { t } = useI18n()

  const templates = useState<EmailTemplate[]>('notifications:templates', () => [])
  const total = useState<number>('notifications:templates:total', () => 0)
  const isLoading = useState<boolean>('notifications:templates:loading', () => false)
  const isSaving = useState<boolean>('notifications:templates:saving', () => false)

  async function fetchTemplates(opts: { locale?: string, page?: number, pageSize?: number } = {}) {
    isLoading.value = true
    try {
      const response = await api.get<PaginatedResponse<EmailTemplate>>(
        '/api/v1/notifications/templates',
        {
          query: {
            page: opts.page ?? 1,
            page_size: opts.pageSize ?? 100,
            locale: opts.locale,
            include_system: true
          },
          errorToast: false
        }
      )
      templates.value = response.data
      total.value = response.total
    } catch (e) {
      toast.add({
        title: t('common.error'),
        description: errorMessage(e, t('notifications.templatesPage.errors.fetchFailed')),
        color: 'error'
      })
    } finally {
      isLoading.value = false
    }
  }

  async function createTemplate(data: EmailTemplateCreate): Promise<EmailTemplate | null> {
    isSaving.value = true
    try {
      const response = await api.post<ApiResponse<EmailTemplate>>(
        '/api/v1/notifications/templates',
        data,
        { errorToast: false }
      )
      toast.add({ title: t('notifications.templatesPage.created'), color: 'success' })
      return response.data
    } catch (e) {
      toast.add({
        title: t('common.error'),
        description: errorMessage(e, t('notifications.templatesPage.errors.saveFailed')),
        color: 'error'
      })
      return null
    } finally {
      isSaving.value = false
    }
  }

  async function updateTemplate(id: string, data: EmailTemplateUpdate): Promise<EmailTemplate | null> {
    isSaving.value = true
    try {
      const response = await api.put<ApiResponse<EmailTemplate>>(
        `/api/v1/notifications/templates/${id}`,
        data,
        { errorToast: false }
      )
      toast.add({ title: t('notifications.templatesPage.saved'), color: 'success' })
      return response.data
    } catch (e) {
      toast.add({
        title: t('common.error'),
        description: errorMessage(e, t('notifications.templatesPage.errors.saveFailed')),
        color: 'error'
      })
      return null
    } finally {
      isSaving.value = false
    }
  }

  async function deleteTemplate(id: string): Promise<boolean> {
    try {
      await api.del(`/api/v1/notifications/templates/${id}`, { errorToast: false })
      toast.add({ title: t('notifications.templatesPage.deleted'), color: 'success' })
      return true
    } catch (e) {
      toast.add({
        title: t('common.error'),
        description: errorMessage(e, t('notifications.templatesPage.errors.deleteFailed')),
        color: 'error'
      })
      return false
    }
  }

  const isPreviewing = useState<boolean>('notifications:templates:previewing', () => false)
  const isTestSending = useState<boolean>('notifications:templates:testSending', () => false)

  async function previewTemplate(
    data: EmailTemplatePreviewRequest
  ): Promise<EmailTemplatePreviewResult | null> {
    isPreviewing.value = true
    try {
      const response = await api.post<ApiResponse<EmailTemplatePreviewResult>>(
        '/api/v1/notifications/templates/preview',
        data,
        { errorToast: false }
      )
      return response.data
    } catch (e) {
      toast.add({
        title: t('common.error'),
        description: errorMessage(e, t('notifications.templatesPage.errors.previewFailed')),
        color: 'error'
      })
      return null
    } finally {
      isPreviewing.value = false
    }
  }

  async function sendTestEmail(
    data: EmailTemplateTestSendRequest
  ): Promise<EmailTemplateTestSendResult | null> {
    isTestSending.value = true
    try {
      const response = await api.post<ApiResponse<EmailTemplateTestSendResult>>(
        '/api/v1/notifications/templates/test-send',
        data,
        { errorToast: false }
      )
      toast.add({ title: t('notifications.templatesPage.testSendSuccess'), color: 'success' })
      return response.data
    } catch (e) {
      if (errorStatus(e) === 429) {
        toast.add({ title: t('notifications.templatesPage.testSendRateLimited'), color: 'warning' })
        return null
      }
      toast.add({
        title: t('common.error'),
        description: errorMessage(e, t('notifications.templatesPage.errors.testSendFailed')),
        color: 'error'
      })
      return null
    } finally {
      isTestSending.value = false
    }
  }

  // ---- GitHub #155: duplicate / publish / archive / versions ------------
  const isDuplicating = useState<boolean>('notifications:templates:duplicating', () => false)
  const isPublishing = useState<boolean>('notifications:templates:publishing', () => false)
  const isArchiving = useState<boolean>('notifications:templates:archiving', () => false)

  async function duplicateTemplate(
    id: string,
    data: { new_template_key?: string, new_locale?: string }
  ): Promise<EmailTemplate | null> {
    isDuplicating.value = true
    try {
      const response = await api.post<ApiResponse<EmailTemplate>>(
        `/api/v1/notifications/templates/${id}/duplicate`,
        data,
        { errorToast: false }
      )
      toast.add({ title: t('notifications.templatesPage.duplicated'), color: 'success' })
      return response.data
    } catch (e) {
      toast.add({
        title: t('common.error'),
        description: errorMessage(e, t('notifications.templatesPage.errors.duplicateFailed')),
        color: 'error'
      })
      return null
    } finally {
      isDuplicating.value = false
    }
  }

  async function publishTemplate(id: string): Promise<EmailTemplate | null> {
    isPublishing.value = true
    try {
      const response = await api.post<ApiResponse<EmailTemplate>>(
        `/api/v1/notifications/templates/${id}/publish`,
        {},
        { errorToast: false }
      )
      toast.add({ title: t('notifications.templatesPage.published'), color: 'success' })
      return response.data
    } catch (e) {
      toast.add({
        title: t('common.error'),
        description: errorMessage(e, t('notifications.templatesPage.errors.publishFailed')),
        color: 'error'
      })
      return null
    } finally {
      isPublishing.value = false
    }
  }

  async function archiveTemplate(id: string, force = false): Promise<EmailTemplate | null> {
    isArchiving.value = true
    try {
      const response = await api.post<ApiResponse<EmailTemplate>>(
        `/api/v1/notifications/templates/${id}/archive`,
        { force },
        { errorToast: false }
      )
      toast.add({ title: t('notifications.templatesPage.archived'), color: 'success' })
      return response.data
    } catch (e) {
      toast.add({
        title: t('common.error'),
        description: errorMessage(e, t('notifications.templatesPage.errors.archiveFailed')),
        color: 'error'
      })
      return null
    } finally {
      isArchiving.value = false
    }
  }

  async function fetchVersions(id: string): Promise<EmailTemplateVersion[]> {
    try {
      const response = await api.get<ApiResponse<EmailTemplateVersion[]>>(
        `/api/v1/notifications/templates/${id}/versions`,
        { errorToast: false }
      )
      return response.data
    } catch (e) {
      toast.add({
        title: t('common.error'),
        description: errorMessage(e, t('notifications.templatesPage.errors.versionsFailed')),
        color: 'error'
      })
      return []
    }
  }

  async function restoreVersion(templateId: string, versionId: string): Promise<EmailTemplate | null> {
    try {
      const response = await api.post<ApiResponse<EmailTemplate>>(
        `/api/v1/notifications/templates/${templateId}/versions/${versionId}/restore`,
        {},
        { errorToast: false }
      )
      toast.add({ title: t('notifications.templatesPage.restored'), color: 'success' })
      return response.data
    } catch (e) {
      toast.add({
        title: t('common.error'),
        description: errorMessage(e, t('notifications.templatesPage.errors.restoreFailed')),
        color: 'error'
      })
      return null
    }
  }

  async function sendTemplateToPatient(
    templateId: string,
    data: { patient_id: string, context?: Record<string, unknown> }
  ): Promise<{ success: boolean, message: string, log_id: string | null } | null> {
    try {
      const response = await api.post<ApiResponse<{ success: boolean, message: string, log_id: string | null }>>(
        `/api/v1/notifications/templates/${templateId}/send-to-patient`,
        data,
        { errorToast: false }
      )
      return response.data
    } catch (e) {
      toast.add({
        title: t('common.error'),
        description: errorMessage(e, t('notifications.templatesPage.errors.sendFailed')),
        color: 'error'
      })
      return null
    }
  }

  return {
    templates: readonly(templates),
    total: readonly(total),
    isLoading: readonly(isLoading),
    isSaving: readonly(isSaving),
    isPreviewing: readonly(isPreviewing),
    isTestSending: readonly(isTestSending),
    isDuplicating: readonly(isDuplicating),
    isPublishing: readonly(isPublishing),
    isArchiving: readonly(isArchiving),
    fetchTemplates,
    createTemplate,
    updateTemplate,
    deleteTemplate,
    previewTemplate,
    sendTestEmail,
    duplicateTemplate,
    publishTemplate,
    archiveTemplate,
    fetchVersions,
    restoreVersion,
    sendTemplateToPatient
  }
}
