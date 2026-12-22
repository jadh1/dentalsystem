<script setup lang="ts">
import type { CountryCode } from 'libphonenumber-js'
import type { ClinicAddress, ClinicUpdate } from '~/types'
import { PERMISSIONS } from '~/config/permissions'
import {
  countryOptions as buildCountryOptions,
  currencyOptions as buildCurrencyOptions,
  timezoneOptions as buildTimezoneOptions,
  translateCountry as translateCountryName
} from '~/utils/countries'
import { BRAND_COLOR_PRESETS, isSelectedBrandPreset, isValidBrandColor } from '~/utils/brandColorPresets'
import { checkPhoneValid, type PhoneInputHandle } from '~/utils/phoneInputGate'

const { t } = useI18n()
const clinic = useClinic()
const { can } = usePermissions()
const canEdit = computed(() => can(PERMISSIONS.admin.clinicWrite))
const toast = useToast()
const phoneRef = useTemplateRef<PhoneInputHandle>('phoneRef')

const { currentLocale } = useLocale()

// GitHub #152: a curated Dentisflow color palette, synchronized with the
// same `form.brand_color` the native picker and hex input already write
// to — picking a preset, typing a hex, or using the native swatch all
// converge on one value, so only one can ever be "selected" at a time.
const brandColorPresets = BRAND_COLOR_PRESETS

function isSelectedPreset(hex: string): boolean {
  return isSelectedBrandPreset(form.value.brand_color, hex)
}

const brandColorError = computed(() => {
  const value = form.value.brand_color
  if (!value) return undefined
  return isValidBrandColor(value) ? undefined : t('settings.brandColorInvalid')
})

const countryOptions = computed(() => buildCountryOptions(currentLocale.value))
const currencyOptions = computed(() => buildCurrencyOptions(currentLocale.value))
const timezoneOptions = buildTimezoneOptions()
const translateCountry = (value: string | undefined | null) => translateCountryName(currentLocale.value, value)
const phoneDefaultCountry = computed(() => (form.value.country || undefined) as CountryCode | undefined)

const editing = ref(false)
const isSaving = ref(false)
const form = ref({
  name: '',
  tax_id: '',
  legal_name: '',
  street: '',
  city: '',
  postal_code: '',
  country: '',
  phone: '',
  email: '',
  logo: '',
  brand_color: '',
  timezone: 'Europe/Madrid',
  currency: 'USD'
})

function loadForm() {
  const c = clinic.currentClinic.value
  form.value = {
    name: c?.name || '',
    tax_id: c?.tax_id || '',
    legal_name: c?.legal_name || '',
    street: c?.address?.street || '',
    city: c?.address?.city || '',
    postal_code: c?.address?.postal_code || '',
    country: c?.address?.country || '',
    phone: c?.phone || '',
    email: c?.email || '',
    logo: c?.logo || '',
    brand_color: c?.brand_color || '',
    timezone: c?.timezone || 'Europe/Madrid',
    currency: c?.currency || 'USD'
  }
}

function startEdit() {
  loadForm()
  editing.value = true
}

// Guided onboarding lands here to *fill in* the clinic data — mount the
// edit form directly instead of parking the user on the read-only view.
const route = useRoute()
if (route.query.onboarding) {
  let opened = false
  watch(clinic.currentClinic, (c) => {
    if (c && canEdit.value && !opened) {
      opened = true
      startEdit()
    }
  }, { immediate: true })
}

function cancelEdit() {
  editing.value = false
}

async function save() {
  if (!checkPhoneValid(phoneRef.value)) {
    toast.add({ title: t('validation.phone'), color: 'error' })
    return
  }
  if (brandColorError.value) {
    toast.add({ title: brandColorError.value, color: 'error' })
    return
  }
  isSaving.value = true
  const address: ClinicAddress = {
    street: form.value.street || undefined,
    city: form.value.city || undefined,
    postal_code: form.value.postal_code || undefined,
    country: form.value.country || undefined
  }
  const updateData: ClinicUpdate = {
    name: form.value.name || undefined,
    tax_id: form.value.tax_id || undefined,
    legal_name: form.value.legal_name || '',
    address,
    phone: form.value.phone || undefined,
    email: form.value.email || undefined,
    logo: form.value.logo,
    brand_color: form.value.brand_color,
    timezone: form.value.timezone || undefined,
    currency: form.value.currency || undefined
  }
  const result = await clinic.updateClinic(updateData)
  isSaving.value = false
  if (result) editing.value = false
}

function formatAddress(address?: Record<string, string>): string {
  if (!address) return '—'
  const parts = []
  if (address.street) parts.push(address.street)
  const cityLine = [address.postal_code, address.city].filter(Boolean).join(' ')
  if (cityLine) parts.push(cityLine)
  if (address.country) parts.push(translateCountry(address.country))
  return parts.length > 0 ? parts.join(', ') : '—'
}
</script>

<template>
  <SectionCard
    icon="i-lucide-building-2"
    :title="t('settings.clinicInfo')"
  >
    <template
      v-if="canEdit && !editing"
      #actions
    >
      <UButton
        icon="i-lucide-pencil"
        size="xs"
        variant="ghost"
        @click="startEdit"
      >
        {{ t('settings.editClinicInfo') }}
      </UButton>
    </template>

    <p class="text-caption text-subtle mb-4">
      {{ t('settings.clinicInfoDescription') }}
    </p>

    <div
      v-if="clinic.isLoading.value"
      class="space-y-3"
    >
      <USkeleton class="h-4 w-24" />
      <USkeleton class="h-4 w-48" />
      <USkeleton class="h-4 w-64" />
    </div>

    <!-- Read view -->
    <dl
      v-else-if="!editing && clinic.currentClinic.value"
      class="grid grid-cols-1 md:grid-cols-2 gap-x-6 gap-y-3"
    >
      <DataField
        :label="t('settings.clinicName')"
        :value="clinic.currentClinic.value.name"
      />
      <DataField
        :label="t('settings.taxId')"
        :value="clinic.currentClinic.value.tax_id"
      />
      <DataField
        :label="t('settings.legalName')"
        :value="clinic.currentClinic.value.legal_name"
      />
      <DataField :label="t('settings.logo')">
        <img
          v-if="clinic.currentClinic.value.logo"
          :src="clinic.currentClinic.value.logo"
          alt=""
          class="h-10 w-10 rounded border border-default object-contain bg-surface-muted/50"
        >
        <span v-else>—</span>
      </DataField>
      <DataField :label="t('settings.brandColor')">
        <div
          v-if="clinic.currentClinic.value.brand_color"
          class="flex items-center gap-2"
        >
          <span
            class="h-4 w-4 rounded-full border border-default shrink-0"
            :style="{ backgroundColor: clinic.currentClinic.value.brand_color }"
          />
          <span dir="ltr">{{ clinic.currentClinic.value.brand_color }}</span>
        </div>
        <span v-else>—</span>
      </DataField>
      <DataField :label="t('settings.street')">
        {{ formatAddress(clinic.currentClinic.value.address) }}
      </DataField>
      <DataField :label="t('settings.phone')">
        <span dir="ltr">{{ clinic.currentClinic.value.phone || '—' }}</span>
      </DataField>
      <DataField
        :label="t('common.email')"
        :value="clinic.currentClinic.value.email"
      />
      <DataField
        :label="t('settings.timezone')"
        :value="clinic.currentClinic.value.timezone"
      />
      <DataField
        :label="t('settings.currency')"
        :value="clinic.currentClinic.value.currency"
      />
    </dl>

    <!-- Edit view -->
    <form
      v-else-if="editing"
      class="space-y-4"
      @submit.prevent="save"
    >
      <div class="grid grid-cols-1 sm:grid-cols-2 gap-4">
        <UFormField :label="t('settings.clinicName')">
          <UInput
            v-model="form.name"
            class="w-full"
            required
          />
        </UFormField>
        <UFormField :label="t('settings.taxId')">
          <UInput
            v-model="form.tax_id"
            class="w-full"
          />
        </UFormField>
      </div>

      <UFormField
        :label="t('settings.legalName')"
        :help="t('settings.legalNameHelp')"
      >
        <UInput
          v-model="form.legal_name"
          class="w-full"
        />
      </UFormField>

      <UFormField
        :label="t('settings.logo')"
        :help="t('settings.logoHelp')"
      >
        <LogoUpload v-model="form.logo" />
      </UFormField>

      <UFormField
        :label="t('settings.brandColor')"
        :help="t('settings.brandColorHelp')"
        :error="brandColorError"
      >
        <div class="space-y-3">
          <!-- GitHub #152: named presets, synced with the hex input and
               native picker below through the same `form.brand_color`.
               Native <button>s are Tab/Enter/Space-navigable by default;
               `aria-pressed` + the visible checkmark expose the selected
               state to assistive tech, not just sighted users. -->
          <div
            role="group"
            :aria-label="t('settings.brandColorPresets')"
            class="flex flex-wrap gap-2"
          >
            <button
              v-for="preset in brandColorPresets"
              :key="preset.hex"
              type="button"
              class="relative h-8 w-8 shrink-0 rounded-full border border-default focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[var(--color-primary-text)]"
              :style="{ backgroundColor: preset.hex }"
              :aria-label="t(preset.labelKey)"
              :aria-pressed="isSelectedPreset(preset.hex)"
              @click="form.brand_color = preset.hex"
            >
              <UIcon
                v-if="isSelectedPreset(preset.hex)"
                name="i-lucide-check"
                class="absolute inset-0 m-auto h-4 w-4 text-white"
              />
            </button>
          </div>

          <!-- GitHub #151: a native `<input type="color">` always holds a
               real color — binding it directly to an empty `brand_color`
               makes the browser coerce the swatch to black, indistinguishable
               from an admin who deliberately picked black. Unset state gets
               its own neutral, dashed affordance instead; the real color
               input only renders once a value exists (set by typing a hex
               above, picking a preset, or this button seeding a default). -->
          <div class="flex items-center gap-2">
            <input
              v-if="form.brand_color"
              v-model="form.brand_color"
              type="color"
              class="h-9 w-9 rounded border border-default cursor-pointer bg-transparent p-0.5"
            >
            <button
              v-else
              type="button"
              class="h-9 w-9 rounded border border-dashed border-default flex items-center justify-center text-muted hover:text-default"
              :aria-label="t('settings.brandColorPick')"
              @click="form.brand_color = '#2563eb'"
            >
              <UIcon
                name="i-lucide-palette"
                class="h-4 w-4"
              />
            </button>
            <UInput
              v-model="form.brand_color"
              dir="ltr"
              placeholder="#2563eb"
              class="w-32"
            />
            <UButton
              v-if="form.brand_color"
              variant="ghost"
              color="neutral"
              size="xs"
              icon="i-lucide-x"
              @click="form.brand_color = ''"
            >
              {{ t('common.clear') }}
            </UButton>
          </div>

          <!-- Light/dark preview — a static, local preview only; never
               touches the admin's own color-mode preference. -->
          <div
            v-if="form.brand_color && !brandColorError"
            class="flex gap-2"
          >
            <div class="flex flex-1 items-center gap-2 rounded border border-neutral-200 bg-white p-2">
              <span
                class="h-4 w-4 shrink-0 rounded-full border border-neutral-300"
                :style="{ backgroundColor: form.brand_color }"
              />
              <span class="text-xs text-neutral-600">{{ t('settings.brandColorPreviewLight') }}</span>
            </div>
            <div class="flex flex-1 items-center gap-2 rounded border border-neutral-700 bg-neutral-900 p-2">
              <span
                class="h-4 w-4 shrink-0 rounded-full border border-neutral-600"
                :style="{ backgroundColor: form.brand_color }"
              />
              <span class="text-xs text-neutral-300">{{ t('settings.brandColorPreviewDark') }}</span>
            </div>
          </div>
        </div>
      </UFormField>

      <UFormField :label="t('settings.street')">
        <UInput
          v-model="form.street"
          class="w-full"
        />
      </UFormField>

      <div class="grid grid-cols-1 sm:grid-cols-3 gap-4">
        <UFormField :label="t('settings.postalCode')">
          <UInput
            v-model="form.postal_code"
            class="w-full"
          />
        </UFormField>
        <UFormField :label="t('settings.city')">
          <UInput
            v-model="form.city"
            class="w-full"
          />
        </UFormField>
        <UFormField :label="t('settings.country')">
          <USelectMenu
            v-model="form.country"
            :items="countryOptions"
            value-key="value"
            label-key="label"
            searchable
            :search-input="{ placeholder: t('settings.countrySearchPlaceholder') }"
            :placeholder="t('settings.countryPlaceholder')"
            class="w-full"
          />
        </UFormField>
      </div>

      <div class="grid grid-cols-1 sm:grid-cols-2 gap-4">
        <UFormField :label="t('settings.phone')">
          <PhoneInput
            ref="phoneRef"
            v-model="form.phone"
            :default-country="phoneDefaultCountry"
          />
        </UFormField>
        <UFormField :label="t('common.email')">
          <UInput
            v-model="form.email"
            class="w-full"
            type="email"
          />
        </UFormField>
      </div>

      <div class="grid grid-cols-1 sm:grid-cols-2 gap-4">
        <UFormField
          :label="t('settings.timezone')"
          :help="t('settings.timezoneHelp')"
        >
          <USelectMenu
            v-model="form.timezone"
            :items="timezoneOptions"
            value-key="value"
            label-key="label"
            searchable
            class="w-full"
          />
        </UFormField>
        <UFormField
          :label="t('settings.currency')"
          :help="t('settings.currencyHelp')"
        >
          <USelectMenu
            v-model="form.currency"
            :items="currencyOptions"
            value-key="value"
            label-key="label"
            searchable
            class="w-full"
          />
        </UFormField>
      </div>

      <div class="flex justify-end gap-2 pt-2">
        <UButton
          variant="ghost"
          @click="cancelEdit"
        >
          {{ t('common.cancel') }}
        </UButton>
        <UButton
          type="submit"
          :loading="isSaving"
        >
          {{ t('settings.saveChanges') }}
        </UButton>
      </div>
    </form>
  </SectionCard>
</template>
