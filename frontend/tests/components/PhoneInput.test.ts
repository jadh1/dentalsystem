import { mountSuspended } from '@nuxt/test-utils/runtime'
import { describe, expect, it } from 'vitest'
import PhoneInput from '~/components/shared/PhoneInput.vue'

// GitHub #139 (DF-138): a shared submit-gate needs the component itself
// to expose whether its current value is valid — a parent can't reliably
// re-derive this from the emitted `modelValue` string alone (it can be
// E.164-shaped for a number libphonenumber parses but still considers
// invalid; see `showInvalid`'s own identical check inside the component).

describe('PhoneInput.vue exposed validity', () => {
  it('is valid when the field is empty', async () => {
    const wrapper = await mountSuspended(PhoneInput, {
      props: { modelValue: '', defaultCountry: 'LB' }
    })
    expect(wrapper.vm.isValid).toBe(true)
  })

  it('is valid for a real, complete Lebanese local number', async () => {
    const wrapper = await mountSuspended(PhoneInput, {
      props: { modelValue: '', defaultCountry: 'LB' }
    })
    const input = wrapper.find('input[type="tel"]')
    await input.setValue('03123456')
    expect(wrapper.vm.isValid).toBe(true)
  })

  it('is invalid for an incomplete number, even before blur', async () => {
    const wrapper = await mountSuspended(PhoneInput, {
      props: { modelValue: '', defaultCountry: 'LB' }
    })
    const input = wrapper.find('input[type="tel"]')
    await input.setValue('123')
    // Never blurred — `showInvalid` (the red-border UI check) would stay
    // false here, but `isValid` (the submit-gate check) must not.
    expect(wrapper.vm.isValid).toBe(false)
  })

  it('markTouched() exists and does not throw', async () => {
    const wrapper = await mountSuspended(PhoneInput, {
      props: { modelValue: '', defaultCountry: 'LB' }
    })
    expect(() => wrapper.vm.markTouched()).not.toThrow()
  })
})
