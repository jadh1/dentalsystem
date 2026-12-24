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
 *
 * Asserts against the `useApi().post` mock directly, not a
 * `usePayments()`/`useInvoices()`-level spy (CI repair, 2026-12-24):
 * both are module-layer-only auto-imports, and `vi.stubGlobal` does
 * not reliably intercept their call sites for these specific
 * components in this test runtime -- the real composables run
 * instead, which still call through this same `api.post` mock
 * internally (`usePayments.ts`'s `claimStagedCollection`,
 * `useInvoices.ts`'s `recordPayment`), so asserting on the real
 * endpoint/payload exercises the same "which path did it take"
 * question without depending on that interception. Same root cause
 * and fix as the sibling payments suite above.
 */

const stubs = {
  UModal: defineComponent({
    setup(_props, { slots }) {
      return () => h('div', [slots.body?.(), slots.footer?.()])
    }
  })
}

const postMock = vi.fn()
mockNuxtImport('useApi', () => () => ({
  get: vi.fn(async () => ({ data: [] })),
  post: postMock,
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

describe('InvoiceCollectModal — staged collection branch (F6 Task 31)', () => {
  beforeEach(() => {
    postMock.mockReset()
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

  it('posts to staged-collections, never to the invoice payments endpoint, for direct_debit', async () => {
    postMock.mockResolvedValue({ data: { id: 'staged-1', status: 'pending' } })
    const wrapper = await mountModal()

    await wrapper.findAll('button').find(b => b.text().includes('payments.methods.direct_debit'))!.trigger('click')
    await flushPromises()

    const submitBtn = wrapper.findAll('button').find(b => b.text().includes('shared.collect.stage'))
    expect(submitBtn, 'submit button (staged copy)').toBeDefined()
    await submitBtn!.trigger('click')
    await flushPromises()

    expect(postMock).toHaveBeenCalledTimes(1)
    expect(postMock).toHaveBeenCalledWith(
      '/api/v1/payments/staged-collections',
      expect.objectContaining({
        patient_id: 'patient-1',
        method: 'direct_debit',
        amount: 100,
        allocations: [{ target_type: 'on_account', amount: 100 }]
      }),
      expect.anything()
    )
  })

  it('posts to the invoice payments endpoint, never to staged-collections, for cash', async () => {
    postMock.mockResolvedValue({ data: { id: 'link-1', payment_id: 'pay-1' } })
    const wrapper = await mountModal()
    // Default method is cash -- no click needed.

    const submitBtn = wrapper.findAll('button').find(b => b.text().includes('invoice.collect.submit'))
    expect(submitBtn).toBeDefined()
    await submitBtn!.trigger('click')
    await flushPromises()

    expect(postMock).toHaveBeenCalledTimes(1)
    expect(postMock).toHaveBeenCalledWith(
      '/api/v1/billing/invoices/invoice-1/payments',
      expect.objectContaining({ method: 'cash' }),
      expect.anything()
    )
  })
})
