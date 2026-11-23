import { CalendarDate } from '@internationalized/date'
import { mountSuspended } from '@nuxt/test-utils/runtime'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { nextTick } from 'vue'
import { UCalendar, UPopover } from '#components'
import FilterDateRange from '~/components/shared/FilterDateRange.vue'

/**
 * Characterization tests for the preset/clear/apply contract that must
 * survive the native-input -> UCalendar swap untouched: same presets,
 * same emitted `{from,to}` shape, same open/close behavior. Buttons are
 * found by `data-testid`, not translated text — vue-i18n's lazy-loaded
 * locale messages are not guaranteed to resolve inside this test
 * environment, and a key that renders as a raw key would silently break
 * text-based lookups.
 *
 * UPopover's `#content` is Teleported to `document.body`, outside
 * `wrapper.element`'s subtree — DOM-scoped VTU queries (`find`/`findAll`)
 * never see it, so teleported buttons are clicked via `document` and a
 * real DOM `.click()` instead.
 */

async function mountFilter(modelValue: { from: string | null, to: string | null }) {
  return mountSuspended(FilterDateRange, { props: { modelValue }, attachTo: document.body })
}

async function clickTestId(id: string) {
  const el = document.body.querySelector(`[data-testid="${id}"]`) as HTMLElement | null
  if (!el) throw new Error(`No element with data-testid="${id}"`)
  el.click()
  await nextTick()
}

describe('FilterDateRange presets', () => {
  beforeEach(() => {
    vi.useFakeTimers()
    vi.setSystemTime(new Date('2026-03-15T10:00:00'))
  })

  afterEach(() => {
    vi.useRealTimers()
  })

  it('today preset applies as from=to=today, then closes on Apply', async () => {
    const wrapper = await mountFilter({ from: null, to: null })
    await wrapper.find('button').trigger('click')
    await nextTick()
    await clickTestId('filter-date-range-preset-today')
    await clickTestId('filter-date-range-apply')
    expect(wrapper.emitted('update:modelValue')?.[0]).toEqual([{ from: '2026-03-15', to: '2026-03-15' }])
    expect(wrapper.findComponent(UPopover).props('open')).toBe(false)
  })

  it('last7 preset applies as the trailing 7-day window', async () => {
    const wrapper = await mountFilter({ from: null, to: null })
    await wrapper.find('button').trigger('click')
    await nextTick()
    await clickTestId('filter-date-range-preset-last7')
    await clickTestId('filter-date-range-apply')
    expect(wrapper.emitted('update:modelValue')?.[0]).toEqual([{ from: '2026-03-09', to: '2026-03-15' }])
  })

  it('last30 preset applies as the trailing 30-day window', async () => {
    const wrapper = await mountFilter({ from: null, to: null })
    await wrapper.find('button').trigger('click')
    await nextTick()
    await clickTestId('filter-date-range-preset-last30')
    await clickTestId('filter-date-range-apply')
    expect(wrapper.emitted('update:modelValue')?.[0]).toEqual([{ from: '2026-02-14', to: '2026-03-15' }])
  })

  it('thisMonth preset applies from the 1st of the current month', async () => {
    const wrapper = await mountFilter({ from: null, to: null })
    await wrapper.find('button').trigger('click')
    await nextTick()
    await clickTestId('filter-date-range-preset-thisMonth')
    await clickTestId('filter-date-range-apply')
    expect(wrapper.emitted('update:modelValue')?.[0]).toEqual([{ from: '2026-03-01', to: '2026-03-15' }])
  })

  it('thisQuarter preset applies from the 1st of the current quarter', async () => {
    const wrapper = await mountFilter({ from: null, to: null })
    await wrapper.find('button').trigger('click')
    await nextTick()
    await clickTestId('filter-date-range-preset-thisQuarter')
    await clickTestId('filter-date-range-apply')
    expect(wrapper.emitted('update:modelValue')?.[0]).toEqual([{ from: '2026-01-01', to: '2026-03-15' }])
  })

  it('thisYear preset applies from Jan 1st', async () => {
    const wrapper = await mountFilter({ from: null, to: null })
    await wrapper.find('button').trigger('click')
    await nextTick()
    await clickTestId('filter-date-range-preset-thisYear')
    await clickTestId('filter-date-range-apply')
    expect(wrapper.emitted('update:modelValue')?.[0]).toEqual([{ from: '2026-01-01', to: '2026-03-15' }])
  })

  it('Clear emits both bounds null and closes without requiring Apply', async () => {
    const wrapper = await mountFilter({ from: '2026-01-01', to: '2026-01-31' })
    await wrapper.find('button').trigger('click')
    await nextTick()
    await clickTestId('filter-date-range-clear')
    expect(wrapper.emitted('update:modelValue')?.[0]).toEqual([{ from: null, to: null }])
    expect(wrapper.findComponent(UPopover).props('open')).toBe(false)
  })
})

describe('FilterDateRange calendar selection (the native-input replacement)', () => {
  it('selecting a range on the UCalendar sets the draft, applied on Apply', async () => {
    const wrapper = await mountFilter({ from: null, to: null })
    await wrapper.find('button').trigger('click')
    await nextTick()
    const calendar = wrapper.findComponent(UCalendar)
    expect(calendar.exists()).toBe(true)
    await calendar.vm.$emit('update:modelValue', { start: new CalendarDate(2026, 3, 1), end: new CalendarDate(2026, 3, 10) })
    await clickTestId('filter-date-range-apply')
    expect(wrapper.emitted('update:modelValue')?.[0]).toEqual([{ from: '2026-03-01', to: '2026-03-10' }])
  })

  it('no longer renders a native date input', async () => {
    const wrapper = await mountFilter({ from: null, to: null })
    await wrapper.find('button').trigger('click')
    await nextTick()
    expect(document.body.querySelector('input[type="date"]')).toBeNull()
  })
})
