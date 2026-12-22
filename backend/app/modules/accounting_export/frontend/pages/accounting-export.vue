<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { PERMISSIONS } from '~~/app/config/permissions'
import { errorDetail } from '~~/app/utils/error'
import { toISODate } from '~~/app/utils/wallClock'
import { useAccountingExport, type ExportFilters, type ExportPreview } from '../composables/useAccountingExport'

definePageMeta({ middleware: ['auth'] })

const { t } = useI18n()
const { can } = usePermissions()
const exportApi = useAccountingExport()

if (!can(PERMISSIONS.accountingExport.read)) {
  await navigateTo('/')
}

// --- Date presets (computed client-side; backend only takes concrete dates) ---
type Preset = { key: string, range: () => { from: string, to: string } }
const now = new Date()
const y = now.getFullYear()
const m = now.getMonth()
const q = Math.floor(m / 3)
const presets: Preset[] = [
  { key: 'currentMonth', range: () => ({ from: toISODate(new Date(y, m, 1)), to: toISODate(new Date(y, m + 1, 0)) }) },
  { key: 'previousMonth', range: () => ({ from: toISODate(new Date(y, m - 1, 1)), to: toISODate(new Date(y, m, 0)) }) },
  { key: 'currentQuarter', range: () => ({ from: toISODate(new Date(y, q * 3, 1)), to: toISODate(new Date(y, q * 3 + 3, 0)) }) },
  { key: 'previousQuarter', range: () => ({ from: toISODate(new Date(y, q * 3 - 3, 1)), to: toISODate(new Date(y, q * 3, 0)) }) },
  { key: 'yearToDate', range: () => ({ from: toISODate(new Date(y, 0, 1)), to: toISODate(now) }) },
  { key: 'custom', range: () => ({ from: dateFrom.value, to: dateTo.value }) },
  // GitHub #200: unbounded output must be an explicit, deliberate choice —
  // clearing a custom date used to silently drop that bound instead.
  { key: 'allTime', range: () => ({ from: '', to: '' }) }
]
const presetOptions = computed(() =>
  presets.map(p => ({ value: p.key, label: t(`accountingExport.presets.${p.key}`) }))
)

const selectedPreset = ref('previousMonth')
const dateFrom = ref('')
const dateTo = ref('')
// GitHub #199: "invoice" (default) keeps the existing issuance-cohort
// behavior; "transaction" reports a real cash period instead.
const periodBasis = ref<'invoice' | 'transaction'>('invoice')
const periodBasisOptions = computed(() => [
  { value: 'invoice' as const, label: t('accountingExport.periodBasis.invoice') },
  { value: 'transaction' as const, label: t('accountingExport.periodBasis.transaction') }
])
// DatePicker's v-model is `string | null`; these refs stay plain `string`
// (matching `range.value.from || undefined` below) so this bridge is the
// only place that touches the nullable shape.
const dateFromModel = computed({
  get: () => dateFrom.value || null,
  set: (v: string | null) => { dateFrom.value = v ?? '' }
})
const dateToModel = computed({
  get: () => dateTo.value || null,
  set: (v: string | null) => { dateTo.value = v ?? '' }
})

const range = computed(() => {
  const p = presets.find(x => x.key === selectedPreset.value)!
  return p.range()
})
const isCustom = computed(() => selectedPreset.value === 'custom')

const preview = ref<ExportPreview | null>(null)
// GitHub #200: the exact filters the currently-shown `preview` was run
// with — never re-derived from live state. `download()` submits this
// snapshot, never a freshly-rebuilt `currentFilters` that may have
// changed since the preview was reviewed.
const previewFilters = ref<ExportFilters | null>(null)
const previewError = ref<string | null>(null)
const loadingPreview = ref(false)
const downloading = ref(false)
// Monotonic guard: a slower, superseded preview response must never
// overwrite a newer one (or newer filters) once it finally resolves.
let previewRequestId = 0

// `null` means "no valid selection to preview/download yet" — a custom
// range with either bound still empty, never silently treated as
// unbounded (that's `allTime`'s own, explicit, job).
const currentFilters = computed<ExportFilters | null>(() => {
  const r = range.value
  if (isCustom.value && (!r.from || !r.to)) return null
  return {
    date_from: r.from || undefined,
    date_to: r.to || undefined,
    period_basis: periodBasis.value
  }
})

const canRunPreview = computed(() => currentFilters.value !== null)

// Download stays disabled until a preview actually succeeded AND its own
// snapshot still matches the live selection — any filter change, a
// request still in flight, or a failed refresh all fall through to false.
const canDownload = computed(() => {
  if (!preview.value || !previewFilters.value || !currentFilters.value) return false
  return (
    previewFilters.value.date_from === currentFilters.value.date_from
    && previewFilters.value.date_to === currentFilters.value.date_to
    && previewFilters.value.period_basis === currentFilters.value.period_basis
  )
})

// GitHub #200: any change to the selection invalidates the previous
// preview outright — it must never go on "matching" a different range.
// Bumping `previewRequestId` here too (not just inside `runPreview` itself)
// is required, not optional: without it, a request already in flight when
// the selection changes would still pass its own `requestId` check on
// arrival (no *new* request had started yet to bump the counter) and
// silently repopulate `preview`/`previewFilters` with data for a range the
// user already moved away from.
watch([selectedPreset, dateFrom, dateTo, periodBasis], () => {
  previewRequestId++
  preview.value = null
  previewFilters.value = null
  previewError.value = null
})

async function runPreview() {
  const requestFilters = currentFilters.value
  if (!requestFilters) return
  const requestId = ++previewRequestId
  loadingPreview.value = true
  preview.value = null
  previewFilters.value = null
  previewError.value = null
  try {
    const result = (await exportApi.preview(requestFilters)).data
    if (requestId !== previewRequestId) return // superseded by a newer request
    preview.value = result
    previewFilters.value = requestFilters
  } catch (e: unknown) {
    if (requestId !== previewRequestId) return
    previewError.value = errorDetail(e) ?? String(e)
  } finally {
    if (requestId === previewRequestId) loadingPreview.value = false
  }
}

async function download() {
  if (!canDownload.value || !previewFilters.value) return
  downloading.value = true
  try {
    await exportApi.download(previewFilters.value)
  } finally {
    downloading.value = false
  }
}

const invoiceCols = ['numero', 'fecha_emision', 'cliente', 'nif', 'base', 'cuota_iva', 'total', 'estado']
</script>

<template>
  <div class="container mx-auto p-4 space-y-4 max-w-4xl">
    <h1 class="text-h1">
      {{ t('accountingExport.title') }}
    </h1>
    <p class="text-subtle text-sm">
      {{ t('accountingExport.subtitle') }}
    </p>

    <UCard>
      <div class="flex flex-col sm:flex-row sm:items-end gap-3 flex-wrap">
        <UFormField
          :label="t('accountingExport.period')"
          class="w-full sm:w-auto"
        >
          <USelect
            v-model="selectedPreset"
            :items="presetOptions"
            class="w-full sm:w-56"
          />
        </UFormField>
        <template v-if="isCustom">
          <UFormField
            :label="t('accountingExport.from')"
            class="w-full sm:w-auto"
          >
            <DatePicker v-model="dateFromModel" />
          </UFormField>
          <UFormField
            :label="t('accountingExport.to')"
            class="w-full sm:w-auto"
          >
            <DatePicker v-model="dateToModel" />
          </UFormField>
        </template>
        <UFormField
          :label="t('accountingExport.periodBasis.label')"
          class="w-full sm:w-auto"
        >
          <USelect
            v-model="periodBasis"
            :items="periodBasisOptions"
            class="w-full sm:w-48"
          />
        </UFormField>
        <div class="flex gap-2 w-full sm:w-auto sm:ms-auto">
          <UButton
            icon="i-lucide-eye"
            variant="soft"
            block
            class="sm:w-auto"
            :loading="loadingPreview"
            :disabled="!canRunPreview"
            @click="runPreview"
          >
            {{ t('accountingExport.actions.preview') }}
          </UButton>
          <UButton
            icon="i-lucide-download"
            block
            class="sm:w-auto"
            :loading="downloading"
            :disabled="!canDownload"
            @click="download"
          >
            {{ t('accountingExport.actions.download') }}
          </UButton>
        </div>
      </div>
      <p class="text-caption text-subtle">
        <template v-if="currentFilters && (currentFilters.date_from || currentFilters.date_to)">
          {{ currentFilters.date_from }} — {{ currentFilters.date_to }}
        </template>
        <template v-else-if="currentFilters">
          {{ t('accountingExport.allTimeSelected') }}
        </template>
        <template v-else>
          {{ t('accountingExport.incompleteCustomRange') }}
        </template>
      </p>
    </UCard>

    <p
      v-if="previewError"
      class="text-sm text-[var(--color-danger-text)]"
    >
      {{ previewError }}
    </p>

    <section
      v-if="preview"
      class="space-y-4"
    >
      <div class="grid grid-cols-2 sm:grid-cols-4 gap-2 text-center">
        <UCard :ui="{ body: 'p-2' }">
          <div class="text-h2 tnum">
            {{ preview.invoice_count }}
          </div>
          <div class="text-caption text-subtle">
            {{ t('accountingExport.counters.invoices') }}
          </div>
        </UCard>
        <UCard :ui="{ body: 'p-2' }">
          <div class="text-h2 tnum">
            {{ preview.payment_count }}
          </div>
          <div class="text-caption text-subtle">
            {{ t('accountingExport.counters.payments') }}
          </div>
        </UCard>
        <UCard :ui="{ body: 'p-2' }">
          <div class="text-h2 tnum">
            {{ preview.total_base }}
          </div>
          <div class="text-caption text-subtle">
            {{ t('accountingExport.counters.base') }}
          </div>
        </UCard>
        <UCard :ui="{ body: 'p-2' }">
          <div class="text-h2 tnum">
            {{ preview.total }}
          </div>
          <div class="text-caption text-subtle">
            {{ t('accountingExport.counters.total') }}
          </div>
        </UCard>
      </div>

      <UCard
        v-if="preview.sample_invoices.length"
        :ui="{ body: 'p-0 overflow-x-auto' }"
      >
        <table class="w-full text-sm">
          <thead>
            <tr class="text-start text-subtle">
              <th
                v-for="c in invoiceCols"
                :key="c"
                class="px-2 py-1 whitespace-nowrap"
              >
                {{ t(`accountingExport.cols.${c}`) }}
              </th>
            </tr>
          </thead>
          <tbody>
            <tr
              v-for="(row, i) in preview.sample_invoices"
              :key="i"
              class="border-t"
            >
              <td
                v-for="c in invoiceCols"
                :key="c"
                class="px-2 py-1 whitespace-nowrap"
              >
                {{ row[c] }}
              </td>
            </tr>
          </tbody>
        </table>
      </UCard>
    </section>
  </div>
</template>
