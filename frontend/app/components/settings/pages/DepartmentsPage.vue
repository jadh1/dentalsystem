<script setup lang="ts">
import type { Department } from '~/composables/useDepartments'

/**
 * Phase 4 Batch 4 (frontend): the UI half of `/api/v1/departments`,
 * which shipped backend-complete with 7/7 tests and no UI until now —
 * the same backend-first precedent B19 (RolesPage.vue) set. A
 * department is an optional, clinic-scoped grouping of staff (never an
 * authorization boundary on its own); staff assignment itself happens
 * in `UsersPage.vue`'s edit form, not here.
 */

const { t } = useI18n()
const { departments, isLoading, fetchDepartments, createDepartment, updateDepartment, deleteDepartment }
  = useDepartments()

const sortedDepartments = computed<Department[]>(() =>
  [...departments.value].sort((a, b) => a.name.localeCompare(b.name))
)

onMounted(() => {
  fetchDepartments()
})

// ---- Create/edit -------------------------------------------------------

const showEditor = ref(false)
const isSaving = ref(false)
const editingDepartment = ref<Department | null>(null)
const formName = ref('')

function openCreate() {
  editingDepartment.value = null
  formName.value = ''
  showEditor.value = true
}

function openEdit(department: Department) {
  editingDepartment.value = department
  formName.value = department.name
  showEditor.value = true
}

async function saveDepartment() {
  if (!formName.value.trim()) return
  isSaving.value = true
  try {
    const name = formName.value.trim()
    const ok = editingDepartment.value
      ? await updateDepartment(editingDepartment.value.id, { name })
      : await createDepartment({ name })
    if (ok) showEditor.value = false
  } finally {
    isSaving.value = false
  }
}

// ---- Delete -------------------------------------------------------------

const showDelete = ref(false)
const isDeleting = ref(false)
const toDelete = ref<Department | null>(null)

function openDelete(department: Department) {
  toDelete.value = department
  showDelete.value = true
}

async function confirmDelete() {
  if (!toDelete.value) return
  isDeleting.value = true
  const ok = await deleteDepartment(toDelete.value.id)
  isDeleting.value = false
  if (ok) showDelete.value = false
}
</script>

<template>
  <SectionCard
    icon="i-lucide-network"
    :title="t('settings.departments.title')"
  >
    <template #actions>
      <UButton
        icon="i-lucide-plus"
        size="sm"
        @click="openCreate"
      >
        {{ t('settings.departments.newDepartment') }}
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
      v-else-if="sortedDepartments.length === 0"
      class="text-center py-8 text-muted"
    >
      {{ t('settings.departments.noDepartments') }}
    </div>

    <div
      v-else
      class="divide-y divide-[var(--color-border-subtle)]"
    >
      <div
        v-for="department in sortedDepartments"
        :key="department.id"
        class="flex items-center justify-between gap-3 py-3 flex-wrap sm:flex-nowrap"
      >
        <div class="min-w-0 flex-1">
          <p class="font-medium text-default truncate">
            {{ department.name }}
          </p>
          <p class="text-caption text-subtle truncate">
            {{ t('settings.departments.memberCount', { count: department.member_count }) }}
          </p>
        </div>
        <div class="flex items-center gap-2 shrink-0">
          <UButton
            size="sm"
            variant="ghost"
            icon="i-lucide-pencil"
            :aria-label="t('common.edit')"
            @click="openEdit(department)"
          />
          <UButton
            size="sm"
            variant="ghost"
            color="error"
            icon="i-lucide-trash-2"
            :aria-label="t('common.delete')"
            @click="openDelete(department)"
          />
        </div>
      </div>
    </div>

    <!-- Create/edit -->
    <UModal v-model:open="showEditor">
      <template #content>
        <UCard>
          <template #header>
            <h3 class="font-semibold text-default">
              {{ editingDepartment ? t('settings.departments.editDepartment') : t('settings.departments.newDepartment') }}
            </h3>
          </template>
          <form
            class="space-y-4"
            @submit.prevent="saveDepartment"
          >
            <UFormField :label="t('common.name')">
              <UInput
                v-model="formName"
                class="w-full"
                :disabled="isSaving"
                autofocus
              />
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
                type="submit"
                :loading="isSaving"
                :disabled="!formName.trim()"
              >
                {{ t('common.save') }}
              </UButton>
            </div>
          </form>
        </UCard>
      </template>
    </UModal>

    <!-- Delete confirmation -->
    <UModal v-model:open="showDelete">
      <template #content>
        <UCard v-if="toDelete">
          <template #header>
            <h3 class="font-semibold text-default">
              {{ t('settings.departments.deleteDepartment') }}
            </h3>
          </template>
          <p class="text-body text-muted">
            {{ t('settings.departments.deleteConfirm', { name: toDelete.name }) }}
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
  </SectionCard>
</template>
