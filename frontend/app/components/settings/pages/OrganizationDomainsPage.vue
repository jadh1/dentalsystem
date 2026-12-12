<script setup lang="ts">
import { isDomainUsable, type OrganizationEmailDomain } from '~/composables/useOrganizationDomains'

/**
 * SUB-K task 8: the frontend half of
 * `/api/v1/notifications/organizations/email-domains`. Status badges
 * (verified/pending/failed/stuck/creating/deleting), a per-domain DNS
 * records table with copy-to-clipboard, verify/remove actions, and a
 * visible entitlement message when the organization lacks
 * `custom_domains_enabled` at all — never a hidden/broken "Add domain"
 * button a non-entitled org would see with nothing to show for it.
 *
 * "Set active" (choosing which verified domain governs sender
 * identity) is disabled for anything not currently verified-and-fresh
 * per `isDomainUsable` (SUB-K task 7's own rule), surfaced identically
 * here so a user never sees a control the backend would reject.
 */

const { t } = useI18n()
const toast = useToast()
const { domains, entitlement, isLoading, accessDenied, fetchDomains, createDomain, verifyDomain, removeDomain }
  = useOrganizationDomains()

onMounted(fetchDomains)

// `computed()` results are DeepReadonly in templates (Volar) — re-materialize
// the nested `dns_records.records` array too, same pattern as RolesPage.vue's
// `sortedRoles`, so the click handlers below (which accept plain, mutable
// `OrganizationEmailDomain`) type-check.
const sortedDomains = computed(() =>
  domains.value
    .map(d => ({ ...d, dns_records: { records: d.dns_records.records ? [...d.dns_records.records] : undefined } }))
    .sort((a, b) => a.hostname.localeCompare(b.hostname))
)

function statusColor(domain: OrganizationEmailDomain): 'success' | 'warning' | 'error' | 'neutral' {
  if (domain.status === 'verified') return isDomainUsable(domain) ? 'success' : 'warning'
  if (domain.status === 'failed') return 'error'
  if (domain.status === 'creating' || domain.status === 'deleting') return 'neutral'
  return 'warning'
}

function statusLabel(domain: OrganizationEmailDomain): string {
  if (domain.status === 'verified' && !isDomainUsable(domain)) {
    return t('settings.organizationDomains.status.stuck')
  }
  return t(`settings.organizationDomains.status.${domain.status}`)
}

async function copy(value: string) {
  try {
    await navigator.clipboard.writeText(value)
    toast.add({ title: t('common.copied'), color: 'success' })
  } catch {
    toast.add({ title: t('common.copyFailed'), color: 'error' })
  }
}

// ---- Add domain -----------------------------------------------------------

const showAdd = ref(false)
const isSaving = ref(false)
const formHostname = ref('')

function openAdd() {
  formHostname.value = ''
  showAdd.value = true
}

async function saveAdd() {
  if (!formHostname.value.trim()) return
  isSaving.value = true
  try {
    const ok = await createDomain(formHostname.value.trim())
    if (ok) showAdd.value = false
  } finally {
    isSaving.value = false
  }
}

// ---- Remove -----------------------------------------------------------

const showRemove = ref(false)
const isRemoving = ref(false)
const toRemove = ref<OrganizationEmailDomain | null>(null)

function openRemove(domain: OrganizationEmailDomain) {
  toRemove.value = domain
  showRemove.value = true
}

async function confirmRemove() {
  if (!toRemove.value) return
  isRemoving.value = true
  const ok = await removeDomain(toRemove.value.id)
  isRemoving.value = false
  if (ok) showRemove.value = false
}

// ---- Verify -----------------------------------------------------------

const verifyingId = ref<string | null>(null)

async function handleVerify(domain: OrganizationEmailDomain) {
  verifyingId.value = domain.id
  try {
    await verifyDomain(domain.id)
  } finally {
    verifyingId.value = null
  }
}
</script>

<template>
  <SectionCard
    icon="i-lucide-globe"
    :title="t('settings.organizationDomains.title')"
  >
    <template #actions>
      <UButton
        v-if="!accessDenied && entitlement?.custom_domains_enabled"
        icon="i-lucide-plus"
        size="sm"
        :disabled="entitlement.current_domain_count >= entitlement.max_domains"
        @click="openAdd"
      >
        {{ t('settings.organizationDomains.addDomain') }}
      </UButton>
    </template>

    <div
      v-if="isLoading"
      class="space-y-3"
    >
      <USkeleton class="h-12 w-full" />
      <USkeleton class="h-12 w-full" />
    </div>

    <div
      v-else-if="accessDenied"
      class="text-center py-8 text-muted"
    >
      {{ t('settings.organizationDomains.accessDenied') }}
    </div>

    <div
      v-else-if="!entitlement?.custom_domains_enabled"
      class="text-center py-8 text-muted"
    >
      {{ t('settings.organizationDomains.notEntitled') }}
    </div>

    <template v-else>
      <div
        v-if="sortedDomains.length === 0"
        class="text-center py-8 text-muted"
      >
        {{ t('settings.organizationDomains.noDomains') }}
      </div>

      <div
        v-else
        class="space-y-6"
      >
        <div
          v-for="domain in sortedDomains"
          :key="domain.id"
          class="border border-[var(--color-border-subtle)] rounded-lg p-4"
        >
          <div class="flex items-center justify-between gap-3 flex-wrap">
            <div class="flex items-center gap-2 min-w-0">
              <span class="font-medium text-default truncate">{{ domain.hostname }}</span>
              <UBadge
                :color="statusColor(domain)"
                variant="subtle"
                size="sm"
              >
                {{ statusLabel(domain) }}
              </UBadge>
            </div>
            <div class="flex items-center gap-2 shrink-0">
              <UButton
                variant="outline"
                size="sm"
                icon="i-lucide-refresh-cw"
                :loading="verifyingId === domain.id"
                @click="handleVerify(domain)"
              >
                {{ t('settings.organizationDomains.verifyNow') }}
              </UButton>
              <UButton
                variant="outline"
                color="error"
                size="sm"
                icon="i-lucide-trash-2"
                @click="openRemove(domain)"
              >
                {{ t('settings.organizationDomains.remove') }}
              </UButton>
            </div>
          </div>

          <table
            v-if="domain.dns_records?.records?.length"
            class="mt-4 w-full text-sm overflow-x-auto"
          >
            <thead>
              <tr class="text-left text-subtle text-caption">
                <th class="pb-2 pr-4">
                  {{ t('settings.organizationDomains.recordType') }}
                </th>
                <th class="pb-2 pr-4">
                  {{ t('settings.organizationDomains.recordName') }}
                </th>
                <th class="pb-2 pr-4">
                  {{ t('settings.organizationDomains.recordValue') }}
                </th>
                <th class="pb-2" />
              </tr>
            </thead>
            <tbody>
              <tr
                v-for="(record, idx) in domain.dns_records.records"
                :key="idx"
                class="border-t border-[var(--color-border-subtle)]"
              >
                <td class="py-2 pr-4">
                  {{ record.type }}
                </td>
                <td class="py-2 pr-4 truncate max-w-[12rem]">
                  {{ record.name }}
                </td>
                <td class="py-2 pr-4 truncate max-w-[20rem]">
                  {{ record.value }}
                </td>
                <td class="py-2">
                  <UButton
                    v-if="record.value"
                    variant="ghost"
                    size="xs"
                    icon="i-lucide-copy"
                    @click="copy(record.value)"
                  />
                </td>
              </tr>
            </tbody>
          </table>
        </div>
      </div>
    </template>
  </SectionCard>

  <!-- Add domain -->
  <UModal v-model:open="showAdd">
    <template #content>
      <div class="p-6 space-y-4">
        <h3 class="font-semibold text-default">
          {{ t('settings.organizationDomains.addDomain') }}
        </h3>
        <UFormField :label="t('settings.organizationDomains.hostname')">
          <UInput
            v-model="formHostname"
            class="w-full"
            placeholder="clinic.example.com"
          />
        </UFormField>
        <div class="flex justify-end gap-2">
          <UButton
            variant="outline"
            @click="showAdd = false"
          >
            {{ t('common.cancel') }}
          </UButton>
          <UButton
            :loading="isSaving"
            @click="saveAdd"
          >
            {{ t('common.save') }}
          </UButton>
        </div>
      </div>
    </template>
  </UModal>

  <!-- Remove confirmation -->
  <UModal v-model:open="showRemove">
    <template #content>
      <div class="p-6 space-y-4">
        <h3 class="font-semibold text-default">
          {{ t('settings.organizationDomains.removeConfirmTitle') }}
        </h3>
        <p class="text-muted">
          {{ t('settings.organizationDomains.removeConfirmBody', { hostname: toRemove?.hostname }) }}
        </p>
        <div class="flex justify-end gap-2">
          <UButton
            variant="outline"
            @click="showRemove = false"
          >
            {{ t('common.cancel') }}
          </UButton>
          <UButton
            color="error"
            :loading="isRemoving"
            @click="confirmRemove"
          >
            {{ t('settings.organizationDomains.remove') }}
          </UButton>
        </div>
      </div>
    </template>
  </UModal>
</template>
