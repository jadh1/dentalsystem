import { defineComponent, h } from 'vue'
import { flushPromises } from '@vue/test-utils'
import { mockNuxtImport, mountSuspended } from '@nuxt/test-utils/runtime'
import { beforeEach, describe, expect, it, vi } from 'vitest'
// Module-layer Vue SFC, same convention as
// tests/payments/confirmStagedCollectionModal.test.ts.
import ConfirmSettlementModal from '../../module_layers/treasury/frontend/components/ConfirmSettlementModal.vue'

/**
 * F6 Task 33: confirming a settlement must call the exact same
 * chokepoint the backend exposes (useTreasury().confirmSettlement),
 * with an explicit list of selected pending entries — never an
 * implicit "settle everything in this account."
 */

const stubs = {
  UModal: defineComponent({
    setup(_props, { slots }) {
      return () => h('div', [slots.body?.(), slots.footer?.()])
    }
  })
}

mockNuxtImport('useI18n', () => () => ({ t: (key: string) => key }))
mockNuxtImport('useCurrency', () => () => ({ format: (v: unknown) => `$${v}` }))
mockNuxtImport('useToast', () => () => ({ add: vi.fn() }))

const { statementMock, confirmSettlementMock } = vi.hoisted(() => ({
  statementMock: vi.fn(),
  confirmSettlementMock: vi.fn()
}))
function stubUseTreasury() {
  vi.stubGlobal('useTreasury', () => ({
    statement: statementMock,
    confirmSettlement: confirmSettlementMock
  }))
}
stubUseTreasury()
// Defense-in-depth (same CI flake class as tests/treasury/treasuryAccountSwitch.test.ts's
// own documented 2026-12-22 finding): if the stubGlobal binding above isn't active on some
// run, the real composable's own api.get/post calls land here instead of a real socket.
mockNuxtImport('useApi', () => () => ({
  get: vi.fn(async (url: string) => {
    const entries = url.match(/^\/api\/v1\/treasury\/accounts\/([^/]+)\/entries/)
    if (entries) return { data: await statementMock(entries[1]) }
    throw new Error(`useApi fallback mock: unexpected GET ${url}`)
  }),
  post: vi.fn(async (url: string, body: Record<string, unknown>) => {
    if (url === '/api/v1/treasury/settlements') {
      return {
        data: await confirmSettlementMock({
          idempotencyKey: body.idempotency_key,
          cardClearingAccountId: body.card_clearing_account_id,
          bankAccountId: body.bank_account_id,
          selections: body.selections,
          feeAmount: body.fee_amount
        })
      }
    }
    throw new Error(`useApi fallback mock: unexpected POST ${url}`)
  }),
  patch: vi.fn(),
  put: vi.fn(),
  del: vi.fn(),
  raw: vi.fn()
}))

function account(id: string, name: string, kind: string) {
  return { id, name, kind, opening_balance: '0.00', is_active: true, balance: '0.00', currency: 'USD', is_default: false }
}

function pendingEntry(id: string, amount: string) {
  return {
    id,
    account_id: 'clearing-1',
    group_id: 'g',
    kind: 'payment_in',
    amount,
    at: '2026-01-01T00:00:00Z',
    memo: null,
    fx_rate: null,
    counter_amount: null,
    counter_currency: null,
    status: 'pending'
  }
}

const accounts = [
  account('clearing-1', 'Card clearing', 'card_clearing'),
  account('bank-1', 'Main bank', 'bank')
]

describe('ConfirmSettlementModal (F6 Task 33)', () => {
  beforeEach(() => {
    stubUseTreasury()
    statementMock.mockReset()
    confirmSettlementMock.mockReset()
  })

  it('loads pending entries for the selected card clearing account and filters out confirmed ones', async () => {
    statementMock.mockResolvedValue({
      entries: [pendingEntry('e1', '60.000'), { ...pendingEntry('e2', '40.000'), status: 'confirmed' }],
      hasMore: false
    })
    const wrapper = await mountSuspended(ConfirmSettlementModal, {
      global: { stubs },
      props: { open: false, accounts }
    })
    await wrapper.setProps({ open: true })
    await flushPromises()

    const clearingSelect = wrapper.findAllComponents({ name: 'USelectMenu' })[0]!
    await clearingSelect.vm.$emit('update:modelValue', 'clearing-1')
    await flushPromises()

    expect(statementMock).toHaveBeenCalledWith('clearing-1')
    expect(wrapper.text()).toContain('$60.000')
    expect(wrapper.text()).not.toContain('$40.000')
  })

  it('confirms with exactly the selected entries, the typed fee, and both account ids', async () => {
    statementMock.mockResolvedValue({ entries: [pendingEntry('e1', '60.000')], hasMore: false })
    confirmSettlementMock.mockResolvedValue({ id: 'settlement-1', status: 'confirmed' })
    const wrapper = await mountSuspended(ConfirmSettlementModal, {
      global: { stubs },
      props: { open: false, accounts }
    })
    await wrapper.setProps({ open: true })
    await flushPromises()

    const selects = wrapper.findAllComponents({ name: 'USelectMenu' })
    await selects[0]!.vm.$emit('update:modelValue', 'clearing-1')
    await flushPromises()
    await selects[1]!.vm.$emit('update:modelValue', 'bank-1')

    const checkbox = wrapper.findComponent({ name: 'UCheckbox' })
    await checkbox.vm.$emit('update:modelValue', true)

    const feeInput = wrapper.findAllComponents({ name: 'UInput' }).at(-1)!
    await feeInput.vm.$emit('update:modelValue', '5.00')
    await flushPromises()

    const submitBtn = wrapper.findAll('button').find(b => b.text().includes('treasury.confirmSettlement'))
    expect(submitBtn).toBeDefined()
    expect(submitBtn!.attributes('disabled')).toBeUndefined()
    await submitBtn!.trigger('click')
    await flushPromises()

    expect(confirmSettlementMock).toHaveBeenCalledWith(
      expect.objectContaining({
        cardClearingAccountId: 'clearing-1',
        bankAccountId: 'bank-1',
        selections: [{ source_entry_id: 'e1', amount: '60.000' }],
        feeAmount: '5.00'
      })
    )
    expect(wrapper.emitted('confirmed')).toBeTruthy()
    expect(wrapper.emitted('update:open')?.at(-1)).toEqual([false])
  })

  it('disables submit until at least one entry is selected and a fee amount is entered', async () => {
    statementMock.mockResolvedValue({ entries: [pendingEntry('e1', '60.000')], hasMore: false })
    const wrapper = await mountSuspended(ConfirmSettlementModal, {
      global: { stubs },
      props: { open: false, accounts }
    })
    await wrapper.setProps({ open: true })
    await flushPromises()

    const selects = wrapper.findAllComponents({ name: 'USelectMenu' })
    await selects[0]!.vm.$emit('update:modelValue', 'clearing-1')
    await flushPromises()
    await selects[1]!.vm.$emit('update:modelValue', 'bank-1')
    await flushPromises()

    const submitBtn = wrapper.findAll('button').find(b => b.text().includes('treasury.confirmSettlement'))!
    expect(submitBtn.attributes('disabled')).toBeDefined()
  })
})
