<script setup lang="ts">
import type { SemanticRole } from '~~/app/config/severity'
import { PERMISSIONS } from '~~/app/config/permissions'
import { useTelephony, type CallLog } from '../../composables/useTelephony'
import { formatCallTime, formatCallDuration } from '../../utils/callTime'

/**
 * /calls — the receptionist's call log + live view.
 *
 * Deliberately built on the same DataListLayout/useListQuery primitives
 * as /leads, /patients, /budgets, /invoices — not a bespoke table. That
 * shared shell is what gives this page (for free) consistent alignment,
 * loading/empty/error states, pagination and mobile card fallback.
 */
definePageMeta({ middleware: 'auth' })

const { t, locale } = useI18n()
const { can } = usePermissions()
const telephony = useTelephony()
const { currentClinic } = useClinicState()
const { timeFormat } = useAuth()

if (!can(PERMISSIONS.telephony.callsRead)) await navigateTo('/')

const canSeeSettings = computed(() => can(PERMISSIONS.telephony.settingsWrite))
const canSeePatients = computed(() => can(PERMISSIONS.patients.read))
const timeZone = computed(() => currentClinic.value?.timezone)

interface CallListFilters {
  status: string
  direction: string
}

const STATUSES = ['ringing', 'answered', 'ended', 'missed'] as const
const DIRECTIONS = ['inbound', 'outbound'] as const

const STATUS_ROLE: Record<string, SemanticRole> = {
  ringing: 'warning',
  answered: 'success',
  ended: 'neutral',
  missed: 'danger'
}

const {
  filters,
  page,
  pageSize,
  rows: calls,
  total,
  totalPages,
  isLoading,
  error,
  setFilter,
  resetFilters,
  refresh
} = useListQuery<CallListFilters, CallLog>({
  defaults: { status: '', direction: '' },
  pageSize: 20,
  sortable: ['created_at'],
  defaultSort: 'created_at:desc',
  fetcher: async (q) => {
    const res = await telephony.fetchCalls({
      page: q.page,
      page_size: q.pageSize,
      status: q.filters.status || undefined,
      direction: q.filters.direction || undefined
    })
    return { data: res.data, total: res.total }
  }
})

const activeFilterCount = computed(
  () => (filters.value.status ? 1 : 0) + (filters.value.direction ? 1 : 0)
)
const hasFilters = computed(() => activeFilterCount.value > 0)

// reka-ui's <SelectItem> forbids an empty-string value (it's reserved
// internally for "cleared"), so the "all" option uses a sentinel and
// setFilter() below translates it back to '' for the URL/query contract.
const ALL = 'all'
const statusItems = computed(() => [
  { value: ALL, label: t('telephony.calls.allStatuses') },
  ...STATUSES.map(value => ({ value, label: t(`telephony.calls.status.${value}`) }))
])
const directionItems = computed(() => [
  { value: ALL, label: t('telephony.calls.allDirections') },
  ...DIRECTIONS.map(value => ({ value, label: t(`telephony.calls.direction.${value}`) }))
])

function statusRole(status: string): SemanticRole {
  return STATUS_ROLE[status] ?? 'neutral'
}

function timeLabel(c: CallLog) {
  return formatCallTime(c.started_at || c.created_at, locale.value, timeZone.value, timeFormat.value === '12h')
}

function directionIcon(c: CallLog): string {
  return c.direction === 'outbound' ? 'i-lucide-phone-outgoing' : 'i-lucide-phone-incoming'
}

// --- Gateway connection state --------------------------------------------
// `null` = unknown (still loading, or the probe failed transiently) — only
// an explicit `false` claims the clinic is disconnected; the UI must never
// *assume* a working connection just because it hasn't checked yet.
const gatewayActive = ref<boolean | null>(null)
async function loadStatus() {
  try {
    gatewayActive.value = (await telephony.fetchStatus()).active
  } catch {
    gatewayActive.value = null
  }
}

// --- Live calls banner (ringing/answered in the last minutes) -----------
const active = ref<CallLog[]>([])
let pollTimer: ReturnType<typeof setInterval> | undefined
async function pollActive() {
  try {
    active.value = await telephony.fetchActiveCalls()
  } catch {
    // Background poll — stay quiet.
  }
}
onMounted(() => {
  loadStatus()
  pollActive()
  pollTimer = setInterval(pollActive, 15000)
})
onUnmounted(() => pollTimer && clearInterval(pollTimer))

// --- Call detail slideover ------------------------------------------------
const detailOpen = ref(false)
const selected = ref<CallLog | null>(null)
const noteDraft = ref('')
const savingNote = ref(false)

function openDetail(c: CallLog) {
  selected.value = c
  noteDraft.value = c.note || ''
  detailOpen.value = true
}

async function saveNote() {
  if (!selected.value) return
  savingNote.value = true
  try {
    const updated = await telephony.setCallNote(selected.value.id, noteDraft.value)
    selected.value = updated
    const idx = calls.value.findIndex(c => c.id === updated.id)
    if (idx !== -1) calls.value[idx] = updated
  } finally {
    savingNote.value = false
  }
}
</script>

<template>
  <div>
    <DataListLayout
      :title="t('telephony.calls.title')"
      :loading="isLoading"
      :empty="!calls.length"
      :error="error"
      :page="page"
      :page-size="pageSize"
      :total="total"
      :total-pages="totalPages"
      @update:page="(value) => (page = value)"
      @retry="refresh"
    >
      <template #toolbar>
        <!-- Not connected: the module is installed but no CTI gateway has
             ever reported in for this clinic — the log must say so rather
             than look like a silently-empty, working integration. -->
        <UAlert
          v-if="gatewayActive === false"
          icon="i-lucide-plug"
          color="warning"
          variant="soft"
          :title="t('telephony.calls.disconnectedTitle')"
          :description="t('telephony.calls.disconnectedDescription')"
          class="mb-3"
        >
          <template
            v-if="canSeeSettings"
            #actions
          >
            <UButton
              size="xs"
              variant="outline"
              to="/settings/integrations/telephony"
            >
              {{ t('telephony.calls.configureGateway') }}
            </UButton>
          </template>
        </UAlert>

        <UAlert
          v-for="c in active"
          :key="c.id"
          icon="i-lucide-phone-incoming"
          :color="c.status === 'ringing' ? 'warning' : 'success'"
          :title="c.patient_name || t('telephony.calls.unknownCaller')"
          class="mb-2"
        >
          <template #description>
            <span dir="ltr">{{ c.from_number }}</span>
            — {{ t(`telephony.calls.status.${c.status}`) }}
          </template>
          <template #actions>
            <UButton
              v-if="c.patient_id && canSeePatients"
              size="xs"
              :to="`/patients/${c.patient_id}`"
            >
              {{ t('telephony.calls.openRecord') }}
            </UButton>
            <UButton
              v-else-if="canSeePatients"
              size="xs"
              variant="outline"
              :to="`/patients?phone=${encodeURIComponent(c.from_number)}`"
            >
              {{ t('telephony.calls.searchPatient') }}
            </UButton>
          </template>
        </UAlert>

        <FilterBar
          :active-count="activeFilterCount"
          @reset="resetFilters"
        >
          <USelect
            :model-value="filters.status || ALL"
            :items="statusItems"
            value-key="value"
            label-key="label"
            class="w-40"
            :aria-label="t('telephony.calls.statusCol')"
            @update:model-value="(value) => setFilter('status', value === ALL ? '' : (value as string))"
          />
          <USelect
            :model-value="filters.direction || ALL"
            :items="directionItems"
            value-key="value"
            label-key="label"
            class="w-40"
            :aria-label="t('telephony.calls.directionCol')"
            @update:model-value="(value) => setFilter('direction', value === ALL ? '' : (value as string))"
          />

          <template #right>
            <UButton
              variant="outline"
              color="neutral"
              icon="i-lucide-refresh-cw"
              size="sm"
              :aria-label="t('common.refresh')"
              @click="refresh"
            >
              <span class="hidden sm:inline">{{ t('common.refresh') }}</span>
            </UButton>
          </template>
        </FilterBar>
      </template>

      <template #empty>
        <EmptyState
          icon="i-lucide-phone"
          :title="hasFilters ? t('lists.empty.title') : t('telephony.calls.empty')"
          :description="hasFilters ? t('lists.empty.description') : t('telephony.calls.emptyHint')"
        >
          <template
            v-if="hasFilters"
            #actions
          >
            <UButton
              variant="outline"
              color="neutral"
              icon="i-lucide-list-filter"
              @click="resetFilters"
            >
              {{ t('telephony.calls.clearFilters') }}
            </UButton>
          </template>
        </EmptyState>
      </template>

      <template #rows>
        <DataListItem
          v-for="c in calls"
          :key="c.id"
        >
          <template #row>
            <ListRow
              class="!px-0 !py-0 !mx-0"
              clickable
              @click="openDetail(c)"
            >
              <template #leading>
                <UIcon
                  :name="directionIcon(c)"
                  class="icon-density"
                  :class="c.status === 'missed' ? 'text-[var(--color-danger-accent)]' : 'text-subtle'"
                  aria-hidden="true"
                />
              </template>
              <template #title>
                <span class="truncate">{{ c.patient_name || t('telephony.calls.unknownCaller') }}</span>
                <StatusBadge
                  :role="statusRole(c.status)"
                  :label="t(`telephony.calls.status.${c.status}`)"
                  size="xs"
                />
              </template>
              <template #subtitle>
                <span dir="ltr">{{ c.from_number }}</span>
                <span v-if="c.note"> · {{ c.note }}</span>
              </template>
              <template #meta>
                <span class="text-caption text-subtle whitespace-nowrap w-20 text-end">
                  {{ t(`telephony.calls.direction.${c.direction}`) }}
                </span>
                <span class="text-caption text-subtle whitespace-nowrap tnum w-16 text-end">
                  {{ formatCallDuration(c.duration_seconds) }}
                </span>
                <!-- Bucketed on the clinic's timezone (`useClinicState`),
                     which is fetched client-side only — SSR has no clinic
                     record yet, so rendering this server-side would format
                     in the wrong zone and then visibly jump on hydration
                     (Vue would also flag it as a hydration mismatch). -->
                <ClientOnly>
                  <span
                    class="text-caption text-subtle whitespace-nowrap tnum"
                    :title="timeLabel(c).full"
                  >
                    {{ timeLabel(c).primary }}
                  </span>
                </ClientOnly>
              </template>
            </ListRow>
          </template>

          <template #card>
            <div
              role="button"
              tabindex="0"
              class="flex flex-col gap-2 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--color-primary)] rounded-token-md"
              @click="openDetail(c)"
              @keydown.enter="openDetail(c)"
              @keydown.space.prevent="openDetail(c)"
            >
              <div class="flex items-center gap-3">
                <UIcon
                  :name="directionIcon(c)"
                  class="icon-density shrink-0"
                  :class="c.status === 'missed' ? 'text-[var(--color-danger-accent)]' : 'text-subtle'"
                  aria-hidden="true"
                />
                <div class="flex-1 min-w-0">
                  <div class="font-medium text-default truncate">
                    {{ c.patient_name || t('telephony.calls.unknownCaller') }}
                  </div>
                  <div
                    class="text-caption text-subtle truncate"
                    dir="ltr"
                  >
                    {{ c.from_number }}
                  </div>
                </div>
                <StatusBadge
                  :role="statusRole(c.status)"
                  :label="t(`telephony.calls.status.${c.status}`)"
                  size="xs"
                  class="shrink-0"
                />
              </div>
              <div class="flex items-center justify-between gap-2 text-caption text-subtle">
                <span>{{ t(`telephony.calls.direction.${c.direction}`) }}</span>
                <span class="tnum">{{ formatCallDuration(c.duration_seconds) }}</span>
                <ClientOnly>
                  <span
                    class="tnum whitespace-nowrap"
                    :title="timeLabel(c).full"
                  >{{ timeLabel(c).primary }}</span>
                </ClientOnly>
              </div>
            </div>
          </template>
        </DataListItem>
      </template>
    </DataListLayout>

    <USlideover v-model:open="detailOpen">
      <template #content>
        <UCard
          v-if="selected"
          class="h-full flex flex-col"
        >
          <template #header>
            <div class="flex items-center justify-between">
              <h2 class="text-h2 text-default truncate">
                {{ selected.patient_name || t('telephony.calls.unknownCaller') }}
              </h2>
              <UButton
                variant="ghost"
                color="neutral"
                icon="i-lucide-x"
                :aria-label="t('common.close')"
                @click="detailOpen = false"
              />
            </div>
          </template>

          <div class="flex flex-col gap-4">
            <dl class="grid grid-cols-[auto_1fr] gap-x-3 gap-y-2 text-ui">
              <dt class="text-subtle">
                {{ t('telephony.calls.number') }}
              </dt>
              <dd dir="ltr">
                {{ selected.from_number }}
              </dd>

              <dt class="text-subtle">
                {{ t('telephony.calls.directionCol') }}
              </dt>
              <dd>{{ t(`telephony.calls.direction.${selected.direction}`) }}</dd>

              <dt class="text-subtle">
                {{ t('telephony.calls.statusCol') }}
              </dt>
              <dd>
                <StatusBadge
                  :role="statusRole(selected.status)"
                  :label="t(`telephony.calls.status.${selected.status}`)"
                  size="xs"
                />
              </dd>

              <dt class="text-subtle">
                {{ t('telephony.calls.when') }}
              </dt>
              <dd class="tnum">
                {{ timeLabel(selected).full }}
              </dd>

              <dt class="text-subtle">
                {{ t('telephony.calls.duration') }}
              </dt>
              <dd class="tnum">
                {{ formatCallDuration(selected.duration_seconds) }}
              </dd>

              <template v-if="selected.agent_extension">
                <dt class="text-subtle">
                  {{ t('telephony.calls.agentExtension') }}
                </dt>
                <dd>{{ selected.agent_extension }}</dd>
              </template>
            </dl>

            <div
              v-if="selected.patient_id && canSeePatients"
              class="flex"
            >
              <UButton
                size="sm"
                :to="`/patients/${selected.patient_id}`"
              >
                {{ t('telephony.calls.openRecord') }}
              </UButton>
            </div>
            <div
              v-else-if="canSeePatients"
              class="flex"
            >
              <UButton
                size="sm"
                variant="outline"
                :to="`/patients?phone=${encodeURIComponent(selected.from_number)}`"
              >
                {{ t('telephony.calls.searchPatient') }}
              </UButton>
            </div>

            <div class="flex flex-col gap-2">
              <label class="text-caption text-subtle">{{ t('telephony.calls.note') }}</label>
              <UTextarea
                v-model="noteDraft"
                :disabled="!can(PERMISSIONS.telephony.callsWrite)"
                :placeholder="t('telephony.calls.notePlaceholder')"
                :rows="3"
              />
              <div
                v-if="can(PERMISSIONS.telephony.callsWrite)"
                class="flex justify-end"
              >
                <UButton
                  size="sm"
                  :loading="savingNote"
                  :disabled="noteDraft === (selected.note || '')"
                  @click="saveNote"
                >
                  {{ t('common.save') }}
                </UButton>
              </div>
            </div>
          </div>
        </UCard>
      </template>
    </USlideover>
  </div>
</template>
