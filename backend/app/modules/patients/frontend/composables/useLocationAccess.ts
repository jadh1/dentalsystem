import type { ApiResponse } from '~~/app/types'

/**
 * Cross-location access grants (Phase 4 Batch 3): a thin client over
 * ``POST/DELETE/GET /api/v1/patients/{id}/location-access`` and the
 * clinic-name picker behind it, ``GET /api/v1/auth/clinics/search``.
 * All authorization/validation lives server-side
 * (``PatientLocationAccessService``) — this composable has no logic of
 * its own beyond shaping requests and surfacing errors as toasts.
 */

export type LocationAccessScope = 'treatment' | 'read_only'

export interface LocationAccessGrant {
  id: string
  patient_id: string
  clinic_id: string
  clinic_name: string
  scope: LocationAccessScope
  granted_by_user_id: string
  granted_at: string
  revoked_by_user_id: string | null
  revoked_at: string | null
}

export interface ClinicSearchResult {
  id: string
  name: string
}

export function useLocationAccess() {
  const api = useApi()
  const { t } = useI18n()
  const toast = useToast()

  const grants = ref<LocationAccessGrant[]>([])
  const isLoading = ref(false)

  async function fetchGrants(patientId: string, includeRevoked = false): Promise<void> {
    isLoading.value = true
    try {
      const response = await api.get<ApiResponse<LocationAccessGrant[]>>(
        `/api/v1/patients/${patientId}/location-access`,
        { query: { include_revoked: includeRevoked }, errorToast: false }
      )
      grants.value = response.data
    } catch (e) {
      console.error('Failed to fetch location-access grants:', e)
      toast.add({ title: t('common.error'), description: t('patients.sharedLocations.errors.fetchFailed'), color: 'error' })
    } finally {
      isLoading.value = false
    }
  }

  async function searchClinics(query: string): Promise<ClinicSearchResult[]> {
    if (query.trim().length < 2) return []
    try {
      const response = await api.get<ApiResponse<ClinicSearchResult[]>>(
        '/api/v1/auth/clinics/search',
        { query: { q: query }, errorToast: false }
      )
      return response.data
    } catch (e) {
      console.error('Clinic search failed:', e)
      return []
    }
  }

  async function grant(
    patientId: string,
    clinicId: string,
    scope: LocationAccessScope
  ): Promise<boolean> {
    try {
      await api.post(`/api/v1/patients/${patientId}/location-access`, { clinic_id: clinicId, scope }, { errorToast: false })
      toast.add({ title: t('common.success'), description: t('patients.sharedLocations.granted'), color: 'success' })
      await fetchGrants(patientId)
      return true
    } catch (e: unknown) {
      const fetchError = e as { statusCode?: number }
      const description = fetchError.statusCode === 409
        ? t('patients.sharedLocations.errors.alreadyGranted')
        : t('patients.sharedLocations.errors.grantFailed')
      toast.add({ title: t('common.error'), description, color: 'error' })
      console.error('Failed to grant location access:', e)
      return false
    }
  }

  async function revoke(patientId: string, clinicId: string): Promise<boolean> {
    try {
      await api.del(`/api/v1/patients/${patientId}/location-access/${clinicId}`, { errorToast: false })
      toast.add({ title: t('common.success'), description: t('patients.sharedLocations.revoked'), color: 'success' })
      await fetchGrants(patientId)
      return true
    } catch (e) {
      toast.add({ title: t('common.error'), description: t('patients.sharedLocations.errors.revokeFailed'), color: 'error' })
      console.error('Failed to revoke location access:', e)
      return false
    }
  }

  return {
    grants: readonly(grants),
    isLoading: readonly(isLoading),
    fetchGrants,
    searchClinics,
    grant,
    revoke
  }
}
