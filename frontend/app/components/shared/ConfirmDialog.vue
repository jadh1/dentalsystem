<script setup lang="ts">
/**
 * Generic confirmation modal, opened only via ``useConfirm()`` — never
 * imported/used directly. Mounted once, app-wide, by Nuxt UI's
 * ``useOverlay()`` (OverlayProvider, already part of ``<UApp>``): the
 * ``open``/``update:open``/``close``/``after:leave`` contract below is
 * exactly what the overlay system drives automatically, not a custom
 * protocol.
 *
 * Same height-safe shape as ModuleConfirmModal.vue (max-h-[85vh] +
 * flex-col body), generalized: title/message/labels/color are props
 * instead of a fixed variant enum, so any of the 16+ window.confirm()
 * call sites across the app can replace their native dialog with this
 * one.
 */
interface Props {
  open: boolean
  title: string
  message: string
  confirmLabel?: string
  cancelLabel?: string
  confirmColor?: 'primary' | 'error' | 'warning' | 'info' | 'success' | 'neutral'
  icon?: string
}

const props = withDefaults(defineProps<Props>(), {
  confirmLabel: undefined,
  cancelLabel: undefined,
  confirmColor: 'primary',
  icon: undefined
})

const emit = defineEmits<{
  'update:open': [value: boolean]
  'close': [value: boolean]
  'after:leave': []
}>()

const { t } = useI18n()

function onUpdateOpen(value: boolean) {
  emit('update:open', value)
  if (!value) emit('close', false)
}

function onCancel() {
  onUpdateOpen(false)
}

function onConfirm() {
  emit('close', true)
}
</script>

<template>
  <UModal
    :open="open"
    :ui="{ content: 'max-h-[85vh] flex flex-col sm:max-w-md' }"
    @update:open="onUpdateOpen"
    @after:leave="emit('after:leave')"
  >
    <template #content>
      <UCard :ui="{ root: 'flex flex-col min-h-0', body: 'overflow-y-auto min-h-0' }">
        <template #header>
          <div class="flex items-center gap-2">
            <UIcon
              v-if="icon"
              :name="icon"
              class="w-5 h-5 text-warning-accent"
            />
            <h3 class="font-semibold text-default">
              {{ title }}
            </h3>
          </div>
        </template>

        <p class="text-muted whitespace-pre-line">
          {{ message }}
        </p>

        <template #footer>
          <div class="flex justify-end gap-3">
            <UButton
              variant="outline"
              color="neutral"
              @click="onCancel"
            >
              {{ cancelLabel ?? t('common.cancel') }}
            </UButton>
            <UButton
              :color="confirmColor"
              @click="onConfirm"
            >
              {{ confirmLabel ?? t('common.confirm') }}
            </UButton>
          </div>
        </template>
      </UCard>
    </template>
  </UModal>
</template>
