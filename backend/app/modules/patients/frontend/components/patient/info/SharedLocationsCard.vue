<script setup lang="ts">
/**
 * Cross-location access grants (Phase 4 Batch 3). Only the patient's
 * home clinic ever sees this card — the backend 404s the whole
 * location-access endpoint family for any other caller
 * (`_patient_in_home_clinic_or_404`), so there is no separate check
 * needed here beyond the existing `canEdit` (patients.write) gate the
 * other info cards already use.
 */
import type { PatientExtended } from '~~/app/types'
import { useLocationAccess, type ClinicSearchResult, type LocationAccessScope } from '../../../composables/useLocationAccess'

interface Props {
  patient: PatientExtended
  canEdit: boolean
}

const props = defineProps<Props>()
const { t } = useI18n()
const { grants, isLoading, fetchGrants, searchClinics, grant, revoke } = useLocationAccess()

const activeGrants = computed(() => grants.value.filter(g => g.revoked_at === null))

onMounted(() => {
  fetchGrants(props.patient.id)
})

// --- Grant modal ---------------------------------------------------------

const isModalOpen = ref(false)
const searchQuery = ref('')
const searchResults = ref<ClinicSearchResult[]>([])
const selectedClinic = ref<ClinicSearchResult | null>(null)
const selectedScope = ref<LocationAccessScope>('treatment')
const isSearching = ref(false)
const isSaving = ref(false)
let searchDebounce: ReturnType<typeof setTimeout> | undefined

const scopeOptions = computed(() => [
  { value: 'treatment' as const, label: t('patients.sharedLocations.scopeTreatment') },
  { value: 'read_only' as const, label: t('patients.sharedLocations.scopeReadOnly') }
])

function openModal() {
  searchQuery.value = ''
  searchResults.value = []
  selectedClinic.value = null
  selectedScope.value = 'treatment'
  isModalOpen.value = true
}

watch(searchQuery, (q) => {
  selectedClinic.value = null
  if (searchDebounce) clearTimeout(searchDebounce)
  if (q.trim().length < 2) {
    searchResults.value = []
    return
  }
  searchDebounce = setTimeout(async () => {
    isSearching.value = true
    searchResults.value = await searchClinics(q)
    isSearching.value = false
  }, 300)
})

function pickClinic(clinic: ClinicSearchResult) {
  selectedClinic.value = clinic
  searchResults.value = []
}

async function confirmGrant() {
  if (!selectedClinic.value) return
  isSaving.value = true
  const ok = await grant(props.patient.id, selectedClinic.value.id, selectedScope.value)
  isSaving.value = false
  if (ok) isModalOpen.value = false
}

// --- Revoke ----------------------------------------------------------------

const revokingClinicId = ref<string | null>(null)

async function confirmRevoke(clinicId: string) {
  revokingClinicId.value = clinicId
  await revoke(props.patient.id, clinicId)
  revokingClinicId.value = null
}
</script>

<template>
  <UCard
    role="region"
    aria-labelledby="shared-locations-title"
  >
    <template #header>
      <div class="flex items-center justify-between gap-3">
        <div class="flex items-center gap-2 min-w-0">
          <UIcon
            name="i-lucide-share-2"
            class="w-5 h-5 text-default shrink-0"
            aria-hidden="true"
          />
          <h2
            id="shared-locations-title"
            class="text-h2 text-default truncate"
          >
            {{ t('patients.sharedLocations.title') }}
          </h2>
        </div>
        <UButton
          v-if="canEdit"
          variant="soft"
          color="neutral"
          icon="i-lucide-plus"
          size="sm"
          @click="openModal"
        >
          <span class="hidden lg:inline">{{ t('patients.sharedLocations.grant') }}</span>
        </UButton>
      </div>
    </template>

    <p class="text-caption text-subtle mb-3">
      {{ t('patients.sharedLocations.description') }}
    </p>

    <USkeleton
      v-if="isLoading"
      class="h-16 w-full rounded-token-lg"
    />

    <p
      v-else-if="activeGrants.length === 0"
      class="text-body text-subtle"
    >
      {{ t('patients.sharedLocations.empty') }}
    </p>

    <ul
      v-else
      class="space-y-2"
    >
      <li
        v-for="g in activeGrants"
        :key="g.id"
        class="flex items-center justify-between gap-3 rounded-token-lg border border-default px-3 py-2"
      >
        <div class="min-w-0">
          <div class="text-ui text-default truncate">
            {{ g.clinic_name }}
          </div>
          <div class="text-caption text-subtle">
            {{ g.scope === 'treatment' ? t('patients.sharedLocations.scopeTreatment') : t('patients.sharedLocations.scopeReadOnly') }}
          </div>
        </div>
        <UButton
          v-if="canEdit"
          variant="ghost"
          color="error"
          size="sm"
          icon="i-lucide-x"
          :loading="revokingClinicId === g.clinic_id"
          :aria-label="t('patients.sharedLocations.revoke')"
          @click="confirmRevoke(g.clinic_id)"
        />
      </li>
    </ul>

    <UModal v-model:open="isModalOpen">
      <template #content>
        <UCard>
          <template #header>
            <h3 class="font-semibold text-default">
              {{ t('patients.sharedLocations.grantModalTitle') }}
            </h3>
          </template>

          <div class="space-y-4">
            <UFormField :label="t('patients.sharedLocations.searchLabel')">
              <UInput
                v-model="searchQuery"
                :placeholder="t('patients.sharedLocations.searchPlaceholder')"
                class="w-full"
                icon="i-lucide-search"
              />
              <div
                v-if="selectedClinic"
                class="mt-2 flex items-center gap-2 text-ui text-default"
              >
                <UIcon
                  name="i-lucide-check-circle"
                  class="w-4 h-4 text-success"
                />
                {{ selectedClinic.name }}
              </div>
              <ul
                v-else-if="searchResults.length > 0"
                class="mt-2 border border-default rounded-token-lg divide-y divide-default max-h-48 overflow-y-auto"
              >
                <li
                  v-for="c in searchResults"
                  :key="c.id"
                >
                  <button
                    type="button"
                    class="w-full text-left px-3 py-2 text-ui hover:bg-elevated"
                    @click="pickClinic(c)"
                  >
                    {{ c.name }}
                  </button>
                </li>
              </ul>
              <p
                v-else-if="isSearching"
                class="text-caption text-subtle mt-2"
              >
                {{ t('common.loading') }}
              </p>
              <p
                v-else-if="searchQuery.trim().length >= 2"
                class="text-caption text-subtle mt-2"
              >
                {{ t('patients.sharedLocations.noResults') }}
              </p>
            </UFormField>

            <UFormField :label="t('patients.sharedLocations.scopeLabel')">
              <USelect
                v-model="selectedScope"
                :items="scopeOptions"
                value-key="value"
                label-key="label"
                class="w-full"
              />
            </UFormField>
          </div>

          <template #footer>
            <div class="flex justify-end gap-2">
              <UButton
                variant="ghost"
                @click="isModalOpen = false"
              >
                {{ t('common.cancel') }}
              </UButton>
              <UButton
                :disabled="!selectedClinic"
                :loading="isSaving"
                @click="confirmGrant"
              >
                {{ t('common.save') }}
              </UButton>
            </div>
          </template>
        </UCard>
      </template>
    </UModal>
  </UCard>
</template>
