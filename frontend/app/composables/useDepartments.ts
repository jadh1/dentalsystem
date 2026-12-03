import type { ApiResponse } from '~/types'
import { errorMessage } from '~/utils/error'

/**
 * Phase 4 Batch 4 (frontend): department management, the UI half of an
 * already-complete, already-tested backend API (`/api/v1/departments`,
 * 7/7 tests passing before this composable ever existed). Wraps the
 * three CRUD endpoints 1:1 — no logic duplicated here. Staff assignment
 * itself rides `useUsers().updateUser`'s `department_id` field, not a
 * method here (see `UsersPage.vue`).
 */

export interface Department {
  id: string
  clinic_id: string
  name: string
  member_count: number
}

export function useDepartments() {
  const api = useApi()
  const toast = useToast()
  const { t } = useI18n()

  const departments = ref<Department[]>([])
  const isLoading = ref(false)

  async function fetchDepartments(): Promise<void> {
    isLoading.value = true
    try {
      const response = await api.get<ApiResponse<Department[]>>('/api/v1/departments', { errorToast: false })
      departments.value = response.data
    } catch (e) {
      toast.add({
        title: t('common.error'),
        description: errorMessage(e, t('settings.departments.errors.fetchFailed')),
        color: 'error'
      })
    } finally {
      isLoading.value = false
    }
  }

  async function createDepartment(data: { name: string }): Promise<Department | null> {
    try {
      const response = await api.post<ApiResponse<Department>>('/api/v1/departments', data, {
        errorToast: false
      })
      departments.value = [...departments.value, response.data]
      toast.add({ title: t('common.success'), description: t('settings.departments.created'), color: 'success' })
      return response.data
    } catch (e) {
      toast.add({
        title: t('common.error'),
        description: errorMessage(e, t('settings.departments.errors.saveFailed')),
        color: 'error'
      })
      return null
    }
  }

  async function updateDepartment(departmentId: string, data: { name: string }): Promise<Department | null> {
    try {
      const response = await api.put<ApiResponse<Department>>(`/api/v1/departments/${departmentId}`, data, {
        errorToast: false
      })
      departments.value = departments.value.map(d => (d.id === departmentId ? response.data : d))
      toast.add({ title: t('common.success'), description: t('settings.departments.saved'), color: 'success' })
      return response.data
    } catch (e) {
      toast.add({
        title: t('common.error'),
        description: errorMessage(e, t('settings.departments.errors.saveFailed')),
        color: 'error'
      })
      return null
    }
  }

  async function deleteDepartment(departmentId: string): Promise<boolean> {
    try {
      await api.del(`/api/v1/departments/${departmentId}`, { errorToast: false })
      departments.value = departments.value.filter(d => d.id !== departmentId)
      toast.add({ title: t('common.success'), description: t('settings.departments.deleted'), color: 'success' })
      return true
    } catch (e) {
      toast.add({
        title: t('common.error'),
        description: errorMessage(e, t('settings.departments.errors.deleteFailed')),
        color: 'error'
      })
      return false
    }
  }

  return {
    departments: readonly(departments),
    isLoading: readonly(isLoading),
    fetchDepartments,
    createDepartment,
    updateDepartment,
    deleteDepartment
  }
}
