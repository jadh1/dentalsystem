<script setup lang="ts">
import type { Role } from '~/composables/useRoles'
import { PERMISSIONS } from '~/config/permissions'

/**
 * B19 (Phase 1 reconciliation, Phase 6): the frontend half of
 * `/api/v1/roles`, which shipped backend-complete with 24/24 tests and
 * no UI until now. System roles (admin/dentist/hygienist/assistant/
 * receptionist) get a per-clinic "overrides" editor (grant/revoke on
 * top of their default grant set); custom roles get full CRUD.
 */

const { t } = useI18n()
// GitHub #36 (DF-35, C3): the page itself only checks admin.roles.read
// (settings.registry.ts) — every mutation control (new/edit/delete/
// overrides) needs its own visible admin.roles.write check, matching
// what the API already enforces server-side (router_roles.py), or a
// read-only user can start an operation the server silently rejects.
const { can } = usePermissions()
const canWrite = computed(() => can(PERMISSIONS.admin.rolesWrite))
const {
  roles,
  catalogByModule,
  isLoading,
  fetchRoles,
  fetchCatalog,
  createRole,
  updateRole,
  deleteRole,
  setRoleOverrides
} = useRoles()
const { departments, fetchDepartments } = useDepartments()

// Empty-string sentinel for "clinic-wide" — same convention as
// UsersPage.vue's UNASSIGNED; `department_id` itself is only ever a
// UUID or `null` once this leaves the form.
const CLINIC_WIDE = ''
const departmentScopeOptions = computed(() => [
  { value: CLINIC_WIDE, label: t('settings.roles.clinicWide') },
  ...departments.value.map(d => ({ value: d.id, label: d.name }))
])
const departmentNameById = computed(() => new Map(departments.value.map(d => [d.id, d.name])))

const SYSTEM_ORDER: Record<string, number> = {
  admin: 0,
  dentist: 1,
  hygienist: 2,
  assistant: 3,
  receptionist: 4
}

const sortedRoles = computed<Role[]>(() =>
  roles.value
    // `roles` is `readonly(ref<Role[]>)` — Vue's DeepReadonly marks nested
    // array fields (`permissions`, `effective_permissions`) readonly too,
    // so a shallow `[...roles.value]` spread (enough for useClinic.ts's
    // flat `clinics`) isn't enough here; re-materialize each role so the
    // click handlers below (which accept plain, mutable `Role`) type-check.
    .map(r => ({ ...r, permissions: [...r.permissions], effective_permissions: [...r.effective_permissions] }))
    .sort((a, b) => {
      if (a.is_system !== b.is_system) return a.is_system ? -1 : 1
      if (a.is_system) return (SYSTEM_ORDER[a.name] ?? 99) - (SYSTEM_ORDER[b.name] ?? 99)
      return a.name.localeCompare(b.name)
    })
)

onMounted(() => {
  fetchRoles()
  fetchCatalog()
  fetchDepartments()
})

// ---- Create/edit custom role -----------------------------------------

const showEditor = ref(false)
const isSaving = ref(false)
const editingRole = ref<Role | null>(null)
const formName = ref('')
const formDescription = ref('')
const formDepartmentId = ref(CLINIC_WIDE)
const formChecked = ref<Set<string>>(new Set())

function openCreate() {
  editingRole.value = null
  formName.value = ''
  formDescription.value = ''
  formDepartmentId.value = CLINIC_WIDE
  formChecked.value = new Set()
  showEditor.value = true
}

function openEditCustom(role: Role) {
  editingRole.value = role
  formName.value = role.name
  formDescription.value = ''
  formDepartmentId.value = role.department_id ?? CLINIC_WIDE
  formChecked.value = new Set(role.permissions)
  showEditor.value = true
}

function toggleChecked(code: string) {
  const next = new Set(formChecked.value)
  if (next.has(code)) next.delete(code)
  else next.add(code)
  formChecked.value = next
}

async function saveRole() {
  if (!formName.value.trim()) return
  isSaving.value = true
  try {
    const permissions = [...formChecked.value]
    const department_id = formDepartmentId.value || null
    // GitHub #143: useRoles.ts's createRole/updateRole already toast the
    // error and return null on a rejected save (e.g. a duplicate name,
    // 409) — but this used to ignore that return value and close the
    // editor unconditionally, discarding the user's draft on every
    // rejection instead of letting them fix it in place. Only a
    // successful save (a non-null Role back) may close it now.
    const saved = editingRole.value
      ? await updateRole(editingRole.value.id, {
          name: formName.value.trim(),
          description: formDescription.value.trim() || undefined,
          permissions,
          department_id
        })
      : await createRole({
          name: formName.value.trim(),
          description: formDescription.value.trim() || undefined,
          permissions,
          department_id
        })
    if (saved) showEditor.value = false
  } finally {
    isSaving.value = false
  }
}

// ---- Delete custom role ------------------------------------------------

const showDelete = ref(false)
const isDeleting = ref(false)
const toDelete = ref<Role | null>(null)

function openDelete(role: Role) {
  toDelete.value = role
  showDelete.value = true
}

async function confirmDelete() {
  if (!toDelete.value) return
  isDeleting.value = true
  const ok = await deleteRole(toDelete.value.id)
  isDeleting.value = false
  if (ok) showDelete.value = false
}

// ---- System-role overrides ---------------------------------------------

const showOverrides = ref(false)
const isSavingOverrides = ref(false)
const overridingRole = ref<Role | null>(null)
const overrideChecked = ref<Set<string>>(new Set())

function openOverrides(role: Role) {
  overridingRole.value = role
  overrideChecked.value = new Set(role.effective_permissions)
  showOverrides.value = true
}

function toggleOverrideChecked(code: string) {
  const next = new Set(overrideChecked.value)
  if (next.has(code)) next.delete(code)
  else next.add(code)
  overrideChecked.value = next
}

async function saveOverrides() {
  if (!overridingRole.value) return
  const base = new Set(overridingRole.value.permissions)
  const checked = overrideChecked.value
  const granted = [...checked].filter(c => !base.has(c))
  const revoked = [...base].filter(c => !checked.has(c))
  isSavingOverrides.value = true
  try {
    const ok = await setRoleOverrides(overridingRole.value.id, { granted, revoked })
    if (ok) showOverrides.value = false
  } finally {
    isSavingOverrides.value = false
  }
}
</script>

<template>
  <SectionCard
    icon="i-lucide-shield-check"
    :title="t('settings.roles.title')"
  >
    <template #actions>
      <UButton
        v-if="canWrite"
        icon="i-lucide-plus"
        size="sm"
        @click="openCreate"
      >
        {{ t('settings.roles.newRole') }}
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
      v-else
      class="divide-y divide-[var(--color-border-subtle)]"
    >
      <div
        v-for="role in sortedRoles"
        :key="role.id"
        class="flex items-center justify-between gap-3 py-3 flex-wrap sm:flex-nowrap"
      >
        <div class="min-w-0 flex-1">
          <p class="font-medium text-default truncate">
            {{ role.is_system ? t(`settings.roles.${role.name}`) : role.name }}
          </p>
          <p class="text-caption text-subtle truncate">
            {{ t('settings.roles.permissionCount', { count: role.effective_permissions.length }) }}
          </p>
        </div>
        <div class="flex items-center gap-2 shrink-0">
          <UBadge
            :color="role.is_system ? 'neutral' : 'primary'"
            variant="subtle"
          >
            {{ role.is_system ? t('settings.roles.system') : t('settings.roles.custom') }}
          </UBadge>
          <UBadge
            v-if="role.department_id && departmentNameById.get(role.department_id)"
            color="neutral"
            variant="outline"
            icon="i-lucide-network"
          >
            {{ departmentNameById.get(role.department_id) }}
          </UBadge>
          <UButton
            v-if="role.is_system && canWrite"
            size="sm"
            variant="ghost"
            icon="i-lucide-sliders-horizontal"
            @click="openOverrides(role)"
          >
            {{ t('settings.roles.overrides') }}
          </UButton>
          <template v-else-if="!role.is_system && canWrite">
            <UButton
              size="sm"
              variant="ghost"
              icon="i-lucide-pencil"
              :aria-label="t('common.edit')"
              @click="openEditCustom(role)"
            />
            <UButton
              size="sm"
              variant="ghost"
              color="error"
              icon="i-lucide-trash-2"
              :aria-label="t('common.delete')"
              @click="openDelete(role)"
            />
          </template>
        </div>
      </div>
    </div>

    <!-- Create/edit custom role -->
    <UModal v-model:open="showEditor">
      <template #content>
        <UCard>
          <template #header>
            <h3 class="font-semibold text-default">
              {{ editingRole ? t('settings.roles.editRole') : t('settings.roles.newRole') }}
            </h3>
          </template>
          <div class="space-y-4">
            <UFormField :label="t('common.name')">
              <UInput
                v-model="formName"
                class="w-full"
                :disabled="isSaving"
              />
            </UFormField>
            <UFormField :label="t('common.description')">
              <UInput
                v-model="formDescription"
                class="w-full"
                :disabled="isSaving"
              />
            </UFormField>
            <UFormField
              :label="t('common.department')"
              :help="t('settings.roles.departmentScopeHelp')"
            >
              <USelect
                v-model="formDepartmentId"
                class="w-full"
                :items="departmentScopeOptions"
                value-key="value"
                label-key="label"
                :disabled="isSaving"
              />
            </UFormField>
            <UFormField :label="t('settings.roles.permissions')">
              <div class="max-h-80 overflow-y-auto space-y-4 rounded-token-md ring-1 ring-[var(--color-border-subtle)] p-3">
                <div
                  v-for="group in catalogByModule"
                  :key="group.module"
                >
                  <p class="text-caption font-medium text-subtle uppercase mb-1">
                    {{ group.module }}
                  </p>
                  <div class="space-y-1">
                    <UCheckbox
                      v-for="code in group.codes"
                      :id="`role-perm-${code}`"
                      :key="code"
                      :model-value="formChecked.has(code)"
                      :label="code"
                      :disabled="isSaving"
                      @update:model-value="() => toggleChecked(code)"
                    />
                  </div>
                </div>
              </div>
            </UFormField>
            <div class="flex justify-end gap-2 pt-2">
              <UButton
                variant="ghost"
                :disabled="isSaving"
                @click="showEditor = false"
              >
                {{ t('common.cancel') }}
              </UButton>
              <UButton
                :loading="isSaving"
                :disabled="!formName.trim()"
                @click="saveRole"
              >
                {{ t('common.save') }}
              </UButton>
            </div>
          </div>
        </UCard>
      </template>
    </UModal>

    <!-- Delete confirmation -->
    <UModal v-model:open="showDelete">
      <template #content>
        <UCard v-if="toDelete">
          <template #header>
            <h3 class="font-semibold text-default">
              {{ t('settings.roles.deleteRole') }}
            </h3>
          </template>
          <p class="text-body text-muted">
            {{ t('settings.roles.deleteConfirm', { name: toDelete.name }) }}
          </p>
          <div class="flex justify-end gap-2 pt-4">
            <UButton
              variant="ghost"
              :disabled="isDeleting"
              @click="showDelete = false"
            >
              {{ t('common.cancel') }}
            </UButton>
            <UButton
              color="error"
              :loading="isDeleting"
              @click="confirmDelete"
            >
              {{ t('common.delete') }}
            </UButton>
          </div>
        </UCard>
      </template>
    </UModal>

    <!-- System-role overrides -->
    <UModal v-model:open="showOverrides">
      <template #content>
        <UCard v-if="overridingRole">
          <template #header>
            <h3 class="font-semibold text-default">
              {{ t('settings.roles.overridesTitle', { name: t(`settings.roles.${overridingRole.name}`) }) }}
            </h3>
          </template>
          <div class="space-y-4">
            <p class="text-caption text-subtle">
              {{ t('settings.roles.overridesHelp') }}
            </p>
            <div class="max-h-80 overflow-y-auto space-y-4 rounded-token-md ring-1 ring-[var(--color-border-subtle)] p-3">
              <div
                v-for="group in catalogByModule"
                :key="group.module"
              >
                <p class="text-caption font-medium text-subtle uppercase mb-1">
                  {{ group.module }}
                </p>
                <div class="space-y-1">
                  <UCheckbox
                    v-for="code in group.codes"
                    :id="`role-override-${code}`"
                    :key="code"
                    :model-value="overrideChecked.has(code)"
                    :label="code"
                    :disabled="isSavingOverrides || (overridingRole.name === 'admin' && overrideChecked.has(code))"
                    @update:model-value="() => toggleOverrideChecked(code)"
                  />
                </div>
              </div>
            </div>
            <div class="flex justify-end gap-2 pt-2">
              <UButton
                variant="ghost"
                :disabled="isSavingOverrides"
                @click="showOverrides = false"
              >
                {{ t('common.cancel') }}
              </UButton>
              <UButton
                :loading="isSavingOverrides"
                @click="saveOverrides"
              >
                {{ t('common.save') }}
              </UButton>
            </div>
          </div>
        </UCard>
      </template>
    </UModal>
  </SectionCard>
</template>
