import { Time } from '@internationalized/date'
import { mountSuspended } from '@nuxt/test-utils/runtime'
import { describe, expect, it } from 'vitest'
import { UInputTime } from '#components'
import TimePicker from '~/components/shared/TimePicker.vue'

async function mountPicker(props: Record<string, unknown>) {
  return mountSuspended(TimePicker, { props })
}

describe('TimePicker', () => {
  it('passes the ISO HH:mm value through to UInputTime as a Time', async () => {
    const wrapper = await mountPicker({ modelValue: '09:30' })
    const input = wrapper.findComponent(UInputTime)
    expect(input.exists()).toBe(true)
    expect(input.props('modelValue')).toEqual(new Time(9, 30))
  })

  it('emits update:modelValue as HH:mm when UInputTime changes', async () => {
    const wrapper = await mountPicker({ modelValue: null })
    const input = wrapper.findComponent(UInputTime)
    await input.vm.$emit('update:modelValue', new Time(14, 5))
    expect(wrapper.emitted('update:modelValue')?.[0]).toEqual(['14:05'])
  })

  it('emits null when UInputTime is cleared', async () => {
    const wrapper = await mountPicker({ modelValue: '09:30' })
    const input = wrapper.findComponent(UInputTime)
    await input.vm.$emit('update:modelValue', undefined)
    expect(wrapper.emitted('update:modelValue')?.[0]).toEqual([null])
  })
})
