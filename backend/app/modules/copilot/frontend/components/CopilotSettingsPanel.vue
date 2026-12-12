<script setup lang="ts">
// Copilot settings: morning digest opt-in (+ redaction visibility).
// Mounted at /settings/integrations/copilot via the settings registry.
import type { ApiResponse } from '~~/app/types'
import { errorDetail } from '~~/app/utils/error'

interface CopilotSettings {
  provider: string
  model: string
  has_api_key: boolean
  redaction_enabled: boolean
  digest_enabled: boolean
  digest_hour: number
  digest_recipient_user_ids: string[]
}

interface ProviderOption {
  name: string
  label: string
  default_model: string
  configured: boolean
}

interface ProviderUsage {
  provider: string
  applicable: boolean
  has_key: boolean
  usage_usd: number | null
  limit_usd: number | null
  limit_remaining_usd: number | null
  is_unlimited: boolean | null
  synced_at: string | null
  sync_error: string | null
}

interface ToolStat { tool_name: string, calls: number, errors: number }
interface CopilotMetrics {
  window_days: number
  total_tool_calls: number
  failed_tool_calls: number
  error_rate: number
  avg_execution_ms: number
  conversations: number
  top_tools: ToolStat[]
  period_input_tokens: number
  period_output_tokens: number
  monthly_token_limit: number | null
  token_usage_pct: number | null
}

const { t } = useI18n()
const { formatDateTime } = useOrgDateTime()

function toolDisplayName(name: string): string {
  const i18nKey = name.replace(/\./g, '_')
  const key = `copilot.settings.metrics.toolNames.${i18nKey}`
  const translated = t(key)
  return translated !== key ? translated : name
}
const toast = useToast()
const api = useApi()
const { users, fetchUsers } = useUsers()

const settings = ref<CopilotSettings | null>(null)
const metrics = ref<CopilotMetrics | null>(null)
const providers = ref<ProviderOption[]>([])
const providerUsage = ref<ProviderUsage | null>(null)
const isLoading = ref(false)
const isSaving = ref(false)
const isSavingEngine = ref(false)
const isTesting = ref(false)
const isRefreshingUsage = ref(false)

// Local copy — only committed to the server when "Save" is pressed, same
// as the digest card below. apiKey is write-only: always starts blank,
// a blank value on save leaves the stored key untouched (see apiKeyStored
// hint), and it's cleared again after a successful save.
const engineForm = ref({ provider: '', model: '', apiKey: '' })

// Not disabled when unconfigured: the clinic can pick it and paste its
// own key below, which is exactly what makes it "configured" afterwards.
const providerOptions = computed(() =>
  providers.value.map(p => ({
    label: p.configured ? p.label : t('copilot.settings.engine.providerUnconfigured', { label: p.label }),
    value: p.name
  }))
)

const selectedProviderSpec = computed(() =>
  providers.value.find(p => p.name === engineForm.value.provider) ?? null
)

// Switching provider without picking a model would leave the previous
// vendor's model id behind — jump to the new provider's default, same
// behaviour the backend already applies server-side on a bare switch.
watch(() => engineForm.value.provider, (next, prev) => {
  if (!prev) return // initial load, not a user-driven switch
  const spec = providers.value.find(p => p.name === next)
  if (spec) engineForm.value.model = spec.default_model
})

const hourOptions = Array.from({ length: 24 }, (_, h) => ({
  label: `${String(h).padStart(2, '0')}:00`,
  value: h
}))

// Clinic members eligible as digest recipients. Each gets their own
// email scoped to their role permissions (RBAC parity).
const recipientOptions = computed(() =>
  users.value.map(u => ({
    label: `${u.first_name} ${u.last_name}`.trim() || u.email,
    value: u.id
  }))
)

const tokensUsedPct = computed(() =>
  metrics.value?.token_usage_pct != null ? Math.round(metrics.value.token_usage_pct * 100) : null
)
const errorRatePct = computed(() =>
  metrics.value ? Math.round(metrics.value.error_rate * 100) : 0
)

async function loadProviderUsage() {
  try {
    const res = await api.get<ApiResponse<ProviderUsage>>('/api/v1/copilot/provider-usage', { errorToast: false })
    providerUsage.value = res.data
  } catch {
    // copilot.configure-gated, same as settings above; absent on 403.
    providerUsage.value = null
  }
}

async function load() {
  isLoading.value = true
  try {
    const [res, providersRes] = await Promise.all([
      api.get<ApiResponse<CopilotSettings>>('/api/v1/copilot/settings'),
      api.get<ApiResponse<ProviderOption[]>>('/api/v1/copilot/providers'),
      fetchUsers(),
      loadProviderUsage()
    ])
    settings.value = res.data
    providers.value = providersRes.data
    engineForm.value = { provider: res.data.provider, model: res.data.model, apiKey: '' }
    // Observability is admin-only; ignore if forbidden.
    try {
      const m = await api.get<ApiResponse<CopilotMetrics>>('/api/v1/copilot/metrics?days=30')
      metrics.value = m.data
    } catch {
      metrics.value = null
    }
  } finally {
    isLoading.value = false
  }
}

onMounted(load)

async function refreshProviderUsage() {
  if (isRefreshingUsage.value) return
  isRefreshingUsage.value = true
  try {
    const res = await api.post<ApiResponse<ProviderUsage>>(
      '/api/v1/copilot/provider-usage/refresh', {}, { errorToast: false }
    )
    providerUsage.value = res.data
    if (res.data.sync_error) {
      toast.add({ title: t('copilot.settings.providerUsage.refreshFailed'), description: res.data.sync_error, color: 'error' })
    } else {
      toast.add({ title: t('copilot.settings.providerUsage.refreshed'), color: 'success' })
    }
  } catch (e) {
    toast.add({ title: t('copilot.settings.providerUsage.refreshFailed'), description: errorDetail(e), color: 'error' })
  } finally {
    isRefreshingUsage.value = false
  }
}

const usdFormatter = new Intl.NumberFormat(undefined, { style: 'currency', currency: 'USD' })
function formatUsd(value: number | null): string {
  return value === null ? '—' : usdFormatter.format(value)
}

async function save() {
  if (!settings.value || isSaving.value) return
  isSaving.value = true
  try {
    const res = await api.patch<ApiResponse<CopilotSettings>>('/api/v1/copilot/settings', {
      digest_enabled: settings.value.digest_enabled,
      digest_hour: settings.value.digest_hour,
      digest_recipient_user_ids: settings.value.digest_recipient_user_ids
    }, { errorToast: false })
    settings.value = res.data
    toast.add({ title: t('copilot.settings.saved'), color: 'success' })
  } catch (e) {
    toast.add({ title: t('common.error'), description: errorDetail(e), color: 'error' })
  } finally {
    isSaving.value = false
  }
}

async function saveEngine() {
  if (!settings.value || isSavingEngine.value) return
  isSavingEngine.value = true
  try {
    const body: Record<string, string> = {
      provider: engineForm.value.provider,
      model: engineForm.value.model
    }
    // Write-only: omit entirely when blank so an unrelated save (e.g. just
    // switching model) never wipes an already-stored key.
    if (engineForm.value.apiKey) body.api_key = engineForm.value.apiKey
    const res = await api.patch<ApiResponse<CopilotSettings>>('/api/v1/copilot/settings', body, { errorToast: false })
    settings.value = res.data
    engineForm.value = { provider: res.data.provider, model: res.data.model, apiKey: '' }
    // Switching provider (or pasting a new key) changes whether the
    // usage panel below even applies, and to which key — refetch rather
    // than leave the previous provider's cached numbers on screen.
    await loadProviderUsage()
    toast.add({ title: t('copilot.settings.saved'), color: 'success' })
  } catch (e) {
    // The backend rejects an unconfigured provider or an unknown name
    // (400) — surface its exact message rather than a generic one.
    toast.add({ title: t('common.error'), description: errorDetail(e), color: 'error' })
  } finally {
    isSavingEngine.value = false
  }
}

interface TestConnectionResult { success: boolean, error: string | null }

async function testConnection() {
  if (isTesting.value) return
  isTesting.value = true
  try {
    const res = await api.post<ApiResponse<TestConnectionResult>>('/api/v1/copilot/settings/test', {
      provider: engineForm.value.provider,
      model: engineForm.value.model || undefined,
      api_key: engineForm.value.apiKey || undefined
    }, { errorToast: false })
    if (res.data.success) {
      toast.add({ title: t('copilot.settings.engine.testSuccess'), color: 'success' })
    } else {
      toast.add({ title: t('copilot.settings.engine.testFailed'), description: res.data.error ?? undefined, color: 'error' })
    }
  } catch (e) {
    toast.add({ title: t('copilot.settings.engine.testFailed'), description: errorDetail(e), color: 'error' })
  } finally {
    isTesting.value = false
  }
}
</script>

<template>
  <div class="flex flex-col gap-6">
    <USkeleton
      v-if="isLoading && !settings"
      class="h-40 w-full"
    />

    <template v-if="settings">
      <UCard>
        <template #header>
          <div>
            <p class="font-medium">
              {{ t('copilot.settings.digest.title') }}
            </p>
            <p class="text-sm text-muted">
              {{ t('copilot.settings.digest.description') }}
            </p>
          </div>
        </template>

        <div class="flex flex-col gap-4">
          <UFormField :label="t('copilot.settings.digest.enabled')">
            <USwitch v-model="settings.digest_enabled" />
          </UFormField>

          <UFormField
            v-if="settings.digest_enabled"
            :label="t('copilot.settings.digest.hour')"
            :help="t('copilot.settings.digest.hourHelp')"
          >
            <USelect
              v-model="settings.digest_hour"
              :items="hourOptions"
              class="w-full sm:w-40"
            />
          </UFormField>

          <UFormField
            v-if="settings.digest_enabled"
            :label="t('copilot.settings.digest.recipients')"
            :help="t('copilot.settings.digest.recipientsHelp')"
          >
            <USelectMenu
              v-model="settings.digest_recipient_user_ids"
              :items="recipientOptions"
              value-key="value"
              multiple
              :placeholder="t('copilot.settings.digest.recipientsPlaceholder')"
              class="w-full sm:w-80"
            />
          </UFormField>

          <div>
            <UButton
              :loading="isSaving"
              @click="save"
            >
              {{ t('common.save') }}
            </UButton>
          </div>
        </div>
      </UCard>

      <UCard v-if="metrics">
        <template #header>
          <div>
            <p class="font-medium">
              {{ t('copilot.settings.metrics.title') }}
            </p>
            <p class="text-sm text-muted">
              {{ t('copilot.settings.metrics.description', { days: metrics.window_days }) }}
            </p>
          </div>
        </template>

        <div class="flex flex-col gap-4">
          <div class="grid grid-cols-2 gap-4 sm:grid-cols-4">
            <div>
              <p class="text-2xl font-semibold">
                {{ metrics.total_tool_calls }}
              </p>
              <p class="text-xs text-muted">
                {{ t('copilot.settings.metrics.toolCalls') }}
              </p>
            </div>
            <div>
              <p
                class="text-2xl font-semibold"
                :class="errorRatePct > 10 ? 'text-error' : ''"
              >
                {{ errorRatePct }}%
              </p>
              <p class="text-xs text-muted">
                {{ t('copilot.settings.metrics.errorRate') }}
              </p>
            </div>
            <div>
              <p class="text-2xl font-semibold">
                {{ metrics.avg_execution_ms }} ms
              </p>
              <p class="text-xs text-muted">
                {{ t('copilot.settings.metrics.avgLatency') }}
              </p>
            </div>
            <div>
              <p class="text-2xl font-semibold">
                {{ metrics.conversations }}
              </p>
              <p class="text-xs text-muted">
                {{ t('copilot.settings.metrics.conversations') }}
              </p>
            </div>
          </div>

          <div v-if="tokensUsedPct !== null">
            <div class="mb-1 flex justify-between text-sm">
              <span class="text-muted">{{ t('copilot.settings.metrics.tokenBudget') }}</span>
              <span>{{ tokensUsedPct }}%</span>
            </div>
            <UProgress
              :model-value="tokensUsedPct"
              :color="tokensUsedPct >= 80 ? 'warning' : 'primary'"
            />
          </div>

          <div v-if="metrics.top_tools.length">
            <p class="mb-2 text-sm font-medium">
              {{ t('copilot.settings.metrics.topTools') }}
            </p>
            <div class="flex flex-col gap-1 text-sm">
              <div
                v-for="tool in metrics.top_tools"
                :key="tool.tool_name"
                class="flex justify-between"
              >
                <span class="font-mono text-xs">{{ toolDisplayName(tool.tool_name) }}</span>
                <span class="text-muted">
                  {{ tool.calls }}
                  <template v-if="tool.errors">
                    · <span class="text-error">{{ tool.errors }} err</span>
                  </template>
                </span>
              </div>
            </div>
          </div>
        </div>
      </UCard>

      <UCard>
        <template #header>
          <div>
            <p class="font-medium">
              {{ t('copilot.settings.engine.title') }}
            </p>
            <p class="text-sm text-muted">
              {{ t('copilot.settings.engine.description') }}
            </p>
          </div>
        </template>

        <div class="flex flex-col gap-4">
          <UFormField :label="t('copilot.settings.engine.provider')">
            <USelect
              v-model="engineForm.provider"
              :items="providerOptions"
              class="w-full sm:w-72"
            />
          </UFormField>

          <UFormField
            :label="t('copilot.settings.engine.model')"
            :help="selectedProviderSpec ? t('copilot.settings.engine.modelHelp', { model: selectedProviderSpec.default_model }) : undefined"
          >
            <UInput
              v-model="engineForm.model"
              class="w-full sm:w-72"
            />
          </UFormField>

          <UFormField
            :label="t('copilot.settings.engine.apiKey')"
            :help="settings.has_api_key ? t('copilot.settings.engine.apiKeyStored') : t('copilot.settings.engine.apiKeyHelp')"
          >
            <UInput
              v-model="engineForm.apiKey"
              type="password"
              autocomplete="off"
              :placeholder="settings.has_api_key ? '••••••••' : ''"
              class="w-full sm:w-72"
            />
          </UFormField>

          <div class="flex items-center justify-between">
            <span class="text-sm text-muted">{{ t('copilot.settings.engine.redaction') }}</span>
            <UBadge
              :color="settings.redaction_enabled ? 'success' : 'warning'"
              variant="soft"
            >
              {{ settings.redaction_enabled ? t('copilot.settings.engine.redactionOn') : t('copilot.settings.engine.redactionOff') }}
            </UBadge>
          </div>

          <div class="flex gap-2">
            <UButton
              :loading="isSavingEngine"
              :disabled="!engineForm.provider || !engineForm.model.trim()"
              @click="saveEngine"
            >
              {{ t('common.save') }}
            </UButton>
            <UButton
              variant="outline"
              color="neutral"
              icon="i-lucide-plug-zap"
              :loading="isTesting"
              :disabled="!engineForm.provider"
              @click="testConnection"
            >
              {{ t('copilot.settings.engine.testConnection') }}
            </UButton>
          </div>
        </div>
      </UCard>

      <UCard v-if="providerUsage?.applicable">
        <template #header>
          <div class="flex items-center justify-between gap-2">
            <div>
              <p class="font-medium">
                {{ t('copilot.settings.providerUsage.title') }}
              </p>
              <p class="text-sm text-muted">
                {{ t('copilot.settings.providerUsage.description') }}
              </p>
            </div>
            <UButton
              variant="outline"
              color="neutral"
              icon="i-lucide-refresh-cw"
              size="sm"
              :loading="isRefreshingUsage"
              :disabled="!providerUsage.has_key"
              @click="refreshProviderUsage"
            >
              {{ t('copilot.settings.providerUsage.refresh') }}
            </UButton>
          </div>
        </template>

        <div
          v-if="!providerUsage.has_key"
          class="text-sm text-muted"
        >
          {{ t('copilot.settings.providerUsage.noKey') }}
        </div>

        <div
          v-else
          class="flex flex-col gap-4"
        >
          <UAlert
            v-if="providerUsage.sync_error"
            color="error"
            variant="subtle"
            :title="t('copilot.settings.providerUsage.refreshFailed')"
            :description="providerUsage.sync_error"
          />

          <div class="grid grid-cols-3 gap-4">
            <div>
              <p class="text-2xl font-semibold">
                {{ formatUsd(providerUsage.usage_usd) }}
              </p>
              <p class="text-xs text-muted">
                {{ t('copilot.settings.providerUsage.usage') }}
              </p>
            </div>
            <div>
              <p class="text-2xl font-semibold">
                {{ providerUsage.is_unlimited ? t('copilot.settings.providerUsage.unlimited') : formatUsd(providerUsage.limit_usd) }}
              </p>
              <p
                class="text-xs text-muted"
                :title="t('copilot.settings.providerUsage.limitHelp')"
              >
                {{ t('copilot.settings.providerUsage.limit') }}
              </p>
            </div>
            <div>
              <p class="text-2xl font-semibold">
                {{ providerUsage.is_unlimited ? '—' : formatUsd(providerUsage.limit_remaining_usd) }}
              </p>
              <p class="text-xs text-muted">
                {{ t('copilot.settings.providerUsage.remaining') }}
              </p>
            </div>
          </div>

          <p class="text-xs text-muted">
            {{ providerUsage.synced_at
              ? t('copilot.settings.providerUsage.lastSynced', { time: formatDateTime(providerUsage.synced_at) })
              : t('copilot.settings.providerUsage.neverSynced') }}
          </p>
        </div>
      </UCard>
    </template>
  </div>
</template>
