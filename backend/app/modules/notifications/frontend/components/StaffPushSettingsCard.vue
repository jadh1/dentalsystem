<script setup lang="ts">
/**
 * Personal (per-staff-member) browser-notification toggle (GitHub #59/
 * staff-push-infra). Deliberately not admin-gated — every role can
 * manage their OWN browser subscription, same posture as the backend
 * self-service endpoints it wraps (`useStaffPush`).
 */
const { t } = useI18n()
const toast = useToast()
const { isSupported, isSubscribed, isLoading, state, enable, disable } = useStaffPush()

const stateMessageKey: Record<string, string> = {
  'unsupported': 'notifications.staffPush.state.unsupported',
  'permission-denied': 'notifications.staffPush.state.permissionDenied',
  'permission-not-requested': 'notifications.staffPush.state.permissionNotRequested',
  'disabled': 'notifications.staffPush.state.disabled',
  'enabled': 'notifications.staffPush.state.enabled',
  'unavailable': 'notifications.staffPush.state.unavailable'
}

const stateMessage = computed(() => t(stateMessageKey[state.value] ?? stateMessageKey.disabled!))
const canToggleOn = computed(() => isSupported.value && state.value !== 'permission-denied' && state.value !== 'unavailable')

async function handleToggle() {
  if (isSubscribed.value) {
    await disable()
    return
  }
  const ok = await enable()
  if (!ok) {
    toast.add({ title: t('notifications.staffPush.enableFailed'), color: 'error' })
  }
}

const isTesting = ref(false)
async function sendTestNotification() {
  isTesting.value = true
  try {
    const api = useApi()
    await api.post('/api/v1/notifications/push/test')
    toast.add({ title: t('notifications.staffPush.testSent'), color: 'success' })
  } catch {
    toast.add({ title: t('notifications.staffPush.testFailed'), color: 'error' })
  } finally {
    isTesting.value = false
  }
}
</script>

<template>
  <UCard>
    <template #header>
      <div class="flex items-center gap-2">
        <UIcon
          name="i-lucide-bell-ring"
          class="w-5 h-5 text-primary-accent"
        />
        <h2 class="text-h3 text-default">
          {{ t('notifications.staffPush.cardTitle') }}
        </h2>
      </div>
    </template>

    <div class="space-y-3">
      <p class="text-muted">
        {{ t('notifications.staffPush.cardDescription') }}
      </p>
      <p class="text-caption text-subtle">
        {{ stateMessage }}
      </p>

      <div class="flex items-center gap-2">
        <UButton
          v-if="canToggleOn"
          :loading="isLoading"
          :color="isSubscribed ? 'neutral' : 'primary'"
          :variant="isSubscribed ? 'outline' : 'solid'"
          @click="handleToggle"
        >
          {{ isSubscribed ? t('notifications.staffPush.disable') : t('notifications.staffPush.enable') }}
        </UButton>
        <UButton
          v-if="isSubscribed"
          variant="ghost"
          color="neutral"
          :loading="isTesting"
          @click="sendTestNotification"
        >
          {{ t('notifications.staffPush.testNotification') }}
        </UButton>
      </div>
    </div>
  </UCard>
</template>
