<script setup lang="ts">
import type { AgentApproval, ApprovalStatus } from '~/composables/useAgentApprovals'

/**
 * B12 — frontend for the existing backend-complete agent approval queue
 * (`agents.supervise`). No agent runs in `SUPERVISED` mode today, so this
 * page is expected to show empty until that's separately decided and
 * wired — building the review UI doesn't by itself create callers.
 */

const { t, locale } = useI18n()
const { approvals, isLoading, fetchApprovals, approve, reject } = useAgentApprovals()
const { timezone } = useAuth()
const { formatTime } = useOrgDateTime()

const statusFilter = ref<ApprovalStatus>('pending')
const statusOptions: { value: ApprovalStatus, label: string }[] = [
  { value: 'pending', label: t('settings.agentApprovals.status.pending') },
  { value: 'approved', label: t('settings.agentApprovals.status.approved') },
  { value: 'rejected', label: t('settings.agentApprovals.status.rejected') },
  { value: 'executed', label: t('settings.agentApprovals.status.executed') },
  { value: 'failed', label: t('settings.agentApprovals.status.failed') }
]

async function load() {
  await fetchApprovals(statusFilter.value)
}

watch(statusFilter, load)
onMounted(load)

function formatDate(iso: string): string {
  const dateLabel = new Date(iso).toLocaleDateString(locale.value, { dateStyle: 'medium', timeZone: timezone.value })
  return `${dateLabel} ${formatTime(iso)}`
}

function statusColor(status: ApprovalStatus): 'warning' | 'success' | 'neutral' | 'error' {
  if (status === 'pending') return 'warning'
  if (status === 'executed' || status === 'approved') return 'success'
  if (status === 'rejected') return 'neutral'
  return 'error'
}

// ---- Decision modal (approve or reject, both take an optional note) ------

const showDecision = ref(false)
const decisionKind = ref<'approve' | 'reject'>('approve')
const decisionTarget = ref<AgentApproval | null>(null)
const decisionNotes = ref('')
const isDeciding = ref(false)

function openDecision(item: AgentApproval, kind: 'approve' | 'reject') {
  decisionTarget.value = item
  decisionKind.value = kind
  decisionNotes.value = ''
  showDecision.value = true
}

async function confirmDecision() {
  if (!decisionTarget.value) return
  isDeciding.value = true
  const action = decisionKind.value === 'approve' ? approve : reject
  const ok = await action(decisionTarget.value.id, decisionNotes.value.trim() || undefined)
  isDeciding.value = false
  if (ok) {
    showDecision.value = false
    await load()
  }
}
</script>

<template>
  <SectionCard
    icon="i-lucide-shield-check"
    :title="t('settings.agentApprovals.title')"
  >
    <template #actions>
      <USelectMenu
        v-model="statusFilter"
        :items="statusOptions"
        value-key="value"
        label-key="label"
        class="w-40"
      />
    </template>

    <p class="text-caption text-subtle mb-4">
      {{ t('settings.agentApprovals.description') }}
    </p>

    <div
      v-if="isLoading"
      class="space-y-3"
    >
      <USkeleton class="h-16 w-full" />
      <USkeleton class="h-16 w-full" />
    </div>

    <div
      v-else-if="approvals.length === 0"
      class="text-center py-8 text-muted"
    >
      {{ t('settings.agentApprovals.empty') }}
    </div>

    <div
      v-else
      class="divide-y divide-[var(--color-border-subtle)]"
    >
      <div
        v-for="item in approvals"
        :key="item.id"
        class="py-3 space-y-2"
      >
        <div class="flex items-center justify-between gap-3 flex-wrap">
          <div class="flex items-center gap-2 min-w-0">
            <span class="font-mono text-sm font-medium text-default truncate">{{ item.tool_name }}</span>
            <UBadge
              :color="statusColor(item.status)"
              variant="subtle"
              size="sm"
            >
              {{ t(`settings.agentApprovals.status.${item.status}`) }}
            </UBadge>
          </div>
          <span class="text-caption text-subtle shrink-0">{{ formatDate(item.created_at) }}</span>
        </div>

        <p
          v-if="item.reason"
          class="text-body text-muted"
        >
          {{ item.reason }}
        </p>

        <pre class="text-xs font-mono bg-surface-muted rounded p-2 overflow-x-auto">{{ JSON.stringify(item.arguments, null, 2) }}</pre>

        <p
          v-if="item.review_notes"
          class="text-caption text-subtle"
        >
          {{ t('settings.agentApprovals.reviewNotes') }}: {{ item.review_notes }}
        </p>
        <p
          v-if="item.error"
          class="text-caption text-danger-accent"
        >
          {{ item.error }}
        </p>

        <div
          v-if="item.status === 'pending'"
          class="flex justify-end gap-2 pt-1"
        >
          <UButton
            size="sm"
            variant="soft"
            color="neutral"
            icon="i-lucide-x"
            @click="openDecision(item, 'reject')"
          >
            {{ t('settings.agentApprovals.reject') }}
          </UButton>
          <UButton
            size="sm"
            color="success"
            icon="i-lucide-check"
            @click="openDecision(item, 'approve')"
          >
            {{ t('settings.agentApprovals.approve') }}
          </UButton>
        </div>
      </div>
    </div>

    <!-- Decision modal -->
    <UModal v-model:open="showDecision">
      <template #content>
        <UCard v-if="decisionTarget">
          <template #header>
            <h3 class="font-semibold text-default">
              {{ decisionKind === 'approve' ? t('settings.agentApprovals.approve') : t('settings.agentApprovals.reject') }}
            </h3>
          </template>
          <p class="text-body text-muted mb-4">
            <span class="font-mono">{{ decisionTarget.tool_name }}</span>
          </p>
          <UFormField :label="t('settings.agentApprovals.notesOptional')">
            <UTextarea
              v-model="decisionNotes"
              class="w-full"
              :rows="3"
              :disabled="isDeciding"
            />
          </UFormField>
          <div class="flex justify-end gap-2 pt-4">
            <UButton
              variant="ghost"
              :disabled="isDeciding"
              @click="showDecision = false"
            >
              {{ t('common.cancel') }}
            </UButton>
            <UButton
              :color="decisionKind === 'approve' ? 'success' : 'neutral'"
              :loading="isDeciding"
              @click="confirmDecision"
            >
              {{ decisionKind === 'approve' ? t('settings.agentApprovals.approve') : t('settings.agentApprovals.reject') }}
            </UButton>
          </div>
        </UCard>
      </template>
    </UModal>
  </SectionCard>
</template>
