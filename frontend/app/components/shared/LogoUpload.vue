<script setup lang="ts">
/**
 * LogoUpload — square thumbnail + choose/remove, v-model is a base64
 * data URL (or ''). Same convert-on-select pattern as the documents
 * module's letterhead logo field; no bytes ever touch disk/S3.
 */
interface Props {
  modelValue: string | null | undefined
  disabled?: boolean
}

const props = withDefaults(defineProps<Props>(), { disabled: false })
const emit = defineEmits<{ 'update:modelValue': [value: string] }>()

const { t } = useI18n()
const fileInput = ref<HTMLInputElement | null>(null)

function onChange(event: Event): void {
  const input = event.target as HTMLInputElement
  const file = input.files?.[0]
  if (!file) return
  const reader = new FileReader()
  reader.onload = () => {
    emit('update:modelValue', String(reader.result ?? ''))
  }
  reader.readAsDataURL(file)
  input.value = ''
}

function clear(): void {
  emit('update:modelValue', '')
}
</script>

<template>
  <div class="flex items-center gap-3">
    <div
      v-if="props.modelValue"
      class="h-14 w-14 rounded-lg border border-default overflow-hidden bg-surface-muted/50 flex items-center justify-center shrink-0"
    >
      <img
        :src="props.modelValue"
        alt=""
        class="max-h-full max-w-full object-contain"
      >
    </div>
    <UButton
      variant="outline"
      color="neutral"
      icon="i-lucide-upload"
      :disabled="props.disabled"
      @click="fileInput?.click()"
    >
      {{ t('shared.logoUpload.choose') }}
    </UButton>
    <UButton
      v-if="props.modelValue"
      variant="ghost"
      color="error"
      icon="i-lucide-x"
      :disabled="props.disabled"
      @click="clear"
    >
      {{ t('common.remove') }}
    </UButton>
    <input
      ref="fileInput"
      type="file"
      accept="image/*"
      class="hidden"
      @change="onChange"
    >
  </div>
</template>
