import type { Appointment, AppointmentCreate, AppointmentStatus, AppointmentUpdate, PaginatedResponse, ApiResponse } from '~~/app/types'
import { detectNewArrivals, isArrivalRelevantTo } from './arrivalAlerts'

export function useAppointments() {
  const api = useApi()

  // State
  const appointments = useState<Appointment[]>('appointments:list', () => [])
  const isLoading = useState<boolean>('appointments:loading', () => false)
  const error = useState<string | null>('appointments:error', () => null)
  // GitHub #59: guards the arrival-toast diff from firing on the very
  // first fetch of a date range (nothing "new" has happened yet).
  const hasFetchedOnce = useState<boolean>('appointments:fetched-once', () => false)

  // Whenever the loaded appointments change (initial fetch, navigation,
  // mutation), refresh the "has notes" indicator for the new id set.
  // Guarded by a single ``useState`` flag so the watcher is wired
  // exactly once across the whole app, regardless of how many
  // components call ``useAppointments``.
  if (import.meta.client) {
    const wired = useState<boolean>('appointments:notes-indicator-wired', () => false)
    if (!wired.value) {
      wired.value = true
      const notesIndicator = useAppointmentNotesIndicator()
      watch(
        appointments,
        (list) => {
          notesIndicator.fetchFor(list.map(a => a.id))
        },
        { immediate: true }
      )
    }
  }

  // GitHub #59/staff-push-infra: the toast is this view's own stopgap
  // signal (fires off data this page already polls every 30s —
  // AppointmentKanbanView.vue — the instant a poll notices a transition
  // INTO checked_in), deliberately independent of whether real staff
  // Web Push (useStaffPush.ts) is now also wired up. When this browser
  // has an active push subscription, the OS-level notification already
  // represents the same arrival — showing the toast too would be the
  // exact "unnecessary duplicate alert for the same event" the ticket
  // calls out, so the toast is suppressed in that case and the push
  // notification (plus the bell inbox, independent of both) carries it
  // instead. Deliberately scoped to `fetchAppointments` only, not a
  // generic watch on `appointments` — `transition()`'s own optimistic +
  // confirmed updates also reassign that ref, and the person who just
  // clicked "mark as arrived" must not get a second, redundant toast
  // for their own action. A poll never runs from `transition()`, so the
  // actor's own check-in is naturally excluded here.
  // Diff/relevance logic lives in arrivalAlerts.ts as plain functions
  // (unit-tested there); this is just the live-composable glue.
  function _toastNewArrivals(previous: Appointment[], next: Appointment[]) {
    if (!import.meta.client) return
    const arrivals = detectNewArrivals(previous, next)
    if (arrivals.length === 0) return
    if (useStaffPush().isSubscribed.value) return
    const { user, clinics } = useAuth()
    const { currentClinic } = useClinic()
    const membership = clinics.value.find(c => c.id === currentClinic.value?.id)
    const toast = useToast()
    const { t } = useI18n()
    for (const apt of arrivals) {
      if (!isArrivalRelevantTo(apt, user.value?.id, membership?.role)) continue
      const name = apt.patient
        ? `${apt.patient.first_name} ${apt.patient.last_name}`
        : t('appointments.arrivalToastUnknownPatient')
      toast.add({
        title: t('appointments.arrivalToast', { name }),
        icon: 'i-lucide-door-open',
        color: 'info'
      })
    }
  }

  // Actions
  async function fetchAppointments(startDate: Date, endDate: Date): Promise<Appointment[]> {
    isLoading.value = true
    error.value = null

    try {
      const params = new URLSearchParams({
        start_date: startDate.toISOString(),
        end_date: endDate.toISOString(),
        page_size: '500'
      })

      // Callers render `error` as the #101 load-error banner.
      const response = await api.get<PaginatedResponse<Appointment>>(
        `/api/v1/agenda/appointments?${params.toString()}`,
        { errorToast: false }
      )

      const previous = appointments.value
      appointments.value = response.data
      // Skip the very first fetch of this app session — every
      // already-checked-in appointment in it is pre-existing state,
      // not a new arrival a toast should announce.
      if (hasFetchedOnce.value) {
        _toastNewArrivals(previous, response.data)
      }
      hasFetchedOnce.value = true
      return response.data
    } catch (e) {
      error.value = 'Failed to fetch appointments'
      console.error('Failed to fetch appointments:', e)
      return []
    } finally {
      isLoading.value = false
    }
  }

  async function createAppointment(data: AppointmentCreate): Promise<Appointment> {
    // Callers catch and present (409 conflict copy, form toasts).
    const response = await api.post<ApiResponse<Appointment>>(
      '/api/v1/agenda/appointments',
      data,
      { errorToast: false }
    )

    // Add to local state
    appointments.value = [...appointments.value, response.data]

    return response.data
  }

  async function updateAppointment(id: string, data: AppointmentUpdate): Promise<Appointment> {
    // Callers catch and present (409 conflict copy, form toasts).
    const response = await api.put<ApiResponse<Appointment>>(
      `/api/v1/agenda/appointments/${id}`,
      data,
      { errorToast: false }
    )

    // Update local state
    appointments.value = appointments.value.map(apt =>
      apt.id === id ? response.data : apt
    )

    return response.data
  }

  async function cancelAppointment(id: string): Promise<void> {
    // Caller (AppointmentModal) catches and toasts errorMessage.
    await api.del(`/api/v1/agenda/appointments/${id}`, { errorToast: false })

    // Update local state - mark as cancelled
    appointments.value = appointments.value.map(apt =>
      apt.id === id ? { ...apt, status: 'cancelled' as const } : apt
    )
  }

  async function updateAppointmentStatus(id: string, status: Appointment['status']): Promise<Appointment> {
    return await updateAppointment(id, { status })
  }

  /**
   * Assign, reassign or unassign (``cabinet_id=null``) a cabinet.
   * Optimistic local update + rollback on failure.
   */
  async function assignCabinet(
    id: string,
    cabinetId: string | null,
    note?: string
  ): Promise<Appointment> {
    const previous = appointments.value.find(apt => apt.id === id)
    const optimisticNow = new Date().toISOString()

    if (previous) {
      appointments.value = appointments.value.map(apt =>
        apt.id === id
          ? {
              ...apt,
              cabinet_id: cabinetId,
              cabinet: cabinetId === null ? null : apt.cabinet,
              cabinet_assigned_at: cabinetId === null ? null : optimisticNow
            }
          : apt
      )
    }

    try {
      // Callers catch the rethrow and toast the conflict themselves.
      const response = await api.patch<ApiResponse<Appointment>>(
        `/api/v1/agenda/appointments/${id}/cabinet`,
        { cabinet_id: cabinetId, note: note ?? null },
        { errorToast: false }
      )
      appointments.value = appointments.value.map(apt =>
        apt.id === id ? response.data : apt
      )
      return response.data
    } catch (err) {
      if (previous) {
        appointments.value = appointments.value.map(apt =>
          apt.id === id ? previous : apt
        )
      }
      throw err
    }
  }

  /**
   * Transition an appointment through the status lifecycle. Updates the
   * local list optimistically (``status`` + ``current_status_since``) and
   * rolls back on failure. Returns the server's authoritative response.
   */
  async function transition(
    id: string,
    to: AppointmentStatus,
    note?: string
  ): Promise<Appointment> {
    const previous = appointments.value.find(apt => apt.id === id)
    const optimisticSince = new Date().toISOString()

    if (previous) {
      appointments.value = appointments.value.map(apt =>
        apt.id === id
          ? { ...apt, status: to, current_status_since: optimisticSince }
          : apt
      )
    }

    try {
      // Callers catch the rethrow and toast the failed transition.
      const response = await api.post<ApiResponse<Appointment>>(
        `/api/v1/agenda/appointments/${id}/transitions`,
        { to_status: to, note: note ?? null },
        { errorToast: false }
      )
      appointments.value = appointments.value.map(apt =>
        apt.id === id ? response.data : apt
      )
      return response.data
    } catch (err) {
      if (previous) {
        appointments.value = appointments.value.map(apt =>
          apt.id === id ? previous : apt
        )
      }
      throw err
    }
  }

  /** Mint a short-lived QR check-in token for an appointment. */
  async function mintCheckinToken(id: string): Promise<{ token: string, expires_at: string, url: string }> {
    const response = await api.post<ApiResponse<{ token: string, expires_at: string, url: string }>>(
      `/api/v1/agenda/appointments/${id}/check-in-token`
    )
    return response.data
  }

  /**
   * Fetch the check-in QR PNG as an object URL. Uses `useApi.raw`
   * (session-cookie auth + refresh/retry + CSRF) because `<img>` needs
   * bytes and the download should authenticate like every other call.
   * The encoded URL is built server-side from ALLOWED_ORIGINS — no
   * origin parameter is sent (it was always ignored).
   */
  async function fetchCheckinQr(id: string): Promise<string> {
    const response = await api.raw(
      `/api/v1/agenda/appointments/${id}/check-in-qr`
    )
    if (!response.ok) throw new Error(`check-in QR: ${response.status}`)
    return URL.createObjectURL(await response.blob())
  }

  return {
    // shallowReadonly: consumers cannot swap the list, while elements keep
    // their `Appointment` type — the deep `readonly()` view forces
    // DeepReadonly<Appointment> through every child prop and emit.
    appointments: shallowReadonly(appointments),
    isLoading: readonly(isLoading),
    error: readonly(error),
    fetchAppointments,
    createAppointment,
    updateAppointment,
    cancelAppointment,
    updateAppointmentStatus,
    transition,
    assignCabinet,
    mintCheckinToken,
    fetchCheckinQr
  }
}
