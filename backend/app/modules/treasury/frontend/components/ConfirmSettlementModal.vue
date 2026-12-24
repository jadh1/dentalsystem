<script setup lang="ts">
/**
 * F6 Task 33. Confirms a card-processor settlement — explicit selection
 * of which pending card_clearing entries fund it (never an implicit
 * "settle everything"), plus the processor's own fee. Calls the exact
 * same chokepoint the backend exposes (`useTreasury().confirmSettlement`)
 * — `SettlementService.confirm_settlement` does its own authoritative
 * validation (consumable fund, same clearing account, availability);
 * this modal only needs to present sensible candidates.
 */
import type { TreasuryAccount, TreasuryEntry, Settlement } from '../composables/useTreasury'
import { errorDetail } from '~~/app/utils/error'

const props = defineProps<{
  open: boolean
  accounts: TreasuryAccount[]
}>()

const emit = defineEmits<{
  (e: 'update:open', value: boolean): void
  (e: 'confirmed', settlement: Settlement): void
}>()

const { t } = useI18n()
const { statement, confirmSettlement } = useTreasury()
const { format: formatMoney } = useCurrency()
const toast = useToast()

const cardClearingAccountId = ref<string | undefined>(undefined)
const bankAccountId = ref<string | undefined>(undefined)
const pendingEntries = ref<TreasuryEntry[]>([])
const selectedAmounts = ref<Record<string, string>>({})
const feeAmount = ref('')
const idempotencyKey = ref('')
const isLoadingEntries = ref(false)
const isSubmitting = ref(false)
const errorMsg = ref<string | null>(null)

const cardClearingAccounts = computed(() =>
  props.accounts.filter(a => a.kind === 'card_clearing' && a.is_active)
)
const bankAccounts = computed(() => props.accounts.filter(a => a.kind === 'bank' && a.is_active))

function resetForm() {
  cardClearingAccountId.value = undefined
  bankAccountId.value = undefined
  pendingEntries.value = []
  selectedAmounts.value = {}
  feeAmount.value = ''
  idempotencyKey.value = crypto.randomUUID()
  errorMsg.value = null
}

watch(() => props.open, (isOpen) => {
  if (isOpen) resetForm()
})

watch(cardClearingAccountId, async (accountId) => {
  pendingEntries.value = []
  selectedAmounts.value = {}
  if (!accountId) return
  isLoadingEntries.value = true
  try {
    const result = await statement(accountId)
    pendingEntries.value = result.entries.filter(e => e.status === 'pending')
  } catch (e: unknown) {
    errorMsg.value = errorDetail(e) ?? String(e)
  } finally {
    isLoadingEntries.value = false
  }
})

function isSelected(entryId: string): boolean {
  return entryId in selectedAmounts.value
}

function toggleEntry(entry: TreasuryEntry, checked: boolean) {
  const next: Record<string, string> = {}
  for (const [id, amount] of Object.entries(selectedAmounts.value)) {
    if (id !== entry.id) next[id] = amount
  }
  if (checked) next[entry.id] = entry.amount
  selectedAmounts.value = next
}

const grossAmount = computed(() =>
  Object.values(selectedAmounts.value).reduce((sum, v) => sum + (Number(v) || 0), 0)
)
const netAmount = computed(() => Math.max(0, grossAmount.value - (Number(feeAmount.value) || 0)))

const canSubmit = computed(() =>
  !!cardClearingAccountId.value
  && !!bankAccountId.value
  && Object.keys(selectedAmounts.value).length > 0
  && feeAmount.value !== ''
  && !isSubmitting.value
)

async function submit() {
  if (!canSubmit.value || !cardClearingAccountId.value || !bankAccountId.value) return
  errorMsg.value = null
  isSubmitting.value = true
  try {
    const settlement = await confirmSettlement({
      idempotencyKey: idempotencyKey.value,
      cardClearingAccountId: cardClearingAccountId.value,
      bankAccountId: bankAccountId.value,
      selections: Object.entries(selectedAmounts.value).map(([source_entry_id, amount]) => ({
        source_entry_id,
        amount
      })),
      feeAmount: feeAmount.value
    })
    toast.add({ title: t('treasury.confirmSettlement'), description: t('treasury.settlementConfirmed'), color: 'success' })
    emit('confirmed', settlement)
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
    :title="t('treasury.confirmSettlement')"
    @update:open="emit('update:open', $event)"
  >
    <template #body>
      <div class="space-y-4">
        <UFormField :label="t('treasury.cardClearingAccount')">
          <USelectMenu
            v-model="cardClearingAccountId"
            value-key="value"
            :items="cardClearingAccounts.map(a => ({ label: a.name, value: a.id }))"
            class="w-full"
          />
        </UFormField>
        <UFormField :label="t('treasury.bankAccount')">
          <USelectMenu
            v-model="bankAccountId"
            value-key="value"
            :items="bankAccounts.map(a => ({ label: a.name, value: a.id }))"
            class="w-full"
          />
        </UFormField>

        <div v-if="cardClearingAccountId">
          <p class="mb-1 text-xs uppercase tracking-wide text-subtle">
            {{ t('treasury.pendingEntries') }}
          </p>
          <USkeleton
            v-if="isLoadingEntries"
            class="h-16"
          />
          <p
            v-else-if="pendingEntries.length === 0"
            class="text-sm text-muted"
          >
            {{ t('treasury.noPendingEntries') }}
          </p>
          <ul
            v-else
            class="max-h-48 space-y-1 overflow-y-auto"
          >
            <li
              v-for="entry in pendingEntries"
              :key="entry.id"
              class="flex items-center gap-2"
            >
              <UCheckbox
                :model-value="isSelected(entry.id)"
                @update:model-value="(v: boolean | 'indeterminate') => { if (typeof v === 'boolean') toggleEntry(entry, v) }"
              />
              <span class="flex-1 truncate text-sm">
                {{ t(`treasury.kind.${entry.kind}`) }} · {{ formatMoney(entry.amount) }}
              </span>
            </li>
          </ul>
        </div>

        <UFormField :label="t('treasury.feeAmount')">
          <UInput
            v-model="feeAmount"
            inputmode="decimal"
            placeholder="0.00"
            class="w-full"
          />
        </UFormField>

        <div class="grid grid-cols-2 gap-4 rounded-md border border-default p-3 text-sm">
          <div>
            <div class="text-xs text-subtle uppercase tracking-wide">
              {{ t('treasury.grossAmount') }}
            </div>
            <div class="font-mono">
              {{ formatMoney(grossAmount) }}
            </div>
          </div>
          <div>
            <div class="text-xs text-subtle uppercase tracking-wide">
              {{ t('treasury.netAmount') }}
            </div>
            <div class="font-mono">
              {{ formatMoney(netAmount) }}
            </div>
          </div>
        </div>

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
          color="primary"
          :disabled="!canSubmit"
          :loading="isSubmitting"
          @click="submit"
        >
          {{ t('treasury.confirmSettlement') }}
        </UButton>
      </div>
    </template>
  </UModal>
</template>
