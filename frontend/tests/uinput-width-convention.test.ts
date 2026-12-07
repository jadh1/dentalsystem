import { existsSync, readFileSync } from 'node:fs'
import { describe, expect, it } from 'vitest'

/**
 * Recurrence guard for the UInput width defect family (Stage A of the
 * core-system-stabilization roadmap; docs: master ledger §Q.41/§Q.46,
 * root CLAUDE.md "Form input/dropdown width convention"). `UInput`'s
 * generated theme wraps the control in `slots.root: "relative inline-flex
 * items-center"` — no width at all — the same defect category as the
 * already-fixed USelect/USelectMenu bug (see dropdown-width-convention
 * .test.ts). The inner native `<input>` does carry `w-full`, but that
 * resolves against the undefined outer width, so an unclassed UInput
 * collapses to the browser's intrinsic input size regardless of its
 * container.
 *
 * This is an explicit allowlist, not a blanket scan: toolbar/filter/
 * inline-compact UInputs (and ones already given a deliberate narrow
 * width like `w-28`/`w-32`/`max-w-xs`, or a custom CSS rule) are
 * correctly excluded and must stay as they are — a new consumer
 * doesn't automatically need an entry here, only ones of this specific
 * "fills a form row" shape.
 *
 * Each entry anchors on a unique nearby string (usually `v-model`) so
 * the check survives unrelated edits to the same file and still fails
 * loudly if the one line this fixed gets its class stripped.
 */

// Mirrors dropdown-width-convention.test.ts's own resolution.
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
  { file: 'backend/app/modules/agenda/frontend/components/clinical/AppointmentModal.vue', anchor: 'v-model="formData.startTime"', label: 'AppointmentModal — formData.startTime' },
  { file: 'backend/app/modules/billing/frontend/components/billing/InvoiceItemModal.vue', anchor: 'v-model.number="form.quantity"', label: 'InvoiceItemModal — form.quantity' },
  { file: 'backend/app/modules/billing/frontend/components/billing/InvoiceItemModal.vue', anchor: 'v-model.number="form.tooth_number"', label: 'InvoiceItemModal — form.tooth_number' },
  { file: 'backend/app/modules/billing/frontend/components/billing/InvoiceItemModal.vue', anchor: 'v-model.number="form.unit_price"', label: 'InvoiceItemModal — form.unit_price' },
  { file: 'backend/app/modules/billing/frontend/components/billing/InvoiceItemModal.vue', anchor: 'v-model.number="form.discount_value"', label: 'InvoiceItemModal — form.discount_value' },
  { file: 'backend/app/modules/billing/frontend/components/billing/NewInvoiceItemModal.vue', anchor: 'v-model.number="form.quantity"', label: 'NewInvoiceItemModal — form.quantity' },
  { file: 'backend/app/modules/billing/frontend/components/billing/NewInvoiceItemModal.vue', anchor: 'v-model.number="form.tooth_number"', label: 'NewInvoiceItemModal — form.tooth_number' },
  { file: 'backend/app/modules/billing/frontend/components/billing/NewInvoiceItemModal.vue', anchor: 'v-model.number="form.unit_price"', label: 'NewInvoiceItemModal — form.unit_price' },
  { file: 'backend/app/modules/billing/frontend/components/billing/NewInvoiceItemModal.vue', anchor: 'v-model.number="form.discount_value"', label: 'NewInvoiceItemModal — form.discount_value' },
  { file: 'backend/app/modules/billing/frontend/pages/invoices/[id]/edit.vue', anchor: 'v-model.number="form.payment_term_days"', label: 'invoice edit — form.payment_term_days' },
  { file: 'backend/app/modules/billing/frontend/pages/invoices/from-budget/[budgetId].vue', anchor: 'v-model.number="form.payment_term_days"', label: 'invoice from-budget — form.payment_term_days' },
  { file: 'backend/app/modules/billing/frontend/pages/settings/invoice-series/index.vue', anchor: 'v-model="newSeries.prefix"', label: 'invoice-series — newSeries.prefix' },
  { file: 'backend/app/modules/billing/frontend/pages/settings/invoice-series/index.vue', anchor: 'v-model="newSeries.description"', label: 'invoice-series — newSeries.description' },
  { file: 'backend/app/modules/billing/frontend/pages/settings/invoice-series/index.vue', anchor: 'v-model="editData.prefix"', label: 'invoice-series — editData.prefix' },
  { file: 'backend/app/modules/billing/frontend/pages/settings/invoice-series/index.vue', anchor: 'v-model="editData.description"', label: 'invoice-series — editData.description' },
  { file: 'backend/app/modules/billing/frontend/pages/settings/invoice-series/index.vue', anchor: 'v-model.number="newNumber"', label: 'invoice-series — newNumber' },
  { file: 'backend/app/modules/budget/frontend/components/budget/BudgetItemModal.vue', anchor: 'v-model.number="form.quantity"', label: 'BudgetItemModal — form.quantity' },
  { file: 'backend/app/modules/budget/frontend/components/budget/BudgetItemModal.vue', anchor: 'v-model.number="form.tooth_number"', label: 'BudgetItemModal — form.tooth_number' },
  { file: 'backend/app/modules/budget/frontend/components/budget/BudgetItemModal.vue', anchor: 'v-model.number="form.discount_value"', label: 'BudgetItemModal — form.discount_value' },
  { file: 'backend/app/modules/budget/frontend/components/clinical/modals/AcceptInClinicModal.vue', anchor: 'v-model="signerName"', label: 'AcceptInClinicModal — signerName' },
  { file: 'backend/app/modules/budget/frontend/components/clinical/modals/SetPublicCodeModal.vue', anchor: 'v-model="code"', label: 'SetPublicCodeModal — code' },
  { file: 'backend/app/modules/budget/frontend/components/public/BudgetVerifyForm.vue', anchor: 'v-model="value"', label: 'BudgetVerifyForm — value' },
  { file: 'backend/app/modules/budget/frontend/pages/budgets/[id].vue', anchor: 'v-model="editForm.global_discount_value"', label: 'budget detail — editForm.global_discount_value' },
  { file: 'backend/app/modules/budget/frontend/pages/budgets/[id].vue', anchor: 'v-model="signatureForm.signed_by_name"', label: 'budget detail — signatureForm.signed_by_name' },
  { file: 'backend/app/modules/budget/frontend/pages/budgets/[id].vue', anchor: 'v-model="signatureForm.signed_by_email"', label: 'budget detail — signatureForm.signed_by_email' },
  { file: 'backend/app/modules/budget/frontend/pages/p/budget/[token].vue', anchor: 'v-model="signerName"', label: 'public budget accept — signerName' },
  { file: 'backend/app/modules/catalog/frontend/components/catalog/CatalogItemModal.vue', anchor: 'v-model="formData.internal_code"', label: 'CatalogItemModal — formData.internal_code' },
  { file: 'backend/app/modules/catalog/frontend/components/catalog/CatalogItemModal.vue', anchor: 'v-model="itemName"', label: 'CatalogItemModal — itemName' },
  { file: 'backend/app/modules/catalog/frontend/components/catalog/CatalogItemModal.vue', anchor: 'v-model.number="formData.default_price"', label: 'CatalogItemModal — formData.default_price' },
  { file: 'backend/app/modules/catalog/frontend/components/catalog/CatalogItemModal.vue', anchor: 'v-model.number="formData.cost_price"', label: 'CatalogItemModal — formData.cost_price' },
  { file: 'backend/app/modules/catalog/frontend/components/catalog/CatalogItemModal.vue', anchor: ':model-value="getTierPrice(tier)"', label: 'CatalogItemModal — surface tier price' },
  { file: 'backend/app/modules/catalog/frontend/pages/settings/catalog/index.vue', anchor: 'v-model="searchQuery"', label: 'catalog settings — searchQuery' },
  { file: 'backend/app/modules/catalog/frontend/pages/settings/vat-types/index.vue', anchor: 'v-model="newVatType.name"', label: 'vat-types — newVatType.name' },
  { file: 'backend/app/modules/catalog/frontend/pages/settings/vat-types/index.vue', anchor: 'v-model.number="newVatType.rate"', label: 'vat-types — newVatType.rate' },
  { file: 'backend/app/modules/catalog/frontend/pages/settings/vat-types/index.vue', anchor: 'v-model="editData.name"', label: 'vat-types — editData.name' },
  { file: 'backend/app/modules/catalog/frontend/pages/settings/vat-types/index.vue', anchor: 'v-model.number="editData.rate"', label: 'vat-types — editData.rate' },
  { file: 'backend/app/modules/india_gst/frontend/pages/settings/india-gst/index.vue', anchor: 'v-model="form.trade_name"', label: 'india-gst settings — form.trade_name' },
  { file: 'backend/app/modules/india_gst/frontend/pages/settings/india-gst/index.vue', anchor: 'v-model="form.gstin"', label: 'india-gst settings — form.gstin' },
  { file: 'backend/app/modules/india_gst/frontend/pages/settings/india-gst/index.vue', anchor: 'v-model.number="form.turnover_threshold"', label: 'india-gst settings — form.turnover_threshold' },
  { file: 'backend/app/modules/leads/frontend/components/leads/LeadConvertDrawer.vue', anchor: 'v-model="form.first_name"', label: 'LeadConvertDrawer — form.first_name' },
  { file: 'backend/app/modules/leads/frontend/components/leads/LeadConvertDrawer.vue', anchor: 'v-model="form.last_name"', label: 'LeadConvertDrawer — form.last_name' },
  { file: 'backend/app/modules/leads/frontend/components/leads/LeadConvertDrawer.vue', anchor: 'v-model="form.email"', label: 'LeadConvertDrawer — form.email' },
  { file: 'backend/app/modules/leads/frontend/components/leads/LeadConvertDrawer.vue', anchor: 'v-model="form.national_id"', label: 'LeadConvertDrawer — form.national_id' },
  { file: 'backend/app/modules/leads/frontend/components/leads/LeadEditModal.vue', anchor: 'v-model="form.full_name"', label: 'LeadEditModal — form.full_name' },
  { file: 'backend/app/modules/leads/frontend/components/leads/LeadEditModal.vue', anchor: 'v-model="form.email"', label: 'LeadEditModal — form.email' },
  { file: 'backend/app/modules/leads/frontend/components/leads/LeadEditModal.vue', anchor: 'v-model="form.motive"', label: 'LeadEditModal — form.motive' },
  { file: 'backend/app/modules/media/frontend/components/media/DocumentGallery.vue', anchor: 'v-model="editTitle"', label: 'DocumentGallery — editTitle' },
  { file: 'backend/app/modules/media/frontend/components/media/DocumentUpload.vue', anchor: 'v-model="title"', label: 'DocumentUpload — title' },
  { file: 'backend/app/modules/media/frontend/components/media/PhotoUpload.vue', anchor: 'v-model="title"', label: 'PhotoUpload — title' },
  { file: 'backend/app/modules/migration_import/frontend/components/settings/DataMigrationPage.vue', anchor: 'v-model="passphrase"', label: 'DataMigrationPage — passphrase' },
  { file: 'backend/app/modules/nav_online/frontend/components/NavOnlineSettingsPage.vue', anchor: 'v-model="form.tax_number"', label: 'NavOnlineSettingsPage — form.tax_number' },
  { file: 'backend/app/modules/nav_online/frontend/components/NavOnlineSettingsPage.vue', anchor: 'v-model="form.technical_user_login"', label: 'NavOnlineSettingsPage — form.technical_user_login' },
  { file: 'backend/app/modules/nav_online/frontend/components/NavOnlineSettingsPage.vue', anchor: 'v-model="form.technical_user_password"', label: 'NavOnlineSettingsPage — form.technical_user_password' },
  { file: 'backend/app/modules/nav_online/frontend/components/NavOnlineSettingsPage.vue', anchor: 'v-model="form.signature_key"', label: 'NavOnlineSettingsPage — form.signature_key' },
  { file: 'backend/app/modules/nav_online/frontend/components/NavOnlineSettingsPage.vue', anchor: 'v-model="form.exchange_key"', label: 'NavOnlineSettingsPage — form.exchange_key' },
  { file: 'backend/app/modules/nav_online/frontend/components/NavOnlineSettingsPage.vue', anchor: 'v-model="form.software_id"', label: 'NavOnlineSettingsPage — form.software_id' },
  { file: 'backend/app/modules/nav_online/frontend/components/NavOnlineSettingsPage.vue', anchor: 'v-model="form.software_dev_contact"', label: 'NavOnlineSettingsPage — form.software_dev_contact' },
  { file: 'backend/app/modules/migration_import/frontend/components/settings/DataMigrationPage.vue', anchor: 'accept=".dpm,.zst,.enc"', label: 'DataMigrationPage — upload file input (no v-model to anchor on)' },
  { file: 'backend/app/modules/orthodontics/frontend/components/OrthoCaseSheet.vue', anchor: 'v-model="ctlOther"', label: 'OrthoCaseSheet — ctlOther' },
  { file: 'backend/app/modules/orthodontics/frontend/components/OrthoCaseSheet.vue', anchor: 'v-model="statusNote"', label: 'OrthoCaseSheet — statusNote' },
  { file: 'backend/app/modules/notifications/frontend/pages/settings/notifications.vue', anchor: 'v-model="quietHoursForm.start"', label: 'notifications settings — quietHoursForm.start' },
  { file: 'backend/app/modules/notifications/frontend/pages/settings/notifications.vue', anchor: 'v-model="quietHoursForm.end"', label: 'notifications settings — quietHoursForm.end' },
  { file: 'backend/app/modules/notifications/frontend/pages/settings/notifications.vue', anchor: 'v-model="testEmail"', label: 'notifications settings — testEmail' },
  { file: 'backend/app/modules/notifications/frontend/pages/settings/notifications.vue', anchor: 'v-model="smtpForm.host"', label: 'notifications settings — smtpForm.host' },
  { file: 'backend/app/modules/notifications/frontend/pages/settings/notifications.vue', anchor: 'v-model.number="smtpForm.port"', label: 'notifications settings — smtpForm.port' },
  { file: 'backend/app/modules/notifications/frontend/pages/settings/notifications.vue', anchor: 'v-model="smtpForm.username"', label: 'notifications settings — smtpForm.username' },
  { file: 'backend/app/modules/notifications/frontend/pages/settings/notifications.vue', anchor: 'v-model="smtpForm.password"', label: 'notifications settings — smtpForm.password' },
  { file: 'backend/app/modules/notifications/frontend/pages/settings/notifications.vue', anchor: 'v-model="smtpForm.from_email"', label: 'notifications settings — smtpForm.from_email' },
  { file: 'backend/app/modules/notifications/frontend/pages/settings/notifications.vue', anchor: 'v-model="smtpForm.from_name"', label: 'notifications settings — smtpForm.from_name' },
  { file: 'backend/app/modules/patients/frontend/components/patient/PatientSectionEditModal.vue', anchor: 'v-model="demographicsForm.first_name"', label: 'PatientSectionEditModal — demographicsForm.first_name' },
  { file: 'backend/app/modules/patients/frontend/components/patient/PatientSectionEditModal.vue', anchor: 'v-model="demographicsForm.last_name"', label: 'PatientSectionEditModal — demographicsForm.last_name' },
  { file: 'backend/app/modules/patients/frontend/components/patient/PatientSectionEditModal.vue', anchor: 'v-model="demographicsForm.email"', label: 'PatientSectionEditModal — demographicsForm.email' },
  { file: 'backend/app/modules/patients/frontend/components/patient/PatientSectionEditModal.vue', anchor: 'v-model="demographicsForm.national_id"', label: 'PatientSectionEditModal — demographicsForm.national_id' },
  { file: 'backend/app/modules/patients/frontend/components/patient/PatientSectionEditModal.vue', anchor: 'v-model="demographicsForm.profession"', label: 'PatientSectionEditModal — demographicsForm.profession' },
  { file: 'backend/app/modules/patients/frontend/components/patient/PatientSectionEditModal.vue', anchor: 'v-model="demographicsForm.workplace"', label: 'PatientSectionEditModal — demographicsForm.workplace' },
  { file: 'backend/app/modules/patients/frontend/components/patient/PatientSectionEditModal.vue', anchor: 'v-model="billingForm.billing_name"', label: 'PatientSectionEditModal — billingForm.billing_name' },
  { file: 'backend/app/modules/patients/frontend/components/patient/PatientSectionEditModal.vue', anchor: 'v-model="billingForm.billing_tax_id"', label: 'PatientSectionEditModal — billingForm.billing_tax_id' },
  { file: 'backend/app/modules/patients/frontend/components/patient/PatientSectionEditModal.vue', anchor: 'v-model="billingForm.billing_email"', label: 'PatientSectionEditModal — billingForm.billing_email' },
  { file: 'backend/app/modules/patients/frontend/components/patient/PatientSectionEditModal.vue', anchor: 'v-model="billingForm.billing_address.street"', label: 'PatientSectionEditModal — billing_address.street' },
  { file: 'backend/app/modules/patients/frontend/components/patient/PatientSectionEditModal.vue', anchor: 'v-model="billingForm.billing_address.city"', label: 'PatientSectionEditModal — billing_address.city' },
  { file: 'backend/app/modules/patients/frontend/components/patient/PatientSectionEditModal.vue', anchor: 'v-model="billingForm.billing_address.postal_code"', label: 'PatientSectionEditModal — billing_address.postal_code' },
  { file: 'backend/app/modules/patients/frontend/components/patient/PatientSectionEditModal.vue', anchor: 'v-model="billingForm.billing_address.province"', label: 'PatientSectionEditModal — billing_address.province' },
  { file: 'backend/app/modules/patients/frontend/components/patient/PatientSectionEditModal.vue', anchor: 'v-model="billingForm.billing_address.country"', label: 'PatientSectionEditModal — billing_address.country' },
  { file: 'backend/app/modules/patients/frontend/pages/patients/import.vue', anchor: ':key="inputKey"', label: 'patients import — file input' },
  { file: 'backend/app/modules/patients/frontend/pages/patients/index.vue', anchor: 'v-model="newPatient.first_name"', label: 'patients index — newPatient.first_name' },
  { file: 'backend/app/modules/patients/frontend/pages/patients/index.vue', anchor: 'v-model="newPatient.last_name"', label: 'patients index — newPatient.last_name' },
  { file: 'backend/app/modules/patients/frontend/pages/patients/index.vue', anchor: 'v-model="newPatient.email"', label: 'patients index — newPatient.email' },
  { file: 'backend/app/modules/patients_clinical/frontend/components/patient/EmergencyContactForm.vue', anchor: 'v-model="localContact.name"', label: 'EmergencyContactForm — localContact.name' },
  { file: 'backend/app/modules/patients_clinical/frontend/components/patient/EmergencyContactForm.vue', anchor: 'v-model="localContact.email"', label: 'EmergencyContactForm — localContact.email' },
  { file: 'backend/app/modules/patients_clinical/frontend/components/patient/LegalGuardianForm.vue', anchor: 'v-model="localGuardian.name"', label: 'LegalGuardianForm — localGuardian.name' },
  { file: 'backend/app/modules/patients_clinical/frontend/components/patient/LegalGuardianForm.vue', anchor: 'v-model="localGuardian.dni"', label: 'LegalGuardianForm — localGuardian.dni' },
  { file: 'backend/app/modules/patients_clinical/frontend/components/patient/LegalGuardianForm.vue', anchor: 'v-model="localGuardian.email"', label: 'LegalGuardianForm — localGuardian.email' },
  { file: 'backend/app/modules/patients_clinical/frontend/components/patient/LegalGuardianForm.vue', anchor: 'v-model="localGuardian.address"', label: 'LegalGuardianForm — localGuardian.address' },
  { file: 'backend/app/modules/patients_clinical/frontend/components/patient/MedicalHistoryForm.vue', anchor: 'v-model="newAllergy.name"', label: 'MedicalHistoryForm — newAllergy.name' },
  { file: 'backend/app/modules/patients_clinical/frontend/components/patient/MedicalHistoryForm.vue', anchor: 'v-model="newMedication.name"', label: 'MedicalHistoryForm — newMedication.name' },
  { file: 'backend/app/modules/patients_clinical/frontend/components/patient/MedicalHistoryForm.vue', anchor: 'v-model="newMedication.dosage"', label: 'MedicalHistoryForm — newMedication.dosage' },
  { file: 'backend/app/modules/patients_clinical/frontend/components/patient/MedicalHistoryForm.vue', anchor: 'v-model="newMedication.frequency"', label: 'MedicalHistoryForm — newMedication.frequency' },
  { file: 'backend/app/modules/patients_clinical/frontend/components/patient/MedicalHistoryForm.vue', anchor: 'v-model="newDisease.name"', label: 'MedicalHistoryForm — newDisease.name' },
  { file: 'backend/app/modules/patients_clinical/frontend/components/patient/MedicalHistoryForm.vue', anchor: 'v-model="localData.anticoagulant_medication"', label: 'MedicalHistoryForm — anticoagulant_medication' },
  { file: 'backend/app/modules/patients_clinical/frontend/components/patient/MedicalHistoryForm.vue', anchor: 'v-model.number="localData.inr_value"', label: 'MedicalHistoryForm — inr_value' },
  { file: 'backend/app/modules/patients_clinical/frontend/components/patient/MedicalHistoryForm.vue', anchor: 'v-model="localData.anesthesia_reaction_details"', label: 'MedicalHistoryForm — anesthesia_reaction_details' },
  { file: 'backend/app/modules/patients_clinical/frontend/components/patient/MedicalHistoryForm.vue', anchor: 'v-model="newSurgery.procedure"', label: 'MedicalHistoryForm — newSurgery.procedure' },
  { file: 'backend/app/modules/payments/frontend/components/PaymentCreateModal.vue', anchor: 'v-model="form.reference"', label: 'PaymentCreateModal — form.reference' },
  { file: 'backend/app/modules/payments/frontend/components/PaymentCreateModal.vue', anchor: 'v-model="form.notes"', label: 'PaymentCreateModal — form.notes' },
  { file: 'backend/app/modules/prescriptions/frontend/components/settings/PrescriberProfileSettingsPage.vue', anchor: 'v-model="licenseNumber"', label: 'PrescriberProfileSettingsPage — licenseNumber' },
  { file: 'backend/app/modules/prescriptions/frontend/pages/prescriptions/index.vue', anchor: 'v-model="item.medication_name"', label: 'prescriptions index — item.medication_name' },
  { file: 'backend/app/modules/prescriptions/frontend/pages/prescriptions/index.vue', anchor: 'v-model="item.dosage"', label: 'prescriptions index — item.dosage' },
  { file: 'backend/app/modules/prescriptions/frontend/pages/prescriptions/index.vue', anchor: 'v-model="item.unit"', label: 'prescriptions index — item.unit' },
  { file: 'backend/app/modules/prescriptions/frontend/pages/prescriptions/index.vue', anchor: 'v-model="item.frequency"', label: 'prescriptions index — item.frequency' },
  { file: 'backend/app/modules/prescriptions/frontend/pages/prescriptions/index.vue', anchor: 'v-model="item.route"', label: 'prescriptions index — item.route' },
  { file: 'backend/app/modules/prescriptions/frontend/pages/prescriptions/index.vue', anchor: 'v-model="item.duration"', label: 'prescriptions index — item.duration' },
  { file: 'backend/app/modules/prescriptions/frontend/pages/prescriptions/index.vue', anchor: 'v-model="item.instructions"', label: 'prescriptions index — item.instructions' },
  { file: 'backend/app/modules/purchase_orders/frontend/pages/procurement/orders/index.vue', anchor: 'v-model="line.quantity_ordered"', label: 'procurement orders — line.quantity_ordered' },
  { file: 'backend/app/modules/purchase_orders/frontend/pages/procurement/orders/index.vue', anchor: 'v-model="line.unit_price"', label: 'procurement orders — line.unit_price' },
  { file: 'backend/app/modules/purchase_orders/frontend/pages/procurement/orders/index.vue', anchor: 'v-model="entry.good"', label: 'procurement orders — entry.good' },
  { file: 'backend/app/modules/purchase_orders/frontend/pages/procurement/orders/index.vue', anchor: 'v-model="entry.rejected"', label: 'procurement orders — entry.rejected' },
  { file: 'backend/app/modules/razorpay/frontend/components/RazorpayTransactionDetailModal.vue', anchor: 'v-model.number="refundForm.amount"', label: 'RazorpayTransactionDetailModal — refundForm.amount' },
  { file: 'backend/app/modules/razorpay/frontend/components/RazorpayTransactionDetailModal.vue', anchor: 'v-model="refundForm.reason_note"', label: 'RazorpayTransactionDetailModal — refundForm.reason_note' },
  { file: 'backend/app/modules/razorpay/frontend/pages/settings/razorpay/index.vue', anchor: 'v-model="form.key_id"', label: 'razorpay settings — form.key_id' },
  { file: 'backend/app/modules/razorpay/frontend/pages/settings/razorpay/index.vue', anchor: 'v-model="form.key_secret"', label: 'razorpay settings — form.key_secret' },
  { file: 'backend/app/modules/razorpay/frontend/pages/settings/razorpay/index.vue', anchor: 'v-model="form.webhook_secret"', label: 'razorpay settings — form.webhook_secret' },
  { file: 'backend/app/modules/recalls/frontend/components/RecallRow.vue', anchor: 'v-model.number="snoozeMonths"', label: 'RecallRow — snoozeMonths' },
  { file: 'backend/app/modules/schedules/frontend/components/settings/ClinicHoursPage.vue', anchor: 'v-model="overrideForm.reason"', label: 'ClinicHoursPage — overrideForm.reason' },
  { file: 'backend/app/modules/schedules/frontend/components/settings/ProfessionalSchedulesPage.vue', anchor: 'v-model="overrideForm.reason"', label: 'ProfessionalSchedulesPage — overrideForm.reason' },
  { file: 'backend/app/modules/sdi_it/frontend/components/SdiItSettingsPage.vue', anchor: 'v-model.number="form.smtp_port"', label: 'SdiItSettingsPage — form.smtp_port' },
  { file: 'backend/app/modules/sdi_it/frontend/components/SdiItSettingsPage.vue', anchor: 'v-model.number="form.imap_port"', label: 'SdiItSettingsPage — form.imap_port' },
  { file: 'backend/app/modules/sistema_ts/frontend/components/SistemaTsSettingsPage.vue', anchor: 'v-model="form.codice_regione"', label: 'SistemaTsSettingsPage — form.codice_regione' },
  { file: 'backend/app/modules/sistema_ts/frontend/components/SistemaTsSettingsPage.vue', anchor: 'v-model="form.codice_asl"', label: 'SistemaTsSettingsPage — form.codice_asl' },
  { file: 'backend/app/modules/sistema_ts/frontend/components/SistemaTsSettingsPage.vue', anchor: 'v-model="form.codice_ssa"', label: 'SistemaTsSettingsPage — form.codice_ssa' },
  { file: 'backend/app/modules/sistema_ts/frontend/components/SistemaTsSettingsPage.vue', anchor: 'v-model="form.dispositivo"', label: 'SistemaTsSettingsPage — form.dispositivo' },
  { file: 'backend/app/modules/staff_attendance/frontend/pages/attendance/index.vue', anchor: 'v-model="clockNote"', label: 'staff attendance — clockNote' },
  { file: 'backend/app/modules/treatment_consumables/frontend/pages/treatment-consumables/index.vue', anchor: 'v-model="treatmentQuery"', label: 'treatment consumables — treatmentQuery' },
  { file: 'backend/app/modules/treatment_consumables/frontend/pages/treatment-consumables/index.vue', anchor: 'v-model="itemQuery"', label: 'treatment consumables — itemQuery' },
  { file: 'backend/app/modules/treatment_plan/frontend/components/treatment-plans/TreatmentPlanModal.vue', anchor: 'v-model="form.title"', label: 'TreatmentPlanModal — form.title' },
  { file: 'backend/app/modules/treatment_plan/frontend/pages/treatment-plans/new.vue', anchor: 'v-model="searchQuery"', label: 'new treatment plan — patient searchQuery' },
  { file: 'backend/app/modules/treatment_plan/frontend/pages/treatment-plans/new.vue', anchor: 'v-model="form.title"', label: 'new treatment plan — form.title' },
  { file: 'backend/app/modules/verifactu/frontend/pages/settings/verifactu/certificate.vue', anchor: 'v-model="password"', label: 'verifactu certificate — password' },
  { file: 'backend/app/modules/verifactu/frontend/pages/settings/verifactu/producer.vue', anchor: 'v-model="form.producer_name"', label: 'verifactu producer — form.producer_name' },
  { file: 'backend/app/modules/verifactu/frontend/pages/settings/verifactu/producer.vue', anchor: 'v-model="form.producer_nif"', label: 'verifactu producer — form.producer_nif' },
  { file: 'backend/app/modules/verifactu/frontend/pages/settings/verifactu/producer.vue', anchor: 'v-model="form.producer_id_sistema"', label: 'verifactu producer — form.producer_id_sistema' },
  { file: 'backend/app/modules/verifactu/frontend/pages/settings/verifactu/producer.vue', anchor: 'v-model="form.producer_version"', label: 'verifactu producer — form.producer_version' },
  { file: 'backend/app/modules/verifactu/frontend/pages/settings/verifactu/vat-mapping.vue', anchor: 'v-model="row.notes"', label: 'verifactu vat-mapping — row.notes' },
  { file: 'backend/app/modules/whatsapp_kapso/frontend/components/KapsoSettingsPage.vue', anchor: 'v-model="form.api_key"', label: 'KapsoSettingsPage — form.api_key' },
  { file: 'backend/app/modules/whatsapp_kapso/frontend/components/KapsoSettingsPage.vue', anchor: 'v-model="form.phone_number_id"', label: 'KapsoSettingsPage — form.phone_number_id' },
  { file: 'backend/app/modules/whatsapp_kapso/frontend/components/KapsoSettingsPage.vue', anchor: 'v-model="form.business_account_id"', label: 'KapsoSettingsPage — form.business_account_id' },
  { file: 'backend/app/modules/whatsapp_kapso/frontend/components/KapsoSettingsPage.vue', anchor: 'v-model="form.webhook_secret"', label: 'KapsoSettingsPage — form.webhook_secret' },
  { file: 'backend/app/modules/whatsapp_kapso/frontend/components/KapsoSettingsPage.vue', anchor: 'v-model="test.to_number"', label: 'KapsoSettingsPage — test.to_number' },
  { file: 'backend/app/modules/whatsapp_webhook/frontend/components/WebhookSettingsPage.vue', anchor: 'v-model="form.target_url"', label: 'WebhookSettingsPage — form.target_url' },
  { file: 'frontend/app/components/settings/pages/ClinicInfoPage.vue', anchor: 'v-model="form.name"', label: 'ClinicInfoPage — form.name' },
  { file: 'frontend/app/components/settings/pages/ClinicInfoPage.vue', anchor: 'v-model="form.tax_id"', label: 'ClinicInfoPage — form.tax_id' },
  { file: 'frontend/app/components/settings/pages/ClinicInfoPage.vue', anchor: 'v-model="form.legal_name"', label: 'ClinicInfoPage — form.legal_name' },
  { file: 'frontend/app/components/settings/pages/ClinicInfoPage.vue', anchor: 'v-model="form.street"', label: 'ClinicInfoPage — form.street' },
  { file: 'frontend/app/components/settings/pages/ClinicInfoPage.vue', anchor: 'v-model="form.postal_code"', label: 'ClinicInfoPage — form.postal_code' },
  { file: 'frontend/app/components/settings/pages/ClinicInfoPage.vue', anchor: 'v-model="form.city"', label: 'ClinicInfoPage — form.city' },
  { file: 'frontend/app/components/settings/pages/ClinicInfoPage.vue', anchor: 'v-model="form.email"', label: 'ClinicInfoPage — form.email' },
  { file: 'frontend/app/components/settings/pages/UsersPage.vue', anchor: 'v-model="editData.first_name"', label: 'UsersPage — editData.first_name' },
  { file: 'frontend/app/components/settings/pages/UsersPage.vue', anchor: 'v-model="editData.last_name"', label: 'UsersPage — editData.last_name' },
  { file: 'frontend/app/components/settings/pages/UsersPage.vue', anchor: 'v-model="editData.email"', label: 'UsersPage — editData.email' },
  { file: 'frontend/app/components/shared/CollectAmountModal.vue', anchor: 'v-model="form.reference"', label: 'CollectAmountModal — form.reference' },
  { file: 'frontend/app/components/shared/CollectAmountModal.vue', anchor: 'v-model="form.notes"', label: 'CollectAmountModal — form.notes' },
  { file: 'frontend/app/components/shared/FilterEntityPicker.vue', anchor: 'v-model="query"', label: 'FilterEntityPicker — search query' },
  { file: 'frontend/app/components/shared/PlannedTreatmentSelector.vue', anchor: 'v-model="searchQuery"', label: 'PlannedTreatmentSelector — searchQuery' },
  { file: 'frontend/app/components/shared/VisualSelector.vue', anchor: 'v-model="searchQuery"', label: 'VisualSelector — searchQuery' }
]

/**
 * Same brace-matching approach as dropdown-width-convention.test.ts,
 * scoped to the nearest preceding `<UInput` tag specifically (not any
 * `<U...` tag) so an anchor near a sibling UFormField/USelect/DatePicker
 * can't be mistaken for the UInput itself.
 */
function uInputTagContainingAnchor(source: string, anchor: string): string {
  const templateStart = source.indexOf('<template>')
  if (templateStart === -1) throw new Error('no <template> block found in file')
  const template = source.slice(templateStart)

  const anchorIndex = template.indexOf(anchor)
  if (anchorIndex === -1) {
    throw new Error(`anchor "${anchor}" not found in the <template> block — update the guard (file moved/renamed?) rather than deleting the entry`)
  }
  const tagStart = template.lastIndexOf('<UInput', anchorIndex)
  if (tagStart === -1) throw new Error(`no opening "<UInput" tag found before anchor "${anchor}"`)
  const tagEnd = template.indexOf('/>', anchorIndex)
  if (tagEnd === -1) throw new Error(`could not find the self-closing "/>" for the tag containing anchor "${anchor}"`)
  return template.slice(tagStart, tagEnd + 2)
}

describe('UInput width convention — form-row consumers keep class="w-full"', () => {
  for (const { file, anchor, label } of GUARDED) {
    it(`${label} (${file})`, () => {
      const source = readFileSync(resolveGuardedFile(file), 'utf-8')
      const tag = uInputTagContainingAnchor(source, anchor)
      expect(tag, `expected the ${label} UInput tag to carry a w-full class:\n${tag}`).toMatch(/class="[^"]*\bw-full\b[^"]*"/)
    })
  }
})
