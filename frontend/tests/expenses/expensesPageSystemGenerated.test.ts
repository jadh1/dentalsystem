import { defineComponent, h } from 'vue'
import { flushPromises } from '@vue/test-utils'
import { mockNuxtImport, mountSuspended } from '@nuxt/test-utils/runtime'
import { beforeEach, describe, expect, it, vi } from 'vitest'
// Module-layer Vue SFC, same convention as tests/treasury/treasuryAccountSwitch.test.ts.
import ExpensesIndexPage from '../../module_layers/expenses/frontend/pages/expenses/index.vue'

/**
 * F6 Task 34: a system-generated expense (source_ref set — a treasury
 * settlement-fee row, never user-created) must render fully
 * read-only: no mark-paid/unpaid, correct, receipts, or delete
 * control at all, not merely a disabled one — matching
 * ExpenseService's own SystemGeneratedExpenseError guard. An ordinary
 * row must offer all four.
 */

const stubs = {
  UModal: defineComponent({
    setup(_props, { slots }) {
      return () => h('div', [slots.content?.() ?? slots.default?.()])
    }
  }),
  CorrectExpenseModal: true,
  ExpenseReceiptsModal: true
}

function expense(overrides: Partial<Record<string, unknown>> = {}) {
  return {
    id: 'exp-1',
    clinic_id: 'clinic-1',
    category: 'rent',
    amount: '1200.000',
    expense_date: '2026-01-01',
    description: 'January rent',
    created_by: 'user-1',
    created_at: '2026-01-01T00:00:00Z',
    updated_at: '2026-01-01T00:00:00Z',
    currency: 'USD',
    method: 'bank_transfer',
    payment_status: 'paid',
    source_ref: null,
    ...overrides
  }
}

// Unlike useTreasury (auto-imported, a bare global in the compiled
// page), the expenses page's own index.vue explicitly imports
// useExpenses from its relative composable path
// (`import { useExpenses, ... } from '../../composables/useExpenses'`)
// — so vi.stubGlobal has nothing to intercept here; vi.mock against
// that same resolved module path is the correct mechanism instead
// (confirmed live: vi.stubGlobal left listMock uncalled).
const { listMock, monthlyTotalsMock, markPaidMock, markUnpaidMock } = vi.hoisted(() => ({
  listMock: vi.fn(),
  monthlyTotalsMock: vi.fn(),
  markPaidMock: vi.fn(),
  markUnpaidMock: vi.fn()
}))
vi.mock('../../module_layers/expenses/frontend/composables/useExpenses', () => ({
  useExpenses: () => ({
    list: listMock,
    create: vi.fn(),
    remove: vi.fn(),
    monthlyTotals: monthlyTotalsMock,
    markPaid: markPaidMock,
    markUnpaid: markUnpaidMock,
    correct: vi.fn(),
    listReceipts: vi.fn(),
    uploadReceipt: vi.fn(),
    downloadReceipt: vi.fn()
  })
}))
mockNuxtImport('usePermissions', () => () => ({ can: () => true }))
mockNuxtImport('useCurrency', () => () => ({ format: (v: unknown) => `$${v}`, step: () => 0.01 }))
mockNuxtImport('useToast', () => () => ({ add: vi.fn() }))
mockNuxtImport('useI18n', () => () => ({ t: (key: string) => key }))

async function mountPage() {
  const wrapper = await mountSuspended(ExpensesIndexPage, { global: { stubs } })
  await flushPromises()
  return wrapper
}

describe('expenses/index.vue — system-generated rows render read-only (F6 Task 34)', () => {
  beforeEach(() => {
    listMock.mockReset()
    monthlyTotalsMock.mockReset()
    markPaidMock.mockReset()
    markUnpaidMock.mockReset()
    monthlyTotalsMock.mockResolvedValue({ data: [] })
  })

  it('shows no action buttons at all for a system-generated row, only an explanatory badge', async () => {
    listMock.mockResolvedValue({
      data: [expense({ source_ref: 'settlement_fee:settlement-1' })],
      total: 1,
      page: 1,
      page_size: 20
    })
    const wrapper = await mountPage()

    expect(wrapper.text()).toContain('expenses.systemGenerated')
    expect(wrapper.find('button[aria-label="expenses.correct"]').exists()).toBe(false)
    expect(wrapper.find('button[aria-label="expenses.receipts"]').exists()).toBe(false)
    expect(wrapper.find('button[aria-label="expenses.delete"]').exists()).toBe(false)
    expect(wrapper.findAll('button').some(b => b.text().includes('expenses.markUnpaid'))).toBe(false)
    expect(wrapper.findAll('button').some(b => b.text().includes('expenses.markPaid'))).toBe(false)
  })

  it('shows all four controls for an ordinary, user-created row', async () => {
    listMock.mockResolvedValue({
      data: [expense({ source_ref: null })],
      total: 1,
      page: 1,
      page_size: 20
    })
    const wrapper = await mountPage()

    expect(wrapper.text()).not.toContain('expenses.systemGenerated')
    expect(wrapper.find('button[aria-label="expenses.correct"]').exists()).toBe(true)
    expect(wrapper.find('button[aria-label="expenses.receipts"]').exists()).toBe(true)
    expect(wrapper.find('button[aria-label="expenses.delete"]').exists()).toBe(true)
    expect(wrapper.findAll('button').some(b => b.text().includes('expenses.markUnpaid'))).toBe(true)
  })

  it('toggles payment_status via markUnpaid/markPaid depending on the row\'s current status', async () => {
    listMock.mockResolvedValue({
      data: [expense({ payment_status: 'paid' })],
      total: 1,
      page: 1,
      page_size: 20
    })
    markUnpaidMock.mockResolvedValue({ data: expense({ payment_status: 'unpaid' }) })
    const wrapper = await mountPage()

    const toggleBtn = wrapper.findAll('button').find(b => b.text().includes('expenses.markUnpaid'))!
    await toggleBtn.trigger('click')
    await flushPromises()

    expect(markUnpaidMock).toHaveBeenCalledWith('exp-1')
    expect(markPaidMock).not.toHaveBeenCalled()
  })

  it('renders the category column through t(), not the raw stored value (found via F6 Task 43 E2E)', async () => {
    // Every other column (amount/method/payment_status) has its own
    // `#<key>-cell` template calling t() — category had none, so
    // UTable's default cell rendering showed the literal lowercase
    // snake_case DB value ("rent") instead of a localized label.
    // Caught live: a Playwright E2E filter-by-category check read a
    // real row's text and found "rent", not "Rent". This identity
    // `useI18n` mock can't distinguish "Rent" from "rent", so the
    // regression guard asserts the translation *key* itself appears
    // (`expenses.categories.rent`) — proof t() was actually called.
    listMock.mockResolvedValue({
      data: [expense({ category: 'rent' })],
      total: 1,
      page: 1,
      page_size: 20
    })
    const wrapper = await mountPage()

    expect(wrapper.text()).toContain('expenses.categories.rent')
  })
})
