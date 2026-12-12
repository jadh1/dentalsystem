<script setup lang="ts">
import { PERMISSIONS } from '~~/app/config/permissions'
import { errorMessage } from '~~/app/utils/error'
import {
  CSV_IMPORT_COLUMNS,
  CSV_IMPORT_MAX_ROWS,
  CSV_IMPORT_REQUIRED_COLUMNS,
  csvImportTemplate,
  errorReportCsv,
  usePatientCsvImport,
  type CsvRowDuplicate,
  type PatientCsvColumnMapping,
  type PatientImportReport,
  type PatientImportLogResponse
} from '../../composables/usePatientCsvImport'

/** Mapping-UI target fields: the known columns plus the synthetic
 * ``full_name`` the server also accepts (splits into first/last). */
const MAPPING_TARGET_FIELDS = [...CSV_IMPORT_COLUMNS, 'full_name'] as const

/**
 * /patients/import — CSV patient import (#819).
 *
 * Wraps ``POST /api/v1/patients/import.csv`` in three steps: check the
 * file (the endpoint's dry run, nothing written), confirm, and show what
 * was created. Validation, duplicate detection and the caps all live on
 * the server; this page only presents the report.
 */

definePageMeta({ middleware: ['auth'] })

const { t } = useI18n()
const { formatDateTime } = useOrgDateTime()
const { can } = usePermissions()
const csvImport = usePatientCsvImport()

if (!can(PERMISSIONS.patients.write)) {
  await navigateTo('/patients')
}

const optionalColumns = CSV_IMPORT_COLUMNS.filter(
  c => !(CSV_IMPORT_REQUIRED_COLUMNS as readonly string[]).includes(c)
)

const file = ref<File | null>(null)
const report = ref<PatientImportReport | null>(null)
const result = ref<PatientImportReport | null>(null)
const allowDuplicates = ref(false)
const checking = ref(false)
const importing = ref(false)
const fileError = ref('')
// Task 11: server-side column mapping. Populated when check() reports
// detected_headers — the file's own headers don't resolve to known
// columns on their own, so one USelect per header lets the user pick
// (or ignore) a target before re-checking with columnMapping.
const pendingHeaders = ref<string[]>([])
const headerMapping = ref<Record<string, string>>({})
// The mapping that produced the current report.value — commit() must
// reuse it: each HTTP call re-uploads the raw file and re-validates it
// from scratch, so without this a mapped file would resolve to
// detected_headers all over again on commit and silently create
// nothing.
const appliedColumnMapping = ref<PatientCsvColumnMapping | undefined>(undefined)

const mappingFieldOptions = computed(() => [
  { label: t('patients.import.mapping.ignore'), value: '' },
  ...MAPPING_TARGET_FIELDS.map(field => ({
    label: t(`patients.import.mapping.fields.${field}`),
    value: field
  }))
])

/** Only the headers the user actually mapped (not left as "ignore"). */
function buildColumnMapping(): PatientCsvColumnMapping | undefined {
  const mapping: Record<string, string> = {}
  for (const header of pendingHeaders.value) {
    const target = headerMapping.value[header]
    if (target) mapping[header] = target
  }
  return Object.keys(mapping).length ? mapping : undefined
}

function applyDetectedHeaders(nextReport: PatientImportReport) {
  const detected = nextReport.detected_headers
  if (!detected || detected.length === 0) {
    pendingHeaders.value = []
    return
  }
  pendingHeaders.value = detected
  const next = { ...headerMapping.value }
  for (const header of detected) {
    if (!(header in next)) next[header] = ''
  }
  headerMapping.value = next
}
// Bumped to remount the file input, which is the only way to clear it.
const inputKey = ref(0)
// Import history panel state
const historyExpanded = ref(false)
const historyLoading = ref(false)
const historyPage = ref(1)
const historyPageSize = ref(20)
const historyTotal = ref(0)
const historyItems = ref<PatientImportLogResponse[]>([])

// Fetch import history on mount
onMounted(async () => {
  await loadHistory()
})

async function loadHistory(page: number = 1) {
  historyLoading.value = true
  try {
    const { history, total } = await csvImport.fetchHistory(page, historyPageSize.value)
    historyItems.value = history.value
    historyTotal.value = total
    historyPage.value = page
  } catch (err: unknown) {
    console.error('Failed to load import history:', err)
  } finally {
    historyLoading.value = false
  }
}

function onFileChange(evt: Event) {
  const input = evt.target as HTMLInputElement
  file.value = input.files?.[0] ?? null
  // A report (and any pending column mapping) belongs to the file it
  // was made from.
  report.value = null
  allowDuplicates.value = false
  fileError.value = ''
  pendingHeaders.value = []
  appliedColumnMapping.value = undefined
  headerMapping.value = {}
}

async function check() {
  if (!file.value) return
  checking.value = true
  fileError.value = ''
  report.value = null
  try {
    report.value = await csvImport.check(file.value)
    appliedColumnMapping.value = undefined
    applyDetectedHeaders(report.value)
  } catch (err: unknown) {
    fileError.value = errorMessage(err, t('patients.import.checkFailed'))
  } finally {
    checking.value = false
  }
}

/** Re-check with the user's chosen mapping once detected_headers was shown. */
async function confirmMapping() {
  if (!file.value) return
  checking.value = true
  fileError.value = ''
  try {
    const mapping = buildColumnMapping()
    report.value = await csvImport.check(file.value, mapping)
    appliedColumnMapping.value = mapping
    applyDetectedHeaders(report.value)
  } catch (err: unknown) {
    fileError.value = errorMessage(err, t('patients.import.checkFailed'))
  } finally {
    checking.value = false
  }
}

/** Rows the commit will create: valid ones, minus duplicates unless allowed. */
const toCreate = computed(() => {
  if (!report.value) return 0
  return allowDuplicates.value
    ? report.value.valid
    : report.value.valid - report.value.duplicates.length
})

async function commit() {
  if (!file.value || !toCreate.value) return
  importing.value = true
  fileError.value = ''
  try {
    result.value = await csvImport.commit(file.value, allowDuplicates.value, appliedColumnMapping.value)
    report.value = null
    // Refresh history to show the newly completed import
    await loadHistory()
  } catch (err: unknown) {
    fileError.value = errorMessage(err, t('patients.import.commitFailed'))
  } finally {
    importing.value = false
  }
}

function reset() {
  file.value = null
  report.value = null
  result.value = null
  allowDuplicates.value = false
  fileError.value = ''
  inputKey.value++
  pendingHeaders.value = []
  appliedColumnMapping.value = undefined
  headerMapping.value = {}
}

function downloadTemplate() {
  const blob = new Blob([csvImportTemplate()], { type: 'text/csv;charset=utf-8' })
  const url = window.URL.createObjectURL(blob)
  const link = document.createElement('a')
  link.href = url
  link.download = 'patients_template.csv'
  document.body.appendChild(link)
  link.click()
  document.body.removeChild(link)
  window.URL.revokeObjectURL(url)
}

function downloadErrorReport() {
  if (!report.value) return
  const blob = new Blob([errorReportCsv(report.value)], { type: 'text/csv;charset=utf-8' })
  const url = window.URL.createObjectURL(blob)
  const link = document.createElement('a')
  link.href = url
  link.download = 'patients_import_errors.csv'
  document.body.appendChild(link)
  link.click()
  document.body.removeChild(link)
  window.URL.revokeObjectURL(url)
}

function matchedOnLabel(dup: CsvRowDuplicate): string {
  if (dup.matched_on === 'national_id') return t('patients.import.matchedOn.nationalId')
  if (dup.matched_on === 'email+date_of_birth') return t('patients.import.matchedOn.emailAndBirthDate')
  if (dup.matched_on === 'same_file') return t('patients.import.matchedOn.sameFile')
  return dup.matched_on
}
</script>

<template>
  <div class="container mx-auto p-4 space-y-4 max-w-4xl">
    <div>
      <UButton
        to="/patients"
        variant="link"
        color="neutral"
        icon="i-lucide-arrow-left"
        class="px-0"
      >
        {{ t('patients.import.back') }}
      </UButton>
      <PageHeader
        :title="t('patients.import.title')"
        :subtitle="t('patients.import.subtitle')"
      />
    </div>

    <!-- Done -->
    <UCard v-if="result">
      <div class="space-y-4">
        <UAlert
          color="success"
          variant="subtle"
          icon="i-lucide-circle-check"
          :title="t('patients.import.done.title')"
          :description="t('patients.import.done.summary', { created: result.created, skipped: result.skipped })"
        />
        <p
          v-if="result.errors.length"
          class="text-sm text-subtle"
        >
          {{ t('patients.import.done.notImported', { count: result.errors.length }) }}
        </p>
        <div class="flex flex-wrap gap-2">
          <UButton
            to="/patients"
            color="primary"
          >
            {{ t('patients.import.done.goToList') }}
          </UButton>
          <UButton
            variant="soft"
            color="neutral"
            @click="reset"
          >
            {{ t('patients.import.done.another') }}
          </UButton>
        </div>
      </div>
    </UCard>

    <template v-else>
      <!-- Upload -->
      <UCard>
        <div class="space-y-4">
          <div class="space-y-2 text-sm">
            <h2 class="text-h2">
              {{ t('patients.import.format.title') }}
            </h2>
            <p>
              {{ t('patients.import.format.required') }}
              <code
                v-for="column in CSV_IMPORT_REQUIRED_COLUMNS"
                :key="column"
                class="mx-0.5"
              >{{ column }}</code>
            </p>
            <p>
              {{ t('patients.import.format.optional') }}
              <code
                v-for="column in optionalColumns"
                :key="column"
                class="mx-0.5"
              >{{ column }}</code>
            </p>
            <p class="text-subtle">
              {{ t('patients.import.format.rules') }}
            </p>
            <p class="text-subtle">
              {{ t('patients.import.format.limits', { rows: CSV_IMPORT_MAX_ROWS }) }}
            </p>
            <UButton
              variant="soft"
              color="neutral"
              size="sm"
              icon="i-lucide-download"
              @click="downloadTemplate"
            >
              {{ t('patients.import.format.template') }}
            </UButton>
          </div>

          <UFormField :label="t('patients.import.file')">
            <UInput
              :key="inputKey"
              class="w-full"
              type="file"
              accept=".csv,.xlsx,text/csv,application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
              :aria-label="t('patients.import.file')"
              @change="onFileChange"
            />
          </UFormField>

          <UAlert
            v-if="fileError"
            color="error"
            variant="subtle"
            icon="i-lucide-circle-alert"
            :description="fileError"
          />

          <UButton
            color="primary"
            icon="i-lucide-file-search"
            :disabled="!file"
            :loading="checking"
            @click="check"
          >
            {{ t('patients.import.check') }}
          </UButton>
        </div>
      </UCard>

      <!-- Column mapping (Task 11): shown when the file's own headers
           don't resolve to known columns on their own. -->
      <UCard v-if="pendingHeaders.length">
        <div class="space-y-4">
          <h2 class="text-h2">
            {{ t('patients.import.mapping.title') }}
          </h2>
          <p class="text-sm text-subtle">
            {{ t('patients.import.mapping.description') }}
          </p>

          <div class="grid gap-3 sm:grid-cols-2">
            <UFormField
              v-for="header in pendingHeaders"
              :key="header"
              :label="header"
            >
              <USelect
                v-model="headerMapping[header]"
                class="w-full"
                :items="mappingFieldOptions"
                value-key="value"
                label-key="label"
              />
            </UFormField>
          </div>

          <UButton
            color="primary"
            icon="i-lucide-check"
            :loading="checking"
            @click="confirmMapping"
          >
            {{ t('patients.import.mapping.confirm') }}
          </UButton>
        </div>
      </UCard>

      <!-- Import history -->
      <UCard>
        <template #header>
          <button
            class="flex w-full items-center justify-between gap-2 text-start"
            @click="historyExpanded = !historyExpanded"
          >
            <h2 class="text-h2">
              {{ t('patients.import.history.title') }}
            </h2>
            <UIcon
              :name="historyExpanded ? 'i-lucide-chevron-up' : 'i-lucide-chevron-down'"
              class="shrink-0"
            />
          </button>
        </template>

        <div
          v-if="historyExpanded"
          class="space-y-4"
        >
          <div
            v-if="historyLoading"
            class="text-center text-sm text-subtle py-4"
          >
            {{ t('patients.import.history.loading') }}
          </div>
          <div
            v-else-if="historyItems.length === 0"
            class="text-center text-sm text-subtle py-4"
          >
            {{ t('patients.import.history.empty') }}
          </div>
          <div
            v-else
            class="overflow-x-auto"
          >
            <table class="w-full text-sm">
              <thead>
                <tr class="border-b border-default">
                  <th class="px-3 py-2 text-start font-medium">
                    {{ t('patients.import.history.date') }}
                  </th>
                  <th class="px-3 py-2 text-start font-medium">
                    {{ t('patients.import.history.source') }}
                  </th>
                  <th class="px-3 py-2 text-center font-medium">
                    {{ t('patients.import.history.total') }}
                  </th>
                  <th class="px-3 py-2 text-center font-medium">
                    {{ t('patients.import.history.created') }}
                  </th>
                  <th class="px-3 py-2 text-center font-medium">
                    {{ t('patients.import.history.skipped') }}
                  </th>
                  <th class="px-3 py-2 text-center font-medium">
                    {{ t('patients.import.history.errors') }}
                  </th>
                </tr>
              </thead>
              <tbody>
                <tr
                  v-for="item in historyItems"
                  :key="item.id"
                  class="border-b border-default hover:bg-gray-50 dark:hover:bg-gray-900/50"
                >
                  <td class="px-3 py-2">
                    {{ formatDateTime(item.created_at) }}
                  </td>
                  <td class="px-3 py-2">
                    {{ item.source }}
                  </td>
                  <td class="px-3 py-2 text-center">
                    {{ item.total_rows }}
                  </td>
                  <td class="px-3 py-2 text-center text-green-600 dark:text-green-400">
                    {{ item.created_count }}
                  </td>
                  <td class="px-3 py-2 text-center text-yellow-600 dark:text-yellow-400">
                    {{ item.skipped_count }}
                  </td>
                  <td class="px-3 py-2 text-center text-red-600 dark:text-red-400">
                    {{ item.error_count }}
                  </td>
                </tr>
              </tbody>
            </table>
          </div>
        </div>
      </UCard>

      <!-- Report (dry run) -->
      <UCard v-if="report && !pendingHeaders.length">
        <div class="space-y-4">
          <h2 class="text-h2">
            {{ t('patients.import.report.title') }}
          </h2>
          <dl class="grid grid-cols-2 sm:grid-cols-4 gap-3">
            <div>
              <dt class="text-xs text-subtle">
                {{ t('patients.import.report.total') }}
              </dt>
              <dd class="text-lg font-semibold">
                {{ report.total }}
              </dd>
            </div>
            <div>
              <dt class="text-xs text-subtle">
                {{ t('patients.import.report.valid') }}
              </dt>
              <dd class="text-lg font-semibold">
                {{ report.valid }}
              </dd>
            </div>
            <div>
              <dt class="text-xs text-subtle">
                {{ t('patients.import.report.errors') }}
              </dt>
              <dd class="text-lg font-semibold">
                {{ report.errors.length }}
              </dd>
            </div>
            <div>
              <dt class="text-xs text-subtle">
                {{ t('patients.import.report.duplicates') }}
              </dt>
              <dd class="text-lg font-semibold">
                {{ report.duplicates.length }}
              </dd>
            </div>
          </dl>

          <div
            v-if="report.errors.length"
            class="space-y-2"
          >
            <h3 class="font-medium">
              {{ t('patients.import.report.errorsTitle') }}
            </h3>
            <p class="text-sm text-subtle">
              {{ t('patients.import.report.errorsHint') }}
            </p>
            <ul class="text-sm divide-y divide-default border border-default rounded-md">
              <li
                v-for="error in report.errors"
                :key="`e-${error.row}`"
                class="px-3 py-2 flex gap-3"
              >
                <span class="text-subtle shrink-0">{{ t('patients.import.report.row', { row: error.row }) }}</span>
                <span class="break-words min-w-0">{{ error.message }}</span>
              </li>
            </ul>
            <UButton
              variant="soft"
              color="neutral"
              size="sm"
              icon="i-lucide-download"
              @click="downloadErrorReport"
            >
              {{ t('patients.import.report.downloadErrors') }}
            </UButton>
          </div>

          <div
            v-if="report.duplicates.length"
            class="space-y-2"
          >
            <h3 class="font-medium">
              {{ t('patients.import.report.duplicatesTitle') }}
            </h3>
            <ul class="text-sm divide-y divide-default border border-default rounded-md">
              <li
                v-for="dup in report.duplicates"
                :key="`d-${dup.row}`"
                class="px-3 py-2 flex flex-wrap gap-x-3 gap-y-1"
              >
                <span class="text-subtle shrink-0">{{ t('patients.import.report.row', { row: dup.row }) }}</span>
                <span>{{ matchedOnLabel(dup) }}</span>
                <NuxtLink
                  v-if="dup.patient_id"
                  :to="`/patients/${dup.patient_id}`"
                  target="_blank"
                  class="text-primary underline"
                >
                  {{ t('patients.import.report.openPatient') }}
                </NuxtLink>
              </li>
            </ul>
            <UCheckbox
              v-model="allowDuplicates"
              :label="t('patients.import.report.allowDuplicates')"
              :description="t('patients.import.report.allowDuplicatesHelp')"
            />
          </div>

          <div
            v-if="report.phone_format_warnings?.length"
            class="space-y-2"
          >
            <h3 class="font-medium">
              {{ t('patients.import.report.phoneWarningsTitle') }}
            </h3>
            <p class="text-sm text-subtle">
              {{ t('patients.import.report.phoneWarningsHint') }}
            </p>
            <ul class="text-sm divide-y divide-default border border-warning-accent/40 rounded-md">
              <li
                v-for="warning in report.phone_format_warnings"
                :key="`w-${warning.row}`"
                class="px-3 py-2 flex gap-3"
              >
                <span class="text-subtle shrink-0">{{ t('patients.import.report.row', { row: warning.row }) }}</span>
                <span class="break-words min-w-0">{{ warning.message }}</span>
              </li>
            </ul>
          </div>

          <UAlert
            v-if="!toCreate"
            color="warning"
            variant="subtle"
            icon="i-lucide-triangle-alert"
            :description="t('patients.import.report.nothingToImport')"
          />
          <UButton
            v-else
            color="primary"
            icon="i-lucide-upload"
            :loading="importing"
            @click="commit"
          >
            {{ t('patients.import.report.commit', { count: toCreate }) }}
          </UButton>
        </div>
      </UCard>
    </template>
  </div>
</template>
