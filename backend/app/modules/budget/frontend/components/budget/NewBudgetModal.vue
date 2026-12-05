<script setup lang="ts">
import type { Patient, BudgetCreate, Budget } from '~~/app/types'
import { errorMessage } from '~~/app/utils/error'
import { toISODate } from '~~/app/utils/wallClock'

const props = defineProps<{
  open: boolean
}>()
const emit = defineEmits<{
  'update:open': [value: boolean]
  'created': [budget: Budget]
}>()

const { t } = useI18n()
const toast = useToast()
const { createBudget } = useBudgets()

const selectedPatient = ref<Patient | null>(null)
const isCreating = ref(false)

const form = reactive({
  valid_from: toISODate(new Date()),
  valid_until: '',
  patient_notes: '',
  internal_notes: ''
})

// Reset to a clean slate every time the modal is reopened — otherwise a
// previously created budget's leftover form state (patient, notes, dates)
// would reappear on the next "New quote" click.
watch(() => props.open, (isOpen) => {
  if (isOpen) {
    selectedPatient.value = null
    form.valid_from = toISODate(new Date())
    form.valid_until = ''
    form.patient_notes = ''
    form.internal_notes = ''
  }
})

// DatePicker's v-model is `string | null`. valid_from is required — a
// clear falls back to the current value instead, since DatePicker has no
// participation in the form's own constraint validation. valid_until
// stays optional, matching `|| undefined` below.
const validFromModel = computed({
  get: () => form.valid_from || null,
  set: (v: string | null) => { form.valid_from = v ?? form.valid_from }
})
const validUntilModel = computed({
  get: () => form.valid_until || null,
  set: (v: string | null) => { form.valid_until = v ?? '' }
})

const canSubmit = computed(() => !!selectedPatient.value && !isCreating.value)

function closeModal() {
  if (!isCreating.value) {
    emit('update:open', false)
  }
}

async function handleCreate() {
  if (!selectedPatient.value) return

  isCreating.value = true

  try {
    const data: BudgetCreate = {
      patient_id: selectedPatient.value.id,
      valid_from: form.valid_from,
      valid_until: form.valid_until || undefined,
      patient_notes: form.patient_notes || undefined,
      internal_notes: form.internal_notes || undefined
    }

    const budget = await createBudget(data)

    toast.add({
      title: t('common.success'),
      description: t('budget.messages.created'),
      color: 'success'
    })

    emit('created', budget)
    emit('update:open', false)
  } catch (e) {
    toast.add({
      title: t('common.error'),
      description: errorMessage(e, t('budget.errors.create')),
      color: 'error'
    })
  } finally {
    isCreating.value = false
  }
}
</script>

<template>
  <UModal
    :open="open"
    :dismissible="!isCreating"
    :ui="{ content: 'max-h-[85vh] flex flex-col sm:max-w-xl' }"
    @update:open="emit('update:open', $event)"
  >
    <template #content>
      <UCard :ui="{ root: 'flex flex-col min-h-0', body: 'overflow-y-auto min-h-0' }">
        <template #header>
          <h3 class="font-semibold text-default">
            {{ t('budget.new') }}
          </h3>
        </template>

        <form
          class="space-y-6"
          @submit.prevent="handleCreate"
        >
          <!-- Patient selection -->
          <UFormField
            :label="t('budget.patient')"
            required
          >
            <PatientVisualSelector
              v-model="selectedPatient"
              in-modal
              :placeholder="t('budget.selectPatient')"
            />
            <p class="text-caption text-subtle mt-1">
              {{ t('budget.selectPatientHint') }}
            </p>
          </UFormField>

          <!-- Other modules (treatment_plan) may warn about existing plans. -->
          <ModuleSlot
            name="budget.new.form"
            :ctx="{ patient: selectedPatient }"
          />

          <!-- Validity dates -->
          <div class="grid grid-cols-1 sm:grid-cols-2 gap-4">
            <UFormField
              :label="t('budget.validFrom')"
              required
            >
              <DatePicker v-model="validFromModel" />
            </UFormField>
            <UFormField :label="t('budget.validUntil')">
              <DatePicker v-model="validUntilModel" />
              <p class="text-caption text-subtle mt-1">
                {{ t('budget.validUntilHint') }}
              </p>
            </UFormField>
          </div>

          <!-- Notes -->
          <UFormField :label="t('budget.patientNotes')">
            <UTextarea
              v-model="form.patient_notes"
              class="w-full"
              :placeholder="t('budget.patientNotesPlaceholder')"
              :rows="4"
              autoresize
            />
          </UFormField>

          <UFormField :label="t('budget.internalNotes')">
            <UTextarea
              v-model="form.internal_notes"
              class="w-full"
              :placeholder="t('budget.internalNotesPlaceholder')"
              :rows="4"
              autoresize
            />
          </UFormField>
        </form>

        <template #footer>
          <div class="flex justify-end gap-3">
            <UButton
              variant="outline"
              color="neutral"
              :disabled="isCreating"
              @click="closeModal"
            >
              {{ t('common.cancel') }}
            </UButton>
            <UButton
              color="primary"
              icon="i-lucide-plus"
              :disabled="!canSubmit"
              :loading="isCreating"
              @click="handleCreate"
            >
              {{ t('budget.createAndAddItems') }}
            </UButton>
          </div>
        </template>
      </UCard>
    </template>
  </UModal>
</template>
