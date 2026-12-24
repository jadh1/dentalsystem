<script setup lang="ts">
import type { PaginatedResponse, StagedCollectionMethod, StagedCollectionResponse } from '~~/app/types'
import { PERMISSIONS } from '~~/app/config/permissions'

/**
 * /payments/staged-collections — F6 Task 32.
 *
 * Lists bank_transfer/direct_debit collections claimed via Task 31's
 * CollectAmountModal (BudgetCollectModal/InvoiceCollectModal) and lets
 * staff confirm them (once the transfer is actually verified received)
 * or cancel them (the transfer never arrived). Confirming goes through
 * the exact same `usePayments().create(..., pending_collection_id)`
 * chokepoint any other confirmation does — this screen never records
 * money by any other path.
 */

definePageMeta({ middleware: 'auth' })

const { t } = useI18n()
const { listStagedCollections, cancelStagedCollection } = usePayments()
const { can } = usePermissions()
const { confirm } = useConfirm()
const { formatDateTime: formatOrgDateTime } = useOrgDateTime()
const toast = useToast()
const api = useApi()

interface PatientBrief {
  id: string
  first_name: string
  last_name: string
}

interface StagedListFilters {
  status: string[]
  method: string[]
  patient_id: string | null
}

const defaults: StagedListFilters = {
  status: ['pending'],
  method: [],
  patient_id: null
}

async function fetcher(q: {
  filters: StagedListFilters
  page: number
  pageSize: number
}) {
  const response = await listStagedCollections({
    page: q.page,
    page_size: q.pageSize,
    status: q.filters.status[0],
    method: q.filters.method[0],
    patient_id: q.filters.patient_id ?? undefined
  })
  return { data: response.data, total: response.total }
}

const {
  filters,
  page,
  pageSize,
  rows: staged,
  total,
  totalPages,
  isLoading,
  error,
  setFilter,
  resetFilters,
  refresh
} = useListQuery<StagedListFilters, StagedCollectionResponse>({
  defaults,
  pageSize: 20,
  // Only one natural order (claimed date, newest first — the backend's
  // own fixed ordering); no SortMenu rendered, but useListQuery itself
  // requires these two fields regardless.
  sortable: ['claimed_at'],
  defaultSort: 'claimed_at:desc',
  fetcher
})

const STATUSES = ['pending', 'confirmed', 'cancelled'] as const
const statusItems = computed(() =>
  STATUSES.map(s => ({ label: t(`payments.stagedCollections.status.${s}`), value: s }))
)

const METHODS: StagedCollectionMethod[] = ['bank_transfer', 'direct_debit']
const methodItems = computed(() =>
  METHODS.map(m => ({ label: t(`payments.methods.${m}`), value: m }))
)

const activeFilterCount = computed(() => {
  let n = 0
  // "pending" is the default, not a user-applied filter choice.
  if (filters.value.status.length && filters.value.status[0] !== 'pending') n++
  if (filters.value.method.length) n++
  if (filters.value.patient_id) n++
  return n
})

async function patientFetcher(q: string) {
  const params = new URLSearchParams()
  params.set('page_size', '20')
  if (q) params.set('search', q)
  const res = await api.get<PaginatedResponse<PatientBrief & { phone?: string }>>(
    `/api/v1/patients?${params.toString()}`
  )
  return res.data.map(p => ({
    id: p.id,
    label: `${p.last_name}, ${p.first_name}`,
    sublabel: p.phone ?? undefined
  }))
}

async function patientResolver(id: string) {
  try {
    const res = await api.get<{ data: PatientBrief }>(`/api/v1/patients/${id}`)
    return { id: res.data.id, label: `${res.data.last_name}, ${res.data.first_name}` }
  } catch {
    return null
  }
}

function methodIcon(method: string): string {
  return method === 'bank_transfer' ? 'i-lucide-landmark' : 'i-lucide-repeat'
}

function patientName(p: PatientBrief | null | undefined): string {
  if (!p) return t('payments.list.row.noPatient')
  return `${p.last_name}, ${p.first_name}`
}

function statusColor(status: string): 'warning' | 'success' | 'neutral' {
  if (status === 'pending') return 'warning'
  if (status === 'confirmed') return 'success'
  return 'neutral'
}

// --- Confirm modal --------------------------------------------------------
const showConfirmModal = ref(false)
const confirmTarget = ref<StagedCollectionResponse | null>(null)

function openConfirm(row: StagedCollectionResponse) {
  confirmTarget.value = row
  showConfirmModal.value = true
}

function handleConfirmed() {
  showConfirmModal.value = false
  confirmTarget.value = null
  refresh()
}

// --- Cancel -----------------------------------------------------------------
async function handleCancel(row: StagedCollectionResponse) {
  const ok = await confirm({
    title: t('payments.stagedCollections.cancelConfirmTitle'),
    message: t('payments.stagedCollections.cancelConfirmMessage'),
    confirmColor: 'error'
  })
  if (!ok) return
  const result = await cancelStagedCollection(row.id)
  if (result) {
    toast.add({ title: t('payments.stagedCollections.cancelSuccess'), color: 'success' })
    refresh()
  } else {
    toast.add({ title: t('payments.stagedCollections.cancelError'), color: 'error' })
  }
}
</script>

<template>
  <div>
    <DataListLayout
      :title="t('payments.stagedCollections.title')"
      :subtitle="t('payments.stagedCollections.subtitle')"
      :loading="isLoading"
      :empty="!staged.length"
      :error="error"
      :page="page"
      :page-size="pageSize"
      :total="total"
      :total-pages="totalPages"
      @update:page="(v) => (page = v)"
    >
      <template #toolbar>
        <FilterBar
          :active-count="activeFilterCount"
          @reset="resetFilters"
        >
          <FilterChipMulti
            :model-value="filters.status"
            :items="statusItems"
            :multiple="false"
            :label="t('payments.stagedCollections.filter.status')"
            icon="i-lucide-circle-dot"
            @update:model-value="(v) => setFilter('status', v)"
          />

          <FilterChipMulti
            :model-value="filters.method"
            :items="methodItems"
            :multiple="false"
            :label="t('payments.stagedCollections.filter.method')"
            icon="i-lucide-credit-card"
            @update:model-value="(v) => setFilter('method', v)"
          />

          <FilterEntityPicker
            :model-value="filters.patient_id"
            :label="t('payments.stagedCollections.filter.patient')"
            icon="i-lucide-user"
            :fetcher="patientFetcher"
            :resolve="patientResolver"
            @update:model-value="(v) => setFilter('patient_id', v)"
          />
        </FilterBar>
      </template>

      <template #empty>
        <EmptyState
          icon="i-lucide-landmark"
          :title="t('payments.stagedCollections.empty')"
        />
      </template>

      <template #rows>
        <DataListItem
          v-for="row in staged"
          :key="row.id"
        >
          <template #row>
            <div class="shrink-0">
              <UAvatar
                :alt="row.patient?.first_name ?? '?'"
                size="sm"
              />
            </div>
            <div class="flex-1 min-w-0">
              <div class="text-ui text-default flex items-center gap-2 flex-wrap">
                {{ patientName(row.patient) }}
              </div>
              <div class="text-caption text-subtle flex items-center gap-2 flex-wrap">
                <span>{{ formatOrgDateTime(row.claimed_at) }}</span>
                <span class="inline-flex items-center gap-1">
                  <UIcon
                    :name="methodIcon(row.method)"
                    class="w-3.5 h-3.5"
                  />
                  {{ t(`payments.methods.${row.method}`) }}
                </span>
              </div>
            </div>
            <UBadge
              :color="statusColor(row.status)"
              variant="subtle"
              size="xs"
            >
              {{ t(`payments.stagedCollections.status.${row.status}`) }}
            </UBadge>
            <div class="shrink-0 text-end min-w-[100px]">
              <Money
                :value="row.amount"
                strong
              />
            </div>
            <div
              v-if="row.status === 'pending' && can(PERMISSIONS.payments.recordWrite)"
              class="shrink-0 flex items-center gap-1"
            >
              <UButton
                variant="soft"
                color="primary"
                size="xs"
                icon="i-lucide-check"
                @click="openConfirm(row)"
              >
                {{ t('payments.stagedCollections.confirmAction') }}
              </UButton>
              <UButton
                variant="soft"
                color="error"
                size="xs"
                icon="i-lucide-x"
                :aria-label="t('payments.stagedCollections.cancelAction')"
                :title="t('payments.stagedCollections.cancelAction')"
                @click="handleCancel(row)"
              />
            </div>
          </template>

          <template #card>
            <div class="flex items-center justify-between gap-2">
              <div class="min-w-0 flex-1">
                <div class="font-medium text-default truncate">
                  {{ patientName(row.patient) }}
                </div>
                <div class="text-caption text-subtle truncate flex items-center gap-1">
                  <UIcon
                    :name="methodIcon(row.method)"
                    class="w-3.5 h-3.5"
                  />
                  {{ formatOrgDateTime(row.claimed_at) }} · {{ t(`payments.methods.${row.method}`) }}
                </div>
              </div>
              <div class="text-end shrink-0">
                <Money
                  :value="row.amount"
                  strong
                />
                <div>
                  <UBadge
                    :color="statusColor(row.status)"
                    variant="subtle"
                    size="xs"
                  >
                    {{ t(`payments.stagedCollections.status.${row.status}`) }}
                  </UBadge>
                </div>
              </div>
            </div>
            <div
              v-if="row.status === 'pending' && can(PERMISSIONS.payments.recordWrite)"
              class="flex justify-end gap-2"
            >
              <UButton
                variant="soft"
                color="error"
                size="xs"
                icon="i-lucide-x"
                @click="handleCancel(row)"
              >
                {{ t('payments.stagedCollections.cancelAction') }}
              </UButton>
              <UButton
                variant="soft"
                color="primary"
                size="xs"
                icon="i-lucide-check"
                @click="openConfirm(row)"
              >
                {{ t('payments.stagedCollections.confirmAction') }}
              </UButton>
            </div>
          </template>
        </DataListItem>
      </template>
    </DataListLayout>

    <ConfirmStagedCollectionModal
      v-if="confirmTarget"
      v-model:open="showConfirmModal"
      :staged="confirmTarget"
      @confirmed="handleConfirmed"
    />
  </div>
</template>
