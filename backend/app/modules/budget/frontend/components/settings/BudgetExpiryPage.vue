<script setup lang="ts">
const { t } = useI18n()
const { settings, loading, saving, fetch, update } = useBudgetSettings()

const validityDays = ref(30)
const autoCloseDays = ref(30)

watch(
  settings,
  (s) => {
    if (s) {
      validityDays.value = s.budget_expiry_days
      autoCloseDays.value = s.plan_auto_close_days_after_expiry
    }
  }
)

onMounted(fetch)

async function save() {
  await update({
    budget_expiry_days: validityDays.value,
    plan_auto_close_days_after_expiry: autoCloseDays.value
  })
}
</script>

<template>
  <USkeleton
    v-if="loading"
    class="h-48 w-full"
  />
  <UCard v-else>
    <div class="space-y-4">
      <UFormField
        :label="t('budget.settings.expiry.validityDays')"
        :hint="t('budget.settings.expiry.validityHelp')"
      >
        <UInput
          v-model.number="validityDays"
          type="number"
          :min="7"
          :max="180"
          class="w-full"
        >
          <template #trailing>
            <span class="text-sm text-muted">{{ t('budget.settings.expiry.days') }}</span>
          </template>
        </UInput>
      </UFormField>
      <UFormField
        :label="t('budget.settings.expiry.autoCloseDays')"
        :hint="t('budget.settings.expiry.autoCloseHelp')"
      >
        <UInput
          v-model.number="autoCloseDays"
          type="number"
          :min="7"
          :max="180"
          class="w-full"
        >
          <template #trailing>
            <span class="text-sm text-muted">{{ t('budget.settings.expiry.days') }}</span>
          </template>
        </UInput>
      </UFormField>
    </div>
    <template #footer>
      <div class="flex justify-end">
        <UButton
          color="primary"
          :loading="saving"
          @click="save"
        >
          {{ t('budget.settings.expiry.save') }}
        </UButton>
      </div>
    </template>
  </UCard>
</template>
