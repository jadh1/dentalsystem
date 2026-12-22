import { existsSync, readFileSync } from 'node:fs'
import { describe, expect, it } from 'vitest'

// GitHub #141: a fresh patient search could replace `patientOptions` with
// results that exclude the already-selected patient, and Nuxt UI's
// `USelectMenu` falls back to rendering the raw model value (a UUID) when
// no item matches it. The fix keeps the selected label in its own ref,
// always present in the rendered `items`, independent of the live search.

// Mirrors vitest.config.ts's own moduleLayersPath resolution — see
// dropdown-explicit-unset-state.test.ts's identical comment for why this
// isn't fileURLToPath(new URL(..., import.meta.url)) anymore.
const moduleLayersPath = existsSync('/module_layers')
  ? '/module_layers'
  : `${process.cwd()}/../backend/app/modules`

const source = readFileSync(
  `${moduleLayersPath}/imaging_viewer/frontend/pages/imaging/index.vue`,
  'utf-8'
)

describe('imaging/index.vue patient-picker label stability', () => {
  it('keeps the selected option separate from the transient search results', () => {
    expect(source).toContain('const selectedPatientOption = ref<PatientOption | null>(null)')
    // The search function must only ever touch `patientOptions`, never
    // the selected-option ref — otherwise a search result set could
    // still clobber the active selection's own label.
    const searchFn = source.slice(
      source.indexOf('async function searchPatients'),
      source.indexOf('async function searchPatients') + 700
    )
    expect(searchFn).not.toContain('selectedPatientOption.value =')
  })

  it('renders the union of search results and the selected option, deduped by id', () => {
    const block = source.slice(
      source.indexOf('const displayedPatientOptions = computed'),
      source.indexOf('const displayedPatientOptions = computed') + 400
    )
    expect(block).toMatch(/patientOptions\.value\.some\(o => o\.value === selected\.value\)/)
    expect(source).toContain(':items="displayedPatientOptions"')
  })

  it('re-resolves the label on every patientId change, not just initial setup', () => {
    expect(source).toMatch(/watch\(patientId, \(id\) => \{\s*\n\s*if \(id\) void resolvePickedName\(id\)/)
  })

  it('discards stale search and resolve responses via a monotonic request id', () => {
    expect(source).toContain('let searchRequestId = 0')
    expect(source).toContain('let resolveRequestId = 0')
    expect(source).toMatch(/if \(requestId !== searchRequestId\) return/)
    expect(source).toMatch(/if \(requestId !== resolveRequestId\) return/)
  })

  it('never falls back to the raw id as a label on a failed resolve', () => {
    const catchBlock = source.slice(
      source.indexOf('async function resolvePickedName'),
      source.indexOf('async function resolvePickedName') + 900
    )
    expect(catchBlock).toContain('t(\'imagingViewer.list.unknownPatient\')')
  })
})
