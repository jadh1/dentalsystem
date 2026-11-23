import { CalendarDate } from '@internationalized/date'
import { mountSuspended } from '@nuxt/test-utils/runtime'
import { describe, expect, it } from 'vitest'
import { nextTick } from 'vue'
import { UCalendar } from '#components'
import DateRangePicker from '~/components/shared/DateRangePicker.vue'

async function mountPicker(props: Record<string, unknown>) {
  return mountSuspended(DateRangePicker, { props, attachTo: document.body })
}

describe('DateRangePicker', () => {
  it('shows the placeholder when both bounds are null', async () => {
    const wrapper = await mountPicker({ modelValue: { from: null, to: null }, placeholder: 'Pick a range' })
    expect(wrapper.text()).toContain('Pick a range')
  })

  it('shows both ISO bounds in the trigger when set', async () => {
    const wrapper = await mountPicker({ modelValue: { from: '2026-01-01', to: '2026-01-31' } })
    expect(wrapper.text()).toContain('2026-01-01')
    expect(wrapper.text()).toContain('2026-01-31')
  })

  it('emits update:modelValue with the ISO range UCalendar selects', async () => {
    const wrapper = await mountPicker({ modelValue: { from: null, to: null } })
    await wrapper.find('button').trigger('click')
    await nextTick()
    const calendar = wrapper.findComponent(UCalendar)
    expect(calendar.exists()).toBe(true)
    await calendar.vm.$emit('update:modelValue', { start: new CalendarDate(2026, 1, 1), end: new CalendarDate(2026, 1, 31) })
    expect(wrapper.emitted('update:modelValue')?.[0]).toEqual([{ from: '2026-01-01', to: '2026-01-31' }])
  })

  it('emits both bounds null when the calendar range is cleared', async () => {
    const wrapper = await mountPicker({ modelValue: { from: '2026-01-01', to: '2026-01-31' } })
    await wrapper.find('button').trigger('click')
    await nextTick()
    const calendar = wrapper.findComponent(UCalendar)
    await calendar.vm.$emit('update:modelValue', null)
    expect(wrapper.emitted('update:modelValue')?.[0]).toEqual([{ from: null, to: null }])
  })
})
