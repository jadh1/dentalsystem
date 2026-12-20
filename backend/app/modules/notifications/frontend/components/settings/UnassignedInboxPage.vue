<script setup lang="ts">
import type { UnassignedMessage, PatientSearchResult } from '../../composables/useUnassignedInbox'
import { PERMISSIONS } from '~~/app/config/permissions'

/**
 * GitHub #119 (DF-116) — review inbound replies never attributed to a
 * patient (no match at all, or ambiguous across more than one patient
 * sharing the sending address) and either assign one by hand or dismiss
 * the row (wrong number, spam — never assignable).
 */

const { t } = useI18n()
const { can } = usePermissions()
const {
  messages,
  total,
  isLoading,
  isResolving,
  fetchUnassigned,
  assignMessage,
  dismissMessage,
  searchPatients
} = useUnassignedInbox()
const { formatDateTime } = useOrgDateTime()

// `messages` is `readonly(ref<UnassignedMessage[]>)` — Vue's DeepReadonly
// marks the nested `candidates` array readonly too, so re-materialize it
// here (same pattern as RolesPage.vue's `sortedRoles`) rather than typing
// every click-handler parameter as DeepReadonly.
const rows = computed<UnassignedMessage[]>(() =>
  messages.value.map(m => ({ ...m, candidates: [...m.candidates] }))
)

const page = ref(1)
const pageSize = 20

async function load() {
  await fetchUnassigned({ page: page.value, pageSize })
}
watch(page, load)
onMounted(load)

function formatDate(iso: string | null): string {
  if (!iso) return '—'
  return formatDateTime(iso)
}

// ---- Assign modal -----------------------------------------------------
const showAssign = ref(false)
const assignTarget = ref<UnassignedMessage | null>(null)
const searchQuery = ref('')
const searchResults = ref<PatientSearchResult[]>([])
const isSearching = ref(false)
const selectedPatientId = ref<string | null>(null)

function openAssign(msg: UnassignedMessage) {
  assignTarget.value = msg
  searchQuery.value = ''
  searchResults.value = []
  selectedPatientId.value = null
  showAssign.value = true
}

function pickCandidate(patientId: string) {
  selectedPatientId.value = patientId
}

let searchDebounce: ReturnType<typeof setTimeout> | null = null
watch(searchQuery, (value) => {
  if (searchDebounce) clearTimeout(searchDebounce)
  searchDebounce = setTimeout(async () => {
    if (!value.trim()) {
      searchResults.value = []
      return
    }
    isSearching.value = true
    try {
      searchResults.value = await searchPatients(value)
    } finally {
      isSearching.value = false
    }
  }, 300)
})

async function confirmAssign() {
  if (!assignTarget.value || !selectedPatientId.value) return
  const ok = await assignMessage(assignTarget.value.id, selectedPatientId.value)
  if (ok) {
    showAssign.value = false
    await load()
  }
}

async function onDismiss(msg: UnassignedMessage) {
  const ok = await dismissMessage(msg.id)
  if (ok) await load()
}
</script>

<template>
  <SectionCard
    icon="i-lucide-inbox"
    :title="t('notifications.unassignedPage.title')"
  >
    <template
      v-if="total > 0"
      #actions
    >
      <UBadge
        size="sm"
        variant="subtle"
        color="neutral"
      >
        {{ total }}
      </UBadge>
    </template>

    <p class="text-caption text-subtle mb-4">
      {{ t('notifications.unassignedPage.description') }}
    </p>

    <div
      v-if="isLoading"
      class="space-y-3"
    >
      <USkeleton class="h-16 w-full" />
      <USkeleton class="h-16 w-full" />
    </div>

    <div
      v-else-if="rows.length === 0"
      class="text-center py-8 text-muted"
    >
      {{ t('notifications.unassignedPage.empty') }}
    </div>

    <div
      v-else
      class="space-y-3"
    >
      <UCard
        v-for="msg in rows"
        :key="msg.id"
        :ui="{ body: 'p-3' }"
      >
        <div class="flex items-start justify-between gap-3">
          <div class="min-w-0 flex-1">
            <div class="flex items-center gap-2 flex-wrap">
              <span class="font-medium text-default">{{ msg.to_address }}</span>
              <UBadge
                size="xs"
                variant="subtle"
                color="neutral"
              >
                {{ msg.channel }}
              </UBadge>
              <UBadge
                v-if="msg.is_opt_out_keyword"
                size="xs"
                variant="subtle"
                color="warning"
              >
                {{ t('notifications.unassignedPage.optOutBadge') }}
              </UBadge>
              <UBadge
                v-if="msg.candidates.length > 0"
                size="xs"
                variant="subtle"
                color="info"
              >
                {{ t('notifications.unassignedPage.ambiguousBadge', { count: msg.candidates.length }) }}
              </UBadge>
            </div>
            <p
              v-if="msg.body_text"
              class="text-body text-muted mt-1 whitespace-pre-line"
            >
              {{ msg.body_text }}
            </p>
            <p
              v-if="msg.candidates.length > 0"
              class="text-caption text-subtle mt-1"
            >
              {{ t('notifications.unassignedPage.possiblySenders') }}:
              {{ msg.candidates.map(c => `${c.first_name} ${c.last_name}`).join(', ') }}
            </p>
            <p class="text-caption text-subtle mt-1">
              {{ formatDate(msg.sent_at || msg.created_at) }}
            </p>
          </div>
          <div
            v-if="can(PERMISSIONS.notifications.unassignedResolve)"
            class="flex gap-2 shrink-0"
          >
            <UButton
              size="xs"
              variant="solid"
              color="primary"
              @click="openAssign(msg)"
            >
              {{ t('notifications.unassignedPage.assign') }}
            </UButton>
            <UButton
              size="xs"
              variant="ghost"
              color="neutral"
              @click="onDismiss(msg)"
            >
              {{ t('notifications.unassignedPage.dismiss') }}
            </UButton>
          </div>
        </div>
      </UCard>
    </div>

    <div class="flex justify-end gap-2 mt-4">
      <UButton
        size="sm"
        variant="ghost"
        icon="i-lucide-chevron-left"
        :disabled="page <= 1"
        @click="page--"
      >
        {{ t('common.previous') }}
      </UButton>
      <UButton
        size="sm"
        variant="ghost"
        trailing-icon="i-lucide-chevron-right"
        :disabled="rows.length < pageSize"
        @click="page++"
      >
        {{ t('common.next') }}
      </UButton>
    </div>

    <!-- Assign modal -->
    <UModal v-model:open="showAssign">
      <template #content>
        <UCard v-if="assignTarget">
          <template #header>
            <h3 class="font-semibold text-default">
              {{ t('notifications.unassignedPage.assignTitle') }}
            </h3>
          </template>

          <p
            v-if="assignTarget.candidates.length > 0"
            class="text-body text-muted mb-3"
          >
            {{ t('notifications.unassignedPage.pickCandidate') }}
          </p>
          <div
            v-if="assignTarget.candidates.length > 0"
            class="flex flex-col gap-2 mb-4"
          >
            <UButton
              v-for="c in assignTarget.candidates"
              :key="c.id"
              :variant="selectedPatientId === c.id ? 'solid' : 'outline'"
              :color="selectedPatientId === c.id ? 'primary' : 'neutral'"
              @click="pickCandidate(c.id)"
            >
              {{ c.first_name }} {{ c.last_name }}
            </UButton>
          </div>

          <UFormField :label="t('notifications.unassignedPage.searchLabel')">
            <UInput
              v-model="searchQuery"
              class="w-full"
              :placeholder="t('notifications.unassignedPage.searchPlaceholder')"
            />
          </UFormField>
          <div
            v-if="isSearching"
            class="py-2 text-caption text-subtle"
          >
            {{ t('common.loading') }}
          </div>
          <div
            v-else-if="searchResults.length > 0"
            class="flex flex-col gap-1 mt-2 max-h-48 overflow-y-auto"
          >
            <UButton
              v-for="p in searchResults"
              :key="p.id"
              :variant="selectedPatientId === p.id ? 'solid' : 'ghost'"
              :color="selectedPatientId === p.id ? 'primary' : 'neutral'"
              class="justify-start"
              @click="pickCandidate(p.id)"
            >
              {{ p.first_name }} {{ p.last_name }}
              <span class="text-caption text-subtle ml-1">{{ p.phone }}</span>
            </UButton>
          </div>

          <template #footer>
            <div class="flex justify-end gap-2">
              <UButton
                variant="ghost"
                color="neutral"
                @click="showAssign = false"
              >
                {{ t('common.cancel') }}
              </UButton>
              <UButton
                color="primary"
                :disabled="!selectedPatientId"
                :loading="isResolving"
                @click="confirmAssign"
              >
                {{ t('notifications.unassignedPage.confirmAssign') }}
              </UButton>
            </div>
          </template>
        </UCard>
      </template>
    </UModal>
  </SectionCard>
</template>
