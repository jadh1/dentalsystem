<script setup lang="ts">
interface Props {
  selectedCount: number
  installableSelectedCount: number
  uninstallableSelectedCount: number
  allSelected: boolean
}

defineProps<Props>()
const emit = defineEmits<{
  toggleSelectAll: []
  bulkInstall: []
  bulkUninstall: []
  clearSelection: []
}>()
const { t } = useI18n()
</script>

<template>
  <div class="flex items-center gap-3 flex-wrap py-1">
    <UCheckbox
      :model-value="allSelected"
      :label="allSelected ? t('settings.modules.bulk.deselectAll') : t('settings.modules.bulk.selectAll')"
      @update:model-value="emit('toggleSelectAll')"
    />

    <template v-if="selectedCount > 0">
      <span class="text-caption text-subtle">
        {{ t('settings.modules.bulk.selectedCount', { count: selectedCount }) }}
      </span>

      <UButton
        v-if="installableSelectedCount > 0"
        size="xs"
        icon="i-lucide-download"
        @click="emit('bulkInstall')"
      >
        {{ t('settings.modules.bulk.install', { count: installableSelectedCount }) }}
      </UButton>

      <UButton
        v-if="uninstallableSelectedCount > 0"
        size="xs"
        color="error"
        variant="soft"
        icon="i-lucide-trash-2"
        @click="emit('bulkUninstall')"
      >
        {{ t('settings.modules.bulk.uninstall', { count: uninstallableSelectedCount }) }}
      </UButton>

      <UButton
        size="xs"
        variant="ghost"
        color="neutral"
        @click="emit('clearSelection')"
      >
        {{ t('settings.modules.bulk.clear') }}
      </UButton>
    </template>
  </div>
</template>
