/**
 * Business-domain grouping for the module admin screen (`/settings/modules`).
 *
 * This is independent from `ModuleInfo.category` (`official` | `community`,
 * see `~/types/module.ts`), which is a lifecycle/provenance classification
 * baked into the module manifest contract. This map is presentation-only —
 * it groups modules by what a clinic admin actually cares about (billing,
 * accounting, scheduling, …) and is not read by the backend.
 *
 * GitHub #207: a module can belong to more than one category (e.g. Imaging
 * AI is both Clinical and Artificial Intelligence) so it is discoverable
 * from either filter while still rendering as exactly one card. Each
 * module's list is ordered — the first entry is its primary badge/legacy
 * assignment, preserved from before this ticket; anything after it is an
 * additional membership added by #207. `financial` is never listed here
 * directly — it is *derived* from `billing`/`accounting` membership (plus
 * one explicit addition, `reports`) by `getModuleBusinessCategories()`
 * below, so there is exactly one list to keep in sync, not two.
 *
 * A module missing from this map has no business category and is excluded
 * from business-category filtering (still discoverable via search/Other).
 */

export type ModuleBusinessCategory
  = | 'clinical'
    | 'patients'
    | 'scheduling'
    | 'billing'
    | 'accounting'
    | 'compliance'
    | 'procurement'
    | 'communications'
    | 'documents'
    | 'platform'
    | 'financial'
    | 'ai'
    | 'imaging'
    | 'analytics'
    | 'staff'
    | 'integrations'

/** Original ten, kept first so legacy `bcat=` URLs/labels/order don't shift. */
const LEGACY_CATEGORIES: ModuleBusinessCategory[] = [
  'clinical',
  'patients',
  'scheduling',
  'billing',
  'accounting',
  'compliance',
  'procurement',
  'communications',
  'documents',
  'platform'
]

/** The six new, overlapping filters GitHub #207 adds. */
const NEW_CATEGORIES: ModuleBusinessCategory[] = [
  'financial',
  'ai',
  'imaging',
  'analytics',
  'staff',
  'integrations'
]

export const MODULE_BUSINESS_CATEGORIES: ModuleBusinessCategory[] = [
  ...LEGACY_CATEGORIES,
  ...NEW_CATEGORIES
]

/**
 * Directly-assigned categories per module, ordered (first = primary badge).
 * Never include `'financial'` here — it is always derived, see
 * `getModuleBusinessCategories()`.
 */
export const MODULE_BUSINESS_CATEGORY_BY_NAME: Record<string, ModuleBusinessCategory[]> = {
  // Clinical
  clinical_notes: ['clinical'],
  odontogram: ['clinical'],
  orthodontics: ['clinical'],
  periodontogram: ['clinical'],
  treatment_plan: ['clinical'],
  patients_clinical: ['clinical'],
  prescriptions: ['clinical', 'documents'],
  medical_reference: ['clinical'],
  medication_catalog: ['clinical'],
  imaging_viewer: ['clinical', 'imaging'],
  imaging_ai: ['clinical', 'ai', 'imaging'],
  lab_orders: ['clinical'],
  treatment_consumables: ['clinical'],

  // Patients
  patients: ['patients'],
  patient_timeline: ['patients'],
  patient_relationships: ['patients'],
  patient_segments: ['patients'],
  recalls: ['patients', 'scheduling'],
  recall_reminders: ['patients', 'scheduling', 'communications'],
  leads: ['patients'],

  // Scheduling
  agenda: ['scheduling'],
  schedules: ['scheduling', 'staff'],
  staff_attendance: ['scheduling', 'staff'],
  staff_tasks: ['scheduling', 'staff'],
  calendar_sync: ['scheduling', 'integrations'],

  // Billing
  billing: ['billing'],
  payments: ['billing'],
  payment_gateways: ['billing', 'integrations'],
  razorpay: ['billing', 'integrations'],
  budget: ['billing'],
  catalog: ['billing'],

  // Accounting
  accounting_export: ['accounting'],
  expenses: ['accounting'],
  payroll: ['accounting'],
  treasury: ['accounting'],

  // Compliance
  gdpr: ['compliance'],
  verifactu: ['compliance'],
  india_gst: ['compliance'],
  nav_online: ['compliance'],
  sdi_it: ['compliance'],
  sistema_ts: ['compliance'],

  // Procurement
  inventory: ['procurement'],
  inventory_reorder: ['procurement'],
  purchase_orders: ['procurement'],
  suppliers: ['procurement'],
  supplier_items: ['procurement'],
  supplier_ratings: ['procurement'],
  contacts: ['procurement'],

  // Communications
  notifications: ['communications'],
  sms_gateway: ['communications'],
  whatsapp_kapso: ['communications', 'integrations'],
  whatsapp_webhook: ['communications', 'integrations'],
  telephony: ['communications'],

  // Documents
  documents: ['documents'],
  media: ['documents'],

  // Platform
  integrations: ['platform', 'integrations'],
  copilot: ['platform', 'ai'],
  migration_import: ['platform'],
  activity_journal: ['platform'],
  reports: ['platform', 'analytics']
}

/** Categories whose direct membership also counts toward `financial`. */
const FINANCIAL_SOURCE_CATEGORIES: ReadonlySet<ModuleBusinessCategory> = new Set(['billing', 'accounting'])

/**
 * Modules that count toward `financial` despite not being directly tagged
 * `billing`/`accounting` — currently just `reports`, for its financial
 * dashboards, per the #207 spec ("Include reports for its financial
 * dashboards").
 */
const FINANCIAL_EXTRA_MODULES: ReadonlySet<string> = new Set(['reports'])

/**
 * Full, ordered category list for one module — direct assignments, plus
 * `financial` appended when derived (see the module-level doc comment).
 * Returns `[]` for a module missing from the map (unmapped/future module;
 * stays discoverable via search and the "Other" fallback instead).
 */
export function getModuleBusinessCategories(name: string): ModuleBusinessCategory[] {
  const direct = MODULE_BUSINESS_CATEGORY_BY_NAME[name]
  if (!direct || direct.length === 0) return []
  const isFinancial = direct.some(c => FINANCIAL_SOURCE_CATEGORIES.has(c)) || FINANCIAL_EXTRA_MODULES.has(name)
  return isFinancial ? [...direct, 'financial'] : [...direct]
}

/** The primary (first) category for a module, used for the one-badge display. */
export function getModulePrimaryBusinessCategory(name: string): ModuleBusinessCategory | undefined {
  return MODULE_BUSINESS_CATEGORY_BY_NAME[name]?.[0]
}

/** Legacy singular accessor — kept for any external caller still on it. */
export function getModuleBusinessCategory(name: string): ModuleBusinessCategory | undefined {
  return getModulePrimaryBusinessCategory(name)
}

/** Does this module match ANY of the given category filters (OR semantics)? */
export function moduleMatchesAnyBusinessCategory(name: string, selected: readonly string[]): boolean {
  if (selected.length === 0) return true
  const categories = getModuleBusinessCategories(name)
  return selected.some(c => categories.includes(c as ModuleBusinessCategory))
}

const VALID_CATEGORY_IDS: ReadonlySet<string> = new Set(MODULE_BUSINESS_CATEGORIES)

/**
 * Parse a `bcat=` query value into a deduplicated list of known category
 * IDs — drops blanks, duplicates and anything not a real category (an old
 * typo'd link, a stale id from a removed category) instead of letting it
 * silently blank the whole catalog via a filter nothing can ever match.
 */
export function normalizeBusinessCategoryTokens(raw: string | undefined): string[] {
  if (typeof raw !== 'string') return []
  const seen = new Set<string>()
  for (const token of raw.split(',')) {
    const trimmed = token.trim()
    if (trimmed && VALID_CATEGORY_IDS.has(trimmed)) seen.add(trimmed)
  }
  return [...seen]
}
