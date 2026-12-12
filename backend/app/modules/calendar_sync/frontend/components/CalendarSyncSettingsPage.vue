<script setup lang="ts">
import { useCalendarSync } from '../composables/useCalendarSync'
import { errorDetail } from '~~/app/utils/error'

const { t } = useI18n()
const toast = useToast()
const { settings, loading, disconnecting, fetchSettings, connectUrl, disconnect } = useCalendarSync()

const route = useRoute()

onMounted(async () => {
  await fetchSettings()
  // Toast the outcome of a just-completed OAuth callback redirect
  // (router.py's callback() always lands here with these query params).
  const status = route.query.calendar_sync_status as string | undefined
  const provider = route.query.provider as string | undefined
  if (status && provider) {
    if (status === 'connected') {
      toast.add({ title: t('calendar_sync.connected', { provider: t(`calendar_sync.providers.${provider}`) }), color: 'success' })
    } else {
      toast.add({ title: t('calendar_sync.connectError'), color: 'error' })
    }
  }
})

function statusColor(status: string | undefined) {
  if (status === 'connected') return 'success'
  if (status === 'error') return 'error'
  return 'neutral'
}

async function onDisconnect(provider: string) {
  try {
    await disconnect(provider)
    toast.add({ title: t('calendar_sync.disconnected'), color: 'success' })
  } catch (e) {
    toast.add({ title: t('calendar_sync.disconnectError'), description: errorDetail(e), color: 'error' })
  }
}
</script>

<template>
  <div class="space-y-6 max-w-2xl">
    <div>
      <h2 class="text-lg font-semibold">
        {{ t('calendar_sync.settings.title') }}
      </h2>
      <p class="text-sm text-gray-500">
        {{ t('calendar_sync.settings.description') }}
      </p>
    </div>

    <USkeleton
      v-if="loading"
      class="h-40 w-full"
    />

    <template v-else>
      <UCard
        v-for="provider in settings?.providers ?? []"
        :key="provider.provider"
      >
        <template #header>
          <div class="flex items-center justify-between">
            <span class="font-medium">{{ t(`calendar_sync.providers.${provider.provider}`) }}</span>
            <UBadge
              v-if="!provider.configured"
              color="neutral"
              variant="subtle"
            >
              {{ t('calendar_sync.notConfigured') }}
            </UBadge>
            <UBadge
              v-else-if="provider.connection"
              :color="statusColor(provider.connection.status)"
              variant="subtle"
            >
              {{ t(`calendar_sync.status.${provider.connection.status}`) }}
            </UBadge>
            <UBadge
              v-else
              color="neutral"
              variant="subtle"
            >
              {{ t('calendar_sync.notConnected') }}
            </UBadge>
          </div>
        </template>

        <div class="space-y-3">
          <p
            v-if="!provider.configured"
            class="text-sm text-gray-500"
          >
            {{ t('calendar_sync.notConfiguredHelp') }}
          </p>

          <template v-else>
            <p
              v-if="provider.connection?.status === 'error'"
              class="text-sm text-red-600"
            >
              {{ provider.connection.last_error || t('calendar_sync.unknownError') }}
            </p>
            <p
              v-if="provider.connection?.status === 'connected'"
              class="text-sm text-gray-500"
            >
              {{ t('calendar_sync.lastSynced', { date: provider.connection.last_synced_at ?? t('calendar_sync.never') }) }}
            </p>

            <div class="flex gap-2">
              <UButton
                v-if="!provider.connection || provider.connection.status === 'disconnected' || provider.connection.status === 'error'"
                :href="connectUrl(provider.provider)"
                icon="i-lucide-link"
              >
                {{ provider.connection?.status === 'error' ? t('calendar_sync.reconnect') : t('calendar_sync.connect') }}
              </UButton>
              <UButton
                v-if="provider.connection && provider.connection.status !== 'disconnected'"
                color="neutral"
                variant="outline"
                icon="i-lucide-unlink"
                :loading="disconnecting === provider.provider"
                @click="onDisconnect(provider.provider)"
              >
                {{ t('calendar_sync.disconnect') }}
              </UButton>
            </div>
          </template>
        </div>
      </UCard>
    </template>
  </div>
</template>
