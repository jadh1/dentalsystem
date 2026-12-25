import type { Appointment } from '~~/app/types'

/**
 * GitHub #59: pure diff/relevance logic for the arrival toast, extracted
 * from `useAppointments.ts` so it is unit-testable without mocking the
 * whole composable stack (same pattern as `countAppointmentOverlaps.ts`).
 */

/** Appointments that just transitioned INTO `checked_in` between two
 * snapshots of the same list. `previous` with no matching id (a
 * different date range, or the very first load) is never a "new"
 * arrival — only an id present in both counts. */
export function detectNewArrivals(previous: Appointment[], next: Appointment[]): Appointment[] {
  const previousStatus = new Map(previous.map(a => [a.id, a.status]))
  return next.filter((apt) => {
    const prevStatus = previousStatus.get(apt.id)
    return !!prevStatus && prevStatus !== 'checked_in' && apt.status === 'checked_in'
  })
}

/** Whether the given user should hear about this particular arrival:
 * their own assigned patient, or any arrival if they work the front
 * desk. Identity-based, not a permission check — dentist/hygienist/
 * assistant all hold `agenda.appointments.write` too, so a permission
 * alone can't distinguish "my patient only" from "every arrival". */
export function isArrivalRelevantTo(
  apt: Appointment,
  userId: string | null | undefined,
  clinicRole: string | null | undefined
): boolean {
  if (!userId) return false
  if (apt.professional_id === userId) return true
  return clinicRole === 'receptionist' || clinicRole === 'admin'
}
