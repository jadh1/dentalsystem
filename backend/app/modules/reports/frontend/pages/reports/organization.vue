<script setup lang="ts">
import type { OrganizationBillingSummary } from '../../composables/useReports'
import { toISODate } from '~~/app/utils/wallClock'

const { t } = useI18n()
const router = useRouter()
const { fetchOrganizationBillingSummary, formatCurrency, fetchFailed, resetFetchFailed }
  = useReports()

const isLoading = ref(false)
const summary = ref<OrganizationBillingSummary | null>(null)

const today = new Date()
const firstDayOfMonth = new Date(today.getFullYear(), today.getMonth(), 1)
const dateFrom = ref(toISODate(firstDayOfMonth))
const dateTo = ref(toISODate(today))
const dateFromModel = computed({
  get: () => dateFrom.value || null,
  set: (v: string | null) => { dateFrom.value = v ?? '' }
})
const dateToModel = computed({
  get: () => dateTo.value || null,
  set: (v: string | null) => { dateTo.value = v ?? '' }
})

async function loadReport() {
  isLoading.value = true
  resetFetchFailed()
  try {
    summary.value = await fetchOrganizationBillingSummary(dateFrom.value, dateTo.value)
  } finally {
    isLoading.value = false
  }
}

watch([dateFrom, dateTo], () => {
  loadReport()
})

onMounted(() => {
  loadReport()
})

function goBack() {
  router.push('/reports')
}
</script>

<template>
  <div class="space-y-6">
    <div class="flex items-center justify-between">
      <div class="flex items-center gap-4">
        <UButton
          variant="ghost"
          color="neutral"
          icon="i-lucide-arrow-left"
          :aria-label="t('common.back')"
          @click="goBack"
        />
        <div>
          <h1 class="text-display text-default">
            {{ t('reports.organization.title') }}
          </h1>
          <p class="text-caption text-subtle">
            {{ t('reports.organization.description') }}
          </p>
        </div>
      </div>
    </div>

    <UCard>
      <div class="flex flex-wrap items-end gap-4">
        <UFormField :label="t('reports.billing.from')">
          <DatePicker v-model="dateFromModel" />
        </UFormField>
        <UFormField :label="t('reports.billing.to')">
          <DatePicker v-model="dateToModel" />
        </UFormField>
        <UButton
          :loading="isLoading"
          @click="loadReport"
        >
          {{ t('reports.billing.refresh') }}
        </UButton>
      </div>
    </UCard>

    <div
      v-if="isLoading"
      class="flex justify-center py-12"
    >
      <UIcon
        name="i-lucide-loader-2"
        class="h-8 w-8 animate-spin text-primary-accent"
      />
    </div>

    <UAlert
      v-else-if="fetchFailed"
      icon="i-lucide-triangle-alert"
      color="error"
      variant="subtle"
      :title="t('reports.loadError')"
      :actions="[{
        label: t('common.retry'),
        color: 'error',
        variant: 'soft',
        onClick: () => loadReport()
      }]"
    />

    <template v-else-if="summary">
      <div class="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-4 gap-4">
        <UCard>
          <div class="text-center">
            <p class="text-caption text-subtle">
              {{ t('reports.billing.totalInvoiced') }}
            </p>
            <p class="text-display text-default">
              {{ formatCurrency(summary.total_invoiced) }}
            </p>
            <p class="text-caption text-subtle">
              {{ summary.invoice_count }} {{ t('reports.billing.invoices') }}
            </p>
          </div>
        </UCard>

        <UCard>
          <div class="text-center">
            <p class="text-caption text-subtle">
              {{ t('reports.billing.totalCollected') }}
            </p>
            <p class="text-display text-default text-success-accent">
              {{ formatCurrency(summary.total_paid) }}
            </p>
            <p class="text-caption text-subtle">
              {{ summary.paid_count }} {{ t('reports.billing.paid') }}
            </p>
          </div>
        </UCard>

        <UCard>
          <div class="text-center">
            <p class="text-caption text-subtle">
              {{ t('reports.billing.pending') }}
            </p>
            <p class="text-display text-default text-warning-accent">
              {{ formatCurrency(summary.total_pending) }}
            </p>
          </div>
        </UCard>

        <UCard>
          <div class="text-center">
            <p class="text-caption text-subtle">
              {{ t('reports.billing.overdue') }}
            </p>
            <p
              class="text-display text-default"
              :class="summary.overdue_count > 0 ? 'text-danger-accent' : 'text-default'"
            >
              {{ summary.overdue_count }}
            </p>
            <p class="text-caption text-subtle">
              {{ t('reports.billing.invoices') }}
            </p>
          </div>
        </UCard>
      </div>

      <UCard>
        <template #header>
          <h3 class="font-semibold text-default">
            {{ t('reports.organization.byClinic') }}
          </h3>
        </template>

        <div
          v-if="summary.clinics.length > 0"
          class="overflow-x-auto"
        >
          <table class="min-w-full divide-y divide-[var(--color-border-subtle)]">
            <thead>
              <tr>
                <th class="px-3 py-2 text-start text-xs font-medium text-subtle uppercase">
                  {{ t('reports.organization.clinic') }}
                </th>
                <th class="px-3 py-2 text-end text-xs font-medium text-subtle uppercase">
                  {{ t('reports.billing.totalInvoiced') }}
                </th>
                <th class="px-3 py-2 text-end text-xs font-medium text-subtle uppercase">
                  {{ t('reports.billing.totalCollected') }}
                </th>
                <th class="px-3 py-2 text-end text-xs font-medium text-subtle uppercase">
                  {{ t('reports.billing.pending') }}
                </th>
                <th class="px-3 py-2 text-end text-xs font-medium text-subtle uppercase">
                  {{ t('reports.billing.overdue') }}
                </th>
              </tr>
            </thead>
            <tbody class="divide-y divide-[var(--color-border-subtle)]">
              <tr
                v-for="clinic in summary.clinics"
                :key="clinic.clinic_id"
              >
                <td class="px-3 py-2 text-sm text-muted">
                  {{ clinic.clinic_name }}
                </td>
                <td class="px-3 py-2 text-sm text-end text-muted">
                  {{ formatCurrency(clinic.total_invoiced) }}
                </td>
                <td class="px-3 py-2 text-sm text-end text-success-accent">
                  {{ formatCurrency(clinic.total_paid) }}
                </td>
                <td class="px-3 py-2 text-sm text-end text-warning-accent">
                  {{ formatCurrency(clinic.total_pending) }}
                </td>
                <td class="px-3 py-2 text-sm text-end font-medium text-default">
                  {{ clinic.overdue_count }}
                </td>
              </tr>
            </tbody>
          </table>
        </div>
        <p
          v-else
          class="text-subtle text-center py-4"
        >
          {{ t('reports.organization.noClinics') }}
        </p>
      </UCard>
    </template>
  </div>
</template>
