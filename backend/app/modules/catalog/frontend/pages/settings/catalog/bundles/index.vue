<script setup lang="ts">
import type { TreatmentBundle, TreatmentBundleMemberInput } from '~~/app/types'
import { PERMISSIONS } from '~/config/permissions'

const { t, locale } = useI18n()
const { can } = usePermissions()
const { format, symbol } = useCurrency()
const currencySymbol = computed(() => symbol())
const catalog = useCatalog()
const {
  activeBundles,
  isLoading,
  getBundleName,
  membersSubtotal,
  impliedSavings,
  fetchBundles,
  createBundle,
  updateBundle,
  deleteBundle
} = useCatalogBundles()

onMounted(() => {
  fetchBundles()
  catalog.fetchItems({ pageSize: 100, isActive: true })
})

interface MemberRow {
  catalog_item_id: string
  code: string
  name: string
  unit_price: number
  quantity: number
}

const showFormModal = ref(false)
const isSaving = ref(false)
const editingBundle = ref<TreatmentBundle | null>(null)
const isCreateMode = computed(() => !editingBundle.value)

const bundleName = ref('')
const bundlePrice = ref(0)
const members = ref<MemberRow[]>([])
const pickedItemId = ref<string | undefined>(undefined)

const pickerOptions = computed(() =>
  catalog.items.value.map(item => ({
    value: item.id,
    label: `${catalog.getItemName(item)} (${item.internal_code})`,
    item
  }))
)

const membersTotal = computed(() =>
  members.value.reduce((acc, m) => acc + m.unit_price * m.quantity, 0)
)

const savingsPreview = computed(() => Math.max(0, membersTotal.value - Number(bundlePrice.value || 0)))

const isValid = computed(() =>
  bundleName.value.trim().length > 0
  && members.value.length > 0
  && Number(bundlePrice.value) > 0
  && Number(bundlePrice.value) <= membersTotal.value
)

function addPickedMember() {
  if (!pickedItemId.value) return
  const item = catalog.items.value.find(i => i.id === pickedItemId.value)
  if (!item) return
  const existing = members.value.find(m => m.catalog_item_id === item.id)
  if (existing) {
    existing.quantity += 1
  } else {
    members.value.push({
      catalog_item_id: item.id,
      code: item.internal_code,
      name: catalog.getItemName(item),
      unit_price: Number(item.default_price) || 0,
      quantity: 1
    })
  }
  pickedItemId.value = undefined
}

function removeMember(idx: number) {
  members.value.splice(idx, 1)
}

function openCreateModal() {
  editingBundle.value = null
  bundleName.value = ''
  bundlePrice.value = 0
  members.value = []
  pickedItemId.value = undefined
  showFormModal.value = true
}

function openEditModal(bundle: TreatmentBundle) {
  editingBundle.value = bundle
  bundleName.value = getBundleName(bundle)
  bundlePrice.value = Number(bundle.bundle_price)
  members.value = bundle.members.map(m => ({
    catalog_item_id: m.catalog_item_id,
    code: m.catalog_item.internal_code,
    name: m.catalog_item.names[locale.value] || m.catalog_item.names.en || m.catalog_item.internal_code,
    unit_price: Number(m.catalog_item.default_price) || 0,
    quantity: m.quantity
  }))
  pickedItemId.value = undefined
  showFormModal.value = true
}

async function handleSubmit() {
  if (!isValid.value) return
  isSaving.value = true
  const memberInputs: TreatmentBundleMemberInput[] = members.value.map((m, idx) => ({
    catalog_item_id: m.catalog_item_id,
    quantity: m.quantity,
    sequence: idx
  }))

  const result = editingBundle.value
    ? await updateBundle(editingBundle.value.id, {
        names: { [locale.value]: bundleName.value },
        bundle_price: Number(bundlePrice.value),
        members: memberInputs
      })
    : await createBundle({
        names: { [locale.value]: bundleName.value },
        bundle_price: Number(bundlePrice.value),
        members: memberInputs
      })
  isSaving.value = false
  if (result) {
    showFormModal.value = false
  }
}

const showDeleteModal = ref(false)
const isDeleting = ref(false)
const bundleToDelete = ref<TreatmentBundle | null>(null)

function openDeleteModal(bundle: TreatmentBundle) {
  bundleToDelete.value = bundle
  showDeleteModal.value = true
}

async function handleDelete() {
  if (!bundleToDelete.value) return
  isDeleting.value = true
  const result = await deleteBundle(bundleToDelete.value.id)
  isDeleting.value = false
  if (result) {
    showDeleteModal.value = false
    bundleToDelete.value = null
  }
}
</script>

<template>
  <div class="space-y-6">
    <div class="flex items-center justify-between">
      <div>
        <SettingsBackLink
          to="/settings/catalog"
          :label="t('catalog.title')"
        />
        <div>
          <h1 class="text-display text-default">
            {{ t('catalogBundles.title') }}
          </h1>
          <p class="text-caption text-subtle">
            {{ t('catalogBundles.description') }}
          </p>
        </div>
      </div>

      <UButton
        v-if="can(PERMISSIONS.catalog.write)"
        icon="i-lucide-plus"
        data-testid="new-bundle-button"
        @click="openCreateModal"
      >
        {{ t('catalogBundles.new') }}
      </UButton>
    </div>

    <UCard>
      <div
        v-if="isLoading"
        class="space-y-3"
      >
        <USkeleton class="h-16 w-full" />
        <USkeleton class="h-16 w-full" />
      </div>

      <div
        v-else-if="activeBundles.length === 0"
        class="text-center py-8 text-muted"
        data-testid="bundles-empty-state"
      >
        {{ t('catalogBundles.noItems') }}
      </div>

      <div
        v-else
        class="divide-y divide-[var(--color-border-subtle)]"
      >
        <div
          v-for="bundle in activeBundles"
          :key="bundle.id"
          class="flex items-center justify-between py-4"
          data-testid="bundle-row"
        >
          <div class="min-w-0 flex-1">
            <p class="font-medium text-default">
              {{ getBundleName(bundle) }}
            </p>
            <p class="text-caption text-subtle">
              {{ t('catalogBundles.memberCount', { count: bundle.members.length }) }}
              ·
              {{ bundle.members.map(m => m.catalog_item.internal_code).join(', ') }}
            </p>
          </div>

          <div class="flex items-center gap-3 shrink-0">
            <div class="text-right">
              <p class="font-semibold text-default">
                {{ format(bundle.bundle_price) }}
              </p>
              <p
                v-if="impliedSavings(bundle) > 0"
                class="text-caption text-success-accent"
                data-testid="bundle-savings"
              >
                {{ t('catalogBundles.savings', { amount: format(impliedSavings(bundle)) }) }}
              </p>
              <p
                v-else
                class="text-caption text-subtle"
              >
                {{ format(membersSubtotal(bundle)) }}
              </p>
            </div>

            <UButton
              v-if="can(PERMISSIONS.catalog.write)"
              icon="i-lucide-pencil"
              :aria-label="t('common.edit')"
              size="xs"
              variant="ghost"
              color="neutral"
              @click="openEditModal(bundle)"
            />
            <UButton
              v-if="can(PERMISSIONS.catalog.write)"
              icon="i-lucide-trash-2"
              :aria-label="t('common.delete')"
              size="xs"
              variant="ghost"
              color="error"
              @click="openDeleteModal(bundle)"
            />
          </div>
        </div>
      </div>
    </UCard>

    <!-- Create/Edit Modal -->
    <UModal
      v-model:open="showFormModal"
      :ui="{ content: '!max-w-2xl' }"
    >
      <template #content>
        <UCard>
          <template #header>
            <div class="flex items-center gap-2">
              <UIcon
                :name="isCreateMode ? 'i-lucide-plus' : 'i-lucide-pencil'"
                class="w-5 h-5 text-primary-accent"
              />
              <h3 class="font-semibold text-default">
                {{ isCreateMode ? t('catalogBundles.new') : t('catalogBundles.edit') }}
              </h3>
            </div>
          </template>

          <form
            class="space-y-4"
            @submit.prevent="handleSubmit"
          >
            <UFormField :label="t('catalogBundles.name')">
              <UInput
                v-model="bundleName"
                class="w-full"
                required
                data-testid="bundle-name-input"
                :placeholder="t('catalogBundles.namePlaceholder')"
              />
            </UFormField>

            <UFormField :label="t('catalogBundles.price')">
              <UInput
                v-model.number="bundlePrice"
                class="w-full"
                type="number"
                step="0.01"
                min="0"
                required
                data-testid="bundle-price-input"
              >
                <template #trailing>
                  {{ currencySymbol }}
                </template>
              </UInput>
            </UFormField>

            <div class="rounded-lg border border-default overflow-hidden">
              <div class="p-3 bg-surface-muted/30">
                <div class="font-medium text-sm text-default flex items-center gap-2">
                  <UIcon
                    name="i-lucide-package"
                    class="w-4 h-4 text-primary-accent"
                  />
                  {{ t('catalogBundles.members') }}
                </div>
              </div>

              <div class="p-3 space-y-2 border-t border-default">
                <div class="flex gap-2">
                  <USelectMenu
                    v-model="pickedItemId"
                    :items="pickerOptions"
                    value-key="value"
                    label-key="label"
                    searchable
                    class="flex-1"
                    data-testid="member-picker"
                    :placeholder="t('catalogBundles.addMemberPlaceholder')"
                  />
                  <UButton
                    icon="i-lucide-plus"
                    variant="soft"
                    :disabled="!pickedItemId"
                    data-testid="add-member-button"
                    @click="addPickedMember"
                  >
                    {{ t('common.add') }}
                  </UButton>
                </div>

                <div
                  v-for="(member, idx) in members"
                  :key="member.catalog_item_id"
                  class="flex items-center gap-2"
                  data-testid="bundle-member-row"
                >
                  <div class="flex-1 min-w-0">
                    <p class="text-sm font-medium text-default truncate">
                      {{ member.name }}
                    </p>
                    <p class="text-xs text-muted">
                      {{ format(member.unit_price) }} {{ t('catalogBundles.each') }}
                    </p>
                  </div>
                  <UInput
                    v-model.number="member.quantity"
                    type="number"
                    min="1"
                    step="1"
                    class="w-20"
                    :aria-label="t('catalogBundles.quantity')"
                  />
                  <UButton
                    icon="i-lucide-trash-2"
                    :aria-label="t('common.delete')"
                    color="error"
                    variant="ghost"
                    size="sm"
                    @click="removeMember(idx)"
                  />
                </div>

                <p
                  v-if="members.length === 0"
                  class="text-sm text-muted text-center py-2"
                >
                  {{ t('catalogBundles.noMembers') }}
                </p>
              </div>

              <!-- Savings preview -->
              <div class="px-3 pb-3 pt-2 border-t border-subtle">
                <div class="flex items-center justify-between text-sm">
                  <span class="text-muted">
                    {{ t('catalogBundles.membersTotal') }}: {{ format(membersTotal) }}
                  </span>
                  <span
                    class="font-medium"
                    :class="Number(bundlePrice) > membersTotal ? 'text-danger-accent' : 'text-success-accent'"
                    data-testid="bundle-savings-preview"
                  >
                    <template v-if="Number(bundlePrice) > membersTotal">
                      {{ t('catalogBundles.priceExceedsMembers') }}
                    </template>
                    <template v-else>
                      {{ t('catalogBundles.savings', { amount: format(savingsPreview) }) }}
                    </template>
                  </span>
                </div>
              </div>
            </div>

            <div class="flex justify-end gap-2 pt-2">
              <UButton
                variant="ghost"
                @click="showFormModal = false"
              >
                {{ t('common.cancel') }}
              </UButton>
              <UButton
                type="submit"
                :loading="isSaving"
                :disabled="!isValid"
                data-testid="save-bundle-button"
              >
                {{ t('common.save') }}
              </UButton>
            </div>
          </form>
        </UCard>
      </template>
    </UModal>

    <!-- Delete Confirmation -->
    <UModal v-model:open="showDeleteModal">
      <template #content>
        <UCard>
          <template #header>
            <div class="flex items-center gap-2">
              <UIcon
                name="i-lucide-alert-triangle"
                class="w-5 h-5 text-danger-accent"
              />
              <h3 class="font-semibold text-default">
                {{ t('catalogBundles.delete') }}
              </h3>
            </div>
          </template>

          <p class="text-muted dark:text-subtle">
            {{ t('catalogBundles.deleteConfirm') }}
            <strong class="text-default">{{ bundleToDelete ? getBundleName(bundleToDelete) : '' }}</strong>?
          </p>

          <div class="flex justify-end gap-2 pt-6">
            <UButton
              variant="ghost"
              @click="showDeleteModal = false"
            >
              {{ t('common.cancel') }}
            </UButton>
            <UButton
              color="error"
              :loading="isDeleting"
              @click="handleDelete"
            >
              {{ t('common.delete') }}
            </UButton>
          </div>
        </UCard>
      </template>
    </UModal>
  </div>
</template>
