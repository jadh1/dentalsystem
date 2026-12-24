<script setup lang="ts">
import { PERMISSIONS } from '~~/app/config/permissions'
import { useExpenses, type Expense, type ExpenseCategory, type ExpenseMonthlyTotal } from '../../composables/useExpenses'
import { toISODate } from '~~/app/utils/wallClock'
import { errorDetail } from '~~/app/utils/error'

definePageMeta({ middleware: ['auth'] })

const { t } = useI18n()
const { can } = usePermissions()
const { format: formatCurrency, step: currencyStep } = useCurrency()
const expensesApi = useExpenses()
const toast = useToast()

if (!can(PERMISSIONS.expenses.read)) {
  await navigateTo('/')
}

const canWrite = computed(() => can(PERMISSIONS.expenses.write))

const CATEGORIES: ExpenseCategory[] = [
  'rent', 'utilities', 'salaries', 'supplies', 'equipment', 'insurance', 'maintenance', 'other'
]
const categoryOptions = computed(() =>
  CATEGORIES.map(c => ({ value: c, label: t(`expenses.categories.${c}`) }))
)
// 'all' sentinel — Reka UI's Select rejects '' as an item value.
const filterCategoryOptions = computed(() => [
  { value: 'all', label: t('expenses.allCategories') },
  ...categoryOptions.value
])

// --- List state (server-side pagination) ----------------------------------
const items = ref<Expense[]>([])
const total = ref(0)
const loading = ref(false)
const page = ref(1)
const PAGE_SIZE = 20
const totalPages = computed(() => Math.max(1, Math.ceil(total.value / PAGE_SIZE)))

const now = new Date()
const filterCategory = ref<ExpenseCategory | 'all'>('all')

async function load() {
  loading.value = true
  try {
    const res = await expensesApi.list({
      category: filterCategory.value === 'all' ? undefined : filterCategory.value,
      page: page.value,
      page_size: PAGE_SIZE
    })
    items.value = res.data
    total.value = res.total
    // A filter change can drop us past the last page.
    if (page.value > totalPages.value) {
      page.value = totalPages.value
      await load()
    }
  } finally {
    loading.value = false
  }
}

function onPage(p: number) {
  page.value = p
  load()
}

const monthlyTotals = ref<ExpenseMonthlyTotal[]>([])
async function loadMonthlyTotals() {
  const res = await expensesApi.monthlyTotals(now.getFullYear(), now.getMonth() + 1)
  monthlyTotals.value = res.data
}

onMounted(async () => {
  await Promise.all([load(), loadMonthlyTotals()])
})

watch(filterCategory, () => {
  page.value = 1
  load()
})

// --- Add expense modal ---
const showModal = ref(false)
const saving = ref(false)
const form = ref({
  category: 'other' as ExpenseCategory,
  amount: 0,
  expense_date: toISODate(new Date()),
  description: ''
})

// DatePicker's v-model is `string | null`; expense_date is always
// submitted, so a clear falls back to today instead of going empty.
const expenseDateModel = computed({
  get: () => form.value.expense_date || null,
  set: (v: string | null) => { form.value.expense_date = v ?? toISODate(new Date()) }
})

async function submit() {
  saving.value = true
  try {
    await expensesApi.create({
      category: form.value.category,
      amount: form.value.amount,
      expense_date: form.value.expense_date,
      description: form.value.description || undefined
    })
    showModal.value = false
    form.value = { category: 'other', amount: 0, expense_date: toISODate(new Date()), description: '' }
    await Promise.all([load(), loadMonthlyTotals()])
  } finally {
    saving.value = false
  }
}

// --- Delete confirmation (same pattern as the catalog settings page) ------
const showDeleteConfirm = ref(false)
const itemToDelete = ref<Expense | null>(null)
const isDeleting = ref(false)

function confirmDelete(expense: Expense) {
  itemToDelete.value = expense
  showDeleteConfirm.value = true
}

async function handleDelete() {
  if (!itemToDelete.value) return
  isDeleting.value = true
  try {
    await expensesApi.remove(itemToDelete.value.id)
    showDeleteConfirm.value = false
    await Promise.all([load(), loadMonthlyTotals()])
  } finally {
    isDeleting.value = false
  }
}

// --- Mark paid / unpaid (F6 Task 34) ---------------------------------------
// System-generated rows (source_ref set — a treasury settlement-fee
// expense, never user-created) must render fully read-only: no
// mark-paid/unpaid, correct, or delete control at all, not merely a
// disabled one, matching ExpenseService's own SystemGeneratedExpenseError
// guard. Receipts stay off the actions row for these too — there is no
// human paper trail to attach to a row the system itself generated.
function isSystemGenerated(expense: Expense): boolean {
  return expense.source_ref !== null
}

const togglingPaidId = ref<string | null>(null)

async function toggleMarkPaid(expense: Expense) {
  if (togglingPaidId.value) return
  togglingPaidId.value = expense.id
  try {
    if (expense.payment_status === 'paid') {
      await expensesApi.markUnpaid(expense.id)
      toast.add({ title: t('expenses.markUnpaid'), description: t('expenses.markUnpaidSuccess'), color: 'success' })
    } else {
      await expensesApi.markPaid(expense.id)
      toast.add({ title: t('expenses.markPaid'), description: t('expenses.markPaidSuccess'), color: 'success' })
    }
    await Promise.all([load(), loadMonthlyTotals()])
  } catch (e: unknown) {
    toast.add({ title: t('expenses.title'), description: errorDetail(e) ?? String(e), color: 'error' })
  } finally {
    togglingPaidId.value = null
  }
}

// --- Correct modal (F6 Task 34) ---------------------------------------
const showCorrectModal = ref(false)
const correctTarget = ref<Expense | null>(null)

function openCorrect(expense: Expense) {
  correctTarget.value = expense
  showCorrectModal.value = true
}

async function onCorrected() {
  await Promise.all([load(), loadMonthlyTotals()])
}

// --- Receipts modal (F6 Task 34) ---------------------------------------
const showReceiptsModal = ref(false)
const receiptsTarget = ref<Expense | null>(null)

function openReceipts(expense: Expense) {
  receiptsTarget.value = expense
  showReceiptsModal.value = true
}

const columns = [
  { accessorKey: 'expense_date', header: t('expenses.date') },
  { accessorKey: 'category', header: t('expenses.category') },
  { accessorKey: 'amount', header: t('expenses.amount') },
  { accessorKey: 'method', header: t('expenses.method') },
  { accessorKey: 'payment_status', header: t('expenses.paymentStatus') },
  { accessorKey: 'description', header: t('expenses.description') },
  { accessorKey: 'actions', header: '' }
]
</script>

<template>
  <div class="p-4 space-y-4">
    <div class="flex items-center justify-between">
      <h1 class="text-h2 text-default">
        {{ t('expenses.title') }}
      </h1>
      <UButton
        v-if="canWrite"
        icon="i-lucide-plus"
        @click="showModal = true"
      >
        {{ t('expenses.add') }}
      </UButton>
    </div>

    <div class="flex flex-wrap gap-2">
      <UBadge
        v-for="mt in monthlyTotals"
        :key="mt.category"
        variant="subtle"
        size="sm"
      >
        {{ t(`expenses.categories.${mt.category}`) }}: {{ formatCurrency(mt.total) }}
      </UBadge>
    </div>

    <USelect
      v-model="filterCategory"
      :items="filterCategoryOptions"
      :placeholder="t('expenses.filterByCategory')"
      :aria-label="t('expenses.filterByCategory')"
      class="max-w-xs"
    />

    <UTable
      :data="items"
      :columns="columns"
      :loading="loading"
    >
      <template #category-cell="{ row }">
        {{ t(`expenses.categories.${row.original.category}`) }}
      </template>
      <template #amount-cell="{ row }">
        <span class="tnum">{{ formatCurrency(row.original.amount) }}</span>
      </template>
      <template #method-cell="{ row }">
        {{ t(`expenses.methods.${row.original.method}`) }}
      </template>
      <template #payment_status-cell="{ row }">
        <UBadge
          size="xs"
          :color="row.original.payment_status === 'paid' ? 'success' : 'warning'"
          variant="subtle"
        >
          {{ t(`expenses.paymentStatusValues.${row.original.payment_status}`) }}
        </UBadge>
      </template>
      <template #actions-cell="{ row }">
        <div
          v-if="isSystemGenerated(row.original)"
          class="flex items-center gap-1"
        >
          <UBadge
            size="xs"
            color="neutral"
            variant="subtle"
            :title="t('expenses.systemGeneratedNote')"
          >
            {{ t('expenses.systemGenerated') }}
          </UBadge>
        </div>
        <div
          v-else
          class="flex items-center gap-1"
        >
          <UButton
            v-if="canWrite"
            size="xs"
            variant="ghost"
            :loading="togglingPaidId === row.original.id"
            :disabled="togglingPaidId !== null"
            @click="toggleMarkPaid(row.original)"
          >
            {{ t(row.original.payment_status === 'paid' ? 'expenses.markUnpaid' : 'expenses.markPaid') }}
          </UButton>
          <UButton
            v-if="canWrite"
            icon="i-lucide-pencil"
            variant="ghost"
            size="xs"
            :aria-label="t('expenses.correct')"
            @click="openCorrect(row.original)"
          />
          <UButton
            icon="i-lucide-paperclip"
            variant="ghost"
            size="xs"
            :aria-label="t('expenses.receipts')"
            @click="openReceipts(row.original)"
          />
          <UButton
            v-if="canWrite"
            icon="i-lucide-trash-2"
            variant="ghost"
            color="error"
            size="xs"
            :aria-label="t('expenses.delete')"
            @click="confirmDelete(row.original)"
          />
        </div>
      </template>
    </UTable>

    <PaginationBar
      :page="page"
      :total-pages="totalPages"
      :total="total"
      :page-size="PAGE_SIZE"
      @update:page="onPage"
    />

    <UModal v-model:open="showModal">
      <template #content>
        <div class="p-4 space-y-4">
          <h2 class="text-h3 text-default">
            {{ t('expenses.add') }}
          </h2>
          <div class="grid grid-cols-1 sm:grid-cols-3 gap-4">
            <UFormField :label="t('expenses.category')">
              <USelect
                v-model="form.category"
                :items="categoryOptions"
                class="w-full"
              />
            </UFormField>
            <UFormField :label="t('expenses.amount')">
              <UInput
                v-model.number="form.amount"
                type="number"
                :step="currencyStep()"
                class="w-full"
              />
            </UFormField>
            <UFormField :label="t('expenses.date')">
              <DatePicker v-model="expenseDateModel" />
            </UFormField>
          </div>
          <UFormField :label="t('expenses.description')">
            <UInput
              v-model="form.description"
              class="w-full"
            />
          </UFormField>
          <div class="flex justify-end gap-2">
            <UButton
              variant="ghost"
              @click="showModal = false"
            >
              {{ t('actions.cancel') }}
            </UButton>
            <UButton
              :loading="saving"
              @click="submit"
            >
              {{ t('actions.save') }}
            </UButton>
          </div>
        </div>
      </template>
    </UModal>

    <!-- Delete confirmation -->
    <UModal v-model:open="showDeleteConfirm">
      <template #content>
        <div class="p-4 space-y-4">
          <h2 class="text-h3 text-default">
            {{ t('expenses.deleteTitle') }}
          </h2>
          <p class="text-ui text-subtle">
            {{ t('expenses.deleteMessage') }}
          </p>
          <div class="flex justify-end gap-2">
            <UButton
              variant="ghost"
              @click="showDeleteConfirm = false"
            >
              {{ t('actions.cancel') }}
            </UButton>
            <UButton
              color="error"
              :loading="isDeleting"
              @click="handleDelete"
            >
              {{ t('expenses.delete') }}
            </UButton>
          </div>
        </div>
      </template>
    </UModal>

    <CorrectExpenseModal
      v-if="correctTarget"
      :open="showCorrectModal"
      :expense="correctTarget"
      @update:open="showCorrectModal = $event"
      @corrected="onCorrected"
    />

    <ExpenseReceiptsModal
      v-if="receiptsTarget"
      :open="showReceiptsModal"
      :expense="receiptsTarget"
      @update:open="showReceiptsModal = $event"
    />
  </div>
</template>
