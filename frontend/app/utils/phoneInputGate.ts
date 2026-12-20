/**
 * GitHub #139 (DF-138): a shared submit-time gate for every `PhoneInput`
 * consumer. `PhoneInput.vue` exposes `{ isValid, markTouched }` via
 * `defineExpose` — this is the one place that reads it, so every call
 * site checks phone validity the same way instead of re-deriving it
 * (unreliably — see `PhoneInput.vue`'s own docstring on why a plain
 * string check isn't enough) from the bound `v-model` value.
 */

export interface PhoneInputHandle {
  isValid: boolean
  markTouched: () => void
}

/**
 * True when `handle` is absent, or its field is empty/valid. False when
 * it's a nonempty, invalid number — and in that case marks the field
 * touched so its red-border feedback appears immediately, even on an
 * immediate submit that never blurred the field.
 *
 * Call at the very top of a submit handler, before any API call:
 * ```ts
 * const phoneRef = useTemplateRef<PhoneInputHandle>('phoneRef')
 * if (!checkPhoneValid(phoneRef.value)) {
 *   toast.add({ title: t('validation.phone'), color: 'error' })
 *   return
 * }
 * ```
 */
export function checkPhoneValid(handle: PhoneInputHandle | null | undefined): boolean {
  if (!handle || handle.isValid) return true
  handle.markTouched()
  return false
}
