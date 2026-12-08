<script setup lang="ts">
import { useKapso } from '../composables/useKapso'
import { errorDetail } from '~~/app/utils/error'

const { t } = useI18n()
const toast = useToast()
const {
  settings, templates, loading, saving, syncing, onboarding,
  fetchSettings, saveSettings, syncTemplates, mapTemplate, testConnection,
  onboard, disconnectCentral
} = useKapso()

// Central-credential architecture (2026-12-07): a clinic connects its own
// number through Dentisflow's own Kapso account — no Kapso account, API
// key, or webhook configuration required. The pre-existing self-managed
// form below stays fully intact for clinics that bring their own Kapso
// account; the two modes are mutually exclusive (enforced server-side),
// so the self-managed form only shows when centrally-managed isn't active.
const showSelfManagedForm = ref(false)
const isCentrallyManaged = computed(() => settings.value?.credential_mode === 'centrally_managed')
const isSelfManaged = computed(() => settings.value?.credential_mode === 'self_managed')

const connectionStatusColor = computed(() => {
  switch (settings.value?.connection_status) {
    case 'connected': return 'success'
    case 'pending': return 'warning'
    case 'error': return 'error'
    case 'disconnected': return 'neutral'
    default: return 'neutral'
  }
})

let pollTimer: ReturnType<typeof setInterval> | undefined
function startPollingWhilePending() {
  stopPolling()
  pollTimer = setInterval(async () => {
    if (settings.value?.connection_status !== 'pending') {
      stopPolling()
      return
    }
    await fetchSettings()
  }, 5000)
}
function stopPolling() {
  if (pollTimer) clearInterval(pollTimer)
  pollTimer = undefined
}
onUnmounted(stopPolling)

async function onConnect() {
  try {
    const res = await onboard()
    window.open(res.setup_url, '_blank', 'noopener')
    await fetchSettings()
    if (settings.value?.connection_status === 'pending') startPollingWhilePending()
  } catch (e) {
    toast.add({ title: t('whatsapp_kapso.central.connectError'), description: errorDetail(e), color: 'error' })
  }
}

async function onDisconnectCentral() {
  try {
    await disconnectCentral()
    stopPolling()
    toast.add({ title: t('whatsapp_kapso.central.disconnected'), color: 'success' })
  } catch (e) {
    toast.add({ title: t('whatsapp_kapso.central.disconnectError'), description: errorDetail(e), color: 'error' })
  }
}

// Notification types that can be mapped to an approved WhatsApp template.
const NOTIFICATION_TYPES = [
  'appointment_confirmation',
  'appointment_reminder',
  'appointment_cancelled',
  'appointment_reschedule',
  'budget_sent',
  'budget_accepted',
  'budget_reminder',
  'invoice_sent',
  'recall_reminder',
  'welcome',
  'prescription_issued',
  'payment_recorded',
  'credit_note_issued',
  'treatment_completed'
]

const notificationTypeItems = computed(() =>
  NOTIFICATION_TYPES.map(key => ({
    value: key,
    label: t(`whatsapp_kapso.types.${key}`)
  }))
)

const form = reactive({
  api_key: '',
  phone_number_id: '',
  business_account_id: '',
  webhook_secret: '',
  display_phone_number: ''
})

const test = reactive({ to_number: '', template_name: '', language: 'es' })
const mapping = reactive({ notification_type: 'appointment_reminder', template_name: '', locale: 'es' })

const webhookUrl = computed(() => `${window.location.origin}/api/v1/whatsapp_kapso/webhook`)
const approvedTemplates = computed(() => templates.value.filter(tpl => tpl.status === 'approved'))

onMounted(async () => {
  await fetchSettings()
  if (settings.value) {
    form.phone_number_id = settings.value.phone_number_id ?? ''
    form.business_account_id = settings.value.business_account_id ?? ''
    form.display_phone_number = settings.value.display_phone_number ?? ''
    if (settings.value.connection_status === 'pending') startPollingWhilePending()
  }
})

async function onSave() {
  // Only send write-only secrets when the user typed them.
  const payload: Record<string, unknown> = {
    phone_number_id: form.phone_number_id,
    business_account_id: form.business_account_id || null,
    display_phone_number: form.display_phone_number || null
  }
  if (form.api_key) payload.api_key = form.api_key
  if (form.webhook_secret) payload.webhook_secret = form.webhook_secret
  try {
    await saveSettings(payload)
    form.api_key = ''
    form.webhook_secret = ''
    toast.add({ title: t('whatsapp_kapso.saved'), color: 'success' })
  } catch (e) {
    toast.add({ title: t('whatsapp_kapso.saveError'), description: errorDetail(e), color: 'error' })
  }
}

async function onSync() {
  try {
    const list = await syncTemplates()
    toast.add({ title: t('whatsapp_kapso.synced', { n: list.length }), color: 'success' })
  } catch (e) {
    toast.add({ title: t('whatsapp_kapso.syncError'), description: errorDetail(e), color: 'error' })
  }
}

async function onMap() {
  if (!mapping.template_name) return
  try {
    await mapTemplate(mapping.notification_type, mapping.locale, mapping.template_name)
    toast.add({ title: t('whatsapp_kapso.mapped'), color: 'success' })
  } catch (e) {
    toast.add({ title: t('whatsapp_kapso.mapError'), description: errorDetail(e), color: 'error' })
  }
}

async function onTest() {
  if (!test.to_number || !test.template_name) return
  try {
    const res = await testConnection(test.to_number, test.template_name, test.language)
    if (res.success) toast.add({ title: t('whatsapp_kapso.testOk'), color: 'success' })
    else toast.add({ title: t('whatsapp_kapso.testFail'), description: res.error ?? '', color: 'error' })
  } catch (e) {
    toast.add({ title: t('whatsapp_kapso.testFail'), description: errorDetail(e), color: 'error' })
  }
}

function copyWebhook() {
  navigator.clipboard?.writeText(webhookUrl.value)
  toast.add({ title: t('whatsapp_kapso.copied'), color: 'success' })
}
</script>

<template>
  <div class="space-y-6 max-w-2xl">
    <div>
      <h2 class="text-lg font-semibold">
        {{ t('whatsapp_kapso.settings.title') }}
      </h2>
      <p class="text-sm text-gray-500">
        {{ t('whatsapp_kapso.settings.description') }}
      </p>
    </div>

    <USkeleton
      v-if="loading"
      class="h-40 w-full"
    />

    <template v-else>
      <!-- Central-credential onboarding: "Connect WhatsApp Business" -->
      <UCard>
        <template #header>
          <div class="flex items-center justify-between">
            <span class="font-medium">{{ t('whatsapp_kapso.central.title') }}</span>
            <UBadge
              v-if="isCentrallyManaged"
              :color="connectionStatusColor"
              variant="subtle"
            >
              {{ t(`whatsapp_kapso.central.status.${settings?.connection_status}`) }}
            </UBadge>
          </div>
        </template>

        <div
          v-if="isSelfManaged"
          class="text-sm text-gray-500"
        >
          {{ t('whatsapp_kapso.central.selfManagedActive') }}
        </div>

        <div
          v-else-if="!settings?.central_onboarding_available"
          class="text-sm text-gray-500"
        >
          {{ t('whatsapp_kapso.central.unavailable') }}
        </div>

        <div
          v-else-if="!isCentrallyManaged"
          class="space-y-3"
        >
          <p class="text-sm text-gray-500">
            {{ t('whatsapp_kapso.central.description') }}
          </p>
          <UButton
            icon="i-lucide-message-circle"
            :loading="onboarding"
            @click="onConnect"
          >
            {{ t('whatsapp_kapso.central.connect') }}
          </UButton>
        </div>

        <div
          v-else
          class="space-y-3"
        >
          <p
            v-if="settings?.connection_status === 'pending'"
            class="text-sm text-gray-500"
          >
            {{ t('whatsapp_kapso.central.pendingHelp') }}
          </p>
          <template v-else-if="settings?.connection_status === 'connected'">
            <p class="text-sm">
              <span class="text-gray-500">{{ t('whatsapp_kapso.displayPhone') }}:</span>
              {{ settings?.display_phone_number }}
            </p>
          </template>
          <div class="flex gap-2">
            <UButton
              v-if="settings?.connection_status !== 'connected'"
              icon="i-lucide-refresh-cw"
              variant="outline"
              :loading="onboarding"
              @click="onConnect"
            >
              {{ t('whatsapp_kapso.central.reconnect') }}
            </UButton>
            <UButton
              icon="i-lucide-unplug"
              variant="outline"
              color="error"
              :loading="saving"
              @click="onDisconnectCentral"
            >
              {{ t('whatsapp_kapso.central.disconnect') }}
            </UButton>
          </div>
        </div>
      </UCard>

      <!-- Self-managed connection (own Kapso account) -->
      <UCard v-if="!isCentrallyManaged">
        <template #header>
          <div class="flex items-center justify-between">
            <div class="flex items-center gap-2">
              <span class="font-medium">{{ t('whatsapp_kapso.connection') }}</span>
              <UButton
                v-if="!isSelfManaged"
                variant="link"
                size="xs"
                @click="showSelfManagedForm = !showSelfManagedForm"
              >
                {{ t('whatsapp_kapso.central.useOwnAccount') }}
              </UButton>
            </div>
            <UBadge
              v-if="settings?.is_verified"
              color="success"
              variant="subtle"
            >
              {{ t('whatsapp_kapso.verified') }}
            </UBadge>
            <UBadge
              v-else
              color="neutral"
              variant="subtle"
            >
              {{ t('whatsapp_kapso.notVerified') }}
            </UBadge>
          </div>
        </template>

        <div
          v-if="isSelfManaged || showSelfManagedForm"
          class="space-y-3"
        >
          <UFormField
            :label="t('whatsapp_kapso.apiKey')"
            :help="settings?.has_api_key ? t('whatsapp_kapso.secretStored') : ''"
          >
            <UInput
              v-model="form.api_key"
              class="w-full"
              type="password"
              :placeholder="settings?.has_api_key ? '••••••••' : ''"
              autocomplete="off"
            />
          </UFormField>
          <UFormField :label="t('whatsapp_kapso.phoneNumberId')">
            <UInput
              v-model="form.phone_number_id"
              class="w-full"
            />
          </UFormField>
          <UFormField
            :label="t('whatsapp_kapso.businessAccountId')"
            :help="t('whatsapp_kapso.businessAccountHelp')"
          >
            <UInput
              v-model="form.business_account_id"
              class="w-full"
            />
          </UFormField>
          <UFormField :label="t('whatsapp_kapso.displayPhone')">
            <PhoneInput v-model="form.display_phone_number" />
          </UFormField>
          <UFormField
            :label="t('whatsapp_kapso.webhookSecret')"
            :help="settings?.has_webhook_secret ? t('whatsapp_kapso.secretStored') : ''"
          >
            <UInput
              v-model="form.webhook_secret"
              class="w-full"
              type="password"
              :placeholder="settings?.has_webhook_secret ? '••••••••' : ''"
              autocomplete="off"
            />
          </UFormField>
          <UButton
            :loading="saving"
            icon="i-lucide-save"
            @click="onSave"
          >
            {{ t('common.save') }}
          </UButton>
        </div>
      </UCard>

      <!-- Webhook URL (self-managed only — a centrally-managed clinic's
           number-scoped webhook is registered automatically) -->
      <UCard v-if="!isCentrallyManaged">
        <template #header>
          <span class="font-medium">{{ t('whatsapp_kapso.webhook') }}</span>
        </template>
        <p class="text-sm text-gray-500 mb-2">
          {{ t('whatsapp_kapso.webhookHelp') }}
        </p>
        <div class="flex gap-2 items-center">
          <UInput
            :model-value="webhookUrl"
            readonly
            class="flex-1"
          />
          <UButton
            icon="i-lucide-copy"
            variant="outline"
            @click="copyWebhook"
          >
            {{ t('whatsapp_kapso.copy') }}
          </UButton>
        </div>
      </UCard>

      <!-- Templates -->
      <UCard>
        <template #header>
          <div class="flex items-center justify-between">
            <span class="font-medium">{{ t('whatsapp_kapso.templates') }}</span>
            <UButton
              :loading="syncing"
              icon="i-lucide-refresh-cw"
              size="sm"
              variant="outline"
              @click="onSync"
            >
              {{ t('whatsapp_kapso.sync') }}
            </UButton>
          </div>
        </template>

        <p
          v-if="!approvedTemplates.length"
          class="text-sm text-gray-500"
        >
          {{ t('whatsapp_kapso.noTemplates') }}
        </p>

        <div
          v-else
          class="space-y-3"
        >
          <div class="grid grid-cols-1 sm:grid-cols-3 gap-2">
            <USelect
              v-model="mapping.notification_type"
              :items="notificationTypeItems"
              value-key="value"
              label-key="label"
              :placeholder="t('whatsapp_kapso.notificationType')"
              class="w-full"
            />
            <USelect
              v-model="mapping.template_name"
              :items="approvedTemplates.map(tpl => ({ label: `${tpl.name} (${tpl.language})`, value: tpl.name }))"
              :placeholder="t('whatsapp_kapso.template')"
              class="w-full"
            />
            <UButton
              icon="i-lucide-link"
              :disabled="!mapping.template_name"
              @click="onMap"
            >
              {{ t('whatsapp_kapso.map') }}
            </UButton>
          </div>
        </div>
      </UCard>

      <!-- Test -->
      <UCard>
        <template #header>
          <span class="font-medium">{{ t('whatsapp_kapso.test') }}</span>
        </template>
        <div class="grid grid-cols-1 sm:grid-cols-3 gap-2">
          <UInput
            v-model="test.to_number"
            class="w-full"
            placeholder="+34600112233"
          />
          <USelect
            v-model="test.template_name"
            :items="approvedTemplates.map(tpl => ({ label: tpl.name, value: tpl.name }))"
            :placeholder="t('whatsapp_kapso.template')"
            class="w-full"
          />
          <UButton
            icon="i-lucide-send"
            :disabled="!test.to_number || !test.template_name"
            @click="onTest"
          >
            {{ t('whatsapp_kapso.sendTest') }}
          </UButton>
        </div>
      </UCard>
    </template>
  </div>
</template>
