import { flushPromises } from '@vue/test-utils'
import { mockNuxtImport, mountSuspended } from '@nuxt/test-utils/runtime'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { defineComponent, h } from 'vue'
// Module-layer Vue SFCs are imported through the `module_layers/<name>`
// symlink, matching the convention in tests/payments/refundConfirmModal.test.ts
// and tests/treasury/treasuryAccountSwitch.test.ts.
import AccountingExportPage from '../../module_layers/accounting_export/frontend/pages/accounting-export.vue'

function preview(total: string) {
  return {
    invoice_count: 1,
    payment_count: 1,
    total_base: total,
    total_cuota: '0',
    total,
    sample_invoices: [],
    sample_payments: []
  }
}

function deferred<T>() {
  let resolve!: (v: T) => void
  let reject!: (e: unknown) => void
  const promise = new Promise<T>((res, rej) => {
    resolve = res
    reject = rej
  })
  return { promise, resolve, reject }
}

// `useAccountingExport` is a module-layer-only auto-import — its compiled
// call site resolves to a real static import of this file, not `#imports`,
// so `vi.mock` against the same resolved path is what actually intercepts
// it (confirmed directly; `vi.stubGlobal` silently let the real composable
// run in an earlier attempt at the equivalent treasury test).
const previewMock = vi.fn()
const downloadMock = vi.fn()
vi.mock('../../module_layers/accounting_export/frontend/composables/useAccountingExport', () => ({
  useAccountingExport: () => ({ preview: previewMock, download: downloadMock })
}))
mockNuxtImport('usePermissions', () => () => ({ can: () => true }))
mockNuxtImport('useI18n', () => () => ({ t: (key: string) => key }))

// USelect pulls in Reka UI's floating-ui/portal machinery — not worth
// fighting in a unit test (same reasoning as refundConfirmModal.test.ts).
const stubs = {
  USelect: defineComponent({
    props: ['modelValue', 'items'],
    emits: ['update:modelValue'],
    setup(props, { emit }) {
      return () => h(
        'select',
        {
          value: props.modelValue,
          onChange: (e: Event) => emit('update:modelValue', (e.target as HTMLSelectElement).value)
        },
        (props.items ?? []).map((i: { value: string, label: string }) =>
          h('option', { key: i.value, value: i.value }, i.label))
      )
    }
  })
}

async function selectPreset(wrapper: Awaited<ReturnType<typeof mountSuspended>>, value: string) {
  await wrapper.find('select').setValue(value)
  await flushPromises()
}

function clickButton(wrapper: Awaited<ReturnType<typeof mountSuspended>>, text: string) {
  return wrapper.findAll('button').find(b => b.text().includes(text))!.trigger('click')
}

describe('accounting-export.vue preview/download binding (GitHub #200)', () => {
  beforeEach(() => {
    previewMock.mockReset()
    downloadMock.mockReset()
  })

  it('disables download until a preview for the current selection has succeeded', async () => {
    const wrapper = await mountSuspended(AccountingExportPage, { global: { stubs } })
    expect(wrapper.findAll('button').find(b => b.text().includes('accountingExport.actions.download'))!.attributes('disabled')).toBeDefined()

    previewMock.mockResolvedValueOnce({ data: preview('100') })
    await clickButton(wrapper, 'accountingExport.actions.preview')
    await flushPromises()

    expect(wrapper.findAll('button').find(b => b.text().includes('accountingExport.actions.download'))!.attributes('disabled')).toBeUndefined()
  })

  it('changing the preset after a successful preview disables download again (no stale match)', async () => {
    previewMock.mockResolvedValueOnce({ data: preview('100') })
    const wrapper = await mountSuspended(AccountingExportPage, { global: { stubs } })
    await clickButton(wrapper, 'accountingExport.actions.preview')
    await flushPromises()
    expect(wrapper.findAll('button').find(b => b.text().includes('accountingExport.actions.download'))!.attributes('disabled')).toBeUndefined()

    await selectPreset(wrapper, 'currentMonth')

    expect(wrapper.findAll('button').find(b => b.text().includes('accountingExport.actions.download'))!.attributes('disabled')).toBeDefined()
    expect(wrapper.text()).not.toContain('100')
  })

  it('a failed refresh preview disables download and shows an error instead of the old totals', async () => {
    previewMock.mockResolvedValueOnce({ data: preview('100') })
    const wrapper = await mountSuspended(AccountingExportPage, { global: { stubs } })
    await clickButton(wrapper, 'accountingExport.actions.preview')
    await flushPromises()
    expect(wrapper.text()).toContain('100')

    previewMock.mockRejectedValueOnce(new Error('network down'))
    await clickButton(wrapper, 'accountingExport.actions.preview')
    await flushPromises()

    expect(wrapper.text()).not.toContain('100')
    expect(wrapper.text()).toContain('network down')
    expect(wrapper.findAll('button').find(b => b.text().includes('accountingExport.actions.download'))!.attributes('disabled')).toBeDefined()
  })

  it('a response that arrives after the selection changed mid-flight is discarded, not shown under the new selection', async () => {
    const inFlight = deferred<{ data: ReturnType<typeof preview> }>()
    previewMock.mockReturnValueOnce(inFlight.promise)
    const wrapper = await mountSuspended(AccountingExportPage, { global: { stubs } })
    await clickButton(wrapper, 'accountingExport.actions.preview')
    await flushPromises()

    // The user changes the selection before that request ever resolves.
    await selectPreset(wrapper, 'currentMonth')

    // The stale, now-superseded response finally arrives.
    inFlight.resolve({ data: preview('100') })
    await flushPromises()

    expect(wrapper.text()).not.toContain('100')
    expect(wrapper.findAll('button').find(b => b.text().includes('accountingExport.actions.download'))!.attributes('disabled')).toBeDefined()
  })

  it('an incomplete custom range disables preview instead of defaulting to unbounded', async () => {
    const wrapper = await mountSuspended(AccountingExportPage, { global: { stubs } })
    await selectPreset(wrapper, 'custom')

    expect(wrapper.findAll('button').find(b => b.text().includes('accountingExport.actions.preview'))!.attributes('disabled')).toBeDefined()
    expect(previewMock).not.toHaveBeenCalled()
  })

  it('"all time" is a distinct, explicit selection that enables preview with no date bounds', async () => {
    previewMock.mockResolvedValueOnce({ data: preview('999') })
    const wrapper = await mountSuspended(AccountingExportPage, { global: { stubs } })
    await selectPreset(wrapper, 'allTime')

    expect(wrapper.findAll('button').find(b => b.text().includes('accountingExport.actions.preview'))!.attributes('disabled')).toBeUndefined()
    await clickButton(wrapper, 'accountingExport.actions.preview')
    await flushPromises()

    expect(previewMock).toHaveBeenCalledWith({
      date_from: undefined,
      date_to: undefined,
      period_basis: 'invoice'
    })
  })
})
