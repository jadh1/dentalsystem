import { existsSync, readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { describe, expect, it } from 'vitest'

/**
 * The picker audit's full native `type="date"` inventory, swapped for the
 * shared DatePicker across three phases (duplicate date-range filters,
 * then financial/payment-critical fields, then everything else). Each
 * leaf input was swapped for DatePicker directly, with its own
 * surrounding preset/ref logic left untouched — this guards all three
 * phases so no file can regress back to a native input.
 */
const MODULES_ROOT = existsSync('/module_layers')
  ? '/module_layers'
  : resolve(__dirname, '../../../backend/app/modules')
const HOST_ROOT = resolve(__dirname, '../../app')

const FILES = [
  'accounting_export/frontend/pages/accounting-export.vue',
  'activity_journal/frontend/pages/journal/index.vue',
  'budget/frontend/components/budget/BudgetFilters.vue',
  'reports/frontend/pages/reports/billing.vue',
  'reports/frontend/pages/reports/budgets.vue',
  'reports/frontend/pages/reports/scheduling.vue'
].map(p => resolve(MODULES_ROOT, p))

function guardNoNativeDateInput(name: string, files: string[]) {
  describe(name, () => {
    it('finds the files it guards', () => {
      expect(files.every(existsSync)).toBe(true)
    })

    it('contains no type="date" input', () => {
      const offenders = files
        .filter(existsSync)
        .filter(f => /type="date"/.test(readFileSync(f, 'utf8')))
      expect(offenders).toEqual([])
    })

    it('still imports or renders a DatePicker in its place', () => {
      const missing = files
        .filter(existsSync)
        .filter(f => !/DatePicker/.test(readFileSync(f, 'utf8')))
      expect(missing).toEqual([])
    })
  })
}

guardNoNativeDateInput('duplicate date-range filters no longer use a native date input', FILES)

// Phase 2 — financial/payment-critical fields (payment_date, due_date,
// valid_from/valid_until). Same leaf-level swap, same guard shape.
const PHASE_2_MODULE_FILES = [
  'payments/frontend/components/PaymentCreateModal.vue',
  // Corrected 2026-12-10 (found investigating two unrelated Phase-7
  // test failures): 'invoices/new.vue' and 'budgets/new.vue' are thin
  // deep-link wrappers that only render these modals pre-opened — they
  // have never had a date field of their own since "New invoice"/"New
  // quote" became modals. The actual due_date/valid_from/valid_until
  // fields (and their DatePicker usage) live here.
  'billing/frontend/components/billing/NewInvoiceModal.vue',
  'billing/frontend/pages/invoices/[id]/edit.vue',
  'billing/frontend/pages/invoices/from-budget/[budgetId].vue',
  'budget/frontend/components/budget/NewBudgetModal.vue',
  'budget/frontend/pages/budgets/[id].vue'
].map(p => resolve(MODULES_ROOT, p))

const PHASE_2_HOST_FILES = [
  'components/shared/CollectAmountModal.vue'
].map(p => resolve(HOST_ROOT, p))

guardNoNativeDateInput('financial fields no longer use a native date input (module layers)', PHASE_2_MODULE_FILES)
guardNoNativeDateInput('financial fields no longer use a native date input (host)', PHASE_2_HOST_FILES)

// Phase 3 — the rest of the 45-input inventory: every remaining native
// `type="date"` found across the module layers once phases 1-2 landed.
const PHASE_3_MODULE_FILES = [
  'agenda/frontend/components/clinical/AppointmentModal.vue',
  'expenses/frontend/pages/expenses/index.vue',
  'lab_orders/frontend/pages/lab-orders/new.vue',
  'leads/frontend/components/leads/LeadConvertDrawer.vue',
  'media/frontend/components/media/PhotoUpload.vue',
  'orthodontics/frontend/components/OrthodonticsView.vue',
  'patients/frontend/components/patient/PatientSectionEditModal.vue',
  'patients/frontend/pages/patients/index.vue',
  'patients_clinical/frontend/components/patient/MedicalHistoryForm.vue',
  'purchase_orders/frontend/pages/procurement/orders/index.vue',
  'recalls/frontend/components/SetRecallModal.vue',
  'schedules/frontend/components/settings/ClinicHoursPage.vue',
  'schedules/frontend/components/settings/ProfessionalSchedulesPage.vue',
  'sistema_ts/frontend/components/SistemaTsSettingsPage.vue',
  'staff_attendance/frontend/pages/attendance/index.vue',
  'staff_tasks/frontend/pages/tasks/index.vue'
].map(p => resolve(MODULES_ROOT, p))

guardNoNativeDateInput('the rest of the picker-audit inventory no longer uses a native date input', PHASE_3_MODULE_FILES)
