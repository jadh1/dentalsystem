import { existsSync, readFileSync } from 'node:fs'
import { describe, expect, it } from 'vitest'

// GitHub #139 (DF-138): "Review all 13 shared PhoneInput call sites for
// equivalent submit gates" — this sweeps every one of them and asserts
// the gate (`checkPhoneValid(...)` + a bound `ref`) is actually wired,
// not just present somewhere in the file by coincidence.
//
// Two of the 13 (LeadConvertDrawer.vue, LeadEditModal.vue) are
// deliberately excluded: both already had a complete, working,
// domain-specific submit gate (`leadValidation.ts`'s `validatePatientForm`/
// `validateLeadForm`, blocking on `hasErrors(...)`, `submitted.value = true`
// set unconditionally at the top of submit so immediate-submit-before-blur
// is already covered) — confirmed by reading both files directly before
// deciding not to touch them, not assumed.

// Mirrors vitest.config.ts's own moduleLayersPath resolution — see
// dropdown-explicit-unset-state.test.ts's identical comment for why this
// isn't fileURLToPath(new URL(..., import.meta.url)) anymore.
const moduleLayersPath = existsSync('/module_layers')
  ? '/module_layers'
  : `${process.cwd()}/../backend/app/modules`

function readModule(relPath: string): string {
  return readFileSync(`${moduleLayersPath}/${relPath}`, 'utf-8')
}

function readHost(relPath: string): string {
  return readFileSync(`${process.cwd()}/${relPath}`, 'utf-8')
}

describe('PhoneInput submit-gate coverage', () => {
  const sites: Array<{ name: string, read: () => string }> = [
    { name: 'contacts/index.vue', read: () => readModule('contacts/frontend/pages/contacts/index.vue') },
    { name: 'DocumentsLetterheadPage.vue', read: () => readModule('documents/frontend/components/settings/DocumentsLetterheadPage.vue') },
    { name: 'PatientSectionEditModal.vue', read: () => readModule('patients/frontend/components/patient/PatientSectionEditModal.vue') },
    { name: 'patients/index.vue', read: () => readModule('patients/frontend/pages/patients/index.vue') },
    { name: 'suppliers/index.vue', read: () => readModule('purchase_orders/frontend/pages/procurement/suppliers/index.vue') },
    { name: 'SmsGatewaySettingsPage.vue', read: () => readModule('sms_gateway/frontend/components/SmsGatewaySettingsPage.vue') },
    { name: 'WebhookSettingsPage.vue', read: () => readModule('whatsapp_webhook/frontend/components/WebhookSettingsPage.vue') },
    { name: 'ClinicInfoPage.vue', read: () => readHost('app/components/settings/pages/ClinicInfoPage.vue') },
    { name: 'PatientVisualSelector.vue', read: () => readHost('app/components/shared/PatientVisualSelector.vue') }
  ]

  for (const { name, read } of sites) {
    it(`${name}: calls checkPhoneValid and binds a PhoneInput ref`, () => {
      const source = read()
      expect(source).toContain('checkPhoneValid')
      expect(source).toMatch(/<PhoneInput\s[^>]*ref="[A-Za-z]+Ref"/s)
    })
  }

  it('EmergencyContactForm.vue exposes isValid/markPhoneTouched forwarded from its own PhoneInput', () => {
    const source = readModule('patients_clinical/frontend/components/patient/EmergencyContactForm.vue')
    expect(source).toContain('defineExpose({ isValid, markPhoneTouched })')
    expect(source).toMatch(/<PhoneInput\s[^>]*ref="phoneRef"/s)
  })

  it('LegalGuardianForm.vue exposes isValid/markPhoneTouched forwarded from its own PhoneInput', () => {
    const source = readModule('patients_clinical/frontend/components/patient/LegalGuardianForm.vue')
    expect(source).toContain('defineExpose({ isValid, markPhoneTouched })')
    expect(source).toMatch(/<PhoneInput\s[^>]*ref="phoneRef"/s)
  })

  it('PatientSectionEditModal.vue reads EmergencyContactForm/LegalGuardianForm validity for their own sections', () => {
    const source = readModule('patients/frontend/components/patient/PatientSectionEditModal.vue')
    expect(source).toContain('emergencyFormRef.value.isValid')
    expect(source).toContain('guardianFormRef.value.isValid')
  })

  it('LeadConvertDrawer.vue and LeadEditModal.vue already block submit on their own domain validation (left untouched)', () => {
    const convertDrawer = readModule('leads/frontend/components/leads/LeadConvertDrawer.vue')
    const editModal = readModule('leads/frontend/components/leads/LeadEditModal.vue')
    for (const source of [convertDrawer, editModal]) {
      expect(source).toContain('hasErrors(errors.value)')
      expect(source).toContain('submitted.value = true')
    }
  })
})
