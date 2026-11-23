<script setup lang="ts">
/**
 * FilterDateRange — date range filter with preset chips.
 *
 * Presets (Hoy / 7d / 30d / Este mes / Trimestre / Año / Personalizado)
 * resolve to concrete ``date_from`` / ``date_to`` ISO strings before
 * being emitted, so the parent + URL stay simple (two scalar values
 * instead of an enum).
 *
 * v-model returns ``{ from: string | null, to: string | null }``.
 */
import { toISODate } from '~/utils/wallClock'
import { calendarRangeToISORange, isoRangeToCalendarRange } from '~/utils/dateAdapter'

interface Range {
  from: string | null
  to: string | null
}

interface Props {
  modelValue: Range
  label?: string
}

const props = withDefaults(defineProps<Props>(), {
  label: undefined
})

const emit = defineEmits<{
  'update:modelValue': [value: Range]
}>()

const { t } = useI18n()

const isOpen = ref(false)
const draft = ref<Range>({ ...props.modelValue })

// UCalendar's v-model is a reka-ui DateRange (@internationalized/date);
// the parent shape stays the app's plain ISO `{from,to}` strings. This
// bridge is the only place that touches the calendar's date type.
const calendarDraft = computed({
  get: () => isoRangeToCalendarRange(draft.value),
  set: (value) => {
    draft.value = calendarRangeToISORange(value)
  }
})

watch(
  () => props.modelValue,
  (v) => {
    draft.value = { ...v }
  },
  { deep: true }
)

function applyPreset(preset: 'today' | 'last7' | 'last30' | 'thisMonth' | 'thisQuarter' | 'thisYear') {
  const now = new Date()
  const today = new Date(now.getFullYear(), now.getMonth(), now.getDate())
  let from = new Date(today)
  const to = new Date(today)
  switch (preset) {
    case 'today':
      break
    case 'last7':
      from.setDate(today.getDate() - 6)
      break
    case 'last30':
      from.setDate(today.getDate() - 29)
      break
    case 'thisMonth':
      from = new Date(today.getFullYear(), today.getMonth(), 1)
      break
    case 'thisQuarter': {
      const q = Math.floor(today.getMonth() / 3)
      from = new Date(today.getFullYear(), q * 3, 1)
      break
    }
    case 'thisYear':
      from = new Date(today.getFullYear(), 0, 1)
      break
  }
  draft.value = { from: toISODate(from), to: toISODate(to) }
}

function apply() {
  emit('update:modelValue', { ...draft.value })
  isOpen.value = false
}

function clear() {
  draft.value = { from: null, to: null }
  emit('update:modelValue', { from: null, to: null })
  isOpen.value = false
}

const labelText = computed(() => {
  const base = props.label ?? t('lists.filter.date')
  if (props.modelValue.from && props.modelValue.to) {
    return `${base} · ${props.modelValue.from} → ${props.modelValue.to}`
  }
  if (props.modelValue.from) return `${base} · ≥ ${props.modelValue.from}`
  if (props.modelValue.to) return `${base} · ≤ ${props.modelValue.to}`
  return base
})

const isActive = computed(() => Boolean(props.modelValue.from || props.modelValue.to))
</script>

<template>
  <UPopover v-model:open="isOpen">
    <UButton
      :color="isActive ? 'primary' : 'neutral'"
      :variant="isActive ? 'soft' : 'outline'"
      size="sm"
      icon="i-lucide-calendar"
      trailing-icon="i-lucide-chevron-down"
    >
      {{ labelText }}
    </UButton>

    <template #content>
      <div class="p-3 w-[320px] flex flex-col gap-3">
        <div class="flex flex-wrap gap-1">
          <UButton
            size="xs"
            variant="ghost"
            data-testid="filter-date-range-preset-today"
            @click="applyPreset('today')"
          >
            {{ t('lists.datePreset.today') }}
          </UButton>
          <UButton
            size="xs"
            variant="ghost"
            data-testid="filter-date-range-preset-last7"
            @click="applyPreset('last7')"
          >
            {{ t('lists.datePreset.last7') }}
          </UButton>
          <UButton
            size="xs"
            variant="ghost"
            data-testid="filter-date-range-preset-last30"
            @click="applyPreset('last30')"
          >
            {{ t('lists.datePreset.last30') }}
          </UButton>
          <UButton
            size="xs"
            variant="ghost"
            data-testid="filter-date-range-preset-thisMonth"
            @click="applyPreset('thisMonth')"
          >
            {{ t('lists.datePreset.thisMonth') }}
          </UButton>
          <UButton
            size="xs"
            variant="ghost"
            data-testid="filter-date-range-preset-thisQuarter"
            @click="applyPreset('thisQuarter')"
          >
            {{ t('lists.datePreset.thisQuarter') }}
          </UButton>
          <UButton
            size="xs"
            variant="ghost"
            data-testid="filter-date-range-preset-thisYear"
            @click="applyPreset('thisYear')"
          >
            {{ t('lists.datePreset.thisYear') }}
          </UButton>
        </div>

        <UCalendar
          v-model="calendarDraft"
          range
          class="self-center"
        />

        <div class="flex items-center justify-between gap-2">
          <UButton
            variant="ghost"
            color="neutral"
            size="sm"
            data-testid="filter-date-range-clear"
            @click="clear"
          >
            {{ t('lists.filter.clear') }}
          </UButton>
          <UButton
            color="primary"
            size="sm"
            data-testid="filter-date-range-apply"
            @click="apply"
          >
            {{ t('lists.filter.apply') }}
          </UButton>
        </div>
      </div>
    </template>
  </UPopover>
</template>
