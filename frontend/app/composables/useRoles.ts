import type { ApiResponse } from '~/types'
import { errorMessage } from '~/utils/error'

/**
 * B19 (Phase 1 reconciliation, Phase 6): custom-role management, the
 * frontend half of an already-complete, already-tested backend API
 * (`/api/v1/roles`, 24/24 tests passing before this composable ever
 * existed). Wraps the five endpoints 1:1 — no logic duplicated here.
 */

export interface Role {
  id: string
  clinic_id: string | null
  name: string
  is_system: boolean
  description: string | null
  department_id: string | null
  permissions: string[]
  effective_permissions: string[]
}

export interface PermissionCode {
  module: string
  code: string
}

export interface RoleOverrides {
  granted: string[]
  revoked: string[]
}

export function useRoles() {
  const api = useApi()
  const toast = useToast()
  const { t } = useI18n()

  const roles = ref<Role[]>([])
  const catalog = ref<PermissionCode[]>([])
  const isLoading = ref(false)

  /** Catalog grouped by owning module, for a grouped permission picker. */
  const catalogByModule = computed(() => {
    const groups = new Map<string, string[]>()
    for (const p of catalog.value) {
      const list = groups.get(p.module) ?? []
      list.push(p.code)
      groups.set(p.module, list)
    }
    return [...groups.entries()]
      .map(([module, codes]) => ({ module, codes: codes.sort() }))
      .sort((a, b) => a.module.localeCompare(b.module))
  })

  async function fetchRoles(): Promise<void> {
    isLoading.value = true
    try {
      const response = await api.get<ApiResponse<Role[]>>('/api/v1/roles', { errorToast: false })
      roles.value = response.data
    } catch (e) {
      toast.add({
        title: t('common.error'),
        description: errorMessage(e, t('settings.roles.errors.fetchFailed')),
        color: 'error'
      })
    } finally {
      isLoading.value = false
    }
  }

  async function fetchCatalog(): Promise<void> {
    try {
      const response = await api.get<ApiResponse<PermissionCode[]>>('/api/v1/roles/catalog', {
        errorToast: false
      })
      catalog.value = response.data
    } catch (e) {
      toast.add({
        title: t('common.error'),
        description: errorMessage(e, t('settings.roles.errors.fetchFailed')),
        color: 'error'
      })
    }
  }

  async function createRole(data: {
    name: string
    description?: string
    permissions: string[]
    department_id?: string | null
  }): Promise<Role | null> {
    try {
      const response = await api.post<ApiResponse<Role>>('/api/v1/roles', data, {
        errorToast: false
      })
      roles.value = [...roles.value, response.data]
      toast.add({ title: t('common.success'), description: t('settings.roles.created'), color: 'success' })
      return response.data
    } catch (e) {
      toast.add({
        title: t('common.error'),
        description: errorMessage(e, t('settings.roles.errors.saveFailed')),
        color: 'error'
      })
      return null
    }
  }

  async function updateRole(
    roleId: string,
    data: { name?: string, description?: string, permissions?: string[], department_id?: string | null }
  ): Promise<Role | null> {
    try {
      const response = await api.put<ApiResponse<Role>>(`/api/v1/roles/${roleId}`, data, {
        errorToast: false
      })
      roles.value = roles.value.map(r => (r.id === roleId ? response.data : r))
      toast.add({ title: t('common.success'), description: t('settings.roles.saved'), color: 'success' })
      return response.data
    } catch (e) {
      toast.add({
        title: t('common.error'),
        description: errorMessage(e, t('settings.roles.errors.saveFailed')),
        color: 'error'
      })
      return null
    }
  }

  async function deleteRole(roleId: string): Promise<boolean> {
    try {
      await api.del(`/api/v1/roles/${roleId}`, { errorToast: false })
      roles.value = roles.value.filter(r => r.id !== roleId)
      toast.add({ title: t('common.success'), description: t('settings.roles.deleted'), color: 'success' })
      return true
    } catch (e) {
      toast.add({
        title: t('common.error'),
        description: errorMessage(e, t('settings.roles.errors.deleteFailed')),
        color: 'error'
      })
      return false
    }
  }

  async function setRoleOverrides(roleId: string, overrides: RoleOverrides): Promise<boolean> {
    try {
      await api.put(`/api/v1/roles/${roleId}/overrides`, overrides, { errorToast: false })
      await fetchRoles()
      toast.add({ title: t('common.success'), description: t('settings.roles.saved'), color: 'success' })
      return true
    } catch (e) {
      toast.add({
        title: t('common.error'),
        description: errorMessage(e, t('settings.roles.errors.saveFailed')),
        color: 'error'
      })
      return false
    }
  }

  return {
    roles: readonly(roles),
    catalog: readonly(catalog),
    catalogByModule,
    isLoading: readonly(isLoading),
    fetchRoles,
    fetchCatalog,
    createRole,
    updateRole,
    deleteRole,
    setRoleOverrides
  }
}
