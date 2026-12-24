<script setup lang="ts">
/**
 * F6 Task 32. Confirms a pending ``StagedCollection`` (claimed via
 * ``CollectAmountModal``/``BudgetCollectModal``/``InvoiceCollectModal``,
 * Task 31) once the bank transfer/direct debit has actually been
 * verified received. Calls the exact same chokepoint any other
 * confirmation does — ``usePayments().create(...)`` with
 * ``pending_collection_id`` set — never a parallel mechanism.
 *
 * Patient/method/amount/currency are already fixed by the claim and
 * shown read-only; only what genuinely varies at confirmation time is
 * editable (destination, payment date, reference/notes) — same
 * "lock what's already decided" shape as ``BudgetCollectModal``'s own
 * locked-budget mode in ``PaymentCreateModal``.
 */

import type { PaymentAllocationCreate, PaymentRecord, StagedCollectionResponse } from '~~/app/types'
import { clinicToday } from '~~/app/utils/wallClock'
import { errorMessage } from '~~/app/utils/error'

const props = defineProps<{
  open: boolean
  staged: StagedCollectionResponse
}>()

const emit = defineEmits<{
  (e: 'update:open', value: boolean): void
  (e: 'confirmed', payment: PaymentRecord): void
}>()

const { t } = useI18n()
const { create } = usePayments()
const { format: formatCurrency } = useCurrency()
const { currentClinic } = useClinic()
const toast = useToast()

function patientName(): string {
  const p = props.staged.patient
  if (!p) return ''
  return `${p.last_name}, ${p.first_name}`
}

// The claim's own `allocations` are informational only (never
// auto-applied — see staged_collection.py's own docstring); this is
// just a sensible default so the common one-target case doesn't need
// re-picking by hand.
function initialTarget(): string {
  const first = props.staged.allocations?.[0] as { target_type?: string, target_id?: string } | undefined
  if (first?.target_type === 'budget' && first.target_id) return first.target_id
  return 'on_account'
}

const target = ref(initialTarget())
const paymentDate = ref(clinicToday(currentClinic.value?.timezone))
const reference = ref('')
const notes = ref('')
const isSubmitting = ref(false)
const errorMsg = ref<string | null>(null)

watch(() => props.open, (isOpen) => {
  if (isOpen) {
    target.value = initialTarget()
    paymentDate.value = clinicToday(currentClinic.value?.timezone)
    reference.value = ''
    notes.value = ''
    errorMsg.value = null
  }
})

const paymentDateModel = computed({
  get: () => paymentDate.value || null,
  set: (v: string | null) => { paymentDate.value = v ?? clinicToday(currentClinic.value?.timezone) }
})

function buildAllocations(): PaymentAllocationCreate[] {
  const amount = Number(props.staged.amount)
  if (target.value === 'on_account') {
    return [{ target_type: 'on_account', amount }]
  }
  return [{ target_type: 'budget', target_id: target.value, amount }]
}

async function submit() {
  errorMsg.value = null
  isSubmitting.value = true
  try {
    const created = await create({
      patient_id: props.staged.patient_id,
      amount: Number(props.staged.amount),
      currency: props.staged.currency,
      method: props.staged.method,
      payment_date: paymentDate.value,
      reference: reference.value.trim() || undefined,
      notes: notes.value.trim() || undefined,
      allocations: buildAllocations(),
      pending_collection_id: props.staged.id
    })
    if (created) {
      toast.add({ title: t('payments.stagedCollections.confirmModal.success'), color: 'success' })
      emit('confirmed', created)
      emit('update:open', false)
    } else {
      errorMsg.value = t('payments.stagedCollections.confirmModal.error')
    }
  } catch (e: unknown) {
    errorMsg.value = errorMessage(e, t('payments.stagedCollections.confirmModal.error'))
  } finally {
    isSubmitting.value = false
  }
}
</script>

<template>
  <UModal
    :open="open"
    :title="t('payments.stagedCollections.confirmModal.title')"
    :description="patientName()"
    @update:open="emit('update:open', $event)"
  >
    <template #body>
      <div class="space-y-4">
        <div class="grid grid-cols-2 gap-4">
          <div>
            <div class="text-xs text-subtle uppercase tracking-wide mb-1">
              {{ t('payments.stagedCollections.confirmModal.amountLabel') }}
            </div>
            <div class="text-xl font-semibold tnum">
              {{ formatCurrency(Number(staged.amount)) }}
            </div>
          </div>
          <div>
            <div class="text-xs text-subtle uppercase tracking-wide mb-1">
              {{ t('payments.stagedCollections.confirmModal.methodLabel') }}
            </div>
            <div class="text-ui text-default">
              {{ t(`payments.methods.${staged.method}`) }}
            </div>
          </div>
        </div>

        <UFormField :label="t('payments.stagedCollections.confirmModal.destinationLabel')">
          <AllocationTargetSelect
            v-model="target"
            :patient-id="staged.patient_id"
          />
        </UFormField>

        <UFormField :label="t('payments.stagedCollections.confirmModal.dateLabel')">
          <DatePicker v-model="paymentDateModel" />
        </UFormField>

        <UFormField :label="t('payments.stagedCollections.confirmModal.referenceLabel')">
          <UInput
            v-model="reference"
            class="w-full"
          />
        </UFormField>

        <UFormField :label="t('payments.stagedCollections.confirmModal.notesLabel')">
          <UInput
            v-model="notes"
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
          {{ t('payments.stagedCollections.confirmModal.cancel') }}
        </UButton>
        <UButton
          color="primary"
          :loading="isSubmitting"
          @click="submit"
        >
          {{ t('payments.stagedCollections.confirmModal.submit') }}
        </UButton>
      </div>
    </template>
  </UModal>
</template>

<style scoped>
.tnum {
  font-variant-numeric: tabular-nums;
}
</style>
