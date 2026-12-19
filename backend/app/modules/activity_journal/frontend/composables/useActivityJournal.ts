export interface JournalEntry {
  id: string
  clinic_id?: string | null
  organization_id?: string | null
  event_type: string
  actor_id?: string | null
  patient_id?: string | null
  source_table: string
  source_entity_id?: string | null
  payload: Record<string, unknown>
  occurred_at: string
}

interface ApiPaged<T> { data: T[], total: number, page: number, page_size: number }

export interface JournalListFilters {
  event_type?: string
  patient_id?: string
  date_from?: string
  date_to?: string
  page?: number
  page_size?: number
}

// Event types the module subscribes to (see backend __init__.py
// _SUBSCRIBED) — drives the filter select so admins never have to type
// raw event strings. Keep in sync when the subscription set grows;
// `tests/modules/activity_journal/test_event_registry_parity.py` fails
// the backend suite if this list and `_SUBSCRIBED` ever diverge again.
export const JOURNAL_EVENT_TYPES = [
  'appointment.scheduled',
  'appointment.updated',
  'appointment.confirmed',
  'appointment.checked_in',
  'appointment.in_treatment',
  'appointment.completed',
  'appointment.cancelled',
  'appointment.no_show',
  'budget.sent',
  'budget.accepted',
  'budget.rejected',
  'budget.cancelled',
  'budget.renegotiated',
  'budget.superseded',
  'invoice.sent',
  'payment.allocated',
  'payment.refunded',
  'patient.created',
  'patient.archived',
  'recall.created',
  'odontogram.treatment.performed',
  'lab_order.status_changed',
  'treatment_plan.treatment_added',
  'treatment_plan.treatment_removed',
  'treatment_plan.item_session_completed',
  'treatment_plan.budget_sync_requested',
  'document.generated',
  'prescription.issued',
  'prescription.cancelled',
  'staff_attendance.clocked',
  'treasury.transferred',
  'treasury.corrected',
  'organization.settings_updated'
] as const

/**
 * Build the i18n key for an event code. Dots are replaced globally
 * (`/\./g`, not a single-shot replace) — `odontogram.treatment.performed`
 * has two dots, and a non-global replace would leave one behind and miss
 * the translation entirely.
 */
export function eventLabelKey(code: string): string {
  return `journal.events.${code.replace(/\./g, '_')}`
}

/**
 * Readable fallback for an event code with no translation yet (a future
 * or unknown event type) — e.g. `odontogram.treatment.performed` →
 * "Odontogram treatment performed". Never the raw machine code, never a
 * bare i18n key string.
 */
export function humanizeEventCode(code: string): string {
  const words = code.replace(/[._]/g, ' ').replace(/\s+/g, ' ').trim()
  return words.charAt(0).toUpperCase() + words.slice(1)
}

/**
 * Centralized resolver — the one place both the filter dropdown and the
 * table badge go through. `translate`/`exists` are passed in rather than
 * calling `useI18n()` here directly, so this stays a plain function the
 * locale-switching/fallback tests can call with mock `t`/`te` and no Nuxt
 * context, matching this repo's existing pure-Node i18n test convention.
 */
export function resolveEventLabel(
  code: string,
  translate: (key: string) => string,
  exists: (key: string) => boolean
): string {
  const key = eventLabelKey(code)
  return exists(key) ? translate(key) : humanizeEventCode(code)
}

export function useActivityJournal() {
  const api = useApi()
  const { t, te } = useI18n()

  /** Human label for an event code, bound to the current locale. */
  function eventLabel(code: string): string {
    return resolveEventLabel(code, t, te)
  }

  async function list(filters: JournalListFilters = {}): Promise<ApiPaged<JournalEntry>> {
    const qs = new URLSearchParams()
    for (const [k, v] of Object.entries(filters)) {
      if (v === undefined || v === null || v === '') continue
      qs.append(k, String(v))
    }
    const url = `/api/v1/activity_journal/${qs.toString() ? `?${qs.toString()}` : ''}`
    return await api.get<ApiPaged<JournalEntry>>(url)
  }

  async function get(id: string): Promise<JournalEntry> {
    const res = await api.get<{ data: JournalEntry }>(`/api/v1/activity_journal/${id}`)
    return res.data
  }

  return { list, get, eventLabel }
}
