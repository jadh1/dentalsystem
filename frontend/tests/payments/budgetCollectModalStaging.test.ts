import { defineComponent, h } from 'vue'
import { flushPromises } from '@vue/test-utils'
import { mockNuxtImport, mountSuspended } from '@nuxt/test-utils/runtime'
import { beforeEach, describe, expect, it, vi } from 'vitest'
// Module-layer Vue SFC, same convention as
// tests/treasury/treasuryAccountSwitch.test.ts.
import BudgetCollectModal from '../../module_layers/payments/frontend/components/BudgetCollectModal.vue'

/**
 * F6 Task 31: BudgetCollectModal must stage (claim), never record
 * directly, a bank_transfer/direct_debit payment -- the backend
 * chokepoint (payments.workflow.record_payment) rejects those two
 * methods without a valid StagedCollection id. Confirming the claim
 * once the transfer actually clears is a separate action (Task 32),
 * never this modal's own submit.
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

// `usePayments` is a module-layer-only auto-import -- the compiled call
// site is a bare global reference, same reasoning as
// treasuryAccountSwitch.test.ts's `useTreasury` stub.
const { createMock, claimMock } = vi.hoisted(() => ({
  createMock: vi.fn(),
  claimMock: vi.fn()
}))
function stubUsePayments() {
  vi.stubGlobal('usePayments', () => ({
    create: createMock,
    claimStagedCollection: claimMock,
    cancelStagedCollection: vi.fn()
  }))
}
stubUsePayments()

describe('BudgetCollectModal — staged collection branch (F6 Task 31)', () => {
  beforeEach(() => {
    stubUsePayments()
    createMock.mockReset()
    claimMock.mockReset()
  })

  async function mountModal() {
    const wrapper = await mountSuspended(BudgetCollectModal, {
      global: { stubs },
      props: {
        open: false,
        budgetId: 'budget-1',
        patientId: 'patient-1',
        pendingAmount: 100
      }
    })
    await wrapper.setProps({ open: true })
    await flushPromises()
    return wrapper
  }

  it('calls claimStagedCollection, never create, for bank_transfer', async () => {
    claimMock.mockResolvedValue({ id: 'staged-1', status: 'pending' })
    const wrapper = await mountModal()

    await wrapper.findAll('button').find(b => b.text().includes('payments.methods.bank_transfer'))!.trigger('click')
    await flushPromises()

    // Staged copy always wins over the caller's submit-label (see
    // CollectAmountModal's own submitText computed) -- "$100" alone
    // would also match the "quickFull · $100" shortcut button above it.
    const submitBtn = wrapper.findAll('button').find(b => b.text().includes('shared.collect.stage'))
    expect(submitBtn, 'submit button (staged copy)').toBeDefined()
    await submitBtn!.trigger('click')
    await flushPromises()

    expect(claimMock).toHaveBeenCalledTimes(1)
    expect(claimMock).toHaveBeenCalledWith(
      expect.objectContaining({
        patient_id: 'patient-1',
        method: 'bank_transfer',
        amount: 100
      })
    )
    expect(createMock).not.toHaveBeenCalled()
  })

  it('calls create, never claimStagedCollection, for cash', async () => {
    createMock.mockResolvedValue({ id: 'pay-1' })
    const wrapper = await mountModal()
    // Default method is cash -- no click needed.

    const submitBtn = wrapper.findAll('button').find(b => b.text().includes('payments.budgetCollect.submit'))
    expect(submitBtn).toBeDefined()
    await submitBtn!.trigger('click')
    await flushPromises()

    expect(createMock).toHaveBeenCalledTimes(1)
    expect(claimMock).not.toHaveBeenCalled()
  })
})
