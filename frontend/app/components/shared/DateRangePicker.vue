<script setup lang="ts">
/**
 * DateRangePicker — standalone range field on Nuxt UI's UCalendar
 * (`range`), for call sites that don't already own a popover. v-model
 * stays the app's existing `{from,to}` ISO-string shape (see
 * `FilterDateRange.vue`, which owns its own popover and embeds the bare
 * `UCalendar` directly instead of this wrapper).
 */
import { calendarRangeToISORange, isoRangeToCalendarRange, type ISORange } from '~/utils/dateAdapter'

interface Props {
  modelValue: ISORange
  placeholder?: string
}

const props = withDefaults(defineProps<Props>(), {
  placeholder: undefined
})

const emit = defineEmits<{
  'update:modelValue': [value: ISORange]
}>()

const { t } = useI18n()

const isOpen = ref(false)

const calendarValue = computed({
  get: () => isoRangeToCalendarRange(props.modelValue),
  set: value => emit('update:modelValue', calendarRangeToISORange(value))
})

const labelText = computed(() => {
  const { from, to } = props.modelValue
  if (from && to) return `${from} → ${to}`
  if (from) return `≥ ${from}`
  if (to) return `≤ ${to}`
  return props.placeholder ?? t('shared.dateRangePicker.placeholder')
})

function clear() {
  emit('update:modelValue', { from: null, to: null })
  isOpen.value = false
}
</script>

<template>
  <UPopover v-model:open="isOpen">
    <UButton
      color="neutral"
      variant="outline"
      icon="i-lucide-calendar"
      trailing-icon="i-lucide-chevron-down"
    >
      {{ labelText }}
    </UButton>

    <template #content>
      <div class="p-3 flex flex-col gap-2">
        <UCalendar
          v-model="calendarValue"
          range
        />
        <div class="flex justify-end">
          <UButton
            size="xs"
            variant="ghost"
            color="neutral"
            icon="i-lucide-x"
            data-testid="date-range-picker-clear"
            @click="clear"
          >
            {{ t('shared.dateRangePicker.clear') }}
          </UButton>
        </div>
      </div>
    </template>
  </UPopover>
</template>
