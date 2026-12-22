/**
 * Composable for treatment bundle management (GitHub #50, DF-49 · B10).
 *
 * A bundle stores only `bundle_price` -- never a discount. The server
 * validates it against the live sum of members' current prices on every
 * create/update, so a catalog price change is immediately visible here.
 */
import type {
  ApiResponse,
  TreatmentBundle,
  TreatmentBundleCreate,
  TreatmentBundleUpdate
} from '~~/app/types'
import { errorMessage } from '~~/app/utils/error'

export function useCatalogBundles() {
  const api = useApi()
  const { t, locale } = useI18n()
  const toast = useToast()

  const bundles = useState<TreatmentBundle[]>('catalogBundles:list', () => [])
  const isLoading = useState<boolean>('catalogBundles:loading', () => false)

  const activeBundles = computed(() => bundles.value.filter(b => b.is_active))

  function getBundleName(bundle: TreatmentBundle | undefined): string {
    if (!bundle) return ''
    return bundle.names[locale.value] || bundle.names.en || Object.values(bundle.names)[0] || ''
  }

  /** Live sum of this bundle's members at their *current* catalog price. */
  function membersSubtotal(bundle: TreatmentBundle): number {
    return bundle.members.reduce(
      (acc, m) => acc + (Number(m.catalog_item.default_price) || 0) * m.quantity,
      0
    )
  }

  function impliedSavings(bundle: TreatmentBundle): number {
    return Math.max(0, membersSubtotal(bundle) - Number(bundle.bundle_price))
  }

  async function fetchBundles(includeInactive = false): Promise<void> {
    isLoading.value = true
    try {
      const params = includeInactive ? '?include_inactive=true' : ''
      const response = await api.get<ApiResponse<TreatmentBundle[]>>(
        `/api/v1/catalog/bundles${params}`,
        { errorToast: false }
      )
      bundles.value = response.data
    } catch (e) {
      toast.add({
        title: t('common.error'),
        description: errorMessage(e, t('catalogBundles.loadError')),
        color: 'error'
      })
    } finally {
      isLoading.value = false
    }
  }

  async function createBundle(data: TreatmentBundleCreate): Promise<TreatmentBundle | null> {
    try {
      const response = await api.post<ApiResponse<TreatmentBundle>>(
        '/api/v1/catalog/bundles',
        data,
        { errorToast: false }
      )
      bundles.value.push(response.data)
      toast.add({
        title: t('common.success'),
        description: t('catalogBundles.created'),
        color: 'success'
      })
      return response.data
    } catch (e: unknown) {
      const fetchError = e as { statusCode?: number }
      toast.add({
        title: t('common.error'),
        description: fetchError.statusCode === 422
          ? errorMessage(e, t('catalogBundles.priceExceedsMembers'))
          : errorMessage(e, t('catalogBundles.createError')),
        color: 'error'
      })
      return null
    }
  }

  async function updateBundle(id: string, data: TreatmentBundleUpdate): Promise<TreatmentBundle | null> {
    try {
      const response = await api.put<ApiResponse<TreatmentBundle>>(
        `/api/v1/catalog/bundles/${id}`,
        data,
        { errorToast: false }
      )
      const index = bundles.value.findIndex(b => b.id === id)
      if (index !== -1) bundles.value[index] = response.data
      toast.add({
        title: t('common.success'),
        description: t('catalogBundles.updated'),
        color: 'success'
      })
      return response.data
    } catch (e: unknown) {
      const fetchError = e as { statusCode?: number }
      toast.add({
        title: t('common.error'),
        description: fetchError.statusCode === 422
          ? errorMessage(e, t('catalogBundles.priceExceedsMembers'))
          : errorMessage(e, t('catalogBundles.updateError')),
        color: 'error'
      })
      return null
    }
  }

  async function deleteBundle(id: string): Promise<boolean> {
    try {
      await api.del(`/api/v1/catalog/bundles/${id}`, { errorToast: false })
      bundles.value = bundles.value.filter(b => b.id !== id)
      toast.add({
        title: t('common.success'),
        description: t('catalogBundles.deleted'),
        color: 'success'
      })
      return true
    } catch (e: unknown) {
      const fetchError = e as { statusCode?: number }
      toast.add({
        title: t('common.error'),
        description: fetchError.statusCode === 409
          ? errorMessage(e, t('catalogBundles.deleteConflict'))
          : errorMessage(e, t('catalogBundles.deleteError')),
        color: 'error'
      })
      return false
    }
  }

  return {
    bundles,
    isLoading,
    activeBundles,
    getBundleName,
    membersSubtotal,
    impliedSavings,
    fetchBundles,
    createBundle,
    updateBundle,
    deleteBundle
  }
}
