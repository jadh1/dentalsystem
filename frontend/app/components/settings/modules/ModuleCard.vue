<script setup lang="ts">
import type { ModuleInfo } from '~/types'
import type { UiColor } from '~/config/severity'
import { MODULE_STATE_ROLE } from '~/config/severity'
import { getModuleBusinessCategories } from '~/config/moduleBusinessCategories'
import { isModuleInstallEligible, isModuleUninstallEligible } from '~/utils/moduleEligibility'

interface Props {
  module: ModuleInfo
  canWrite: boolean
  /** Whether to render the bulk-selection checkbox for this row. */
  selectable?: boolean
  selected?: boolean
}

const props = withDefaults(defineProps<Props>(), {
  selectable: false,
  selected: false
})
const emit = defineEmits<{
  'install': [name: string]
  'uninstall': [name: string]
  'upgrade': [name: string]
  'viewDetails': [name: string]
  'update:selected': [name: string, value: boolean]
}>()
const { t } = useI18n()

const stateRole = computed(() => MODULE_STATE_ROLE[props.module.state] ?? 'neutral')
const stateLabel = computed(() => t(`settings.modules.state.${camelState(props.module.state)}`))
const categoryLabel = computed(() => t(`settings.modules.category.${props.module.category}`))

function camelState(state: string): string {
  return state.replace(/_(.)/g, (_, c) => c.toUpperCase())
}

const canInstall = computed(() => isModuleInstallEligible(props.module))
// Show uninstall for any installed, removable module. The backend still
// enforces reverse-dep checks and Alembic safety, surfacing a 400 with a
// readable reason if removal isn't safe yet — the UI then offers `force`.
const canUninstall = computed(() => isModuleUninstallEligible(props.module))
const canUpgrade = computed(
  () => props.module.state === 'installed' && props.module.upgrade_available
)
const pending = computed(() =>
  ['to_install', 'to_upgrade', 'to_remove'].includes(props.module.state)
)

const categoryColor = computed<UiColor>(() =>
  props.module.category === 'official' ? 'primary' : 'info'
)

// GitHub #207: a module can belong to more than one business category
// (e.g. Imaging AI is both Clinical and Artificial Intelligence). The
// first entry — kept stable from the original single-category map — is
// the primary badge; any others collapse into an accessible "+N"
// disclosure rather than rendering N separate badges on the card.
const businessCategories = computed(() => getModuleBusinessCategories(props.module.name))
const primaryBusinessCategory = computed(() => businessCategories.value[0])
const primaryBusinessCategoryLabel = computed(() =>
  primaryBusinessCategory.value ? t(`settings.modules.businessCategory.${primaryBusinessCategory.value}`) : null
)
const extraBusinessCategories = computed(() => businessCategories.value.slice(1))
const extraBusinessCategoryLabels = computed(() =>
  extraBusinessCategories.value.map(c => t(`settings.modules.businessCategory.${c}`))
)
</script>

<template>
  <UCard>
    <div class="flex items-start justify-between gap-4">
      <UCheckbox
        v-if="canWrite && selectable"
        :model-value="selected"
        class="mt-1 shrink-0"
        :aria-label="t('settings.modules.bulk.selectOne', { name: module.name })"
        @update:model-value="(v) => emit('update:selected', module.name, !!v)"
      />
      <div class="flex-1 min-w-0">
        <div class="flex items-center gap-2 flex-wrap">
          <h3 class="font-semibold text-default">
            {{ module.name }}
          </h3>
          <UBadge
            :color="categoryColor"
            variant="subtle"
            size="xs"
          >
            {{ categoryLabel }}
          </UBadge>
          <UBadge
            v-if="primaryBusinessCategoryLabel"
            color="neutral"
            variant="outline"
            size="xs"
            icon="i-lucide-tag"
          >
            {{ primaryBusinessCategoryLabel }}
          </UBadge>
          <UBadge
            v-if="extraBusinessCategoryLabels.length > 0"
            color="neutral"
            variant="outline"
            size="xs"
            tabindex="0"
            :title="extraBusinessCategoryLabels.join(', ')"
            :aria-label="t('settings.modules.businessCategoryMore', {
              labels: extraBusinessCategoryLabels.join(', ')
            })"
          >
            +{{ extraBusinessCategoryLabels.length }}
          </UBadge>
          <span class="text-caption text-subtle">v{{ module.version }}</span>
          <span
            v-if="module.upgrade_available && module.installed_version"
            class="text-caption text-subtle"
          >({{ module.installed_version }} → {{ module.version }})</span>
        </div>

        <p
          v-if="module.summary"
          class="mt-1 text-sm text-muted line-clamp-2"
        >
          {{ module.summary }}
        </p>

        <div class="mt-3 flex items-center gap-3 flex-wrap">
          <StatusBadge
            :role="stateRole"
            :label="stateLabel"
            dot
          />
          <span
            v-if="module.depends.length > 0"
            class="text-caption text-subtle"
          >
            {{ t('settings.modules.deps') }}:
            <code
              v-for="(dep, idx) in module.depends"
              :key="dep"
              class="ms-1"
            >{{ dep }}{{ idx < module.depends.length - 1 ? ',' : '' }}</code>
          </span>
          <span
            v-else
            class="text-caption text-subtle"
          >
            {{ t('settings.modules.noDeps') }}
          </span>
        </div>

        <p
          v-if="module.error_message"
          class="mt-2 text-sm text-danger-accent"
        >
          <UIcon
            name="i-lucide-alert-circle"
            class="w-4 h-4 inline-block me-1 align-text-bottom"
          />
          {{ module.error_message }}
        </p>
      </div>

      <div class="flex flex-col gap-2 shrink-0">
        <UButton
          variant="ghost"
          size="xs"
          icon="i-lucide-info"
          @click="emit('viewDetails', module.name)"
        >
          {{ t('settings.modules.actions.viewDetails') }}
        </UButton>

        <UButton
          v-if="canWrite && canInstall && !pending"
          size="xs"
          icon="i-lucide-download"
          @click="emit('install', module.name)"
        >
          {{ t('settings.modules.actions.install') }}
        </UButton>

        <UButton
          v-if="canWrite && canUpgrade && !pending"
          size="xs"
          color="info"
          icon="i-lucide-arrow-up-circle"
          @click="emit('upgrade', module.name)"
        >
          {{ t('settings.modules.actions.upgrade') }}
        </UButton>

        <UButton
          v-if="canWrite && canUninstall && !pending"
          size="xs"
          color="error"
          variant="soft"
          icon="i-lucide-trash-2"
          @click="emit('uninstall', module.name)"
        >
          {{ t('settings.modules.actions.uninstall') }}
        </UButton>
      </div>
    </div>
  </UCard>
</template>
