<script setup lang="ts">
/**
 * DatePicker — single-date field on Nuxt UI's UCalendar, replacing a
 * native `<input type="date">`. v-model stays a plain `YYYY-MM-DD`
 * string (or null); `~/utils/dateAdapter` is the only place that touches
 * `@internationalized/date`.
 */
import { calendarDateToISO, clinicTodayCalendarDate, isoToCalendarDate } from '~/utils/dateAdapter'

interface Props {
  modelValue: string | null
  placeholder?: string
  disabled?: boolean
  /** ISO `YYYY-MM-DD` — dates after this are disabled in the calendar. */
  maxDate?: string | null
  /** ISO `YYYY-MM-DD` — dates before this are disabled in the calendar. */
  minDate?: string | null
}

const props = withDefaults(defineProps<Props>(), {
  placeholder: undefined,
  disabled: false,
  maxDate: null,
  minDate: null
})

const emit = defineEmits<{
  'update:modelValue': [value: string | null]
}>()

const { t } = useI18n()
const { currentClinic } = useClinic()

const isOpen = ref(false)

const calendarValue = computed({
  get: () => isoToCalendarDate(props.modelValue),
  set: (value) => {
    emit('update:modelValue', calendarDateToISO(value ?? null))
    isOpen.value = false
  }
})

const labelText = computed(() => props.modelValue ?? props.placeholder ?? t('shared.datePicker.placeholder'))

const maxCalendarValue = computed(() => isoToCalendarDate(props.maxDate))
const minCalendarValue = computed(() => isoToCalendarDate(props.minDate))

function selectToday() {
  emit('update:modelValue', calendarDateToISO(clinicTodayCalendarDate(currentClinic.value?.timezone)))
  isOpen.value = false
}

function clear() {
  emit('update:modelValue', null)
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
      :disabled="disabled"
      :aria-label="labelText"
      block
      class="w-full justify-start"
    >
      {{ labelText }}
    </UButton>

    <template #content>
      <div class="p-3 flex flex-col gap-2">
        <UCalendar
          v-model="calendarValue"
          :max-value="maxCalendarValue"
          :min-value="minCalendarValue"
        />
        <div class="flex items-center justify-between gap-2">
          <UButton
            size="xs"
            variant="ghost"
            color="neutral"
            icon="i-lucide-x"
            data-testid="date-picker-clear"
            @click="clear"
          >
            {{ t('shared.datePicker.clear') }}
          </UButton>
          <UButton
            size="xs"
            variant="soft"
            icon="i-lucide-calendar-check"
            data-testid="date-picker-today"
            @click="selectToday"
          >
            {{ t('shared.datePicker.today') }}
          </UButton>
        </div>
      </div>
    </template>
  </UPopover>
</template>
