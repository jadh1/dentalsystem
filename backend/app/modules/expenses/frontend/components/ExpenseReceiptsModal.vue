<script setup lang="ts">
/**
 * F6 Task 34. Lists an expense's receipts (GET /{id}/receipts), lets
 * staff upload a new one (POST, magic-byte-validated server-side —
 * PDF/JPEG/PNG only) and download an existing one. Append-only — no
 * replace/delete here, matching the backend (ExpenseReceipt has no
 * such operation at all; see expenses/CLAUDE.md's own Data model
 * section on why receipts are never silently rewritten).
 */
import type { Expense, ExpenseReceipt } from '../composables/useExpenses'
import { errorDetail } from '~~/app/utils/error'

const props = defineProps<{
  open: boolean
  expense: Expense
}>()

const emit = defineEmits<{
  (e: 'update:open', value: boolean): void
}>()

const { t } = useI18n()
const { formatDateTime } = useOrgDateTime()
const { listReceipts, uploadReceipt, downloadReceipt } = useExpenses()
const toast = useToast()

const receipts = ref<ExpenseReceipt[]>([])
const loading = ref(false)
const uploading = ref(false)
const errorMsg = ref<string | null>(null)
const fileInput = ref<HTMLInputElement | null>(null)

async function load() {
  loading.value = true
  errorMsg.value = null
  try {
    receipts.value = (await listReceipts(props.expense.id)).data
  } catch (e: unknown) {
    errorMsg.value = errorDetail(e) ?? String(e)
  } finally {
    loading.value = false
  }
}

// `immediate: true` is load-bearing, not stylistic — same bug class as
// treasury's `ReverseSettlementModal.vue` and expenses' own
// `CorrectExpenseModal.vue` (F6 Task 43). The parent mounts this
// component with `v-if="receiptsTarget"` (destroy/recreate each time
// `openReceipts()` runs), so the very first render already has
// `open === true` baked in — a non-immediate `watch` never fires for
// that initial value. Without this, `load()` never ran on an expense's
// first-ever open of this modal: `receipts` stayed its initial `[]`,
// showing the empty state even when real receipts already existed,
// every single time, since `v-if` never leaves a persistent instance
// for a later genuine open/close toggle to re-trigger correctly.
watch(() => props.open, (isOpen) => {
  if (isOpen) void load()
}, { immediate: true })

function triggerUpload() {
  fileInput.value?.click()
}

async function onFileSelected(event: Event) {
  const file = (event.target as HTMLInputElement).files?.[0]
  if (!file) return
  uploading.value = true
  errorMsg.value = null
  try {
    await uploadReceipt(props.expense.id, file)
    toast.add({ title: t('expenses.receipts'), description: t('expenses.uploadSuccess'), color: 'success' })
    await load()
  } catch (e: unknown) {
    errorMsg.value = errorDetail(e) ?? t('expenses.uploadError')
  } finally {
    uploading.value = false
    if (fileInput.value) fileInput.value.value = ''
  }
}

async function download(receipt: ExpenseReceipt) {
  try {
    await downloadReceipt(props.expense.id, receipt.id, receipt.original_filename)
  } catch {
    toast.add({ title: t('expenses.receipts'), description: t('expenses.downloadError'), color: 'error' })
  }
}
</script>

<template>
  <UModal
    :open="open"
    :title="t('expenses.receiptsTitle')"
    @update:open="emit('update:open', $event)"
  >
    <template #body>
      <div class="space-y-3">
        <input
          ref="fileInput"
          type="file"
          accept=".pdf,.jpg,.jpeg,.png"
          class="hidden"
          @change="onFileSelected"
        >
        <UButton
          icon="i-lucide-upload"
          :loading="uploading"
          :disabled="uploading"
          @click="triggerUpload"
        >
          {{ t('expenses.uploadReceipt') }}
        </UButton>

        <USkeleton
          v-if="loading"
          class="h-16"
        />
        <p
          v-else-if="receipts.length === 0"
          class="text-sm text-muted"
        >
          {{ t('expenses.noReceipts') }}
        </p>
        <ul
          v-else
          class="divide-y divide-default text-sm"
        >
          <li
            v-for="r in receipts"
            :key="r.id"
            class="flex items-center justify-between gap-2 py-2"
          >
            <div class="min-w-0">
              <div class="truncate">
                {{ r.original_filename }}
              </div>
              <div class="text-xs text-muted">
                {{ formatDateTime(r.created_at) }}
              </div>
            </div>
            <UButton
              size="xs"
              variant="ghost"
              icon="i-lucide-download"
              @click="download(r)"
            />
          </li>
        </ul>

        <p
          v-if="errorMsg"
          class="text-sm text-danger-accent"
        >
          {{ errorMsg }}
        </p>
      </div>
    </template>
    <template #footer>
      <div class="flex justify-end">
        <UButton
          variant="ghost"
          @click="emit('update:open', false)"
        >
          {{ t('common.close') }}
        </UButton>
      </div>
    </template>
  </UModal>
</template>
