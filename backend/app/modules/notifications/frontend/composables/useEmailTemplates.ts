/**
 * SUB-G — frontend wiring for the existing, backend-complete email
 * template CRUD endpoints (`/api/v1/notifications/templates`). Wraps
 * them 1:1, same shape as `useNotificationSettings.ts`.
 */

import { errorMessage } from '~~/app/utils/error'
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
  created_at: string | null
  updated_at: string | null
}

export interface EmailTemplateUpdate {
  subject?: string | null
  body_html?: string | null
  body_text?: string | null
  description?: string | null
  is_active?: boolean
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

  return {
    templates: readonly(templates),
    total: readonly(total),
    isLoading: readonly(isLoading),
    isSaving: readonly(isSaving),
    fetchTemplates,
    createTemplate,
    updateTemplate,
    deleteTemplate
  }
}
