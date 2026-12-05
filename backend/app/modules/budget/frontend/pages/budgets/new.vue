<script setup lang="ts">
/**
 * Deep-link wrapper for ``/budgets/new`` — "New quote" is a modal now
 * (NewBudgetModal.vue, opened directly from /budgets), but patient
 * profiles still link here with ``?patient_id=X&from=patient`` (see
 * patients/QuickActionsCard.vue, patients/AdministrationTab.vue). This
 * page renders the list page underneath with the modal pre-opened, so
 * those existing links keep working without touching the other module.
 */
import { PERMISSIONS } from '~~/app/config/permissions'

const route = useRoute()
const router = useRouter()
const { can } = usePermissions()

const comesFromPatient = computed(() => route.query.from === 'patient' && !!route.query.patient_id)

if (!can(PERMISSIONS.budget.write)) {
  router.replace('/budgets')
}

const open = ref(true)

function onUpdateOpen(value: boolean) {
  open.value = value
  if (!value) {
    router.push(comesFromPatient.value ? `/patients/${route.query.patient_id}` : '/budgets')
  }
}

function onCreated(budget: { id: string }) {
  const queryParams = comesFromPatient.value
    ? `?from=patient&patientId=${route.query.patient_id}`
    : ''
  router.replace(`/budgets/${budget.id}${queryParams}`)
}
</script>

<template>
  <div>
    <NewBudgetModal
      :open="open"
      @update:open="onUpdateOpen"
      @created="onCreated"
    />
  </div>
</template>
