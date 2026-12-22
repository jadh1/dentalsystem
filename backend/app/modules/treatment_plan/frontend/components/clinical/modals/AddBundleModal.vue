<script setup lang="ts">
/**
 * Add a treatment bundle to a plan, expanding each member's quantity
 * into independent treatments (GitHub #50, DF-49 · B10). Picks from the
 * clinic's active bundles (``useCatalogBundles`` — catalog is in
 * treatment_plan's ``manifest.depends``); server-side
 * ``TreatmentPlanService.add_bundle`` does the actual expansion.
 */

const props = defineProps<{
  open: boolean
  loading?: boolean
}>()

const emit = defineEmits<{
  'update:open': [value: boolean]
  'confirm': [bundleId: string]
}>()

const { t, locale } = useI18n()
const { format } = useCurrency()
const {
  activeBundles,
  isLoading,
  getBundleName,
  membersSubtotal,
  impliedSavings,
  fetchBundles
} = useCatalogBundles()

const selectedBundleId = ref<string | undefined>(undefined)

const selectedBundle = computed(() =>
  activeBundles.value.find(b => b.id === selectedBundleId.value) ?? null
)

const bundleOptions = computed(() =>
  activeBundles.value.map(b => ({
    value: b.id,
    label: `${getBundleName(b)} (${format(b.bundle_price)})`
  }))
)

watch(() => props.open, (isOpen) => {
  if (isOpen) {
    selectedBundleId.value = undefined
    fetchBundles()
  }
})

function submit() {
  if (!selectedBundleId.value) return
  emit('confirm', selectedBundleId.value)
}
</script>

<template>
  <UModal
    :open="open"
    @update:open="(v) => emit('update:open', v)"
  >
    <template #content>
      <UCard>
        <template #header>
          <h2 class="text-lg font-semibold">
            {{ t('clinical.plans.addBundle') }}
          </h2>
        </template>

        <div class="space-y-4 text-sm">
          <UFormField :label="t('catalogBundles.title')">
            <USelectMenu
              v-model="selectedBundleId"
              :items="bundleOptions"
              value-key="value"
              label-key="label"
              class="w-full"
              :loading="isLoading"
              data-testid="plan-bundle-picker"
              :placeholder="t('catalogBundles.addMemberPlaceholder')"
            />
          </UFormField>

          <div
            v-if="selectedBundle"
            class="rounded-lg border border-default p-3 space-y-2"
            data-testid="plan-bundle-preview"
          >
            <p class="font-medium text-default">
              {{ t('catalogBundles.members') }}
            </p>
            <ul class="text-subtle space-y-1">
              <li
                v-for="member in selectedBundle.members"
                :key="member.catalog_item_id"
              >
                {{ member.quantity }}× {{ member.catalog_item.names[locale] || member.catalog_item.names.en || member.catalog_item.internal_code }}
              </li>
            </ul>
            <div class="flex items-center justify-between pt-2 border-t border-subtle">
              <span class="text-muted">{{ t('catalogBundles.membersTotal') }}: {{ format(membersSubtotal(selectedBundle)) }}</span>
              <span class="font-semibold text-default">{{ format(selectedBundle.bundle_price) }}</span>
            </div>
            <p
              v-if="impliedSavings(selectedBundle) > 0"
              class="text-success-accent"
            >
              {{ t('catalogBundles.savings', { amount: format(impliedSavings(selectedBundle)) }) }}
            </p>
          </div>

          <p
            v-else-if="!isLoading && activeBundles.length === 0"
            class="text-muted text-center py-2"
          >
            {{ t('catalogBundles.noItems') }}
          </p>
        </div>

        <template #footer>
          <div class="flex justify-end gap-2">
            <UButton
              color="neutral"
              variant="ghost"
              :disabled="loading"
              @click="emit('update:open', false)"
            >
              {{ t('common.cancel') }}
            </UButton>
            <UButton
              color="primary"
              :loading="loading"
              :disabled="!selectedBundleId"
              data-testid="plan-add-bundle-submit"
              @click="submit"
            >
              {{ t('common.add') }}
            </UButton>
          </div>
        </template>
      </UCard>
    </template>
  </UModal>
</template>
