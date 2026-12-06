import { existsSync, readFileSync } from 'node:fs'
import { describe, expect, it } from 'vitest'

/**
 * Recurrence guard for the USelect/USelectMenu width defect family
 * (docs/technical/2026-12-05-select-dropdown-and-clinic-settings-investigation.md
 * §SPEC C, CLAUDE.md "Form dropdown width convention"). Nuxt UI's
 * generated select theme is `inline-flex` (content-width) by default —
 * every consumer below sits in a form grid or a stacked single-column
 * form next to full-width siblings, so it needs an explicit
 * `class="w-full"` (or `class="... w-full ..."`) on the component tag
 * itself. This is an explicit allowlist, not a blanket scan: toolbar/
 * filter selects are deliberately excluded (see CLAUDE.md) and must
 * stay content-width, so a new consumer doesn't automatically need an
 * entry here — only ones of this specific "fills a form row" shape.
 *
 * Each entry anchors on a unique nearby string (usually `v-model`) so
 * the check survives unrelated edits to the same file and still
 * fails loudly if the one line this fixed gets its class stripped.
 */

// Mirrors vitest.config.ts's own moduleLayersPath resolution: in Docker,
// module frontends are bind-mounted read-only at /module_layers; locally
// (and when this suite runs on the host) they live under
// ../backend/app/modules relative to this frontend/ package, which is
// also process.cwd() here.
const MODULE_LAYERS_PATH = existsSync('/module_layers') ? '/module_layers' : `${process.cwd()}/../backend/app/modules`
const HOST_FRONTEND_PATH = process.cwd()

function resolveGuardedFile(file: string): string {
  const moduleMatch = file.match(/^backend\/app\/modules\/[^/]+\/frontend\/(.*)$/)
  if (moduleMatch) {
    const moduleName = file.split('/')[3]
    return `${MODULE_LAYERS_PATH}/${moduleName}/frontend/${moduleMatch[1]}`
  }
  const hostMatch = file.match(/^frontend\/(.*)$/)
  if (hostMatch) return `${HOST_FRONTEND_PATH}/${hostMatch[1]}`
  throw new Error(`don't know how to resolve guarded file path: ${file}`)
}

interface Guarded {
  file: string
  anchor: string
  label: string
}

const GUARDED: Guarded[] = [
  // Discount Type family (the original reported bug + every later
  // recurrence of the identical 3-option '-'/percentage/absolute select).
  { file: 'backend/app/modules/budget/frontend/components/budget/BudgetItemModal.vue', anchor: 'form.discount_type', label: 'budget item — discount type' },
  { file: 'backend/app/modules/billing/frontend/components/billing/NewInvoiceItemModal.vue', anchor: 'form.discount_type', label: 'new invoice item — discount type' },
  { file: 'backend/app/modules/billing/frontend/components/billing/InvoiceItemModal.vue', anchor: 'form.discount_type', label: 'invoice item — discount type' },
  { file: 'backend/app/modules/budget/frontend/pages/budgets/[id].vue', anchor: 'editForm.global_discount_type', label: 'budget detail edit — discount type' },

  // CatalogItemModal / MedicalHistoryForm / TreatmentPlanModal / LeadEditModal
  // (commit 372cee94).
  { file: 'backend/app/modules/catalog/frontend/components/catalog/CatalogItemModal.vue', anchor: 'formData.category_id', label: 'catalog item — category' },
  { file: 'backend/app/modules/catalog/frontend/components/catalog/CatalogItemModal.vue', anchor: 'formData.vat_type_id', label: 'catalog item — VAT type' },
  { file: 'backend/app/modules/catalog/frontend/components/catalog/CatalogItemModal.vue', anchor: 'odontogramType', label: 'catalog item — odontogram type' },
  { file: 'backend/app/modules/catalog/frontend/components/catalog/CatalogItemModal.vue', anchor: 'clinicalCategory', label: 'catalog item — clinical category' },
  { file: 'backend/app/modules/patients_clinical/frontend/components/patient/MedicalHistoryForm.vue', anchor: 'newAllergy.type', label: 'medical history — allergy type' },
  { file: 'backend/app/modules/patients_clinical/frontend/components/patient/MedicalHistoryForm.vue', anchor: 'newAllergy.severity', label: 'medical history — allergy severity' },
  { file: 'backend/app/modules/patients_clinical/frontend/components/patient/MedicalHistoryForm.vue', anchor: 'newDisease.type', label: 'medical history — disease type' },
  { file: 'backend/app/modules/treatment_plan/frontend/components/treatment-plans/TreatmentPlanModal.vue', anchor: 'form.assigned_professional_id', label: 'treatment plan modal — assigned professional' },
  { file: 'backend/app/modules/leads/frontend/components/leads/LeadEditModal.vue', anchor: 'form.status', label: 'lead edit — status' },

  // AppointmentModal (the one genuinely-remaining site among the task's
  // named four — confirmed by direct source read, not the stale doc).
  { file: 'backend/app/modules/agenda/frontend/components/clinical/AppointmentModal.vue', anchor: 'formData.cabinet', label: 'appointment modal — cabinet' },

  // Everything else found by the full-codebase audit (2026-12-06).
  { file: 'backend/app/modules/sistema_ts/frontend/components/SistemaTsSettingsPage.vue', anchor: 'form.default_tipo_spesa', label: 'sistema_ts settings — default tipo spesa' },
  { file: 'backend/app/modules/recalls/frontend/components/LogAttemptForm.vue', anchor: 'v-model="channel"', label: 'recall log attempt — channel' },
  { file: 'backend/app/modules/recalls/frontend/components/LogAttemptForm.vue', anchor: 'v-model="outcome"', label: 'recall log attempt — outcome' },
  { file: 'backend/app/modules/schedules/frontend/components/settings/ClinicHoursPage.vue', anchor: 'overrideForm.kind', label: 'clinic hours — override kind' },
  { file: 'backend/app/modules/schedules/frontend/components/settings/ProfessionalSchedulesPage.vue', anchor: 'selectedProfessional', label: 'professional schedules — select professional' },
  { file: 'backend/app/modules/schedules/frontend/components/settings/ProfessionalSchedulesPage.vue', anchor: 'overrideForm.kind', label: 'professional schedules — override kind' },
  { file: 'backend/app/modules/whatsapp_kapso/frontend/components/KapsoSettingsPage.vue', anchor: 'mapping.notification_type', label: 'kapso settings — notification type' },
  { file: 'backend/app/modules/whatsapp_kapso/frontend/components/KapsoSettingsPage.vue', anchor: 'mapping.template_name', label: 'kapso settings — template mapping' },
  { file: 'backend/app/modules/whatsapp_kapso/frontend/components/KapsoSettingsPage.vue', anchor: 'test.template_name', label: 'kapso settings — test template' },
  { file: 'backend/app/modules/india_gst/frontend/components/india-gst/IndiaGstInvoiceFormPanel.vue', anchor: 'placeOfSupply', label: 'india GST invoice panel — place of supply' },
  { file: 'backend/app/modules/india_gst/frontend/pages/settings/india-gst/index.vue', anchor: 'v-model="form.registration_type"', label: 'india GST settings — registration type' },
  { file: 'backend/app/modules/india_gst/frontend/pages/settings/india-gst/index.vue', anchor: 'form.clinic_state', label: 'india GST settings — clinic state' },
  { file: 'backend/app/modules/patients/frontend/components/patient/PatientSectionEditModal.vue', anchor: 'demographicsForm.gender', label: 'patient demographics — gender' },
  { file: 'backend/app/modules/patients/frontend/components/patient/PatientSectionEditModal.vue', anchor: 'demographicsForm.national_id_type', label: 'patient demographics — document type' },
  { file: 'backend/app/modules/patients_clinical/frontend/components/patient/LegalGuardianForm.vue', anchor: 'localGuardian.relationship', label: 'legal guardian — relationship' },
  { file: 'backend/app/modules/patients_clinical/frontend/components/patient/EmergencyContactForm.vue', anchor: 'localContact.relationship', label: 'emergency contact — relationship' },
  { file: 'backend/app/modules/treatment_plan/frontend/pages/treatment-plans/new.vue', anchor: 'form.assigned_professional_id', label: 'new treatment plan page — assigned professional' },
  { file: 'backend/app/modules/razorpay/frontend/components/RazorpayTransactionDetailModal.vue', anchor: 'refundForm.reason_code', label: 'razorpay refund modal — reason code' },
  { file: 'frontend/app/components/settings/pages/UsersPage.vue', anchor: 'editSelectedRole', label: 'users settings edit — role' },
  { file: 'frontend/app/components/settings/pages/UsersPage.vue', anchor: 'editDepartmentId', label: 'users settings edit — department' },
  { file: 'backend/app/modules/catalog/frontend/pages/settings/catalog/index.vue', anchor: 'selectedCategoryId', label: 'catalog settings — category filter' },
  { file: 'backend/app/modules/media/frontend/components/media/DocumentGallery.vue', anchor: 'editDocumentType', label: 'document gallery edit modal — document type' }
]

/**
 * Scoped to the <template> block so an anchor that also happens to
 * name a <script> ref/reactive declaration (nearly all of them do)
 * can't accidentally match there instead of its real template usage —
 * and a TS generic like `ref<Foo>()` can't be mistaken for an opening
 * "<U..." tag. Tag boundaries are found by brace-matching `<` / `/>`
 * pairs rather than a fixed-size window, so it's correct regardless of
 * how many attributes the tag carries.
 */
function tagContainingAnchor(source: string, anchor: string): string {
  const templateStart = source.indexOf('<template>')
  if (templateStart === -1) throw new Error('no <template> block found in file')
  const template = source.slice(templateStart)

  const anchorIndex = template.indexOf(anchor)
  if (anchorIndex === -1) {
    throw new Error(`anchor "${anchor}" not found in the <template> block — update the guard (file moved/renamed?) rather than deleting the entry`)
  }
  const tagStart = template.lastIndexOf('<U', anchorIndex)
  if (tagStart === -1) throw new Error(`no opening "<U..." tag found before anchor "${anchor}"`)
  const tagEnd = template.indexOf('/>', anchorIndex)
  if (tagEnd === -1) throw new Error(`could not find the self-closing "/>" for the tag containing anchor "${anchor}"`)
  return template.slice(tagStart, tagEnd + 2)
}

describe('dropdown width convention — USelect/USelectMenu form-row consumers keep class="w-full"', () => {
  for (const { file, anchor, label } of GUARDED) {
    it(`${label} (${file})`, () => {
      const source = readFileSync(resolveGuardedFile(file), 'utf-8')
      const tag = tagContainingAnchor(source, anchor)
      expect(tag, `expected the ${label} select/selectMenu tag to carry a w-full class:\n${tag}`).toMatch(/class="[^"]*\bw-full\b[^"]*"/)
    })
  }
})
