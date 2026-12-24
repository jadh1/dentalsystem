import { defineComponent, h } from 'vue'
import { flushPromises } from '@vue/test-utils'
import { mockNuxtImport, mountSuspended } from '@nuxt/test-utils/runtime'
import { beforeEach, describe, expect, it, vi } from 'vitest'
// Module-layer Vue SFC, same convention as
// tests/treasury/treasuryAccountSwitch.test.ts /
// tests/payments/budgetCollectModalStaging.test.ts.
import InvoiceCollectModal from '../../module_layers/billing/frontend/components/InvoiceCollectModal.vue'

/**
 * F6 Task 31: InvoiceCollectModal must stage (claim), never record
 * directly through billing's own orchestrator, a bank_transfer/
 * direct_debit payment -- same rule as BudgetCollectModal
 * (tests/payments/budgetCollectModalStaging.test.ts). Confirming the
 * claim once the transfer actually clears is a separate action
 * (Task 32), never this modal's own submit.
 */

const stubs = {
  UModal: defineComponent({
    setup(_props, { slots }) {
      return () => h('div', [slots.body?.(), slots.footer?.()])
    }
  })
}

mockNuxtImport('useApi', () => () => ({
  get: vi.fn(async () => ({ data: [] })),
  post: vi.fn(),
  patch: vi.fn(),
  put: vi.fn(),
  del: vi.fn(),
  raw: vi.fn()
}))
mockNuxtImport('useI18n', () => () => ({
  t: (key: string, params?: Record<string, unknown>) =>
    params ? `${key}:${JSON.stringify(params)}` : key
}))
mockNuxtImport('useCurrency', () => () => ({
  format: (v: unknown) => `$${v}`,
  decimals: () => 2,
  step: () => '0.01',
  currency: { value: 'USD' }
}))
mockNuxtImport('useClinic', () => () => ({ currentClinic: { value: { timezone: 'UTC' } } }))
mockNuxtImport('useClinicCountry', () => () => ({ value: null }))
mockNuxtImport('useModules', () => () => ({ modules: { value: [] } }))
mockNuxtImport('useToast', () => () => ({ add: vi.fn() }))

// Both `useInvoices` and `usePayments` are module-layer-only
// auto-imports here -- bare global references at the compiled call
// site, same reasoning as `useTreasury`/`usePayments` in the sibling
// suites above.
const { recordPaymentMock, claimMock } = vi.hoisted(() => ({
  recordPaymentMock: vi.fn(),
  claimMock: vi.fn()
}))
function stubComposables() {
  vi.stubGlobal('useInvoices', () => ({ recordPayment: recordPaymentMock }))
  vi.stubGlobal('usePayments', () => ({
    claimStagedCollection: claimMock,
    create: vi.fn(),
    cancelStagedCollection: vi.fn()
  }))
}
stubComposables()

describe('InvoiceCollectModal — staged collection branch (F6 Task 31)', () => {
  beforeEach(() => {
    stubComposables()
    recordPaymentMock.mockReset()
    claimMock.mockReset()
  })

  async function mountModal() {
    const wrapper = await mountSuspended(InvoiceCollectModal, {
      global: { stubs },
      props: {
        open: false,
        invoiceId: 'invoice-1',
        patientId: 'patient-1',
        balanceDue: 100,
        total: 100
      }
    })
    await wrapper.setProps({ open: true })
    await flushPromises()
    return wrapper
  }

  it('calls claimStagedCollection, never the billing recordPayment orchestrator, for direct_debit', async () => {
    claimMock.mockResolvedValue({ id: 'staged-1', status: 'pending' })
    const wrapper = await mountModal()

    await wrapper.findAll('button').find(b => b.text().includes('payments.methods.direct_debit'))!.trigger('click')
    await flushPromises()

    const submitBtn = wrapper.findAll('button').find(b => b.text().includes('shared.collect.stage'))
    expect(submitBtn, 'submit button (staged copy)').toBeDefined()
    await submitBtn!.trigger('click')
    await flushPromises()

    expect(claimMock).toHaveBeenCalledTimes(1)
    expect(claimMock).toHaveBeenCalledWith(
      expect.objectContaining({
        patient_id: 'patient-1',
        method: 'direct_debit',
        amount: 100,
        allocations: [{ target_type: 'on_account', amount: 100 }]
      })
    )
    expect(recordPaymentMock).not.toHaveBeenCalled()
  })

  it('calls the billing recordPayment orchestrator, never claimStagedCollection, for cash', async () => {
    recordPaymentMock.mockResolvedValue({ id: 'link-1', payment_id: 'pay-1' })
    const wrapper = await mountModal()
    // Default method is cash -- no click needed.

    const submitBtn = wrapper.findAll('button').find(b => b.text().includes('invoice.collect.submit'))
    expect(submitBtn).toBeDefined()
    await submitBtn!.trigger('click')
    await flushPromises()

    expect(recordPaymentMock).toHaveBeenCalledTimes(1)
    expect(claimMock).not.toHaveBeenCalled()
  })
})
