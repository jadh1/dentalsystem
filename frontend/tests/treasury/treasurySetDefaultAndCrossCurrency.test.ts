import { defineComponent, h } from 'vue'
import { flushPromises } from '@vue/test-utils'
import { mockNuxtImport, mountSuspended } from '@nuxt/test-utils/runtime'
import { beforeEach, describe, expect, it, vi } from 'vitest'
// Module-layer Vue SFC, same convention as
// tests/treasury/treasuryAccountSwitch.test.ts.
import TreasuryIndexPage from '../../module_layers/treasury/frontend/pages/treasury/index.vue'

/**
 * F6 Task 33: two of the four settlement-UI task pieces that live
 * directly on the main treasury page rather than in their own modal —
 * set-default (smallest, safest) and the cross-currency transfer
 * fx_rate field (shown/required only when the two selected accounts'
 * currencies genuinely differ, mirroring the backend's own 422).
 *
 * The real UModal never renders its body/footer in this jsdom test
 * runtime regardless of its `open` prop (same root cause every other
 * modal-content test in this repo works around — see
 * tests/payments/confirmStagedCollectionModal.test.ts) — stubbed the
 * same way here, unconditionally rendering body+footer.
 */

const stubs = {
  UModal: defineComponent({
    setup(_props, { slots }) {
      return () => h('div', [slots.body?.(), slots.footer?.()])
    }
  }),
  ConfirmSettlementModal: true,
  ReverseSettlementModal: true
}

function account(
  id: string, name: string, overrides: Partial<Record<string, unknown>> = {}
) {
  return {
    id, name, kind: 'cash', opening_balance: '0.00', is_active: true, balance: '0.00',
    currency: 'USD', is_default: false, ...overrides
  }
}

const { statementMock, listAccountsMock, listSettlementsMock, setDefaultAccountMock, transferMock } = vi.hoisted(() => ({
  statementMock: vi.fn(),
  listAccountsMock: vi.fn(),
  listSettlementsMock: vi.fn(),
  setDefaultAccountMock: vi.fn(),
  transferMock: vi.fn()
}))
function stubUseTreasury() {
  vi.stubGlobal('useTreasury', () => ({
    listAccounts: listAccountsMock,
    createAccount: vi.fn(),
    updateAccount: vi.fn(),
    setDefaultAccount: setDefaultAccountMock,
    transfer: transferMock,
    statement: statementMock,
    correct: vi.fn(),
    listSettlements: listSettlementsMock,
    confirmSettlement: vi.fn(),
    reverseSettlement: vi.fn()
  }))
}
stubUseTreasury()
mockNuxtImport('usePermissions', () => () => ({ can: () => true }))
mockNuxtImport('useOrgDateTime', () => () => ({ formatDateTime: (iso: string) => iso }))
mockNuxtImport('useCurrency', () => () => ({ format: (v: unknown) => `$${v}`, symbol: () => '$' }))
mockNuxtImport('useToast', () => () => ({ add: vi.fn() }))
mockNuxtImport('useI18n', () => () => ({ t: (key: string) => key }))
// Defense-in-depth (same CI flake class as tests/treasury/treasuryAccountSwitch.test.ts's
// own documented 2026-12-22 finding): if vi.stubGlobal('useTreasury', ...) above isn't the
// active binding on some run, the real composable's own api.get/patch/post calls land here
// instead of a real socket — every assertion still observes the same spies either way.
mockNuxtImport('useApi', () => () => ({
  get: vi.fn(async (url: string) => {
    if (url === '/api/v1/treasury/accounts') return { data: await listAccountsMock() }
    if (url === '/api/v1/treasury/settlements') return { data: await listSettlementsMock() }
    const entries = url.match(/^\/api\/v1\/treasury\/accounts\/([^/]+)\/entries/)
    if (entries) return { data: await statementMock(entries[1]) }
    throw new Error(`useApi fallback mock: unexpected GET ${url}`)
  }),
  post: vi.fn(async (url: string, body: Record<string, unknown>) => {
    if (url === '/api/v1/treasury/transfers') {
      return {
        data: await transferMock(
          body.from_account_id,
          body.to_account_id,
          body.amount,
          // Composable sends `memo: memo || null` / `fx_rate: fxRate || null` — both
          // only ever null on the wire when the original arg was falsy/undefined.
          body.memo ?? undefined,
          body.idempotency_key,
          body.fx_rate ?? undefined
        )
      }
    }
    throw new Error(`useApi fallback mock: unexpected POST ${url}`)
  }),
  patch: vi.fn(async (url: string) => {
    const setDefault = url.match(/^\/api\/v1\/treasury\/accounts\/([^/]+)\/set-default$/)
    if (setDefault) return { data: await setDefaultAccountMock(setDefault[1]) }
    throw new Error(`useApi fallback mock: unexpected PATCH ${url}`)
  }),
  put: vi.fn(),
  del: vi.fn(),
  raw: vi.fn()
}))

async function mountPage() {
  const wrapper = await mountSuspended(TreasuryIndexPage, { global: { stubs } })
  await flushPromises()
  return wrapper
}

describe('treasury/index.vue — set-default and cross-currency transfer (F6 Task 33)', () => {
  beforeEach(() => {
    stubUseTreasury()
    statementMock.mockReset()
    listAccountsMock.mockReset()
    listSettlementsMock.mockReset()
    setDefaultAccountMock.mockReset()
    transferMock.mockReset()
    statementMock.mockResolvedValue({ entries: [], hasMore: false })
    listSettlementsMock.mockResolvedValue([])
  })

  it('shows "set default" only for an active, currencied, non-default account and calls setDefaultAccount on click', async () => {
    listAccountsMock.mockResolvedValue([
      account('A', 'Caja USD', { is_default: true }),
      account('B', 'Banco USD')
    ])
    setDefaultAccountMock.mockResolvedValue(account('B', 'Banco USD', { is_default: true }))
    const wrapper = await mountPage()

    const buttons = wrapper.findAll('button').filter(b => b.text().includes('treasury.setDefault'))
    expect(buttons).toHaveLength(1)

    listAccountsMock.mockResolvedValue([
      account('A', 'Caja USD'),
      account('B', 'Banco USD', { is_default: true })
    ])
    await buttons[0]!.trigger('click')
    await flushPromises()

    expect(setDefaultAccountMock).toHaveBeenCalledWith('B')
    expect(listAccountsMock).toHaveBeenCalledTimes(2)
  })

  it('shows the exchange-rate field only once the two selected transfer accounts have different currencies, and sends fx_rate', async () => {
    listAccountsMock.mockResolvedValue([
      account('A', 'Caja USD', { currency: 'USD' }),
      account('B', 'Banco LBP', { currency: 'LBP' })
    ])
    transferMock.mockResolvedValue([])
    const wrapper = await mountPage()

    const selects = wrapper.findAllComponents({ name: 'USelectMenu' })
    const fromSelect = selects.find(s => s.props('placeholder') === 'treasury.fromAccount')!
    const toSelect = selects.find(s => s.props('placeholder') === 'treasury.toAccount')!
    expect(fromSelect).toBeDefined()
    expect(toSelect).toBeDefined()

    await fromSelect.vm.$emit('update:modelValue', 'A')
    await flushPromises()
    expect(wrapper.text()).not.toContain('treasury.exchangeRate')

    await toSelect.vm.$emit('update:modelValue', 'B')
    await flushPromises()
    expect(wrapper.text()).toContain('treasury.exchangeRate')

    const inputs = wrapper.findAllComponents({ name: 'UInput' })
    // The fx_rate field carries the "1 USD = ? LBP" placeholder this
    // cross-currency pair derives; the transfer Amount field is the
    // immediately preceding UInput in the template (declared right
    // before it, inside the same transfer modal).
    const fxIndex = inputs.findIndex(i => String(i.props('placeholder') ?? '').includes('1 USD'))
    expect(fxIndex).toBeGreaterThan(-1)
    const fxInput = inputs[fxIndex]!
    const amount = inputs[fxIndex - 1]!

    await amount.vm.$emit('update:modelValue', '100')
    await fxInput.vm.$emit('update:modelValue', '90000')
    await flushPromises()

    const submitBtn = wrapper.findAll('button').filter(b => b.text().includes('treasury.transfer')).at(-1)!
    await submitBtn.trigger('click')
    await flushPromises()

    expect(transferMock).toHaveBeenCalledWith('A', 'B', '100', undefined, expect.any(String), '90000')
  })
})
