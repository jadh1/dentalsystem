import { existsSync, readFileSync } from 'node:fs'
import { describe, expect, it } from 'vitest'

// GitHub #137: a USelect/USelectMenu with an unset (`undefined`/`''`)
// model value and no `:placeholder` renders a bare nonbreaking space
// (Nuxt UI's own Select.vue/SelectMenu.vue fallback) — indistinguishable
// from "still loading" or a real, blank answer. Each of the three
// screens below needs an explicit, translated prompt instead.

// Mirrors vitest.config.ts's own moduleLayersPath resolution (same
// convention as dropdown-width-convention.test.ts/uinput-width-
// convention.test.ts) — the previous `fileURLToPath(new URL(...,
// import.meta.url))` fallback threw "The URL must be of scheme file" on
// GitHub Actions runners specifically (never reproduced in the Docker
// dev environment, where /module_layers always exists and the fallback
// branch never executes at all) — process.cwd() avoids the import.meta.url
// scheme dependency entirely.
const moduleLayersPath = existsSync('/module_layers')
  ? '/module_layers'
  : `${process.cwd()}/../backend/app/modules`

describe('explicit unset-state prompts on previously placeholder-less selects', () => {
  it('PatientSectionEditModal.vue: national_id_type select has a placeholder', () => {
    const source = readFileSync(
      `${moduleLayersPath}/patients/frontend/components/patient/PatientSectionEditModal.vue`,
      'utf-8'
    )
    const block = source.slice(
      source.indexOf('v-model="demographicsForm.national_id_type"'),
      source.indexOf('v-model="demographicsForm.national_id_type"') + 300
    )
    expect(block).toContain(':placeholder="t(\'patients.nationalIdTypeSelect\')"')
  })

  it('MedicalHistoryForm.vue: alcohol_consumption select has a "not recorded" placeholder, not a selectable option', () => {
    const source = readFileSync(
      `${moduleLayersPath}/patients_clinical/frontend/components/patient/MedicalHistoryForm.vue`,
      'utf-8'
    )
    const block = source.slice(
      source.indexOf('v-model="localData.alcohol_consumption"'),
      source.indexOf('v-model="localData.alcohol_consumption"') + 300
    )
    expect(block).toContain(':placeholder="t(\'patients.medicalHistory.alcohol.notRecorded\')"')
    // "Not recorded" must stay a placeholder, never a real option value —
    // conflating it with the clinical answer "none" would corrupt data.
    expect(source).not.toMatch(/alcohol\.notRecorded.*value:/)
  })

  it('OrganizationFinancialPage.vue: secondary_currency select explains an empty value, not just a blank trigger', () => {
    const source = readFileSync(
      `${process.cwd()}/app/components/settings/pages/OrganizationFinancialPage.vue`,
      'utf-8'
    )
    const block = source.slice(
      source.indexOf('v-model="form.secondary_currency"'),
      source.indexOf('v-model="form.secondary_currency"') + 400
    )
    expect(block).toContain(':placeholder="t(\'settings.organizationFinancial.secondaryCurrencyPlaceholder\')"')
  })
})
