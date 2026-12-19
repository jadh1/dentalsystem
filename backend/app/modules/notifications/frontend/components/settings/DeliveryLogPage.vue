<script setup lang="ts">
import type { EmailLog, EmailLogStatus, ManualReviewAction } from '../../composables/useEmailLogs'

/**
 * SUB-G — frontend for the existing, backend-complete delivery-log
 * endpoints (`/api/v1/notifications/logs`). Includes resolving a
 * `needs_manual_review` row (bug A2 closure) — the one action this
 * list needs beyond plain viewing.
 */

const { t } = useI18n()
const { logs, isLoading, isResolving, fetchLogs, resolveManualReview } = useEmailLogs()
const { formatDateTime } = useOrgDateTime()

const statusFilter = ref<EmailLogStatus | 'all'>('all')
const statusOptions: { value: EmailLogStatus | 'all', label: string }[] = [
  { value: 'all', label: t('notifications.logsPage.status.all') },
  { value: 'queued', label: t('notifications.logsPage.status.queued') },
  { value: 'sent', label: t('notifications.logsPage.status.sent') },
  { value: 'failed', label: t('notifications.logsPage.status.failed') },
  { value: 'delivery_failed', label: t('notifications.logsPage.status.delivery_failed') },
  { value: 'skipped', label: t('notifications.logsPage.status.skipped') },
  { value: 'delivered', label: t('notifications.logsPage.status.delivered') },
  { value: 'needs_manual_review', label: t('notifications.logsPage.status.needs_manual_review') }
]

const page = ref(1)
const pageSize = 25

async function load() {
  await fetchLogs({
    page: page.value,
    pageSize,
    status: statusFilter.value === 'all' ? undefined : statusFilter.value
  })
}
watch(statusFilter, () => {
  page.value = 1
  load()
})
watch(page, load)
onMounted(load)

function formatDate(iso: string | null): string {
  if (!iso) return '—'
  // SA-1: the organization's configured date_format/time_format, not the
  // UI language — see useOrgDateTime.ts.
  return formatDateTime(iso)
}

function statusColor(status: EmailLogStatus): 'success' | 'warning' | 'error' | 'neutral' {
  if (status === 'sent' || status === 'delivered' || status === 'read') return 'success'
  if (status === 'needs_manual_review') return 'warning'
  if (status === 'failed' || status === 'delivery_failed') return 'error'
  return 'neutral'
}

// ---- Manual review resolution ---------------------------------------
const showResolve = ref(false)
const resolveTarget = ref<EmailLog | null>(null)

function openResolve(log: EmailLog) {
  resolveTarget.value = log
  showResolve.value = true
}

async function confirmResolve(action: ManualReviewAction) {
  if (!resolveTarget.value) return
  const ok = await resolveManualReview(resolveTarget.value.id, action)
  if (ok) {
    showResolve.value = false
    await load()
  }
}
</script>

<template>
  <SectionCard
    icon="i-lucide-mail-search"
    :title="t('notifications.logsPage.title')"
  >
    <template #actions>
      <USelectMenu
        v-model="statusFilter"
        :items="statusOptions"
        value-key="value"
        label-key="label"
        class="w-48"
      />
    </template>

    <p class="text-caption text-subtle mb-4">
      {{ t('notifications.logsPage.description') }}
    </p>

    <div
      v-if="isLoading"
      class="space-y-3"
    >
      <USkeleton class="h-12 w-full" />
      <USkeleton class="h-12 w-full" />
      <USkeleton class="h-12 w-full" />
    </div>

    <div
      v-else-if="logs.length === 0"
      class="text-center py-8 text-muted"
    >
      {{ t('notifications.logsPage.empty') }}
    </div>

    <div
      v-else
      class="overflow-x-auto"
      tabindex="0"
      role="region"
      :aria-label="t('notifications.logsPage.title')"
    >
      <table class="w-full text-sm">
        <thead>
          <tr class="border-b border-default">
            <th class="text-start py-2 px-3 font-medium text-subtle">
              {{ t('notifications.logsPage.columns.sentAt') }}
            </th>
            <th class="text-start py-2 px-3 font-medium text-subtle">
              {{ t('notifications.logsPage.columns.to') }}
            </th>
            <th class="text-start py-2 px-3 font-medium text-subtle">
              {{ t('notifications.logsPage.columns.template') }}
            </th>
            <th class="text-start py-2 px-3 font-medium text-subtle">
              {{ t('notifications.logsPage.columns.status') }}
            </th>
            <th class="text-start py-2 px-3 font-medium text-subtle">
              {{ t('notifications.logsPage.columns.attempts') }}
            </th>
            <th class="w-10" />
          </tr>
        </thead>
        <tbody>
          <tr
            v-for="log in logs"
            :key="log.id"
            class="border-b border-subtle"
          >
            <td class="py-2 px-3 text-subtle whitespace-nowrap">
              {{ formatDate(log.sent_at || log.created_at) }}
            </td>
            <td class="py-2 px-3 text-default">
              {{ log.to_address }}
            </td>
            <td class="py-2 px-3 font-mono text-xs text-default">
              {{ log.template_key }}
            </td>
            <td class="py-2 px-3">
              <UBadge
                :color="statusColor(log.status)"
                variant="subtle"
                size="xs"
              >
                {{ t(`notifications.logsPage.status.${log.status}`) }}
              </UBadge>
              <p
                v-if="log.error_message"
                class="text-caption text-danger-accent mt-1 max-w-xs truncate"
                :title="log.error_message"
              >
                {{ log.error_message }}
              </p>
            </td>
            <td class="py-2 px-3 text-subtle">
              {{ log.attempts }}
            </td>
            <td class="py-2 px-3">
              <UButton
                v-if="log.status === 'needs_manual_review'"
                size="xs"
                variant="soft"
                color="warning"
                @click="openResolve(log)"
              >
                {{ t('notifications.logsPage.resolve') }}
              </UButton>
            </td>
          </tr>
        </tbody>
      </table>
    </div>

    <div class="flex justify-end gap-2 mt-4">
      <UButton
        size="sm"
        variant="ghost"
        icon="i-lucide-chevron-left"
        :disabled="page <= 1"
        @click="page--"
      >
        {{ t('common.previous') }}
      </UButton>
      <UButton
        size="sm"
        variant="ghost"
        trailing-icon="i-lucide-chevron-right"
        :disabled="logs.length < pageSize"
        @click="page++"
      >
        {{ t('common.next') }}
      </UButton>
    </div>

    <!-- Manual review resolution modal -->
    <UModal v-model:open="showResolve">
      <template #content>
        <UCard v-if="resolveTarget">
          <template #header>
            <h3 class="font-semibold text-default">
              {{ t('notifications.logsPage.resolveTitle') }}
            </h3>
          </template>
          <p class="text-body text-muted mb-4">
            {{ t('notifications.logsPage.resolveHint', { address: resolveTarget.to_address }) }}
          </p>
          <div class="flex flex-col gap-2">
            <UButton
              color="success"
              :loading="isResolving"
              @click="confirmResolve('confirmed_sent')"
            >
              {{ t('notifications.logsPage.confirmedSent') }}
            </UButton>
            <UButton
              color="warning"
              :loading="isResolving"
              @click="confirmResolve('confirmed_not_sent_requeued')"
            >
              {{ t('notifications.logsPage.confirmedNotSent') }}
            </UButton>
            <UButton
              variant="ghost"
              :disabled="isResolving"
              @click="showResolve = false"
            >
              {{ t('common.cancel') }}
            </UButton>
          </div>
        </UCard>
      </template>
    </UModal>
  </SectionCard>
</template>
