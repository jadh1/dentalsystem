<script setup lang="ts">
const { t } = useI18n()
const { settings, loading, saving, fetch, update } = useCommunicationsSettings()

// Product scope: Dentisflow's supported patient-communication languages
// are English, French and Arabic — not the full set of locale files the
// backend's templates happen to carry (several exist for other
// locales, e.g. Verifactu alerts, but are not offered here as a clinic
// choice). Falls back to 'en' (the default language per the regional
// defaults decision), never silently rewriting an existing clinic's
// stored value — this is a display fallback only, `save()` is the only
// thing that writes.
const language = ref<'en' | 'fr' | 'ar'>('en')

const SUPPORTED = ['en', 'fr', 'ar'] as const

watch(settings, (s) => {
  if (s) language.value = (SUPPORTED.includes(s.language as typeof SUPPORTED[number]) ? s.language as typeof language.value : 'en')
})

onMounted(fetch)

const options = [
  { value: 'en', label: 'English' },
  { value: 'fr', label: 'Français' },
  { value: 'ar', label: 'العربية' }
]

async function save() {
  await update({ language: language.value })
}
</script>

<template>
  <UCard v-if="!loading">
    <div class="space-y-4">
      <div>
        <p class="font-medium">
          {{ t('notifications.communications.language.title') }}
        </p>
        <p class="text-xs text-[var(--ui-text-muted)] mt-1 max-w-xl">
          {{ t('notifications.communications.language.help') }}
        </p>
      </div>
      <UFormField :label="t('notifications.communications.language.label')">
        <USelect
          v-model="language"
          :items="options"
          class="w-full max-w-xs"
        />
      </UFormField>
    </div>
    <template #footer>
      <div class="flex justify-end">
        <UButton
          color="primary"
          :loading="saving"
          @click="save"
        >
          {{ t('notifications.communications.language.save') }}
        </UButton>
      </div>
    </template>
  </UCard>
</template>
