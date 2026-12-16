<script setup lang="ts">
import type { InvoiceItemCreate, Invoice, Patient, VatType } from '~~/app/types'
import { errorMessage } from '~~/app/utils/error'

const props = defineProps<{
  open: boolean
}>()
const emit = defineEmits<{
  'update:open': [value: boolean]
  'created': [invoice: Invoice]
}>()

const { t } = useI18n()
const toast = useToast()
const { confirm } = useConfirm()
const { createInvoice } = useInvoices()
const { currentClinic, fetchClinic, defaultPaymentTermDays } = useClinic()
const api = useApi()

const isLoading = ref(false)
const vatTypes = ref<VatType[]>([])
const selectedPatient = ref<Patient | null>(null)

const form = reactive({
  patient_id: '',
  payment_term_days: 30,
  due_date: '',
  internal_notes: '',
  public_notes: ''
})

const dueDateModel = computed({
  get: () => form.due_date || null,
  set: (v: string | null) => { form.due_date = v ?? '' }
})

const items = ref<InvoiceItemCreate[]>([])
const isItemModalOpen = ref(false)

function openAddItemModal() {
  isItemModalOpen.value = true
}

function handleItemAdded(item: InvoiceItemCreate) {
  items.value.push({
    ...item,
    display_order: items.value.length
  })
}

function removeItem(index: number) {
  items.value.splice(index, 1)
  items.value.forEach((item, i) => {
    item.display_order = i
  })
}

function getItemTotal(item: InvoiceItemCreate): number {
  const subtotal = item.unit_price * (item.quantity || 1)
  const vatType = vatTypes.value.find(v => v.id === item.vat_type_id)
  const vatRate = Number(vatType?.rate || 0)
  const tax = subtotal * (vatRate / 100)
  return subtotal + tax
}

const totals = computed(() => {
  let subtotal = 0
  let totalTax = 0
  items.value.forEach((item) => {
    const itemSubtotal = item.unit_price * (item.quantity || 1)
    const vatType = vatTypes.value.find(v => v.id === item.vat_type_id)
    const vatRate = Number(vatType?.rate || 0)
    const tax = itemSubtotal * (vatRate / 100)
    subtotal += itemSubtotal
    totalTax += tax
  })
  return { subtotal, totalTax, total: subtotal + totalTax }
})

const { format: formatCurrency } = useCurrency()

function handlePatientSelect(patient: Patient | null) {
  selectedPatient.value = patient
  form.patient_id = patient?.id ?? ''
}

// Reset whenever the modal is (re)opened — a previous invoice's leftover
// state must never reappear, same as NewBudgetModal.vue.
watch(() => props.open, async (isOpen) => {
  if (!isOpen) return
  selectedPatient.value = null
  form.patient_id = ''
  form.due_date = ''
  form.internal_notes = ''
  form.public_notes = ''
  items.value = []
  try {
    if (!currentClinic.value) await fetchClinic()
    form.payment_term_days = defaultPaymentTermDays.value
    const response = await api.get<{ data: VatType[] }>('/api/v1/catalog/vat-types')
    vatTypes.value = response.data
  } catch (e) {
    console.error('Failed to load VAT types:', e)
  }
}, { immediate: true })

function closeModal() {
  if (!isLoading.value) {
    emit('update:open', false)
  }
}

async function handleSubmit() {
  if (!form.patient_id) {
    toast.add({ title: t('common.error'), description: t('invoice.errors.patientRequired'), color: 'error' })
    return
  }
  if (items.value.length === 0) {
    toast.add({ title: t('common.error'), description: t('invoice.errors.itemsRequired'), color: 'error' })
    return
  }

  isLoading.value = true
  try {
    const invoice = await createInvoice({
      patient_id: form.patient_id,
      payment_term_days: form.payment_term_days,
      due_date: form.due_date || undefined,
      internal_notes: form.internal_notes || undefined,
      public_notes: form.public_notes || undefined,
      items: items.value
    })

    toast.add({ title: t('common.success'), description: t('invoice.messages.created'), color: 'success' })
    emit('created', invoice)
    emit('update:open', false)
  } catch (e) {
    toast.add({ title: t('common.error'), description: errorMessage(e, t('invoice.errors.create')), color: 'error' })
  } finally {
    isLoading.value = false
  }
}

async function handleCancelClick() {
  if (items.value.length === 0 && !form.patient_id) {
    closeModal()
    return
  }
  const confirmed = await confirm({
    title: t('invoice.title'),
    message: t('common.discardChanges', 'Discard this draft invoice?'),
    confirmColor: 'warning',
    icon: 'i-lucide-alert-triangle'
  })
  if (confirmed) closeModal()
}
</script>

<template>
  <UModal
    :open="open"
    :dismissible="!isLoading"
    :ui="{ content: 'max-h-[85vh] flex flex-col sm:max-w-3xl' }"
    @update:open="(v) => { if (!v) handleCancelClick(); }"
  >
    <template #content>
      <UCard :ui="{ root: 'flex flex-col min-h-0', body: 'overflow-y-auto min-h-0' }">
        <template #header>
          <h3 class="font-semibold text-default">
            {{ t('invoice.new') }}
          </h3>
        </template>

        <div class="space-y-6">
          <!-- Patient selection -->
          <div>
            <h4 class="font-semibold text-default mb-2">
              {{ t('invoice.patient') }}
            </h4>
            <PatientVisualSelector
              :model-value="selectedPatient"
              in-modal
              @update:model-value="handlePatientSelect"
            />
            <div
              v-if="selectedPatient"
              class="mt-2 flex items-center gap-2"
            >
              <UBadge
                v-if="selectedPatient.has_complete_billing_info"
                color="success"
                variant="subtle"
                size="xs"
              >
                <UIcon
                  name="i-lucide-check"
                  class="w-3 h-3 me-1"
                />
                {{ t('invoice.billingDataComplete') }}
              </UBadge>
              <UBadge
                v-else
                color="warning"
                variant="subtle"
                size="xs"
              >
                <UIcon
                  name="i-lucide-alert-triangle"
                  class="w-3 h-3 me-1"
                />
                {{ t('invoice.billingDataIncomplete') }}
              </UBadge>
            </div>
          </div>

          <!-- Payment terms -->
          <div>
            <h4 class="font-semibold text-default mb-2">
              {{ t('invoice.paymentTerms') }}
            </h4>
            <div class="grid grid-cols-1 sm:grid-cols-2 gap-4">
              <UFormField :label="t('invoice.paymentTermDays')">
                <UInput
                  v-model.number="form.payment_term_days"
                  type="number"
                  class="w-full"
                  :min="0"
                />
              </UFormField>
              <UFormField :label="t('invoice.dueDate')">
                <DatePicker v-model="dueDateModel" />
              </UFormField>
            </div>
          </div>

          <!-- Items -->
          <div>
            <div class="flex items-center justify-between mb-2">
              <h4 class="font-semibold text-default">
                {{ t('invoice.items') }}
              </h4>
              <UButton
                icon="i-lucide-plus"
                size="sm"
                @click="openAddItemModal"
              >
                {{ t('invoice.addItem') }}
              </UButton>
            </div>

            <div
              v-if="items.length === 0"
              class="text-center py-8 text-subtle border border-dashed border-default rounded-lg"
            >
              <UIcon
                name="i-lucide-file-text"
                class="w-10 h-10 mx-auto mb-2 text-subtle"
              />
              <p>{{ t('budget.items.empty') }}</p>
            </div>

            <div
              v-else
              class="divide-y divide-[var(--color-border-subtle)] border border-default rounded-lg"
            >
              <div
                v-for="(item, index) in items"
                :key="index"
                class="p-4 flex items-start gap-4"
              >
                <div class="flex-1">
                  <div class="flex items-center gap-2">
                    <span class="font-medium text-default">{{ item.description }}</span>
                    <span
                      v-if="item.tooth_number"
                      class="text-caption text-subtle"
                    >
                      #{{ item.tooth_number }}
                      <span v-if="item.surfaces?.length">({{ item.surfaces.join(', ') }})</span>
                    </span>
                  </div>
                  <p class="text-caption text-subtle mt-1">
                    {{ item.quantity }} x {{ formatCurrency(item.unit_price) }}
                    <span
                      v-if="item.discount_value"
                      class="text-success-accent"
                    >
                      - {{ item.discount_type === 'percentage' ? `${item.discount_value}%` : formatCurrency(item.discount_value) }}
                    </span>
                  </p>
                </div>
                <div class="text-end">
                  <p class="font-semibold text-default">
                    {{ formatCurrency(getItemTotal(item)) }}
                  </p>
                </div>
                <UButton
                  variant="ghost"
                  color="error"
                  icon="i-lucide-trash-2"
                  :aria-label="t('common.delete')"
                  size="sm"
                  @click="removeItem(index)"
                />
              </div>
            </div>
          </div>

          <!-- Notes -->
          <div class="grid grid-cols-1 sm:grid-cols-2 gap-4">
            <UFormField :label="t('invoice.publicNotes')">
              <UTextarea
                v-model="form.public_notes"
                class="w-full"
                :rows="3"
                :placeholder="t('invoice.publicNotesPlaceholder')"
              />
            </UFormField>
            <UFormField :label="t('invoice.internalNotes')">
              <UTextarea
                v-model="form.internal_notes"
                class="w-full"
                :rows="3"
                :placeholder="t('invoice.internalNotesPlaceholder')"
              />
            </UFormField>
          </div>

          <!-- Summary -->
          <div class="border-t border-default pt-4 space-y-2">
            <div class="flex justify-between text-sm">
              <span class="text-subtle">{{ t('invoice.subtotal') }}</span>
              <span class="font-medium">{{ formatCurrency(totals.subtotal) }}</span>
            </div>
            <div class="flex justify-between text-sm">
              <span class="text-subtle">{{ t('invoice.tax') }}</span>
              <span class="font-medium">{{ formatCurrency(totals.totalTax) }}</span>
            </div>
            <div class="flex justify-between pt-2 border-t border-default">
              <span class="font-semibold text-default">{{ t('invoice.total') }}</span>
              <span class="font-bold text-lg text-default">{{ formatCurrency(totals.total) }}</span>
            </div>
          </div>
        </div>

        <template #footer>
          <div class="flex justify-end gap-3">
            <UButton
              variant="outline"
              color="neutral"
              :disabled="isLoading"
              @click="handleCancelClick"
            >
              {{ t('common.cancel') }}
            </UButton>
            <UButton
              color="primary"
              :loading="isLoading"
              :disabled="!form.patient_id || items.length === 0"
              @click="handleSubmit"
            >
              {{ t('invoice.createDraft') }}
            </UButton>
          </div>
        </template>
      </UCard>
    </template>
  </UModal>

  <NewInvoiceItemModal
    v-model:open="isItemModalOpen"
    @added="handleItemAdded"
  />
</template>
