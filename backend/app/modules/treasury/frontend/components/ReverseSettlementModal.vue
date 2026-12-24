<script setup lang="ts">
/**
 * F6 Task 33. Reverses a confirmed (or partially-reversed) settlement.
 * ``reversal_type`` and, for ``correction``, ``fee_was_incurred`` have
 * no default anywhere in this form — the task's own requirement is
 * that staff cannot skip stating them. The backend's own
 * ``SettlementReverseRequest`` has no default for ``reversal_type``
 * either, so a submit with it unset would 422 regardless; this modal
 * blocks the submit button first so staff get a clear prompt instead
 * of a bare validation error.
 */
import type { Settlement, SettlementReversalResult, SettlementReversalType } from '../composables/useTreasury'
import { errorDetail } from '~~/app/utils/error'

const props = defineProps<{
  open: boolean
  settlement: Settlement
}>()

const emit = defineEmits<{
  (e: 'update:open', value: boolean): void
  (e: 'reversed', result: SettlementReversalResult): void
}>()

const { t } = useI18n()
const { reverseSettlement } = useTreasury()
const { format: formatMoney } = useCurrency()
const toast = useToast()

const reversalType = ref<SettlementReversalType | undefined>(undefined)
const reason = ref('')
// Deliberately `undefined`, not `false` — "no answer yet" must be a
// distinct, blocking state from an explicit "no."
const feeWasIncurred = ref<boolean | undefined>(undefined)
const feeWaivedAmount = ref('')
const idempotencyKey = ref('')
const isSubmitting = ref(false)
const errorMsg = ref<string | null>(null)

const reversalTypeItems = computed(() => [
  { label: t('treasury.reversalTypeValues.correction'), value: 'correction' as const },
  { label: t('treasury.reversalTypeValues.processor_reversal'), value: 'processor_reversal' as const }
])
const feeWasIncurredItems = computed(() => [
  { label: t('common.yes'), value: true },
  { label: t('common.no'), value: false }
])

// `immediate: true` is load-bearing, not stylistic: the parent mounts this
// component with `v-if="reversingSettlement"` (destroy/recreate each time,
// unlike ConfirmSettlementModal's `v-model:open` which keeps one instance
// alive and only toggles its `open` prop). So the very first render
// already has `open === true` baked in from creation — a non-immediate
// `watch` never fires for that initial value, only on a later change.
// Without this, `idempotencyKey` stayed at its initial `ref('')` on every
// settlement's first-ever reversal attempt, and the real backend schema
// (`SettlementReverseRequest.reversal_idempotency_key`, `min_length=1`)
// correctly 422s an empty key — so every real first reversal silently
// failed with a generic error, never a stale/wrong value or a crash.
watch(() => props.open, (isOpen) => {
  if (isOpen) {
    reversalType.value = undefined
    reason.value = ''
    feeWasIncurred.value = undefined
    feeWaivedAmount.value = ''
    idempotencyKey.value = crypto.randomUUID()
    errorMsg.value = null
  }
}, { immediate: true })

const canSubmit = computed(() => {
  if (!reversalType.value || !reason.value.trim() || isSubmitting.value) return false
  if (reversalType.value === 'correction' && feeWasIncurred.value === undefined) return false
  return true
})

async function submit() {
  if (!canSubmit.value || !reversalType.value) return
  errorMsg.value = null
  isSubmitting.value = true
  try {
    const result = await reverseSettlement(props.settlement.id, {
      reversalIdempotencyKey: idempotencyKey.value,
      reversalType: reversalType.value,
      reason: reason.value.trim(),
      feeWasIncurred: reversalType.value === 'correction' ? feeWasIncurred.value : undefined,
      feeWaivedAmount: reversalType.value === 'processor_reversal' ? (feeWaivedAmount.value || undefined) : undefined
    })
    toast.add({ title: t('treasury.reverseSettlement'), description: t('treasury.settlementReversed'), color: 'success' })
    emit('reversed', result)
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
    :title="t('treasury.reverseSettlement')"
    @update:open="emit('update:open', $event)"
  >
    <template #body>
      <div class="space-y-4">
        <div class="grid grid-cols-2 gap-4 text-sm">
          <div>
            <div class="text-xs text-subtle uppercase tracking-wide">
              {{ t('treasury.grossAmount') }}
            </div>
            <div class="font-mono">
              {{ formatMoney(settlement.gross_amount) }}
            </div>
          </div>
          <div>
            <div class="text-xs text-subtle uppercase tracking-wide">
              {{ t('treasury.feeAmount') }}
            </div>
            <div class="font-mono">
              {{ formatMoney(settlement.fee_amount) }}
            </div>
          </div>
        </div>

        <UFormField :label="t('treasury.reversalType')">
          <USelectMenu
            v-model="reversalType"
            value-key="value"
            :placeholder="t('treasury.reversalType')"
            :items="reversalTypeItems"
            class="w-full"
          />
        </UFormField>

        <UFormField
          v-if="reversalType === 'correction'"
          :label="t('treasury.feeWasIncurred')"
        >
          <USelectMenu
            v-model="feeWasIncurred"
            value-key="value"
            :placeholder="t('treasury.feeWasIncurred')"
            :items="feeWasIncurredItems"
            class="w-full"
          />
        </UFormField>

        <UFormField
          v-if="reversalType === 'processor_reversal'"
          :label="t('treasury.feeWaivedAmount')"
        >
          <UInput
            v-model="feeWaivedAmount"
            inputmode="decimal"
            placeholder="0.00"
            class="w-full"
          />
        </UFormField>

        <UFormField :label="t('treasury.reversalReason')">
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
          {{ t('common.close') }}
        </UButton>
        <UButton
          color="error"
          :disabled="!canSubmit"
          :loading="isSubmitting"
          @click="submit"
        >
          {{ t('treasury.reverse') }}
        </UButton>
      </div>
    </template>
  </UModal>
</template>
