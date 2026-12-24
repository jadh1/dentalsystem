<script setup lang="ts">
/**
 * Reusable "collect amount" modal — amount-first input, visual method
 * picker, date with "Hoy" shortcut, optional reference/notes. Used by
 * BudgetCollectModal (payments module) and InvoiceCollectModal
 * (billing module). The host wraps it with the appropriate API call.
 *
 * The narration slot lets the caller render context-specific copy
 * (e.g. budget split into pending + on-account, or single-target
 * invoice). The modal exposes computed `amount` via the slot.
 */

import type { ApiResponse, PaymentMethod } from '~~/app/types'
import { clinicToday } from '~~/app/utils/wallClock'

// F6 Task 31: bank_transfer/direct_debit must stage (claim) rather
// than collect immediately — the backend chokepoint
// (payments.workflow.record_payment) rejects these two methods
// without a valid StagedCollection id. The host decides which API
// call to make based on the emitted payload's own `method`; this
// modal only adjusts its own copy/preview, never the API contract.
const STAGED_METHODS = new Set<PaymentMethod>(['bank_transfer', 'direct_debit'])

interface Props {
  open: boolean
  title: string
  subtitle?: string
  pendingAmount: number
  submitLabel?: string
  submitIcon?: string
  submitting?: boolean
  error?: string | null
}

const props = withDefaults(defineProps<Props>(), {
  subtitle: undefined,
  submitIcon: 'i-lucide-wallet',
  submitting: false,
  error: null,
  submitLabel: undefined
})

const emit = defineEmits<{
  (e: 'update:open', value: boolean): void
  (e: 'submit', payload: {
    amount: number
    method: PaymentMethod
    payment_date: string
    reference?: string
    notes?: string
  }): void
}>()

const { t } = useI18n()
const { format: formatCurrency, decimals: currencyDecimals, step: currencyStep } = useCurrency()

interface MethodOption {
  value: PaymentMethod
  icon: string
}

// India-only methods appear for clinics whose server-side country is IN
// (#365) — same gate as PaymentCreateModal / the payments list filter.
const clinicCountry = useClinicCountry()
const METHODS = computed<MethodOption[]>(() => [
  { value: 'cash', icon: 'i-lucide-banknote' },
  { value: 'card', icon: 'i-lucide-credit-card' },
  { value: 'bank_transfer', icon: 'i-lucide-landmark' },
  { value: 'direct_debit', icon: 'i-lucide-repeat' },
  { value: 'insurance', icon: 'i-lucide-shield' },
  ...(clinicCountry.value === 'IN'
    ? [
        { value: 'upi' as PaymentMethod, icon: 'i-lucide-smartphone-nfc' },
        { value: 'netbanking' as PaymentMethod, icon: 'i-lucide-landmark' }
      ]
    : []),
  { value: 'other', icon: 'i-lucide-more-horizontal' }
])

// F6 Task 31: read-only preview of which treasury account this
// payment will post to — display-only, by explicit product decision:
// this modal never offers an override, and never duplicates
// treasury's own routing logic. Mirrors
// AccountRoutingService.resolve_account()'s own three-case logic
// (routing.py) against the exact same data it reads (GET
// /treasury/accounts/eligible's `is_default` flag + candidate count):
//   0 eligible   -> resolve_account just-in-time creates a default
//                   account; genuinely "will be assigned automatically".
//   1 eligible   -> that account, named.
//   >1, 1 default -> that default account, named.
//   >1, 0 default -> resolve_account itself raises ValueError (a
//                   data-integrity state, never an auto-create) -- a
//                   real misconfiguration, not a benign "automatic"
//                   case, so it gets its own distinct warning rather
//                   than the calm auto-assign copy.
// Silently skipped entirely when the `treasury` module isn't
// installed (this shared component is used by every clinic,
// regardless of which optional modules they have) or the request
// fails for any reason.
interface _EligibleAccount {
  id: string
  name: string
  is_default: boolean
}

const { modules } = useModules()
const { currency: clinicCurrencyCode } = useCurrency()
const treasuryInstalled = computed(() => modules.value.some(m => m.name === 'treasury'))
const resolvedAccountName = ref<string | null>(null)
const accountRoutingAmbiguous = ref(false)

async function refreshAccountPreview() {
  resolvedAccountName.value = null
  accountRoutingAmbiguous.value = false
  if (!treasuryInstalled.value) return
  try {
    const api = useApi()
    const resp = await api.get<ApiResponse<_EligibleAccount[]>>(
      `/api/v1/treasury/accounts/eligible?method=${form.value.method}&currency=${clinicCurrencyCode.value}`
    )
    const eligible = resp.data
    if (eligible.length === 1) {
      resolvedAccountName.value = eligible[0]!.name
    } else if (eligible.length > 1) {
      const defaultAccount = eligible.find(a => a.is_default)
      if (defaultAccount) {
        resolvedAccountName.value = defaultAccount.name
      } else {
        accountRoutingAmbiguous.value = true
      }
    }
  } catch {
    resolvedAccountName.value = null
  }
}

// Clinic-local calendar date, not the browser's UTC date (#439/#445
// review follow-up) — a UTC-based default can silently roll to the
// wrong day near local midnight when device and clinic timezone differ.
const { currentClinic } = useClinic()
const todayIso = () => clinicToday(currentClinic.value?.timezone)

const buildInitial = () => ({
  amount: Math.max(0, Number(props.pendingAmount || 0)),
  method: 'cash' as PaymentMethod,
  payment_date: todayIso(),
  reference: '',
  notes: ''
})

const form = ref(buildInitial())
const showDetails = ref(false)

watch(() => props.open, (isOpen) => {
  if (isOpen) {
    form.value = buildInitial()
    showDetails.value = false
    refreshAccountPreview()
  }
})

watch(() => form.value.method, refreshAccountPreview)

const pending = computed(() => Math.max(0, Number(props.pendingAmount || 0)))
const amount = computed(() => Number(form.value.amount || 0))
const isValid = computed(() => amount.value > 0)
const isStaged = computed(() => STAGED_METHODS.has(form.value.method))

// DatePicker's v-model is `string | null`; payment_date must never go
// empty (it's always submitted), so a clear falls back to today rather
// than introducing a new empty-date state the submit payload never had.
const paymentDateModel = computed({
  get: () => form.value.payment_date || null,
  set: (v: string | null) => { form.value.payment_date = v ?? todayIso() }
})

function fmt(value: number | string) {
  return formatCurrency(Number(value || 0))
}

function setAmount(v: number) {
  form.value.amount = Number(v.toFixed(currencyDecimals()))
}

function close() {
  emit('update:open', false)
}

function submit() {
  if (!isValid.value || props.submitting) return
  emit('submit', {
    amount: amount.value,
    method: form.value.method,
    payment_date: form.value.payment_date,
    reference: form.value.reference?.trim() || undefined,
    notes: form.value.notes?.trim() || undefined
  })
}

// F6 Task 31: staged copy always wins over a caller-supplied label.
// Both existing callers pass a fixed "Cobrar"/"Collect" label meant
// for the immediate-collection case — showing it for bank_transfer/
// direct_debit would misstate what submit actually does right now
// (nothing is collected yet, the transfer is only staged pending
// confirmation). The caller's label still wins for every
// non-staged method.
const submitText = computed(() => {
  if (isStaged.value) return t('shared.collect.stage')
  return props.submitLabel || t('shared.collect.submit')
})
</script>

<template>
  <UModal
    :open="open"
    :title="title"
    :description="subtitle"
    :ui="{
      content: 'max-h-[90vh] flex flex-col',
      body: 'overflow-y-auto'
    }"
    @update:open="emit('update:open', $event)"
  >
    <template #body>
      <div class="space-y-5">
        <!-- Amount -->
        <section class="space-y-2">
          <label class="block text-sm font-medium text-default">
            {{ t('shared.collect.amountLabel') }}
          </label>
          <div class="relative">
            <span
              class="pointer-events-none absolute inset-y-0 start-0 flex items-center ps-3 text-xl text-subtle"
            >
              {{ fmt(0).replace(/[\d.,]/g, '').trim() }}
            </span>
            <input
              v-model.number="form.amount"
              type="number"
              inputmode="decimal"
              :step="currencyStep()"
              min="0"
              class="w-full rounded-md border border-default bg-elevated py-3 ps-10 pe-3 text-2xl font-semibold text-default focus:border-primary-accent focus:outline-none focus:ring-1 focus:ring-primary-accent"
            >
          </div>
          <div
            v-if="pending > 0"
            class="flex flex-wrap gap-2"
          >
            <UButton
              size="xs"
              variant="soft"
              :color="amount === pending ? 'primary' : 'neutral'"
              @click="setAmount(pending)"
            >
              {{ t('shared.collect.quickFull') }} · {{ fmt(pending) }}
            </UButton>
            <UButton
              size="xs"
              variant="soft"
              color="neutral"
              @click="setAmount(pending / 2)"
            >
              50% · {{ fmt(pending / 2) }}
            </UButton>
            <UButton
              size="xs"
              variant="soft"
              color="neutral"
              @click="setAmount(pending / 4)"
            >
              25% · {{ fmt(pending / 4) }}
            </UButton>
          </div>
        </section>

        <!-- Method -->
        <section class="space-y-2">
          <label class="block text-sm font-medium text-default">
            {{ t('shared.collect.methodLabel') }}
          </label>
          <div class="grid grid-cols-3 gap-2">
            <button
              v-for="m in METHODS"
              :key="m.value"
              type="button"
              class="flex flex-col items-center gap-1 rounded-md border px-2 py-3 text-xs transition-all focus:outline-none focus:ring-1 focus:ring-primary-accent"
              :class="form.method === m.value
                ? 'border-primary-accent bg-primary-50 text-primary-accent dark:bg-primary-950'
                : 'border-default bg-elevated text-default hover:border-primary-accent'"
              @click="form.method = m.value"
            >
              <UIcon
                :name="m.icon"
                class="h-5 w-5"
              />
              <span>{{ t(`payments.methods.${m.value}`) }}</span>
            </button>
          </div>
        </section>

        <!-- F6 Task 31: read-only treasury-account preview — display
             only, never an override (see refreshAccountPreview's own
             comment for the resolution rule and why no treasury
             module / no reliably-resolvable account both render no
             guess). -->
        <p
          v-if="treasuryInstalled && resolvedAccountName"
          class="flex items-center gap-1.5 text-sm text-subtle"
        >
          <UIcon
            name="i-lucide-landmark"
            class="h-4 w-4 shrink-0"
          />
          {{ t('shared.collect.accountPreview', { account: resolvedAccountName }) }}
        </p>
        <p
          v-else-if="treasuryInstalled && accountRoutingAmbiguous"
          class="flex items-center gap-1.5 text-sm text-amber-600 dark:text-amber-400"
        >
          <UIcon
            name="i-lucide-triangle-alert"
            class="h-4 w-4 shrink-0"
          />
          {{ t('shared.collect.accountRoutingAmbiguous') }}
        </p>
        <p
          v-else-if="treasuryInstalled"
          class="flex items-center gap-1.5 text-sm text-subtle"
        >
          <UIcon
            name="i-lucide-landmark"
            class="h-4 w-4 shrink-0"
          />
          {{ t('shared.collect.accountAutoAssigned') }}
        </p>

        <!-- Date -->
        <section class="space-y-2">
          <label class="block text-sm font-medium text-default">
            {{ t('shared.collect.dateLabel') }}
          </label>
          <DatePicker
            v-model="paymentDateModel"
            class="flex-1"
          />
        </section>

        <!-- Caller-supplied narration (e.g. allocation breakdown) -->
        <slot
          name="narration"
          :amount="amount"
          :pending="pending"
        />

        <!-- Optional details -->
        <section>
          <button
            type="button"
            class="flex items-center gap-1 text-sm text-subtle hover:text-default"
            @click="showDetails = !showDetails"
          >
            <UIcon
              :name="showDetails ? 'i-lucide-chevron-down' : 'i-lucide-chevron-right'"
              class="h-4 w-4"
            />
            {{ t('shared.collect.optionalDetails') }}
          </button>
          <div
            v-if="showDetails"
            class="mt-3 space-y-3"
          >
            <UFormField :label="t('shared.collect.referenceLabel')">
              <UInput
                v-model="form.reference"
                class="w-full"
                :placeholder="t('shared.collect.referencePlaceholder')"
              />
            </UFormField>
            <UFormField :label="t('shared.collect.notesLabel')">
              <UInput
                v-model="form.notes"
                class="w-full"
              />
            </UFormField>
          </div>
        </section>

        <p
          v-if="error"
          class="text-sm text-red-600"
        >
          {{ error }}
        </p>
      </div>
    </template>

    <template #footer>
      <div class="flex w-full flex-col-reverse gap-2 sm:flex-row sm:justify-end">
        <UButton
          variant="ghost"
          color="neutral"
          :disabled="submitting"
          @click="close"
        >
          {{ t('shared.collect.cancel') }}
        </UButton>
        <UButton
          color="primary"
          size="lg"
          :loading="submitting"
          :disabled="!isValid || submitting"
          @click="submit"
        >
          <UIcon
            :name="submitIcon"
            class="me-1 h-4 w-4"
          />
          {{ submitText }} {{ fmt(amount) }}
        </UButton>
      </div>
    </template>
  </UModal>
</template>
