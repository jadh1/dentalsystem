<script setup lang="ts">
/**
 * Deep-link wrapper for ``/invoices/new`` — "New invoice" is a modal now
 * (NewInvoiceModal.vue, opened directly from /invoices), but
 * PatientBillingSummary.vue still links here with
 * ``?patient_id=X&from=patient``. This page renders the list page
 * underneath with the modal pre-opened, so that existing link keeps
 * working without touching the other component.
 */
import { PERMISSIONS } from '~~/app/config/permissions'

const route = useRoute()
const router = useRouter()

// Deep-link bypasses /invoices' own `v-if="can(billing.write)"` on the
// "New invoice" trigger — guard the route itself too.
const { can } = usePermissions()
if (!can(PERMISSIONS.billing.write)) await navigateTo('/invoices')

const comesFromPatient = computed(() => route.query.from === 'patient' && !!route.query.patient_id)

const open = ref(true)

function onUpdateOpen(value: boolean) {
  open.value = value
  if (!value) {
    router.push(comesFromPatient.value ? `/patients/${route.query.patient_id}` : '/invoices')
  }
}

function onCreated(invoice: { id: string }) {
  const queryParams = comesFromPatient.value
    ? `?from=patient&patientId=${route.query.patient_id}`
    : ''
  router.replace(`/invoices/${invoice.id}${queryParams}`)
}
</script>

<template>
  <div>
    <NewInvoiceModal
      :open="open"
      @update:open="onUpdateOpen"
      @created="onCreated"
    />
  </div>
</template>
