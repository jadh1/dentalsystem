import type { SystemRole, User, UserCreate, UserRole, UserUpdate, PaginatedResponse, ApiResponse } from '~/types'
import { errorMessage } from '~/utils/error'

export interface ClinicUser {
  id: string
  email: string
  first_name: string
  last_name: string
  is_active: boolean
  role: UserRole
  is_professional: boolean
  created_at: string
  department_id: string | null
}

// The 5 built-in roles, unchanged by RBAC_FROM_DB activation (Phase 4
// Batch 8) — custom roles are additive, never a replacement. Exported so
// callers (e.g. UsersPage.vue's label/colour lookups) can tell a system
// role from a clinic-authored custom one without duplicating this list.
export const SYSTEM_ROLES: readonly SystemRole[] = [
  'admin',
  'dentist',
  'hygienist',
  'assistant',
  'receptionist'
]

export interface RoleOption {
  value: UserRole
  label: string
  // GitHub #144 (DF-143): null = clinic-wide, a uuid = department-scoped
  // (ADR 0046). System roles are never department-scoped (DB CHECK).
  // Carried through so consumers can disable/flag scoped roles instead
  // of discovering the mismatch only after a 422 from the backend.
  department_id: string | null
}

function _systemRoleOptions(): RoleOption[] {
  return SYSTEM_ROLES.map(value => ({ value, label: value, department_id: null }))
}

export function useUsers() {
  const api = useApi()
  const toast = useToast()
  const { t } = useI18n()

  const users = ref<ClinicUser[]>([])
  const isLoading = ref(false)
  const error = ref<string | null>(null)

  // Available roles for user creation/assignment: the 5 system roles
  // plus this clinic's own custom roles (RBAC_FROM_DB, Phase 4 Batch 8
  // — `_role_is_valid_for_clinic` on the backend accepts a custom role
  // name once the flag is on; before that, assigning one here would
  // 422 at the API boundary, same as today). Starts system-only and
  // widens once `fetchAvailableRoles` resolves, so the picker is never
  // empty while that request is in flight.
  // Note: Labels are role codes - use t(`settings.roles.${role}`) in templates for translation
  const availableRoles = ref<RoleOption[]>(_systemRoleOptions())
  // GitHub #144: a failed custom-role fetch used to only log to the
  // console — the admin saw a silently-incomplete picker (system roles
  // only) with no indication anything went wrong or any way to retry.
  const rolesFetchError = ref<string | null>(null)

  async function fetchAvailableRoles(): Promise<void> {
    try {
      const response = await api.get<ApiResponse<{ name: string, is_system: boolean, department_id: string | null }[]>>(
        '/api/v1/roles',
        { errorToast: false }
      )
      const customRoles = response.data
        .filter(r => !r.is_system)
        .map(r => ({ value: r.name as UserRole, label: r.name, department_id: r.department_id }))
      availableRoles.value = [..._systemRoleOptions(), ...customRoles]
      rolesFetchError.value = null
    } catch (e) {
      // Custom-role listing is additive — a failed fetch must never
      // block basic user management, so the 5 system roles already
      // set above stay as a safe, fully-functional fallback. The error
      // is still surfaced (not just logged) so the admin can retry.
      rolesFetchError.value = t('settings.errors.loadRoles')
      console.error('Failed to fetch available roles:', e)
    }
  }

  async function fetchUsers(): Promise<void> {
    isLoading.value = true
    error.value = null

    try {
      // The backend returns users with their clinic membership info in paginated format
      const response = await api.get<PaginatedResponse<ClinicUser>>('/api/v1/auth/users')
      users.value = response.data
    } catch (e) {
      error.value = t('settings.errors.loadUsers')
      console.error('Failed to fetch users:', e)
    } finally {
      isLoading.value = false
    }
  }

  async function createUser(data: UserCreate): Promise<User | null> {
    isLoading.value = true
    error.value = null

    try {
      // The catch below toasts a status-specific message itself.
      const response = await api.post<ApiResponse<User>>('/api/v1/auth/users', data, { errorToast: false })
      toast.add({
        title: t('common.success'),
        description: t('settings.messages.userCreated'),
        color: 'success'
      })
      // Refresh the user list
      await fetchUsers()
      return response.data
    } catch (e: unknown) {
      const fetchError = e as { statusCode?: number, data?: { message?: string, detail?: string } }
      if (fetchError.statusCode === 409) {
        error.value = t('settings.errors.emailExists')
        toast.add({
          title: t('common.error'),
          description: t('settings.errors.emailExists'),
          color: 'error'
        })
      } else if (fetchError.statusCode === 422) {
        error.value = errorMessage(e, t('settings.errors.invalidData'))
        toast.add({
          title: t('common.error'),
          description: error.value,
          color: 'error'
        })
      } else {
        error.value = t('settings.errors.createUser')
        toast.add({
          title: t('common.error'),
          description: t('settings.errors.createUser'),
          color: 'error'
        })
      }
      console.error('Failed to create user:', e)
      return null
    } finally {
      isLoading.value = false
    }
  }

  async function updateUser(userId: string, data: UserUpdate): Promise<ClinicUser | null> {
    isLoading.value = true
    error.value = null

    try {
      const response = await api.put<ApiResponse<ClinicUser>>(`/api/v1/auth/users/${userId}`, data, { errorToast: false })
      toast.add({
        title: t('common.success'),
        description: t('settings.messages.userUpdated'),
        color: 'success'
      })
      // Refresh the user list
      await fetchUsers()
      return response.data
    } catch (e: unknown) {
      const fetchError = e as { statusCode?: number, data?: { message?: string, detail?: string } }
      if (fetchError.statusCode === 409) {
        error.value = t('settings.errors.emailExists')
        toast.add({
          title: t('common.error'),
          description: t('settings.errors.emailExists'),
          color: 'error'
        })
      } else if (fetchError.statusCode === 400) {
        error.value = errorMessage(e, t('settings.errors.operationNotAllowed'))
        toast.add({
          title: t('common.error'),
          description: error.value,
          color: 'error'
        })
      } else if (fetchError.statusCode === 404) {
        error.value = t('settings.errors.userNotFound')
        toast.add({
          title: t('common.error'),
          description: t('settings.errors.userNotFound'),
          color: 'error'
        })
      } else {
        error.value = t('settings.errors.updateUser')
        toast.add({
          title: t('common.error'),
          description: t('settings.errors.updateUser'),
          color: 'error'
        })
      }
      console.error('Failed to update user:', e)
      return null
    } finally {
      isLoading.value = false
    }
  }

  async function deleteUser(userId: string): Promise<boolean> {
    isLoading.value = true
    error.value = null

    try {
      await api.del(`/api/v1/auth/users/${userId}`, { errorToast: false })
      toast.add({
        title: t('common.success'),
        description: t('settings.messages.userDeleted'),
        color: 'success'
      })
      // Refresh the user list
      await fetchUsers()
      return true
    } catch (e: unknown) {
      const fetchError = e as { statusCode?: number, data?: { message?: string, detail?: string } }
      if (fetchError.statusCode === 400) {
        error.value = errorMessage(e, t('settings.errors.operationNotAllowed'))
        toast.add({
          title: t('common.error'),
          description: error.value,
          color: 'error'
        })
      } else if (fetchError.statusCode === 404) {
        error.value = t('settings.errors.userNotFound')
        toast.add({
          title: t('common.error'),
          description: t('settings.errors.userNotFound'),
          color: 'error'
        })
      } else {
        error.value = t('settings.errors.deleteUser')
        toast.add({
          title: t('common.error'),
          description: t('settings.errors.deleteUser'),
          color: 'error'
        })
      }
      console.error('Failed to delete user:', e)
      return false
    } finally {
      isLoading.value = false
    }
  }

  /** Mint a one-time set-password link for a member (new account or admin reset). */
  async function createInviteLink(userId: string): Promise<{ url: string, expiresAt: string } | null> {
    try {
      const response = await api.post<ApiResponse<{ token: string, expires_at: string }>>(
        `/api/v1/auth/users/${userId}/invite-link`,
        null,
        { errorToast: false }
      )
      const url = `${window.location.origin}/set-password?token=${encodeURIComponent(response.data.token)}`
      return { url, expiresAt: response.data.expires_at }
    } catch (e) {
      toast.add({
        title: t('common.error'),
        description: t('settings.errors.inviteLink'),
        color: 'error'
      })
      console.error('Failed to create invite link:', e)
      return null
    }
  }

  return {
    users: readonly(users),
    isLoading: readonly(isLoading),
    error: readonly(error),
    availableRoles: readonly(availableRoles),
    rolesFetchError: readonly(rolesFetchError),
    fetchUsers,
    fetchAvailableRoles,
    createUser,
    createInviteLink,
    updateUser,
    deleteUser
  }
}
