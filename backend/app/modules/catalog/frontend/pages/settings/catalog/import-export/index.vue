<script setup lang="ts">
import type { CatalogImportReport } from '~~/app/types'
import { PERMISSIONS } from '~~/app/config/permissions'
import { errorMessage } from '~~/app/utils/error'

/**
 * /settings/catalog/import-export — the catalog-only CSV/XLSX round
 * trip (GitHub #51, DF-50 · B11): export, edit in a spreadsheet,
 * reimport. Wraps POST /api/v1/catalog/items/import.csv in two steps
 * (check = dry run, commit = write) exactly like the patients importer;
 * validation and the create/update resolution stay on the server.
 */

definePageMeta({ middleware: ['auth'] })

const { t } = useI18n()
const { formatDateTime } = useOrgDateTime()
const { can } = usePermissions()
const csvImport = useCatalogCsvImport()

const canWrite = computed(() => can(PERMISSIONS.catalog.write))

const file = ref<File | null>(null)
const report = ref<CatalogImportReport | null>(null)
const result = ref<CatalogImportReport | null>(null)
const checking = ref(false)
const importing = ref(false)
const fileError = ref('')
const exportingCsv = ref(false)
const exportingXlsx = ref(false)
const inputKey = ref(0)
const historyExpanded = ref(false)
const historyLoading = ref(false)

async function handleExport(format: 'csv' | 'xlsx') {
  const busy = format === 'csv' ? exportingCsv : exportingXlsx
  busy.value = true
  try {
    await csvImport.downloadExport(format)
  } catch (e) {
    fileError.value = errorMessage(e, t('catalogImport.importFailed'))
  } finally {
    busy.value = false
  }
}

function onFileChange(evt: Event) {
  const input = evt.target as HTMLInputElement
  file.value = input.files?.[0] ?? null
  report.value = null
  result.value = null
  fileError.value = ''
}

async function handleCheck() {
  if (!file.value) return
  checking.value = true
  fileError.value = ''
  try {
    report.value = await csvImport.check(file.value)
  } catch (e) {
    fileError.value = errorMessage(e, t('catalogImport.importFailed'))
  } finally {
    checking.value = false
  }
}

async function handleCommit() {
  if (!file.value) return
  importing.value = true
  fileError.value = ''
  try {
    result.value = await csvImport.commit(file.value)
    report.value = null
    file.value = null
    inputKey.value += 1
    if (historyExpanded.value) await loadHistory()
  } catch (e) {
    fileError.value = errorMessage(e, t('catalogImport.importFailed'))
  } finally {
    importing.value = false
  }
}

function resetForAnotherImport() {
  result.value = null
  report.value = null
  file.value = null
  inputKey.value += 1
}

async function loadHistory() {
  historyLoading.value = true
  try {
    await csvImport.fetchHistory()
  } finally {
    historyLoading.value = false
  }
}

async function toggleHistory() {
  historyExpanded.value = !historyExpanded.value
  if (historyExpanded.value && csvImport.history.value.length === 0) {
    await loadHistory()
  }
}
</script>

<template>
  <div class="space-y-6">
    <div>
      <SettingsBackLink
        to="/settings/catalog"
        :label="t('catalog.title')"
      />
      <h1 class="text-display text-default">
        {{ t('catalogImport.title') }}
      </h1>
      <p class="text-caption text-subtle mt-1">
        {{ t('catalogImport.description') }}
      </p>
    </div>

    <!-- Export -->
    <UCard>
      <template #header>
        <h3 class="font-semibold text-default">
          {{ t('common.export') }}
        </h3>
      </template>
      <div class="flex flex-wrap gap-3">
        <UButton
          icon="i-lucide-download"
          variant="outline"
          :loading="exportingCsv"
          data-testid="export-csv-button"
          @click="handleExport('csv')"
        >
          {{ t('catalogImport.exportCsv') }}
        </UButton>
        <UButton
          icon="i-lucide-download"
          variant="outline"
          :loading="exportingXlsx"
          data-testid="export-xlsx-button"
          @click="handleExport('xlsx')"
        >
          {{ t('catalogImport.exportXlsx') }}
        </UButton>
      </div>
    </UCard>

    <!-- Import -->
    <UCard v-if="canWrite">
      <template #header>
        <h3 class="font-semibold text-default">
          {{ t('catalogImport.uploadTitle') }}
        </h3>
      </template>

      <div
        v-if="!result"
        class="space-y-4"
      >
        <p class="text-caption text-subtle">
          {{ t('catalogImport.uploadHelp') }}
        </p>

        <UFormField :label="t('catalogImport.chooseFile')">
          <UInput
            :key="inputKey"
            type="file"
            accept=".csv,.xlsx"
            class="w-full"
            data-testid="import-file-input"
            @change="onFileChange"
          />
        </UFormField>

        <p
          v-if="fileError"
          class="text-sm text-danger-accent"
        >
          {{ fileError }}
        </p>

        <div class="flex gap-2">
          <UButton
            icon="i-lucide-search-check"
            :disabled="!file"
            :loading="checking"
            data-testid="check-file-button"
            @click="handleCheck"
          >
            {{ t('catalogImport.check') }}
          </UButton>
        </div>

        <!-- Dry-run report -->
        <div
          v-if="report"
          class="rounded-lg border border-default p-4 space-y-3"
          data-testid="import-report"
        >
          <div class="grid grid-cols-3 gap-4 text-center">
            <div>
              <p class="text-xl font-semibold text-default">
                {{ report.total }}
              </p>
              <p class="text-caption text-subtle">
                {{ t('catalogImport.total') }}
              </p>
            </div>
            <div>
              <p class="text-xl font-semibold text-success-accent">
                {{ report.to_create }}
              </p>
              <p class="text-caption text-subtle">
                {{ t('catalogImport.toCreate') }}
              </p>
            </div>
            <div>
              <p class="text-xl font-semibold text-info-accent">
                {{ report.to_update }}
              </p>
              <p class="text-caption text-subtle">
                {{ t('catalogImport.toUpdate') }}
              </p>
            </div>
          </div>

          <div v-if="report.errors.length > 0">
            <p class="text-sm font-medium text-danger-accent mb-2">
              {{ t('catalogImport.errorsFound') }} ({{ report.errors.length }})
            </p>
            <ul class="space-y-1 max-h-48 overflow-y-auto text-sm">
              <li
                v-for="(err, idx) in report.errors"
                :key="idx"
                class="text-danger-accent"
              >
                {{ t('catalogImport.row') }} {{ err.row }}: {{ err.message }}
              </li>
            </ul>
          </div>
          <p
            v-else
            class="text-sm text-success-accent"
          >
            {{ t('catalogImport.noErrors') }}
          </p>

          <div class="flex justify-end">
            <UButton
              icon="i-lucide-check"
              :loading="importing"
              :disabled="report.to_create + report.to_update === 0"
              data-testid="commit-import-button"
              @click="handleCommit"
            >
              {{ t('catalogImport.commit') }}
            </UButton>
          </div>
        </div>
      </div>

      <!-- Done state -->
      <div
        v-else
        class="space-y-4"
        data-testid="import-result"
      >
        <UAlert
          color="success"
          variant="subtle"
          icon="i-lucide-check-circle-2"
          :title="t('catalogImport.importSuccess')"
          :description="`${t('catalogImport.created')}: ${result.created} · ${t('catalogImport.updated')}: ${result.updated}`"
        />
        <UButton
          variant="outline"
          icon="i-lucide-rotate-ccw"
          @click="resetForAnotherImport"
        >
          {{ t('catalogImport.uploadTitle') }}
        </UButton>
      </div>
    </UCard>

    <!-- History -->
    <UCard>
      <template #header>
        <button
          type="button"
          class="flex items-center justify-between w-full"
          @click="toggleHistory"
        >
          <h3 class="font-semibold text-default">
            {{ t('catalogImport.historyTitle') }}
          </h3>
          <UIcon
            :name="historyExpanded ? 'i-lucide-chevron-up' : 'i-lucide-chevron-down'"
            class="w-4 h-4 text-muted"
          />
        </button>
      </template>

      <div v-if="historyExpanded">
        <div
          v-if="historyLoading"
          class="space-y-2"
        >
          <USkeleton class="h-10 w-full" />
          <USkeleton class="h-10 w-full" />
        </div>
        <div
          v-else-if="csvImport.history.value.length === 0"
          class="text-center py-4 text-muted"
        >
          {{ t('catalogImport.noHistory') }}
        </div>
        <table
          v-else
          class="w-full text-sm"
        >
          <tbody class="divide-y divide-[var(--color-border-subtle)]">
            <tr
              v-for="log in csvImport.history.value"
              :key="log.id"
            >
              <td class="py-2 text-subtle">
                {{ formatDateTime(log.created_at) }}
              </td>
              <td class="py-2 uppercase text-xs text-muted">
                {{ log.source }}
              </td>
              <td class="py-2 text-success-accent">
                +{{ log.created_count }}
              </td>
              <td class="py-2 text-info-accent">
                ~{{ log.updated_count }}
              </td>
              <td class="py-2 text-danger-accent">
                {{ log.error_count }} {{ t('catalogImport.errorsFound').toLowerCase() }}
              </td>
            </tr>
          </tbody>
        </table>
      </div>
    </UCard>
  </div>
</template>
