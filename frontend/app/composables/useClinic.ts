import type { Cabinet, CabinetCreate, CabinetUpdate, Clinic, ClinicMembership, ClinicUpdate, ApiResponse } from '~/types'

/**
 * Context-free access to the clinic state (only ``useState``). Use from
 * code that may run outside a component setup — e.g. getting-started
 * rule predicates evaluated inside computeds/watchers — where
 * ``useClinic()`` (``useI18n``, ``useToast``) would throw.
 */
export function useClinicState() {
  return {
    currentClinic: useState<Clinic | null>('clinic:current', () => null)
  }
}

export function useClinic() {
  const api = useApi()
  const auth = useAuth()
  const toast = useToast()
  const { t } = useI18n()

  // State
  const { currentClinic } = useClinicState()
  const membership = useState<ClinicMembership | null>('clinic:membership', () => null)
  const isLoading = useState<boolean>('clinic:loading', () => false)

  // Computed
  const clinicName = computed(() => currentClinic.value?.name || '')
  const cabinets = computed(() => currentClinic.value?.cabinets || [])
  const slotDuration = computed(() => currentClinic.value?.settings?.slot_duration_min || 15)
  // Clinic-wide default from the billing settings registry (#755); the
  // registry default is 30 when unset. ?? not ||: 0 is a valid term
  // (paid up front).
  const defaultPaymentTermDays = computed(
    () => currentClinic.value?.settings?.billing?.default_payment_term_days ?? 30
  )

  // Phase 4 Batch 5: every clinic the user is a member of, not just the
  // active one — /auth/clinics only ever returns ctx.clinic (singular,
  // despite its plural name: it depends on get_clinic_context, which
  // already resolved to exactly one clinic before this endpoint's own
  // body runs). useAuth's `clinics` (from /me, which is NOT gated
  // through get_clinic_context) is the real multi-membership list.
  const clinics = computed(() => [...auth.clinics.value])
  const hasMultipleClinics = computed(() => clinics.value.length > 1)

  // Persisted across reloads so a switch survives a refresh — a plain
  // cookie (not localStorage) so SSR's first render can read it too,
  // same mechanism the session cookies already use.
  const _lastClinicIdCookie = useCookie<string | null>('dp_last_clinic_id', {
    sameSite: 'lax',
    maxAge: 60 * 60 * 24 * 365
  })

  // Actions

  /** Resolve `response.data` into local state without reloading. The
   * ONLY caller is `fetchClinic()`'s own first-load resolution, below
   * — there is no prior tenant-scoped state to invalidate on a fresh
   * page load, so reloading here would loop forever
   * (`reloadNuxtApp` → remount → `fetchClinic` → `reloadNuxtApp` → …).
   * Deliberately not exported: every OTHER caller must go through the
   * public `switchClinic()`, which cannot skip the reload — see its
   * own docstring for why that must be an enforced invariant, not an
   * opt-in. */
  async function _resolveInitialClinic(clinicId: string): Promise<boolean> {
    try {
      const response = await api.get<ApiResponse<Clinic>>(`/api/v1/auth/clinics/${clinicId}`, {
        query: { clinic_id: clinicId },
        errorToast: false
      })
      currentClinic.value = response.data
      _lastClinicIdCookie.value = clinicId
      return true
    } catch (error) {
      console.error('Failed to resolve clinic:', error)
      return false
    }
  }

  async function fetchClinic(): Promise<void> {
    if (!auth.isAuthenticated.value) {
      return
    }

    isLoading.value = true
    try {
      const preferred
        = _lastClinicIdCookie.value
          && clinics.value.some(c => c.id === _lastClinicIdCookie.value)
          ? _lastClinicIdCookie.value
          : clinics.value[0]?.id
      if (preferred) {
        await _resolveInitialClinic(preferred)
      }
    } catch (error) {
      console.error('Failed to fetch clinic:', error)
    } finally {
      isLoading.value = false
    }
  }

  /** Switch the active clinic context — the ONLY entry point any
   * runtime caller (the layout's `USelectMenu`, or any future one) may
   * use to change clinics after the app has already loaded. Every
   * subsequent API call (`useApi`'s automatic `clinic_id` query param)
   * targets this clinic until switched again — the K-3 fix: there used
   * to be no way to operate on anything but the user's first
   * membership at all.
   *
   * The hard reload below is unconditional, not an opt-in flag, on
   * purpose: an optional `{ reload: true }` parameter is exactly the
   * shape a future call site could silently omit, quietly
   * reintroducing the stale-tenant-state bug this function exists to
   * close. Making the public function *always* reload, with no
   * parameter that could disable it, is what makes this an enforced
   * runtime invariant rather than a convention someone has to
   * remember. First-load resolution is deliberately a *separate*,
   * non-exported function (`_resolveInitialClinic` above) for exactly
   * this reason — it is structurally impossible to reach this
   * function's reload from a first load, and structurally impossible
   * to reach a real switch without one.
   *
   * Why a hard reload at all, closing every edge case the mandate
   * named at once: every clinic-scoped composable in the app
   * (`useUsers`, `useRoles`, patients, appointments, billing,
   * documents, treatment plans, departments, notifications,
   * dashboard/report caches, …) keeps its own fetched-on-mount
   * `ref`/`useState`, and none of them watch `currentClinic` to
   * invalidate themselves — patching each one individually is both
   * infeasible to keep correct as the app grows and, more importantly,
   * insufficient on its own: a response already in flight when the
   * user switches can still resolve *after* the switch and write
   * clinic A's data into state now presented as clinic B's, which a
   * per-composable "watch and refetch" pattern does not prevent (the
   * stale write still lands, just followed by a correct one). A hard
   * reload closes this and every other item at once: request
   * cancellation (the JS context holding the in-flight fetch is
   * destroyed, not merely told to stop), delayed responses (nothing
   * survives to apply them), concurrent/rapid switching (`force: true`
   * below — `reloadNuxtApp`'s own 10s same-path dedup would otherwise
   * silently swallow a second rapid switch), browser back/forward and
   * multi-tab (each tab/history entry independently reloads and
   * re-resolves its own membership state fresh — there is no
   * cross-tab shared JS state to desync in the first place), and
   * revoked-membership recovery (a fresh `/me` on the reloaded page
   * re-resolves real, current membership state from scratch). Backend
   * authorization is independently enforced regardless of any of this
   * — `get_clinic_context` re-checks membership fresh on every single
   * request, so even if this frontend mechanism were somehow bypassed,
   * no request can actually read or write against a clinic the caller
   * isn't currently a member of; this reload is a tenant-isolation UX
   * correctness fix (what the user sees matches what they're allowed
   * to see), not the authorization boundary itself. */
  async function switchClinic(clinicId: string): Promise<boolean> {
    try {
      const response = await api.get<ApiResponse<Clinic>>(`/api/v1/auth/clinics/${clinicId}`, {
        // Explicit override: the auto-injected clinic_id (useApi.ts)
        // would otherwise still be the OLD currentClinic's id for this
        // one call, since currentClinic hasn't moved yet — this is
        // the actual target, naming itself in both the path and the
        // query the backend dependency reads.
        query: { clinic_id: clinicId },
        errorToast: false
      })
      currentClinic.value = response.data
      _lastClinicIdCookie.value = clinicId
      // useCookie's browser-side write happens via a watcher, flushed on
      // Vue's next microtask — not synchronously on assignment above.
      // Without this await, `reloadNuxtApp`'s own navigation can fire
      // before that flush lands, so the reloaded page's very first
      // request still carries the *old* cookie value and fetchClinic()
      // resolves back to the clinic the user just switched away from.
      await nextTick()
      reloadNuxtApp({ force: true })
      return true
    } catch (error) {
      console.error('Failed to switch clinic:', error)
      toast.add({
        title: t('common.error'),
        description: t('settings.clinicSwitchError'),
        color: 'error'
      })
      return false
    }
  }

  async function updateClinic(data: ClinicUpdate): Promise<Clinic | null> {
    try {
      // The catch below toasts the failure itself.
      const response = await api.put<ApiResponse<Clinic>>('/api/v1/auth/clinics', data, { errorToast: false })
      currentClinic.value = response.data
      toast.add({
        title: t('common.success'),
        description: t('settings.clinicUpdated'),
        color: 'success'
      })
      return response.data
    } catch (e: unknown) {
      toast.add({
        title: t('common.error'),
        description: t('settings.clinicUpdateError'),
        color: 'error'
      })
      console.error('Failed to update clinic:', e)
      return null
    }
  }

  // Merge a partial settings object into the local Clinic state (after a
  // settings PATCH) without re-fetching the whole clinic payload.
  function patchSettings(partial: Partial<Clinic['settings']>): void {
    const clinic = currentClinic.value
    if (!clinic) return
    currentClinic.value = { ...clinic, settings: { ...(clinic.settings ?? {}), ...partial } }
  }

  // Mutate the cabinets array on the local Clinic state without re-fetching
  // the entire clinic payload.
  function patchCabinets(mutate: (list: Cabinet[]) => Cabinet[]): Cabinet[] | null {
    const clinic = currentClinic.value
    if (!clinic) return null
    const snapshot = clinic.cabinets ?? []
    currentClinic.value = { ...clinic, cabinets: mutate(snapshot.slice()) }
    return snapshot
  }

  async function createCabinet(data: CabinetCreate): Promise<Cabinet | null> {
    try {
      const response = await api.post<ApiResponse<Cabinet>>('/api/v1/agenda/cabinets', data, { errorToast: false })
      patchCabinets(list => [...list, response.data])
      toast.add({
        title: t('common.success'),
        description: t('cabinet.toast.created'),
        color: 'success'
      })
      return response.data
    } catch (e: unknown) {
      const fetchError = e as { statusCode?: number }
      const description = fetchError.statusCode === 409
        ? t('cabinet.toast.duplicateName')
        : t('cabinet.toast.createFailed')
      toast.add({ title: t('common.error'), description, color: 'error' })
      console.error('Failed to create cabinet:', e)
      return null
    }
  }

  async function updateCabinet(cabinetId: string, data: CabinetUpdate): Promise<Cabinet | null> {
    const rollback = patchCabinets(list =>
      list.map(c => c.id === cabinetId ? { ...c, ...data } as Cabinet : c)
    )
    try {
      const response = await api.put<ApiResponse<Cabinet>>(`/api/v1/agenda/cabinets/${cabinetId}`, data, { errorToast: false })
      patchCabinets(list => list.map(c => c.id === cabinetId ? response.data : c))
      toast.add({
        title: t('common.success'),
        description: t('cabinet.toast.updated'),
        color: 'success'
      })
      return response.data
    } catch (e: unknown) {
      if (rollback) patchCabinets(() => rollback)
      const fetchError = e as { statusCode?: number }
      const key = fetchError.statusCode === 409
        ? 'cabinet.toast.duplicateName'
        : fetchError.statusCode === 404
          ? 'cabinet.toast.notFound'
          : 'cabinet.toast.updateFailed'
      toast.add({ title: t('common.error'), description: t(key), color: 'error' })
      console.error('Failed to update cabinet:', e)
      return null
    }
  }

  async function deleteCabinet(cabinetId: string): Promise<boolean> {
    const rollback = patchCabinets(list => list.filter(c => c.id !== cabinetId))
    try {
      await api.del(`/api/v1/agenda/cabinets/${cabinetId}`, { errorToast: false })
      toast.add({
        title: t('common.success'),
        description: t('cabinet.toast.deleted'),
        color: 'success'
      })
      return true
    } catch (e: unknown) {
      if (rollback) patchCabinets(() => rollback)
      const fetchError = e as { statusCode?: number }
      const key = fetchError.statusCode === 404
        ? 'cabinet.toast.notFound'
        : 'cabinet.toast.deleteFailed'
      toast.add({ title: t('common.error'), description: t(key), color: 'error' })
      console.error('Failed to delete cabinet:', e)
      return false
    }
  }

  // Initialize clinic when auth state changes
  watch(() => auth.isAuthenticated.value, async (isAuth) => {
    if (isAuth && !currentClinic.value) {
      await fetchClinic()
    } else if (!isAuth) {
      currentClinic.value = null
      membership.value = null
    }
  }, { immediate: true })

  return {
    currentClinic: readonly(currentClinic),
    membership: readonly(membership),
    isLoading: readonly(isLoading),
    clinicName,
    cabinets,
    slotDuration,
    defaultPaymentTermDays,
    clinics,
    hasMultipleClinics,
    switchClinic,
    fetchClinic,
    updateClinic,
    patchSettings,
    createCabinet,
    updateCabinet,
    deleteCabinet
  }
}
