<script setup lang="ts">
/**
 * Doctor-facing WhatsApp connection experience (Phase 7, "fully managed
 * WhatsApp" mandate). Calls only the clinic-safe `/connection` contract
 * (plus `/onboard`, `/onboard/disconnect`, `/assisted-onboarding-request`,
 * none of which return a raw provider identifier or credential) — never
 * `/settings` or `/readiness`, which stay reserved for admin/diagnostic
 * use. Template selection, language handling, provisioning, approval,
 * sync and activation are fully automatic (Phases 4/5) and have no UI
 * here by design; notification-type preferences are owned by
 * notifications' own settings page (linked, not duplicated).
 */
import { useKapsoConnection } from '../composables/useKapsoConnection'
import { useKapso } from '../composables/useKapso'
import { errorDetail } from '~~/app/utils/error'

const { t, d } = useI18n()
const toast = useToast()
const {
  connection, loading, connecting, disconnecting, requestingAssisted,
  fetchConnection, connect, disconnect, requestAssistedOnboarding, shouldPoll
} = useKapsoConnection()

// Self-managed (bring-your-own-Kapso-account) credential form. Removed
// from this page in Phase 7's rewrite with no replacement surface — see
// the module CLAUDE.md's "Deliberately not built" note. Restored here
// against the same, untouched `/settings` endpoint (never `/connection`,
// which has no credential_mode field at all — this form is deliberately
// independent of the doctor-facing status above it, since a clinic that
// is already self-managed-and-connected needs to be able to rotate its
// key regardless of what `/connection` currently reports).
const kapso = useKapso()
const showSelfManagedForm = ref(false)
const selfManagedSaving = ref(false)
const selfManagedForm = reactive({
  api_key: '',
  webhook_secret: '',
  phone_number_id: '',
  business_account_id: '',
  display_phone_number: '',
  is_active: true
})

async function openSelfManagedForm() {
  showSelfManagedForm.value = true
  if (!kapso.settings.value) await kapso.fetchSettings()
  const s = kapso.settings.value
  selfManagedForm.display_phone_number = s?.display_phone_number ?? ''
  selfManagedForm.is_active = s?.is_active ?? true
  // phone_number_id/business_account_id/api_key/webhook_secret are
  // write-only (the backend never returns their stored value) — left
  // blank means "unchanged" on save.
  selfManagedForm.api_key = ''
  selfManagedForm.webhook_secret = ''
  selfManagedForm.phone_number_id = ''
  selfManagedForm.business_account_id = ''
}

async function saveSelfManaged() {
  selfManagedSaving.value = true
  try {
    await kapso.saveSettings({
      api_key: selfManagedForm.api_key || undefined,
      webhook_secret: selfManagedForm.webhook_secret || undefined,
      phone_number_id: selfManagedForm.phone_number_id || undefined,
      business_account_id: selfManagedForm.business_account_id || undefined,
      display_phone_number: selfManagedForm.display_phone_number || undefined,
      is_active: selfManagedForm.is_active
    })
    selfManagedForm.api_key = ''
    selfManagedForm.webhook_secret = ''
    toast.add({ title: t('whatsapp_kapso.selfManaged.saved'), color: 'success' })
  } catch (e) {
    toast.add({ title: t('whatsapp_kapso.connectError'), description: errorDetail(e), color: 'error' })
  } finally {
    selfManagedSaving.value = false
  }
}

const showConnectModal = ref(false)
const showDisconnectConfirm = ref(false)
const assistedRequested = ref(false)

const isConnectedShell = computed(() => [
  'connected_preparing', 'operational', 'limited', 'temporarily_unavailable'
].includes(connection.value?.status ?? ''))

const statusColor = computed(() => {
  switch (connection.value?.status) {
    case 'operational': return 'success'
    case 'limited':
    case 'temporarily_unavailable':
    case 'action_required': return 'warning'
    default: return 'neutral'
  }
})

const quotaRemainingText = computed(() => {
  const q = connection.value?.quota
  if (!q?.available || q.remaining == null || q.allowance == null) return null
  return t('whatsapp_kapso.quota.remaining', { remaining: q.remaining, allowance: q.allowance })
})

const quotaResetText = computed(() => {
  const resetAt = connection.value?.quota.reset_at
  if (!resetAt) return null
  return t('whatsapp_kapso.quota.resets', { date: d(new Date(resetAt), 'short') })
})

let pollTimer: ReturnType<typeof setInterval> | undefined
function startPolling() {
  stopPolling()
  pollTimer = setInterval(async () => {
    if (!shouldPoll(connection.value?.status)) {
      stopPolling()
      return
    }
    await fetchConnection()
  }, 5000)
}
function stopPolling() {
  if (pollTimer) clearInterval(pollTimer)
  pollTimer = undefined
}
onUnmounted(stopPolling)

onMounted(async () => {
  await fetchConnection()
  if (shouldPoll(connection.value?.status)) startPolling()
})

async function onChoose(connectionType: 'dedicated' | 'coexistence') {
  showConnectModal.value = false
  try {
    const setupUrl = await connect(connectionType)
    window.open(setupUrl, '_blank', 'noopener')
    await fetchConnection()
    if (shouldPoll(connection.value?.status)) startPolling()
  } catch (e) {
    toast.add({ title: t('whatsapp_kapso.connectError'), description: errorDetail(e), color: 'error' })
  }
}

async function onDisconnect() {
  showDisconnectConfirm.value = false
  try {
    await disconnect()
    stopPolling()
    toast.add({ title: t('whatsapp_kapso.disconnected'), color: 'success' })
  } catch (e) {
    toast.add({ title: t('whatsapp_kapso.disconnectError'), description: errorDetail(e), color: 'error' })
  }
}

async function onRequestAssisted() {
  try {
    await requestAssistedOnboarding()
    assistedRequested.value = true
  } catch (e) {
    toast.add({ title: t('whatsapp_kapso.connectError'), description: errorDetail(e), color: 'error' })
  }
}
</script>

<template>
  <div class="space-y-6 max-w-2xl">
    <div>
      <h2 class="text-lg font-semibold text-default">
        {{ t('whatsapp_kapso.settings.title') }}
      </h2>
      <p class="text-sm text-muted">
        {{ t('whatsapp_kapso.settings.description') }}
      </p>
    </div>

    <USkeleton
      v-if="loading && !connection"
      class="h-40 w-full"
    />

    <template v-else-if="connection">
      <!-- Not connected / disconnected -->
      <UCard v-if="connection.status === 'not_connected' || connection.status === 'disconnected'">
        <div class="space-y-4">
          <p class="text-sm text-muted">
            {{ t(`whatsapp_kapso.statusHelp.${connection.status}`) }}
          </p>
          <UButton
            icon="i-lucide-message-circle"
            :loading="connecting"
            :disabled="!connection.central_onboarding_available"
            @click="showConnectModal = true"
          >
            {{ connection.status === 'disconnected' ? t('whatsapp_kapso.reconnect') : t('whatsapp_kapso.connect') }}
          </UButton>

          <div class="pt-2 border-t border-default">
            <p class="text-sm font-medium text-default">
              {{ t('whatsapp_kapso.existingProvider.title') }}
            </p>
            <p class="text-caption text-subtle mt-1">
              {{ t('whatsapp_kapso.existingProvider.description') }}
            </p>
            <p
              v-if="assistedRequested"
              class="text-caption text-success mt-2"
            >
              {{ t('whatsapp_kapso.existingProvider.requested') }}
            </p>
            <UButton
              v-else
              variant="outline"
              color="neutral"
              size="sm"
              class="mt-2"
              :loading="requestingAssisted"
              @click="onRequestAssisted"
            >
              {{ t('whatsapp_kapso.existingProvider.request') }}
            </UButton>
          </div>
        </div>
      </UCard>

      <!-- Authorization pending / recoverable processing issue / expired -->
      <UCard v-else-if="!isConnectedShell">
        <div class="flex items-start gap-3">
          <UIcon
            v-if="connection.status === 'awaiting_authorization' || connection.status === 'processing_issue'"
            name="i-lucide-loader-circle"
            class="w-5 h-5 text-primary-accent animate-spin mt-0.5 flex-shrink-0"
          />
          <UIcon
            v-else
            name="i-lucide-triangle-alert"
            class="w-5 h-5 text-warning-accent mt-0.5 flex-shrink-0"
          />
          <div class="space-y-3 flex-1">
            <div>
              <p class="font-medium text-default">
                {{ t(`whatsapp_kapso.status.${connection.status}`) }}
              </p>
              <p class="text-sm text-muted">
                {{ t(`whatsapp_kapso.statusHelp.${connection.status}`) }}
              </p>
            </div>
            <UButton
              v-if="connection.status === 'action_required'"
              icon="i-lucide-refresh-cw"
              :loading="connecting"
              @click="showConnectModal = true"
            >
              {{ t('whatsapp_kapso.reconnect') }}
            </UButton>
          </div>
        </div>
      </UCard>

      <!-- Connected (preparing / operational / limited / temporarily unavailable) -->
      <template v-else>
        <UCard>
          <template #header>
            <div class="flex items-center justify-between">
              <span class="font-medium text-default">{{ t('whatsapp_kapso.settings.title') }}</span>
              <UBadge
                :color="statusColor"
                variant="subtle"
              >
                {{ t(`whatsapp_kapso.status.${connection.status}`) }}
              </UBadge>
            </div>
          </template>

          <div class="space-y-4">
            <p class="text-sm text-muted">
              {{ t(`whatsapp_kapso.statusHelp.${connection.status}`) }}
            </p>

            <div class="grid grid-cols-1 sm:grid-cols-2 gap-4 text-sm">
              <div v-if="connection.business_name">
                <span class="text-muted">{{ t('whatsapp_kapso.businessLabel') }}:</span>
                <span class="ms-2 text-default">{{ connection.business_name }}</span>
              </div>
              <div v-if="connection.display_phone_number">
                <span class="text-muted">{{ t('whatsapp_kapso.phoneLabel') }}:</span>
                <span class="ms-2 text-default">{{ connection.display_phone_number }}</span>
              </div>
            </div>

            <UButton
              v-if="connection.can_disconnect"
              variant="outline"
              color="error"
              size="sm"
              icon="i-lucide-unplug"
              :loading="disconnecting"
              @click="showDisconnectConfirm = true"
            >
              {{ t('whatsapp_kapso.disconnect') }}
            </UButton>
          </div>
        </UCard>

        <!-- Notification preferences — links to the existing, authoritative
             clinic settings page rather than duplicating it here. -->
        <UCard>
          <template #header>
            <span class="font-medium text-default">{{ t('whatsapp_kapso.notifications.title') }}</span>
          </template>
          <div class="flex items-center justify-between gap-4">
            <p class="text-sm text-muted">
              {{ t('whatsapp_kapso.notifications.description') }}
            </p>
            <UButton
              variant="outline"
              size="sm"
              icon="i-lucide-bell"
              to="/settings/communications/notifications"
            >
              {{ t('whatsapp_kapso.notifications.manage') }}
            </UButton>
          </div>
        </UCard>

        <!-- Message allowance — the dedicated worktree's organization
             quota contract; never fabricated when unavailable. -->
        <UCard>
          <template #header>
            <span class="font-medium text-default">{{ t('whatsapp_kapso.quota.title') }}</span>
          </template>
          <p
            v-if="!connection.quota.available"
            class="text-sm text-muted"
          >
            {{ t('whatsapp_kapso.quota.unavailable') }}
          </p>
          <div
            v-else
            class="text-sm text-default space-y-1"
          >
            <p v-if="quotaRemainingText">
              {{ quotaRemainingText }}
            </p>
            <p
              v-if="quotaResetText"
              class="text-caption text-subtle"
            >
              {{ quotaResetText }}
            </p>
          </div>
        </UCard>
      </template>
    </template>

    <!-- Self-managed (bring-your-own-Kapso-account) credential form.
         Independent of the doctor-facing status above — a self-managed
         clinic that is already connected still needs to rotate its key,
         and a clinic with no centralized account yet can configure its
         own instead of using "Connect". -->
    <UCard v-if="connection">
      <template #header>
        <span class="font-medium text-default">{{ t('whatsapp_kapso.selfManaged.title') }}</span>
      </template>

      <div
        v-if="!showSelfManagedForm"
        class="space-y-2"
      >
        <p class="text-sm text-muted">
          {{ t('whatsapp_kapso.selfManaged.description') }}
        </p>
        <UButton
          variant="outline"
          color="neutral"
          size="sm"
          @click="openSelfManagedForm"
        >
          {{ t('whatsapp_kapso.selfManaged.configure') }}
        </UButton>
      </div>

      <div
        v-else
        class="space-y-4"
      >
        <UFormField :label="t('whatsapp_kapso.selfManaged.apiKey')">
          <UInput
            v-model="selfManagedForm.api_key"
            type="password"
            class="w-full"
            autocomplete="new-password"
            :placeholder="kapso.settings.value?.has_api_key ? '••••••••' : ''"
          />
        </UFormField>
        <UFormField :label="t('whatsapp_kapso.selfManaged.webhookSecret')">
          <UInput
            v-model="selfManagedForm.webhook_secret"
            type="password"
            class="w-full"
            autocomplete="new-password"
            :placeholder="kapso.settings.value?.has_webhook_secret ? '••••••••' : ''"
          />
        </UFormField>
        <UFormField :label="t('whatsapp_kapso.selfManaged.phoneNumberId')">
          <UInput
            v-model="selfManagedForm.phone_number_id"
            class="w-full"
            :placeholder="kapso.settings.value?.has_phone_number ? '••••••••' : ''"
          />
        </UFormField>
        <UFormField :label="t('whatsapp_kapso.selfManaged.businessAccountId')">
          <UInput
            v-model="selfManagedForm.business_account_id"
            class="w-full"
            :placeholder="kapso.settings.value?.has_business_account ? '••••••••' : ''"
          />
        </UFormField>
        <UFormField :label="t('whatsapp_kapso.selfManaged.displayPhoneNumber')">
          <UInput
            v-model="selfManagedForm.display_phone_number"
            class="w-full"
          />
        </UFormField>
        <div class="flex items-center gap-3">
          <USwitch v-model="selfManagedForm.is_active" />
          <span class="text-body text-default">{{ t('whatsapp_kapso.selfManaged.isActive') }}</span>
        </div>
        <div class="flex justify-end gap-2">
          <UButton
            variant="ghost"
            @click="showSelfManagedForm = false"
          >
            {{ t('common.cancel') }}
          </UButton>
          <UButton
            :loading="selfManagedSaving"
            @click="saveSelfManaged"
          >
            {{ t('common.save') }}
          </UButton>
        </div>
      </div>
    </UCard>

    <!-- Connect: choose coexistence vs. a new dedicated number -->
    <UModal v-model:open="showConnectModal">
      <template #content>
        <UCard>
          <template #header>
            <h3 class="font-semibold text-default">
              {{ t('whatsapp_kapso.chooseWay.title') }}
            </h3>
          </template>
          <div class="space-y-3">
            <button
              type="button"
              class="w-full text-start p-4 rounded-lg border border-default hover:border-primary-accent transition-colors"
              @click="onChoose('coexistence')"
            >
              <p class="font-medium text-default">
                {{ t('whatsapp_kapso.chooseWay.coexistenceTitle') }}
              </p>
              <p class="text-caption text-subtle mt-1">
                {{ t('whatsapp_kapso.chooseWay.coexistenceDescription') }}
              </p>
            </button>
            <button
              type="button"
              class="w-full text-start p-4 rounded-lg border border-default hover:border-primary-accent transition-colors"
              @click="onChoose('dedicated')"
            >
              <p class="font-medium text-default">
                {{ t('whatsapp_kapso.chooseWay.dedicatedTitle') }}
              </p>
              <p class="text-caption text-subtle mt-1">
                {{ t('whatsapp_kapso.chooseWay.dedicatedDescription') }}
              </p>
            </button>
          </div>
        </UCard>
      </template>
    </UModal>

    <!-- Disconnect confirmation — never a native confirm() dialog -->
    <UModal v-model:open="showDisconnectConfirm">
      <template #content>
        <UCard>
          <template #header>
            <h3 class="font-semibold text-default">
              {{ t('whatsapp_kapso.disconnectConfirmTitle') }}
            </h3>
          </template>
          <p class="text-sm text-muted mb-4">
            {{ t('whatsapp_kapso.disconnectConfirmBody') }}
          </p>
          <div class="flex justify-end gap-2">
            <UButton
              variant="ghost"
              @click="showDisconnectConfirm = false"
            >
              {{ t('common.cancel') }}
            </UButton>
            <UButton
              color="error"
              :loading="disconnecting"
              @click="onDisconnect"
            >
              {{ t('whatsapp_kapso.disconnect') }}
            </UButton>
          </div>
        </UCard>
      </template>
    </UModal>
  </div>
</template>
