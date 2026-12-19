<script setup lang="ts">
import {
  resolveChannelName,
  resolveCountLabel,
  resolveReasonDetail,
  type IntegrationHealthState,
  type IntegrationHealthStatus
} from '~/composables/useIntegrationHealth'
import type { SemanticRole } from '~/config/severity'

/**
 * B24 — one page across every integration channel (email, WhatsApp,
 * SMS, telephony, calendar sync, AI copilot), not email alone. Each
 * card reads straight off GET /api/v1/integrations/health; a channel
 * whose owning module isn't installed simply never appears, same as
 * the GDPR erasure-coverage list this mirrors on the backend.
 *
 * GitHub #112 (DF-111): the channel title, status description and
 * count-badge labels used to render whatever English/raw-key prose the
 * backend built, regardless of UI language — the state badge was the
 * only thing already translated. All three now resolve through
 * reason_code/channel/count-key translation with a graceful fallback
 * to the backend's own string for anything this frontend build doesn't
 * recognize (see useIntegrationHealth.ts's resolver docs).
 */

const { t, te } = useI18n()
const { statuses, isLoading, hasLoaded, isStale, fetchHealth } = useIntegrationHealth()
const { formatDateTime } = useOrgDateTime()

onMounted(fetchHealth)

const channelIcons: Record<string, string> = {
  email: 'i-lucide-mail',
  whatsapp: 'i-lucide-message-circle',
  sms: 'i-lucide-message-square',
  telephony: 'i-lucide-phone',
  calendar: 'i-lucide-calendar',
  copilot: 'i-lucide-bot'
}

function stateRole(state: IntegrationHealthState): SemanticRole {
  if (state === 'ok') return 'success'
  if (state === 'degraded') return 'warning'
  if (state === 'error') return 'danger'
  return 'neutral'
}

function formatDate(iso: string | null): string {
  if (!iso) return t('settings.integrationHealth.never')
  // SA-1: the organization's configured date_format/time_format, not the
  // UI language (see useOrgDateTime.ts) — this used to format the date
  // half via the old toLocaleDateString(locale.value) pattern while
  // already using this same composable for the time half.
  return formatDateTime(iso)
}

function countEntries(row: IntegrationHealthStatus): [string, number][] {
  if (!row.counts) return []
  return Object.entries(row.counts).filter(([, n]) => n > 0)
}

function channelName(row: IntegrationHealthStatus): string {
  return resolveChannelName(row, t, te)
}

function reasonDetail(row: IntegrationHealthStatus): string {
  return resolveReasonDetail(row, t, te)
}

function countLabel(key: string): string {
  return resolveCountLabel(key, t, te)
}
</script>

<template>
  <SectionCard
    icon="i-lucide-activity"
    :title="t('settings.integrationHealth.title')"
  >
    <template #actions>
      <UButton
        icon="i-lucide-refresh-cw"
        size="sm"
        variant="ghost"
        :loading="isLoading"
        @click="fetchHealth"
      >
        {{ t('common.refresh') }}
      </UButton>
    </template>

    <p class="text-caption text-subtle mb-4">
      {{ t('settings.integrationHealth.description') }}
    </p>

    <div
      v-if="isLoading && statuses.length === 0"
      class="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 gap-3"
    >
      <USkeleton
        v-for="i in 3"
        :key="i"
        class="h-32 w-full"
      />
    </div>

    <div
      v-else-if="isStale && statuses.length === 0"
      class="text-center py-8 text-muted"
    >
      {{ t('settings.integrationHealth.loadFailed') }}
    </div>

    <div
      v-else-if="hasLoaded && statuses.length === 0"
      class="text-center py-8 text-muted"
    >
      {{ t('settings.integrationHealth.empty') }}
    </div>

    <div v-else-if="statuses.length > 0">
      <UAlert
        v-if="isStale"
        color="warning"
        variant="subtle"
        icon="i-lucide-alert-triangle"
        :title="t('settings.integrationHealth.stale')"
        class="mb-3"
      />
      <div class="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 gap-3">
        <div
          v-for="row in statuses"
          :key="row.channel"
          class="rounded-token-md border border-default p-4 flex flex-col gap-2"
        >
          <div class="flex items-center justify-between gap-2">
            <div class="flex items-center gap-2 min-w-0">
              <UIcon
                :name="channelIcons[row.channel] || 'i-lucide-plug'"
                class="w-4 h-4 shrink-0 text-subtle"
              />
              <span class="font-medium text-default truncate">{{ channelName(row) }}</span>
            </div>
            <StatusBadge
              :role="stateRole(row.state)"
              :label="t(`settings.integrationHealth.state.${row.state}`)"
              dot
            />
          </div>

          <p class="text-caption text-subtle">
            {{ reasonDetail(row) }}
          </p>

          <div
            v-if="countEntries(row).length > 0"
            class="flex flex-wrap gap-1 mt-1"
          >
            <UBadge
              v-for="[key, n] in countEntries(row)"
              :key="key"
              color="neutral"
              variant="subtle"
              size="xs"
            >
              {{ countLabel(key) }}: {{ n }}
            </UBadge>
          </div>

          <p class="text-caption text-subtle mt-auto pt-1">
            {{ t('settings.integrationHealth.lastActivity') }}: {{ formatDate(row.last_activity_at) }}
          </p>
        </div>
      </div>
    </div>
  </SectionCard>
</template>
