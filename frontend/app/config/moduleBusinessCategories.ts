/**
 * Business-domain grouping for the module admin screen (`/settings/modules`).
 *
 * This is independent from `ModuleInfo.category` (`official` | `community`,
 * see `~/types/module.ts`), which is a lifecycle/provenance classification
 * baked into the module manifest contract. This map is presentation-only —
 * it groups modules by what a clinic admin actually cares about (billing,
 * accounting, scheduling, …) and is not read by the backend.
 *
 * A module missing from this map has no business category and is excluded
 * from business-category filtering.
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

export const MODULE_BUSINESS_CATEGORIES: ModuleBusinessCategory[] = [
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

export const MODULE_BUSINESS_CATEGORY_BY_NAME: Record<string, ModuleBusinessCategory> = {
  // Clinical
  clinical_notes: 'clinical',
  odontogram: 'clinical',
  orthodontics: 'clinical',
  periodontogram: 'clinical',
  treatment_plan: 'clinical',
  patients_clinical: 'clinical',
  prescriptions: 'clinical',
  medical_reference: 'clinical',
  medication_catalog: 'clinical',
  imaging_viewer: 'clinical',
  imaging_ai: 'clinical',
  lab_orders: 'clinical',
  treatment_consumables: 'clinical',

  // Patients
  patients: 'patients',
  patient_timeline: 'patients',
  patient_relationships: 'patients',
  patient_segments: 'patients',
  recalls: 'patients',
  recall_reminders: 'patients',
  leads: 'patients',

  // Scheduling
  agenda: 'scheduling',
  schedules: 'scheduling',
  staff_attendance: 'scheduling',
  staff_tasks: 'scheduling',

  // Billing
  billing: 'billing',
  payments: 'billing',
  payment_gateways: 'billing',
  razorpay: 'billing',
  budget: 'billing',
  catalog: 'billing',

  // Accounting
  accounting_export: 'accounting',
  expenses: 'accounting',
  payroll: 'accounting',
  treasury: 'accounting',

  // Compliance
  gdpr: 'compliance',
  verifactu: 'compliance',
  india_gst: 'compliance',
  nav_online: 'compliance',
  sdi_it: 'compliance',
  sistema_ts: 'compliance',

  // Procurement
  inventory: 'procurement',
  inventory_reorder: 'procurement',
  purchase_orders: 'procurement',
  suppliers: 'procurement',
  supplier_items: 'procurement',
  supplier_ratings: 'procurement',
  contacts: 'procurement',

  // Communications
  notifications: 'communications',
  sms_gateway: 'communications',
  whatsapp_kapso: 'communications',
  whatsapp_webhook: 'communications',
  telephony: 'communications',

  // Documents
  documents: 'documents',
  media: 'documents',

  // Platform
  integrations: 'platform',
  copilot: 'platform',
  migration_import: 'platform',
  activity_journal: 'platform',
  reports: 'platform'
}

export function getModuleBusinessCategory(name: string): ModuleBusinessCategory | undefined {
  return MODULE_BUSINESS_CATEGORY_BY_NAME[name]
}
