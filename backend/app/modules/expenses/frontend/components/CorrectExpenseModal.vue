<script setup lang="ts">
/**
 * F6 Task 34. Audited correction — the counterpart to the plain
 * mark-paid/mark-unpaid toggle. Calls POST /{id}/corrections (never a
 * plain PATCH) so every change is snapshotted server-side
 * (ExpenseCorrection). A reason is always required.
 */
import type { Expense, ExpenseCategory, ExpenseMethod } from '../composables/useExpenses'
import { toISODate } from '~~/app/utils/wallClock'
import { errorDetail } from '~~/app/utils/error'

const props = defineProps<{
  open: boolean
  expense: Expense
}>()

const emit = defineEmits<{
  (e: 'update:open', value: boolean): void
  (e: 'corrected', expense: Expense): void
}>()

const { t } = useI18n()
const { correct } = useExpenses()
const { step: currencyStep } = useCurrency()
const toast = useToast()

const CATEGORIES: ExpenseCategory[] = [
  'rent', 'utilities', 'salaries', 'supplies', 'equipment', 'insurance', 'maintenance', 'other'
]
const METHODS: ExpenseMethod[] = ['cash', 'bank_transfer', 'card', 'check', 'other']
const categoryOptions = computed(() =>
  CATEGORIES.map(c => ({ value: c, label: t(`expenses.categories.${c}`) }))
)
const methodOptions = computed(() =>
  METHODS.map(m => ({ value: m, label: t(`expenses.methods.${m}`) }))
)

const category = ref<ExpenseCategory>(props.expense.category)
const amount = ref(Number(props.expense.amount))
const expenseDate = ref(props.expense.expense_date)
const method = ref<ExpenseMethod>(props.expense.method)
const reason = ref('')
const idempotencyKey = ref('')
const isSubmitting = ref(false)
const errorMsg = ref<string | null>(null)

// `immediate: true` is load-bearing, not stylistic — same fix as
// treasury's `ReverseSettlementModal.vue` (F6 Task 43). The parent
// mounts this component with `v-if="correctTarget"` (destroy/recreate
// each time `openCorrect()` runs, both `correctTarget` and
// `showCorrectModal` set together), so the very first render already
// has `open === true` baked in — a non-immediate `watch` never fires
// for that initial value. Without this, `idempotencyKey` stayed at its
// initial `ref('')` on every expense's first-ever correction attempt,
// and the backend's real `min_length=1` constraint on
// `ExpenseCorrectionRequest.idempotency_key` correctly 422'd it.
watch(() => props.open, (isOpen) => {
  if (isOpen) {
    category.value = props.expense.category
    amount.value = Number(props.expense.amount)
    expenseDate.value = props.expense.expense_date
    method.value = props.expense.method
    reason.value = ''
    idempotencyKey.value = crypto.randomUUID()
    errorMsg.value = null
  }
}, { immediate: true })

const expenseDateModel = computed({
  get: () => expenseDate.value || null,
  set: (v: string | null) => { expenseDate.value = v ?? toISODate(new Date()) }
})

const canSubmit = computed(() => reason.value.trim().length > 0 && !isSubmitting.value)

async function submit() {
  if (!canSubmit.value) return
  errorMsg.value = null
  isSubmitting.value = true
  try {
    const result = await correct(props.expense.id, {
      category: category.value,
      amount: amount.value,
      expense_date: expenseDate.value,
      method: method.value,
      reason: reason.value.trim(),
      idempotency_key: idempotencyKey.value
    })
    toast.add({ title: t('expenses.correct'), description: t('expenses.correctSuccess'), color: 'success' })
    emit('corrected', result.data)
    emit('update:open', false)
  } catch (e: unknown) {
    errorMsg.value = errorDetail(e) ?? String(e)
  } finally {
    isSubmitting.value = false
  }
}
</script>

<template>
  <UModal
    :open="open"
    :title="t('expenses.correctTitle')"
    @update:open="emit('update:open', $event)"
  >
    <template #body>
      <div class="space-y-3">
        <div class="grid grid-cols-1 sm:grid-cols-3 gap-4">
          <UFormField :label="t('expenses.category')">
            <USelect
              v-model="category"
              :items="categoryOptions"
              class="w-full"
            />
          </UFormField>
          <UFormField :label="t('expenses.amount')">
            <UInput
              v-model.number="amount"
              type="number"
              :step="currencyStep()"
              class="w-full"
            />
          </UFormField>
          <UFormField :label="t('expenses.date')">
            <DatePicker v-model="expenseDateModel" />
          </UFormField>
        </div>
        <UFormField :label="t('expenses.method')">
          <USelect
            v-model="method"
            :items="methodOptions"
            class="w-full"
          />
        </UFormField>
        <UFormField :label="t('expenses.correctReason')">
          <UTextarea
            v-model="reason"
            class="w-full"
          />
        </UFormField>
        <p
          v-if="errorMsg"
          class="text-sm text-danger-accent"
        >
          {{ errorMsg }}
        </p>
      </div>
    </template>
    <template #footer>
      <div class="flex justify-end gap-2">
        <UButton
          variant="ghost"
          :disabled="isSubmitting"
          @click="emit('update:open', false)"
        >
          {{ t('actions.cancel') }}
        </UButton>
        <UButton
          :disabled="!canSubmit"
          :loading="isSubmitting"
          @click="submit"
        >
          {{ t('expenses.correct') }}
        </UButton>
      </div>
    </template>
  </UModal>
</template>
