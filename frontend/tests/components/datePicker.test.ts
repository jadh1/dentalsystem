import { CalendarDate } from '@internationalized/date'
import { mountSuspended } from '@nuxt/test-utils/runtime'
import { describe, expect, it } from 'vitest'
import { nextTick } from 'vue'
import { UCalendar } from '#components'
import DatePicker from '~/components/shared/DatePicker.vue'

async function mountPicker(props: Record<string, unknown>) {
  return mountSuspended(DatePicker, { props, attachTo: document.body })
}

describe('DatePicker', () => {
  it('shows the placeholder when modelValue is null', async () => {
    const wrapper = await mountPicker({ modelValue: null, placeholder: 'Pick a date' })
    expect(wrapper.text()).toContain('Pick a date')
  })

  it('shows the ISO value in the trigger when set', async () => {
    const wrapper = await mountPicker({ modelValue: '2026-03-05' })
    expect(wrapper.text()).toContain('2026-03-05')
  })

  it('emits update:modelValue with the ISO date UCalendar selects', async () => {
    const wrapper = await mountPicker({ modelValue: null })
    await wrapper.find('button').trigger('click')
    await nextTick()
    const calendar = wrapper.findComponent(UCalendar)
    expect(calendar.exists()).toBe(true)
    await calendar.vm.$emit('update:modelValue', new CalendarDate(2026, 3, 5))
    expect(wrapper.emitted('update:modelValue')?.[0]).toEqual(['2026-03-05'])
  })

  it('emits null when the calendar is cleared', async () => {
    const wrapper = await mountPicker({ modelValue: '2026-03-05' })
    await wrapper.find('button').trigger('click')
    await nextTick()
    const calendar = wrapper.findComponent(UCalendar)
    await calendar.vm.$emit('update:modelValue', undefined)
    expect(wrapper.emitted('update:modelValue')?.[0]).toEqual([null])
  })

  it('emits today\'s ISO date when the today shortcut is used', async () => {
    const wrapper = await mountPicker({ modelValue: null })
    await wrapper.find('button').trigger('click')
    await nextTick()
    // UPopover's #content is Teleported to document.body, outside
    // wrapper.element's subtree — DOM-scoped queries need to go through
    // document directly rather than wrapper.find/findAll.
    const todayBtn = document.body.querySelector('[data-testid="date-picker-today"]') as HTMLElement | null
    expect(todayBtn).toBeTruthy()
    todayBtn!.click()
    await nextTick()
    const emitted = wrapper.emitted('update:modelValue')?.[0]?.[0] as string
    expect(emitted).toMatch(/^\d{4}-\d{2}-\d{2}$/)
  })

  it('disables the trigger button when disabled is set', async () => {
    const wrapper = await mountPicker({ modelValue: null, disabled: true })
    expect(wrapper.find('button').attributes('disabled')).toBeDefined()
  })
})
