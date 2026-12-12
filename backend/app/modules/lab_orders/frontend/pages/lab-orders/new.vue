<script setup lang="ts">
import { PERMISSIONS } from '~~/app/config/permissions'
import type { Patient } from '~/types'
import { useLabOrders, type WorkType, type ImpressionType, type Shade, VITA_CLASSICAL_SHADES } from '../../composables/useLabOrders'
import { toISODate } from '~~/app/utils/wallClock'

definePageMeta({ middleware: ['auth'] })

const { t } = useI18n()
const { can } = usePermissions()
const labOrdersApi = useLabOrders()
const contactsApi = useContacts()

if (!can(PERMISSIONS.labOrders.write)) await navigateTo('/lab-orders')

const workTypes: WorkType[] = ['crown', 'bridge', 'denture', 'implant', 'veneer', 'orthodontic', 'repair', 'other']
const impressionTypes: ImpressionType[] = ['alginate', 'pvs_silicone', 'digital_scan', 'other']
const selectedPatient = ref<Patient | null>(null)
const labs = ref<{ id: string, name: string }[]>([])
const saving = ref(false)
const form = ref({
  lab_contact_id: '',
  work_type: 'crown' as WorkType,
  tooth_reference: '',
  impression_type: undefined as ImpressionType | undefined,
  antagonist_info: '',
  shade: undefined as Shade | undefined,
  sent_date: toISODate(new Date()),
  expected_date: '',
  notes: ''
})

// DatePicker's v-model is `string | null`. sent_date is always submitted
// (clear falls back to today); expected_date stays optional (clear goes
// back to '', matching `|| null` on submit below).
const sentDateModel = computed({
  get: () => form.value.sent_date || null,
  set: (v: string | null) => { form.value.sent_date = v ?? toISODate(new Date()) }
})
const expectedDateModel = computed({
  get: () => form.value.expected_date || null,
  set: (v: string | null) => { form.value.expected_date = v ?? '' }
})

onMounted(async () => {
  const response = await contactsApi.list({ contact_type: 'lab', page: 1, page_size: 100 })
  labs.value = response.data.map(contact => ({ id: contact.id, name: contact.name }))
  form.value.lab_contact_id = labs.value[0]?.id ?? ''
})

async function submit() {
  if (!selectedPatient.value || !form.value.lab_contact_id) return
  saving.value = true
  try {
    await labOrdersApi.create({
      patient_id: selectedPatient.value.id,
      lab_contact_id: form.value.lab_contact_id,
      work_type: form.value.work_type,
      tooth_reference: form.value.tooth_reference || null,
      impression_type: form.value.impression_type ?? null,
      antagonist_info: form.value.antagonist_info || null,
      shade: form.value.shade ?? null,
      sent_date: form.value.sent_date,
      expected_date: form.value.expected_date || null,
      notes: form.value.notes || null
    })
    await navigateTo('/lab-orders')
  } finally { saving.value = false }
}
</script>

<template>
  <div class="p-4 space-y-4 max-w-2xl">
    <div>
      <h1 class="text-h2 text-default">
        {{ t('labOrders.add') }}
      </h1>
      <p class="text-sm text-muted-foreground">
        {{ t('labOrders.addSubtitle') }}
      </p>
    </div>

    <UAlert
      v-if="labs.length === 0"
      color="warning"
      variant="subtle"
      icon="i-lucide-triangle-alert"
      :title="t('labOrders.noLabsHint')"
      :actions="[{ label: t('labOrders.goToContacts'), to: '/contacts', color: 'warning' }]"
    />

    <UCard>
      <div class="space-y-5">
        <h2 class="text-caption font-semibold uppercase tracking-wide text-subtle">
          {{ t('labOrders.sections.patientAndLab') }}
        </h2>
        <UFormField
          :label="t('labOrders.patient')"
          required
        >
          <PatientSearch
            v-model="selectedPatient"
            :placeholder="t('labOrders.selectPatient')"
          />
        </UFormField>
        <UFormField
          :label="t('labOrders.lab')"
          required
        >
          <USelect
            v-model="form.lab_contact_id"
            :items="labs.map(lab => ({ value: lab.id, label: lab.name }))"
            :placeholder="t('labOrders.selectLab')"
            class="w-full"
          />
        </UFormField>

        <USeparator />

        <h2 class="text-caption font-semibold uppercase tracking-wide text-subtle">
          {{ t('labOrders.sections.orderDetails') }}
        </h2>
        <div class="grid grid-cols-1 sm:grid-cols-2 gap-4">
          <UFormField :label="t('labOrders.workType')">
            <USelect
              v-model="form.work_type"
              :items="workTypes.map(value => ({ value, label: t(`labOrders.workTypes.${value}`) }))"
              class="w-full"
            />
          </UFormField>
          <UFormField :label="t('labOrders.tooth')">
            <UInput
              v-model="form.tooth_reference"
              :aria-label="t('labOrders.tooth')"
              class="w-full"
            />
          </UFormField>
        </div>
        <div class="grid grid-cols-1 sm:grid-cols-2 gap-4">
          <UFormField :label="t('labOrders.impressionType')">
            <USelect
              v-model="form.impression_type"
              :items="impressionTypes.map(value => ({ value, label: t(`labOrders.impressionTypes.${value}`) }))"
              :placeholder="t('labOrders.impressionType')"
              class="w-full"
            />
          </UFormField>
          <UFormField :label="t('labOrders.shade')">
            <USelect
              v-model="form.shade"
              :items="VITA_CLASSICAL_SHADES.map(value => ({ value, label: value }))"
              :placeholder="t('labOrders.shade')"
              class="w-full"
            />
          </UFormField>
        </div>
        <UFormField :label="t('labOrders.antagonistInfo')">
          <UInput
            v-model="form.antagonist_info"
            :aria-label="t('labOrders.antagonistInfo')"
            class="w-full"
          />
        </UFormField>

        <USeparator />

        <h2 class="text-caption font-semibold uppercase tracking-wide text-subtle">
          {{ t('labOrders.sections.dates') }}
        </h2>
        <div class="grid grid-cols-1 sm:grid-cols-2 gap-4">
          <UFormField :label="t('labOrders.sentDate')">
            <DatePicker v-model="sentDateModel" />
          </UFormField>
          <UFormField :label="t('labOrders.expectedDate')">
            <DatePicker v-model="expectedDateModel" />
          </UFormField>
        </div>

        <USeparator />

        <UFormField :label="t('labOrders.notes')">
          <UTextarea
            v-model="form.notes"
            :rows="4"
            :aria-label="t('labOrders.notes')"
            class="w-full"
          />
        </UFormField>
      </div>

      <template #footer>
        <div class="flex justify-end gap-2">
          <UButton
            variant="ghost"
            to="/lab-orders"
          >
            {{ t('labOrders.cancel') }}
          </UButton>
          <UButton
            :loading="saving"
            :disabled="!selectedPatient || !form.lab_contact_id"
            @click="submit"
          >
            {{ t('labOrders.save') }}
          </UButton>
        </div>
      </template>
    </UCard>
  </div>
</template>
