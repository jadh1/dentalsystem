<script setup lang="ts">
import type { OrganizationMember, OrgRoleName } from '~/composables/useOrganizationMembers'

/**
 * Phase 4 Batch 10, Model B (ADR 0048): the frontend half of
 * `/api/v1/organizations/members`, which shipped backend-complete with
 * a full adversarial test suite and no UI until now — the same
 * backend-first precedent RolesPage.vue/DepartmentsPage.vue both set.
 *
 * Not permission-gated at the registry level (org-level permissions
 * aren't part of the clinic-scoped `/me` payload `usePermissions()`
 * reads): the registry entry is visible to every authenticated role,
 * and this page gates itself — showing a plain notice instead of an
 * error toast when the caller has no organization at all, or isn't an
 * `org_admin` for their current one. The real authorization boundary is
 * the backend's `require_org_permission`, enforced independently of
 * anything this page does.
 */

const { t } = useI18n()
const { organizations, currentOrganization, hasMultipleOrganizations, fetchOrganizations, switchOrganization }
  = useOrganization()
const { members, isLoading, accessDenied, fetchMembers, addMember, updateMemberRole, removeMember }
  = useOrganizationMembers()

const organizationOptions = computed(() =>
  organizations.value.map(o => ({ value: o.organization_id, label: o.organization_name }))
)

// GitHub #146: these two raw API values used to double as the DISPLAYED
// label too — an admin saw the literal string "org_admin" regardless of
// UI language. The API value (submitted on change/add) stays stable;
// only the label is translated — same pattern UserCreateModal.vue's own
// `translatedRoles` already uses for clinic system roles.
const roleOptions = computed<{ value: OrgRoleName, label: string, description: string }[]>(() => [
  {
    value: 'org_admin',
    label: t('settings.organization.roleName.org_admin'),
    description: t('settings.organization.roleDescription.org_admin')
  },
  {
    value: 'org_reporting_viewer',
    label: t('settings.organization.roleName.org_reporting_viewer'),
    description: t('settings.organization.roleDescription.org_reporting_viewer')
  }
])

const sortedMembers = computed<OrganizationMember[]>(() =>
  [...members.value].sort((a, b) => a.full_name.localeCompare(b.full_name))
)

onMounted(async () => {
  await fetchOrganizations()
  if (organizations.value.length > 0) await fetchMembers()
})

// ---- Add member ---------------------------------------------------------

const showAdd = ref(false)
const isSaving = ref(false)
const formEmail = ref('')
const formRole = ref<OrgRoleName>('org_reporting_viewer')

function openAdd() {
  formEmail.value = ''
  formRole.value = 'org_reporting_viewer'
  showAdd.value = true
}

async function saveAdd() {
  if (!formEmail.value.trim()) return
  isSaving.value = true
  try {
    const ok = await addMember({ email: formEmail.value.trim(), role: formRole.value })
    if (ok) showAdd.value = false
  } finally {
    isSaving.value = false
  }
}

// ---- Role change ---------------------------------------------------------

async function changeRole(member: OrganizationMember, role: OrgRoleName) {
  if (role === member.role) return
  await updateMemberRole(member.membership_id, role)
}

// ---- Remove ---------------------------------------------------------------

const showRemove = ref(false)
const isRemoving = ref(false)
const toRemove = ref<OrganizationMember | null>(null)

function openRemove(member: OrganizationMember) {
  toRemove.value = member
  showRemove.value = true
}

async function confirmRemove() {
  if (!toRemove.value) return
  isRemoving.value = true
  const ok = await removeMember(toRemove.value.membership_id)
  isRemoving.value = false
  if (ok) showRemove.value = false
}
</script>

<template>
  <SectionCard
    icon="i-lucide-building-2"
    :title="t('settings.organization.title')"
  >
    <template #actions>
      <UButton
        v-if="!accessDenied && organizations.length > 0"
        icon="i-lucide-plus"
        size="sm"
        @click="openAdd"
      >
        {{ t('settings.organization.newMember') }}
      </UButton>
    </template>

    <div
      v-if="organizations.length === 0"
      class="text-center py-8 text-muted"
    >
      {{ t('settings.organization.noOrganization') }}
    </div>

    <template v-else>
      <div
        v-if="hasMultipleOrganizations"
        class="flex items-center gap-2 mb-4"
      >
        <UIcon
          name="i-lucide-building-2"
          class="w-4 h-4 text-subtle shrink-0"
        />
        <USelectMenu
          :model-value="currentOrganization?.organization_id"
          :items="organizationOptions"
          value-key="value"
          label-key="label"
          variant="none"
          class="text-ui text-muted"
          @update:model-value="(id: string) => id !== currentOrganization?.organization_id && switchOrganization(id)"
        />
      </div>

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
        {{ t('settings.organization.accessDenied') }}
      </div>

      <div
        v-else-if="sortedMembers.length === 0"
        class="text-center py-8 text-muted"
      >
        {{ t('settings.organization.noMembers') }}
      </div>

      <div
        v-else
        class="divide-y divide-[var(--color-border-subtle)]"
      >
        <div
          v-for="member in sortedMembers"
          :key="member.membership_id"
          class="flex items-center justify-between gap-3 py-3 flex-wrap sm:flex-nowrap"
        >
          <div class="min-w-0 flex-1">
            <p class="font-medium text-default truncate">
              {{ member.full_name }}
            </p>
            <p class="text-caption text-subtle truncate">
              {{ member.email }}
            </p>
          </div>
          <div class="flex items-center gap-2 shrink-0">
            <USelectMenu
              :model-value="member.role"
              :items="roleOptions"
              value-key="value"
              label-key="label"
              class="w-44"
              :title="roleOptions.find(r => r.value === member.role)?.description"
              @update:model-value="(role: OrgRoleName) => changeRole(member, role)"
            />
            <UButton
              size="sm"
              variant="ghost"
              color="error"
              icon="i-lucide-trash-2"
              :aria-label="t('common.delete')"
              @click="openRemove(member)"
            />
          </div>
        </div>
      </div>
    </template>

    <!-- Add member -->
    <UModal v-model:open="showAdd">
      <template #content>
        <UCard>
          <template #header>
            <h3 class="font-semibold text-default">
              {{ t('settings.organization.newMember') }}
            </h3>
          </template>
          <form
            class="space-y-4"
            @submit.prevent="saveAdd"
          >
            <UFormField :label="t('common.email')">
              <UInput
                v-model="formEmail"
                type="email"
                class="w-full"
                :disabled="isSaving"
                autofocus
              />
            </UFormField>
            <UFormField
              :label="t('settings.organization.role')"
              :help="roleOptions.find(r => r.value === formRole)?.description"
            >
              <USelectMenu
                v-model="formRole"
                :items="roleOptions"
                value-key="value"
                label-key="label"
                class="w-full"
                :disabled="isSaving"
              />
            </UFormField>
            <div class="flex justify-end gap-2 pt-2">
              <UButton
                variant="ghost"
                :disabled="isSaving"
                @click="showAdd = false"
              >
                {{ t('common.cancel') }}
              </UButton>
              <UButton
                type="submit"
                :loading="isSaving"
                :disabled="!formEmail.trim()"
              >
                {{ t('common.save') }}
              </UButton>
            </div>
          </form>
        </UCard>
      </template>
    </UModal>

    <!-- Remove confirmation -->
    <UModal v-model:open="showRemove">
      <template #content>
        <UCard v-if="toRemove">
          <template #header>
            <h3 class="font-semibold text-default">
              {{ t('settings.organization.removeMember') }}
            </h3>
          </template>
          <p class="text-body text-muted">
            {{ t('settings.organization.removeConfirm', { name: toRemove.full_name }) }}
          </p>
          <div class="flex justify-end gap-2 pt-4">
            <UButton
              variant="ghost"
              :disabled="isRemoving"
              @click="showRemove = false"
            >
              {{ t('common.cancel') }}
            </UButton>
            <UButton
              color="error"
              :loading="isRemoving"
              @click="confirmRemove"
            >
              {{ t('common.delete') }}
            </UButton>
          </div>
        </UCard>
      </template>
    </UModal>
  </SectionCard>
</template>
