import type { ApiResponse } from '~/types'

/**
 * Phase 4 Batch 10, Model B (ADR 0048): organization-scoped context,
 * the sibling of ``useClinic.ts`` — a user may hold an
 * ``OrganizationMembership`` (and so belong here) with zero
 * ``ClinicMembership`` rows anywhere, so this composable is
 * deliberately independent of ``useClinic``/``useClinicState``.
 *
 * Most users have zero organization memberships in this release (no
 * onboarding flow grants one automatically beyond the migration's own
 * backfill for existing clinic admins) — callers should treat an empty
 * ``organizations`` list as the common case, not an error.
 */

export interface MyOrganization {
  organization_id: string
  organization_name: string
  role: 'org_admin' | 'org_reporting_viewer'
}

export function useOrganizationState() {
  return {
    currentOrganizationId: useState<string | null>('organization:current', () => null)
  }
}

export function useOrganization() {
  const api = useApi()

  const { currentOrganizationId } = useOrganizationState()
  const organizations = useState<MyOrganization[]>('organization:list', () => [])
  const isLoading = useState<boolean>('organization:loading', () => false)

  const hasMultipleOrganizations = computed(() => organizations.value.length > 1)
  const currentOrganization = computed(
    () => organizations.value.find(o => o.organization_id === currentOrganizationId.value) ?? null
  )

  async function fetchOrganizations(): Promise<void> {
    isLoading.value = true
    try {
      const response = await api.get<ApiResponse<MyOrganization[]>>('/api/v1/organizations/me', {
        errorToast: false
      })
      organizations.value = response.data
      if (!currentOrganizationId.value && response.data.length > 0) {
        currentOrganizationId.value = response.data[0]!.organization_id
      }
    } catch (e) {
      // Not having any organization membership is the common case, not
      // a failure worth a toast — every other authenticated page works
      // fine with zero organizations.
      console.error('Failed to fetch organizations:', e)
    } finally {
      isLoading.value = false
    }
  }

  /** Same hard-reload contract as ``useClinic``'s ``switchClinic`` — see
   * its own docstring for the full rationale (every organization-scoped
   * composable's fetched-on-mount state must not silently keep stale
   * data from the previous organization). */
  function switchOrganization(organizationId: string): void {
    currentOrganizationId.value = organizationId
    reloadNuxtApp({ force: true })
  }

  return {
    organizations: readonly(organizations),
    currentOrganizationId: readonly(currentOrganizationId),
    currentOrganization,
    hasMultipleOrganizations,
    isLoading: readonly(isLoading),
    fetchOrganizations,
    switchOrganization
  }
}
