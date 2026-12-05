<script setup lang="ts">
/**
 * Deep-link wrapper for ``/invoices/new`` — "New invoice" is a modal now
 * (NewInvoiceModal.vue, opened directly from /invoices), but
 * PatientBillingSummary.vue still links here with
 * ``?patient_id=X&from=patient``. This page renders the list page
 * underneath with the modal pre-opened, so that existing link keeps
 * working without touching the other component.
 */
const route = useRoute()
const router = useRouter()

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
