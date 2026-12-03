import type { ApiResponse } from '~/types'
import { errorMessage, errorStatus } from '~/utils/error'

/**
 * Phase 4 Batch 10, Model B (ADR 0048): the frontend half of
 * ``/api/v1/organizations/members``. Wraps the 3 endpoints 1:1 — no
 * logic duplicated here. Deliberately narrow: only the two seeded
 * organization-system roles (``org_admin``/``org_reporting_viewer``),
 * no organization-custom-role CRUD this increment, matching the ADR's
 * own scoping note.
 */

export type OrgRoleName = 'org_admin' | 'org_reporting_viewer'

export interface OrganizationMember {
  membership_id: string
  user_id: string
  email: string
  full_name: string
  role: OrgRoleName
}

export function useOrganizationMembers() {
  const api = useApi()
  const toast = useToast()
  const { t } = useI18n()

  const members = ref<OrganizationMember[]>([])
  const isLoading = ref(false)
  // 403 here means "not an org_admin for the current organization" (or
  // no organization at all) — a normal, common state for most accounts,
  // not a bug worth an error toast. The page renders a plain notice
  // instead; see OrganizationMembersPage.vue.
  const accessDenied = ref(false)

  async function fetchMembers(): Promise<void> {
    isLoading.value = true
    accessDenied.value = false
    try {
      const response = await api.get<ApiResponse<OrganizationMember[]>>(
        '/api/v1/organizations/members',
        { errorToast: false }
      )
      members.value = response.data
    } catch (e) {
      if (errorStatus(e) === 403) {
        accessDenied.value = true
      } else {
        toast.add({
          title: t('common.error'),
          description: errorMessage(e, t('settings.organization.errors.fetchFailed')),
          color: 'error'
        })
      }
    } finally {
      isLoading.value = false
    }
  }

  async function addMember(data: { email: string, role: OrgRoleName }): Promise<OrganizationMember | null> {
    try {
      const response = await api.post<ApiResponse<OrganizationMember>>(
        '/api/v1/organizations/members',
        data,
        { errorToast: false }
      )
      members.value = [...members.value, response.data]
      toast.add({ title: t('common.success'), description: t('settings.organization.added'), color: 'success' })
      return response.data
    } catch (e) {
      toast.add({
        title: t('common.error'),
        description: errorMessage(e, t('settings.organization.errors.addFailed')),
        color: 'error'
      })
      return null
    }
  }

  async function updateMemberRole(membershipId: string, role: OrgRoleName): Promise<boolean> {
    try {
      const response = await api.put<ApiResponse<OrganizationMember>>(
        `/api/v1/organizations/members/${membershipId}`,
        { role },
        { errorToast: false }
      )
      members.value = members.value.map(m => (m.membership_id === membershipId ? response.data : m))
      toast.add({ title: t('common.success'), description: t('settings.organization.saved'), color: 'success' })
      return true
    } catch (e) {
      toast.add({
        title: t('common.error'),
        description: errorMessage(e, t('settings.organization.errors.saveFailed')),
        color: 'error'
      })
      return false
    }
  }

  async function removeMember(membershipId: string): Promise<boolean> {
    try {
      await api.del(`/api/v1/organizations/members/${membershipId}`, { errorToast: false })
      members.value = members.value.filter(m => m.membership_id !== membershipId)
      toast.add({ title: t('common.success'), description: t('settings.organization.removed'), color: 'success' })
      return true
    } catch (e) {
      toast.add({
        title: t('common.error'),
        description: errorMessage(e, t('settings.organization.errors.removeFailed')),
        color: 'error'
      })
      return false
    }
  }

  return {
    members: readonly(members),
    isLoading: readonly(isLoading),
    accessDenied: readonly(accessDenied),
    fetchMembers,
    addMember,
    updateMemberRole,
    removeMember
  }
}
