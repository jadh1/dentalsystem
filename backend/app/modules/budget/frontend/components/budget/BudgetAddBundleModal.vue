<script setup lang="ts">
import { errorMessage } from '~~/app/utils/error'

/**
 * Add a treatment bundle to a budget as grouped line items (GitHub #50,
 * DF-49 · B10). Picks from the clinic's active bundles
 * (``useCatalogBundles`` — catalog is in budget's ``manifest.depends``)
 * and calls ``useBudgets().addBundle``; discount distribution and
 * per-member pricing stay entirely server-side.
 */

const props = defineProps<{
  open: boolean
  budgetId: string
}>()

const emit = defineEmits<{
  'update:open': [value: boolean]
  'added': []
}>()

const { t, locale } = useI18n()
const toast = useToast()
const { format } = useCurrency()
const { addBundle } = useBudgets()
const {
  activeBundles,
  isLoading,
  getBundleName,
  membersSubtotal,
  impliedSavings,
  fetchBundles
} = useCatalogBundles()

const selectedBundleId = ref<string | undefined>(undefined)
const isSubmitting = ref(false)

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

async function handleSubmit() {
  if (!selectedBundleId.value) return

  isSubmitting.value = true
  try {
    await addBundle(props.budgetId, selectedBundleId.value)
    toast.add({
      title: t('common.success'),
      description: t('budget.messages.itemAdded'),
      color: 'success'
    })
    emit('added')
    close()
  } catch (e) {
    toast.add({
      title: t('common.error'),
      description: errorMessage(e, t('budget.errors.create')),
      color: 'error'
    })
  } finally {
    isSubmitting.value = false
  }
}

function close() {
  emit('update:open', false)
}
</script>

<template>
  <UModal
    :open="open"
    @update:open="emit('update:open', $event)"
  >
    <template #content>
      <UCard class="w-full max-w-lg">
        <template #header>
          <div class="flex items-center justify-between">
            <h2 class="text-h1 text-default">
              {{ t('budget.items.addBundle') }}
            </h2>
            <UButton
              variant="ghost"
              color="neutral"
              icon="i-lucide-x"
              :aria-label="t('common.close')"
              @click="close"
            />
          </div>
        </template>

        <form
          class="space-y-4"
          @submit.prevent="handleSubmit"
        >
          <UFormField
            :label="t('catalogBundles.title')"
            required
          >
            <USelectMenu
              v-model="selectedBundleId"
              :items="bundleOptions"
              value-key="value"
              label-key="label"
              class="w-full"
              :loading="isLoading"
              data-testid="budget-bundle-picker"
              :placeholder="t('catalogBundles.addMemberPlaceholder')"
            />
          </UFormField>

          <div
            v-if="selectedBundle"
            class="rounded-lg border border-default p-3 space-y-2"
            data-testid="budget-bundle-preview"
          >
            <p class="text-sm font-medium text-default">
              {{ t('catalogBundles.members') }}
            </p>
            <ul class="text-sm text-subtle space-y-1">
              <li
                v-for="member in selectedBundle.members"
                :key="member.catalog_item_id"
              >
                {{ member.quantity }}× {{ member.catalog_item.names[locale] || member.catalog_item.names.en || member.catalog_item.internal_code }}
              </li>
            </ul>
            <div class="flex items-center justify-between pt-2 border-t border-subtle text-sm">
              <span class="text-muted">{{ t('catalogBundles.membersTotal') }}: {{ format(membersSubtotal(selectedBundle)) }}</span>
              <span class="font-semibold text-default">{{ format(selectedBundle.bundle_price) }}</span>
            </div>
            <p
              v-if="impliedSavings(selectedBundle) > 0"
              class="text-sm text-success-accent"
            >
              {{ t('catalogBundles.savings', { amount: format(impliedSavings(selectedBundle)) }) }}
            </p>
          </div>

          <p
            v-else-if="!isLoading && activeBundles.length === 0"
            class="text-sm text-muted text-center py-2"
          >
            {{ t('catalogBundles.noItems') }}
          </p>

          <div class="flex justify-end gap-2 pt-2">
            <UButton
              variant="ghost"
              @click="close"
            >
              {{ t('common.cancel') }}
            </UButton>
            <UButton
              type="submit"
              :loading="isSubmitting"
              :disabled="!selectedBundleId"
              data-testid="budget-add-bundle-submit"
            >
              {{ t('common.add') }}
            </UButton>
          </div>
        </form>
      </UCard>
    </template>
  </UModal>
</template>
