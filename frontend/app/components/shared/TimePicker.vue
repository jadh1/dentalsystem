<script setup lang="ts">
/**
 * TimePicker — thin wrapper around Nuxt UI's UInputTime, replacing a
 * native `<input type="time">`. v-model stays the app's existing plain
 * `HH:mm` string (or null); `UInputTime` is already a self-contained
 * segmented field with no popover of its own.
 */
import { isoToTime, timeToISO } from '~/utils/dateAdapter'

interface Props {
  modelValue: string | null
}

defineProps<Props>()

const emit = defineEmits<{
  'update:modelValue': [value: string | null]
}>()
</script>

<template>
  <UInputTime
    :model-value="isoToTime(modelValue)"
    :range="false"
    @update:model-value="emit('update:modelValue', timeToISO($event))"
  />
</template>
