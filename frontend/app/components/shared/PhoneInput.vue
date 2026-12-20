<script setup lang="ts">
/**
 * PhoneInput — single source of truth for collecting a phone number.
 * Country-code picker (flag + dial code) + live as-you-type formatting via
 * libphonenumber-js. v-model stays a plain string: a number libphonenumber
 * can parse is emitted in E.164 (`+34600111222`); anything it can't parse
 * yet (mid-typing, or a legacy free-text value already in the database) is
 * passed through verbatim so a real but unusual number never gets stuck or
 * silently dropped.
 */
import {
  AsYouType,
  getCountryCallingCode,
  isValidPhoneNumber,
  parsePhoneNumberFromString,
  type CountryCode
} from 'libphonenumber-js'
import { countryOptions } from '~/utils/countries'

interface Props {
  modelValue: string
  /** ISO 3166-1 alpha-2. Defaults to the clinic's country, then the browser's. */
  defaultCountry?: CountryCode
  placeholder?: string
  disabled?: boolean
  required?: boolean
  maxlength?: number
  dir?: 'ltr' | 'rtl' | 'auto'
}

const props = withDefaults(defineProps<Props>(), {
  defaultCountry: undefined,
  placeholder: undefined,
  disabled: false,
  required: false,
  maxlength: undefined,
  dir: 'ltr'
})

const emit = defineEmits<{
  'update:modelValue': [value: string]
  'blur': [event: FocusEvent]
}>()

const { t, locale } = useI18n()
const { currentClinic } = useClinic()

const clinicCountry = computed(() => currentClinic.value?.settings?.country as CountryCode | undefined)

// Deliberately no browser-locale-based fallback here: a clinic with no
// stored country (legacy data) must fall through to the product's own
// Lebanon default, not whatever a browser's Accept-Language header
// implies (e.g. 'en-GB' silently producing 'GB' instead of 'LB').
const country = ref<CountryCode>(
  props.defaultCountry
  ?? clinicCountry.value
  ?? 'LB'
)

const rawInput = ref('')
const touched = ref(false)
let syncingFromModel = false

// Nuxt UI's UInput only writes its native <input>'s DOM `.value` when the
// bound `modelValue` prop differs from its previous render. Rejecting every
// character of an invalid sequence (e.g. typing "jkjs") recomputes `rawInput`
// back to the same string each keystroke ("" -> "" -> ...), so Vue sees "no
// change" and never corrects the real element — which already shows the raw,
// unfiltered keystroke, since a native `type="tel"` input has no built-in
// character filtering. Force the DOM to match whenever we set rawInput from
// code, regardless of whether Vue's own diffing thinks it changed.
const phoneInputRef = useTemplateRef<{ inputRef?: HTMLInputElement }>('phoneInputRef')
function setRawInput(value: string) {
  rawInput.value = value
  nextTick(() => {
    const el = phoneInputRef.value?.inputRef
    if (el && el.value !== value) el.value = value
  })
}

// The clinic (or, for callers that pass defaultCountry from a live form
// field — e.g. the clinic settings page's own country picker) can change
// after this component mounts; adopt it, but only while the field is
// still untouched — never yank the country out from under something the
// user already typed.
watch(clinicCountry, (c) => {
  if (c && !props.defaultCountry && !rawInput.value) {
    country.value = c
  }
})
watch(() => props.defaultCountry, (c) => {
  if (c && !rawInput.value) {
    country.value = c
  }
})

function syncFromModel(value: string) {
  syncingFromModel = true
  if (!value) {
    setRawInput('')
  } else if (value.startsWith('+')) {
    const parsed = parsePhoneNumberFromString(value)
    if (parsed?.country) {
      country.value = parsed.country
      setRawInput(parsed.formatNational())
    } else {
      setRawInput(value)
    }
  } else {
    // Legacy / non-E.164 value already on the record — show as stored,
    // keep whatever country is already selected.
    setRawInput(value)
  }
  syncingFromModel = false
}

watch(() => props.modelValue, syncFromModel, { immediate: true })

function emitFromRaw() {
  if (syncingFromModel) return
  if (!rawInput.value.trim()) {
    emit('update:modelValue', '')
    return
  }
  const parsed = parsePhoneNumberFromString(rawInput.value, country.value)
  emit('update:modelValue', parsed?.number ?? rawInput.value)
}

function onInput(value: string | number) {
  setRawInput(new AsYouType(country.value).input(String(value)))
  emitFromRaw()
}

function onBlur(event: FocusEvent) {
  touched.value = true
  emit('blur', event)
}

// Block disallowed characters at the keystroke itself, before they ever
// land in the DOM — a phone field should refuse letters outright, not
// accept them and silently correct a moment later. `beforeinput` fires
// pre-insertion with the text about to be inserted (`event.data`); typing
// is one character, paste/autocomplete/IME can be several. Deletions and
// other non-text input types carry no `data` and are always allowed.
// This is the primary defense; setRawInput's AsYouType correction above
// stays as a second layer for paths that bypass input events entirely
// (e.g. a browser extension or autofill setting .value directly).
const ALLOWED_PHONE_CHARS_RE = /^[0-9+\-() ]*$/
function onBeforeInput(event: InputEvent) {
  if (event.data != null && !ALLOWED_PHONE_CHARS_RE.test(event.data)) {
    event.preventDefault()
  }
}

// --- Country picker -----------------------------------------------------
const countryMenuOpen = ref(false)
const countrySearch = ref('')

const allCountries = computed(() => countryOptions(locale.value))
const filteredCountries = computed(() => {
  const q = countrySearch.value.trim().toLowerCase()
  if (!q) return allCountries.value
  // GitHub #142 (DF-141): the dropdown displays each option's own calling
  // code (`+{{ callingCodeFor(c.value) }}`) but search never matched it —
  // "961" or "+961" couldn't find Lebanon despite "+961" being right there
  // on the row. Normalize both sides (strip a leading "+") so a shared
  // prefix (e.g. "+1") still matches every country that uses it, not just
  // one.
  const qDigits = q.replace(/^\+/, '')
  return allCountries.value.filter(c =>
    c.label.toLowerCase().includes(q)
    || c.value.toLowerCase().includes(q)
    || (qDigits.length > 0 && callingCodeFor(c.value).startsWith(qDigits))
  )
})

function callingCodeFor(iso: string): string {
  try {
    return getCountryCallingCode(iso as CountryCode)
  } catch {
    return '—'
  }
}
const callingCode = computed(() => callingCodeFor(country.value))

function flag(iso: string): string {
  if (!/^[A-Z]{2}$/i.test(iso)) return '🏳️'
  return String.fromCodePoint(...[...iso.toUpperCase()].map(c => 127397 + c.charCodeAt(0)))
}
const flagEmoji = computed(() => flag(country.value))

function selectCountry(iso: string) {
  country.value = iso as CountryCode
  countryMenuOpen.value = false
  countrySearch.value = ''
  // Reformat whatever digits are already typed under the newly picked country.
  const digits = rawInput.value.replace(/\D/g, '')
  setRawInput(digits ? new AsYouType(country.value).input(digits) : '')
  emitFromRaw()
}

// GitHub #142: dismissing the popover without picking anything (click
// outside, Escape — both flow through UPopover's own `open` state, same
// as a real selection) used to leave `countrySearch` exactly as typed.
// Reopening then showed the same (often zero-result) filtered list
// instead of the full one — neither the selected country nor the phone
// number are touched here, only the search box.
watch(countryMenuOpen, (open) => {
  if (!open) countrySearch.value = ''
})

const showInvalid = computed(() =>
  touched.value && rawInput.value.trim().length > 0 && !isValidPhoneNumber(rawInput.value, country.value)
)

// GitHub #139 (DF-138): `isValid` is `showInvalid`'s own check minus the
// `touched` gate — a submit handler must be able to block a nonempty,
// invalid number even when the field was never blurred (paste, autofill,
// or an immediate submit right after typing). A parent can't reliably
// derive this from the emitted `modelValue` alone: `emitFromRaw` can emit
// an E.164-shaped string for a number libphonenumber can *parse* but
// still considers invalid (wrong length/pattern for its country) — the
// same distinction `showInvalid` already draws internally. Exposed so
// every call site gates its own submit the same way this component
// already gates its own red border, instead of re-deriving validity from
// a string that doesn't carry enough information on its own.
const isValid = computed(() =>
  rawInput.value.trim().length === 0 || isValidPhoneNumber(rawInput.value, country.value)
)

const placeholderText = computed(() => props.placeholder ?? t('shared.phoneInput.placeholder'))

// A submit-gate that rejects an invalid value needs to show the same red
// border `showInvalid` already renders on blur — without this, a reject
// triggered by an immediate submit (before the field was ever blurred)
// would block saving with no visible reason on the field itself.
function markTouched() {
  touched.value = true
}

defineExpose({ isValid, markTouched })
</script>

<template>
  <UInput
    ref="phoneInputRef"
    :model-value="rawInput"
    type="tel"
    inputmode="tel"
    autocomplete="tel"
    :dir="dir"
    :disabled="disabled"
    :required="required"
    :maxlength="maxlength"
    :placeholder="placeholderText"
    :color="showInvalid ? 'error' : undefined"
    class="w-full"
    :ui="{ base: 'ps-24' }"
    @update:model-value="onInput"
    @beforeinput="onBeforeInput"
    @blur="onBlur"
  >
    <template #leading>
      <UPopover
        v-model:open="countryMenuOpen"
        :ui="{ content: 'w-72' }"
      >
        <button
          type="button"
          class="flex items-center gap-1 text-sm text-muted hover:text-default transition-colors disabled:opacity-50 disabled:cursor-not-allowed"
          :disabled="disabled"
          :aria-label="`${flagEmoji} +${callingCode} — ${t('shared.phoneInput.selectCountry')}`"
        >
          <span class="text-base leading-none">{{ flagEmoji }}</span>
          <span class="tnum">+{{ callingCode }}</span>
          <UIcon
            name="i-lucide-chevron-down"
            class="w-3 h-3"
          />
        </button>
        <template #content>
          <div class="w-72 p-2">
            <UInput
              v-model="countrySearch"
              icon="i-lucide-search"
              size="sm"
              :placeholder="t('shared.phoneInput.searchCountry')"
              class="w-full mb-2"
            />
            <div class="max-h-64 overflow-y-auto -mx-1">
              <button
                v-for="c in filteredCountries"
                :key="c.value"
                type="button"
                class="flex items-center gap-2 w-full px-2 py-1.5 rounded text-sm text-start hover:bg-elevated transition-colors"
                :class="c.value === country ? 'bg-primary/10 text-primary-accent' : 'text-default'"
                @click="selectCountry(c.value)"
              >
                <span class="text-base leading-none">{{ flag(c.value) }}</span>
                <span class="flex-1 truncate">{{ c.label }}</span>
                <span class="text-muted tnum text-xs">+{{ callingCodeFor(c.value) }}</span>
              </button>
              <p
                v-if="filteredCountries.length === 0"
                class="text-caption text-muted text-center py-3"
              >
                {{ t('common.noResults') }}
              </p>
            </div>
          </div>
        </template>
      </UPopover>
    </template>
  </UInput>
</template>
