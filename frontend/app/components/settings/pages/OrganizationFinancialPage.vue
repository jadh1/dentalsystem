<script setup lang="ts">
import { currencyOptions } from '~/utils/countries'

/**
 * Financial architecture program F2: the frontend half of
 * `/api/v1/organizations/financial-settings` (base/secondary currency,
 * taxation on/off, §7/§10) and `/api/v1/organizations/exchange-rates`
 * (CUR-06, append-only history). Same self-gating shape as
 * OrganizationDomainsPage.vue / OrganizationEmailPage.vue — no
 * `permission:` entry in the registry, since organization-level
 * permissions aren't part of the clinic-scoped `/me` payload
 * `usePermissions()` reads.
 */

const { t, locale } = useI18n()
const {
  settings,
  isLoading,
  accessDenied,
  fetchSettings,
  saveSettings,
  rates,
  ratesTotal,
  ratesPage,
  ratesPageSize,
  isLoadingRates,
  fetchRates,
  setRatesPage,
  createRate
} = useOrganizationFinancialSettings()

onMounted(() => {
  fetchSettings()
  fetchRates()
})

const currentLocale = computed(() => locale.value || 'en')
const currencyItems = computed(() => currencyOptions(currentLocale.value))

// ---- Currency + taxation form ---------------------------------------

const form = reactive({
  base_currency: '',
  secondary_currency: '' as string,
  taxation_enabled: true,
  currency_display_mode: 'single' as 'single' | 'dual'
})

watch(settings, (value) => {
  if (!value) return
  form.base_currency = value.base_currency
  form.secondary_currency = value.secondary_currency ?? ''
  form.taxation_enabled = value.taxation_enabled
  form.currency_display_mode = value.currency_display_mode
}, { immediate: true })

const baseCurrencyChanged = computed(() => !!settings.value && form.base_currency !== settings.value.base_currency)
const isSaving = ref(false)

const displayModeOptions = computed(() => [
  { value: 'single', label: t('settings.organizationFinancial.displayModeSingle') },
  { value: 'dual', label: t('settings.organizationFinancial.displayModeDual'), disabled: !form.secondary_currency }
])

// Clearing the secondary currency while dual display is selected would
// leave nothing to show alongside the base currency — the backend
// reverts this automatically, so mirror that here before sending the
// request rather than letting the form show a value about to change
// server-side.
watch(() => form.secondary_currency, (value) => {
  if (!value && form.currency_display_mode === 'dual') {
    form.currency_display_mode = 'single'
  }
})

async function onSave() {
  if (!settings.value) return
  isSaving.value = true
  try {
    const payload: Record<string, unknown> = {
      taxation_enabled: form.taxation_enabled,
      currency_display_mode: form.currency_display_mode,
      // "" means cleared — the composable's update type accepts null for that.
      secondary_currency: form.secondary_currency || null
    }
    if (form.base_currency !== settings.value.base_currency) {
      payload.base_currency = form.base_currency
    }
    const ok = await saveSettings(payload)
    if (!ok) {
      // Revert an optimistic base-currency edit on failure (e.g. the
      // backend's 409 because the organization already has financial
      // activity) — the form shouldn't keep showing a value that was
      // rejected.
      form.base_currency = settings.value.base_currency
    }
  } finally {
    isSaving.value = false
  }
}

// ---- Exchange rate history --------------------------------------------

const sortedRates = computed(() => [...rates.value].sort(
  (a, b) => new Date(b.effective_from).getTime() - new Date(a.effective_from).getTime()
))

function formatDate(iso: string): string {
  try {
    return new Date(iso).toLocaleDateString(currentLocale.value, { dateStyle: 'medium', timeStyle: 'short' })
  } catch {
    return iso
  }
}

const showAddRate = ref(false)
const isSavingRate = ref(false)
const rateForm = reactive({ rate: '' })

function openAddRate() {
  rateForm.rate = ''
  showAddRate.value = true
}

async function saveAddRate() {
  if (!settings.value?.secondary_currency || !rateForm.rate) return
  isSavingRate.value = true
  try {
    const ok = await createRate({
      base_currency: settings.value.base_currency,
      secondary_currency: settings.value.secondary_currency,
      rate: rateForm.rate
    })
    if (ok) showAddRate.value = false
  } finally {
    isSavingRate.value = false
  }
}
</script>

<template>
  <SectionCard
    icon="i-lucide-coins"
    :title="t('settings.organizationFinancial.title')"
    :description="t('settings.organizationFinancial.description')"
  >
    <div
      v-if="isLoading"
      class="space-y-3"
    >
      <USkeleton class="h-12 w-full" />
      <USkeleton class="h-12 w-full" />
    </div>

    <div
      v-else-if="accessDenied"
      class="text-center py-8 text-muted"
    >
      {{ t('settings.organizationFinancial.accessDenied') }}
    </div>

    <form
      v-else
      class="space-y-6"
      @submit.prevent="onSave"
    >
      <div class="space-y-4">
        <h3 class="text-ui font-medium text-default">
          {{ t('settings.organizationFinancial.currencyTitle') }}
        </h3>
        <div class="grid grid-cols-1 sm:grid-cols-2 gap-4">
          <UFormField
            :label="t('settings.organizationFinancial.baseCurrency')"
            :help="t('settings.organizationFinancial.baseCurrencyHelp')"
          >
            <USelectMenu
              v-model="form.base_currency"
              :items="currencyItems"
              value-key="value"
              label-key="label"
              searchable
              class="w-full"
            />
          </UFormField>
          <UFormField
            :label="t('settings.organizationFinancial.secondaryCurrency')"
            :help="t('settings.organizationFinancial.secondaryCurrencyHelp')"
          >
            <USelectMenu
              v-model="form.secondary_currency"
              :items="currencyItems"
              value-key="value"
              label-key="label"
              searchable
              clear
              clear-icon="i-lucide-x"
              :placeholder="t('settings.organizationFinancial.secondaryCurrencyPlaceholder')"
              class="w-full"
            />
          </UFormField>
        </div>
        <p
          v-if="baseCurrencyChanged"
          class="text-caption text-warning flex items-center gap-2"
        >
          <UIcon name="i-lucide-triangle-alert" />
          {{ t('settings.organizationFinancial.baseCurrencyChangeWarning') }}
        </p>
      </div>

      <div class="space-y-2 border-t border-default pt-4">
        <UFormField
          :label="t('settings.organizationFinancial.displayMode')"
          :help="t('settings.organizationFinancial.displayModeHelp')"
        >
          <USelectMenu
            v-model="form.currency_display_mode"
            :items="displayModeOptions"
            value-key="value"
            label-key="label"
            class="w-full"
          />
        </UFormField>
      </div>

      <div class="space-y-2 border-t border-default pt-4">
        <div class="flex items-center gap-3">
          <USwitch v-model="form.taxation_enabled" />
          <span class="text-body text-default">{{ t('settings.organizationFinancial.taxationEnabled') }}</span>
        </div>
        <p class="text-caption text-subtle">
          {{ t('settings.organizationFinancial.taxationEnabledHelp') }}
        </p>
      </div>

      <div class="flex justify-end">
        <UButton
          type="submit"
          :loading="isSaving"
        >
          {{ t('common.save') }}
        </UButton>
      </div>
    </form>
  </SectionCard>

  <SectionCard
    v-if="!accessDenied"
    icon="i-lucide-trending-up"
    :title="t('settings.organizationFinancial.exchangeRatesTitle')"
    :description="t('settings.organizationFinancial.exchangeRatesDescription')"
    class="mt-6"
  >
    <template #actions>
      <UButton
        v-if="settings?.secondary_currency"
        icon="i-lucide-plus"
        size="sm"
        @click="openAddRate"
      >
        {{ t('settings.organizationFinancial.addRate') }}
      </UButton>
    </template>

    <div
      v-if="!settings?.secondary_currency"
      class="text-center py-8 text-muted"
    >
      {{ t('settings.organizationFinancial.noSecondaryCurrency') }}
    </div>

    <div
      v-else-if="isLoadingRates"
      class="space-y-3"
    >
      <USkeleton class="h-10 w-full" />
      <USkeleton class="h-10 w-full" />
    </div>

    <div
      v-else-if="sortedRates.length === 0"
      class="text-center py-8 text-muted"
    >
      {{ t('settings.organizationFinancial.noRates') }}
    </div>

    <table
      v-else
      class="w-full text-body"
    >
      <thead>
        <tr class="border-b border-default text-caption text-subtle text-left">
          <th class="py-2 font-medium">
            {{ t('settings.organizationFinancial.effectiveFrom') }}
          </th>
          <th class="py-2 font-medium">
            {{ t('settings.organizationFinancial.rate') }}
          </th>
        </tr>
      </thead>
      <tbody>
        <tr
          v-for="row in sortedRates"
          :key="row.id"
          class="border-b border-default last:border-0"
        >
          <td class="py-2">
            {{ formatDate(row.effective_from) }}
          </td>
          <td class="py-2 font-mono">
            1 {{ row.base_currency }} = {{ row.rate }} {{ row.secondary_currency }}
          </td>
        </tr>
      </tbody>
    </table>

    <div
      v-if="ratesTotal > ratesPageSize"
      class="flex justify-center pt-4 border-t border-default mt-4"
    >
      <UPagination
        :page="ratesPage"
        :total="ratesTotal"
        :items-per-page="ratesPageSize"
        @update:page="setRatesPage"
      />
    </div>
  </SectionCard>

  <!-- Add exchange rate -->
  <UModal v-model:open="showAddRate">
    <template #content>
      <div class="p-6 space-y-4">
        <h3 class="font-semibold text-default">
          {{ t('settings.organizationFinancial.addRate') }}
        </h3>
        <UFormField
          :label="t('settings.organizationFinancial.rate')"
          :help="settings ? t('settings.organizationFinancial.rateHelp', {
            base: settings.base_currency, secondary: settings.secondary_currency
          }) : undefined"
        >
          <UInput
            v-model="rateForm.rate"
            type="number"
            step="0.000001"
            min="0.000001"
            class="w-full"
          />
        </UFormField>
        <div class="flex justify-end gap-2">
          <UButton
            variant="outline"
            @click="showAddRate = false"
          >
            {{ t('common.cancel') }}
          </UButton>
          <UButton
            :loading="isSavingRate"
            :disabled="!rateForm.rate"
            @click="saveAddRate"
          >
            {{ t('common.save') }}
          </UButton>
        </div>
      </div>
    </template>
  </UModal>
</template>
