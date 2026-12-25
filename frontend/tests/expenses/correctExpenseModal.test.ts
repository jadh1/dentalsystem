import { defineComponent, h } from 'vue'
import { flushPromises } from '@vue/test-utils'
import { mockNuxtImport, mountSuspended } from '@nuxt/test-utils/runtime'
import { beforeEach, describe, expect, it, vi } from 'vitest'
// Module-layer Vue SFC, same convention as
// tests/treasury/confirmSettlementModal.test.ts.
import CorrectExpenseModal from '../../module_layers/expenses/frontend/components/CorrectExpenseModal.vue'

/**
 * F6 Task 34: correcting an expense must go through the audited
 * POST /{id}/corrections chokepoint (useExpenses().correct), never a
 * plain PATCH — and must never submit with an empty reason, matching
 * the backend's own ExpenseCorrectionRequest.reason (required,
 * non-empty).
 */

const stubs = {
  UModal: defineComponent({
    setup(_props, { slots }) {
      return () => h('div', [slots.body?.(), slots.footer?.()])
    }
  })
}

mockNuxtImport('useI18n', () => () => ({ t: (key: string) => key }))
mockNuxtImport('useCurrency', () => () => ({ step: () => 0.01 }))
mockNuxtImport('useToast', () => () => ({ add: vi.fn() }))

const { correctMock } = vi.hoisted(() => ({ correctMock: vi.fn() }))
function stubUseExpenses() {
  vi.stubGlobal('useExpenses', () => ({ correct: correctMock }))
}
stubUseExpenses()
// Defense-in-depth (same CI flake class as tests/treasury/treasuryAccountSwitch.test.ts's
// own documented 2026-12-22 finding): if the stubGlobal binding above isn't active on some
// run, the real composable's own api.post call lands here instead of a real socket.
mockNuxtImport('useApi', () => () => ({
  get: vi.fn(),
  post: vi.fn(async (url: string, body: Record<string, unknown>) => {
    const match = url.match(/^\/api\/v1\/expenses\/([^/]+)\/corrections$/)
    // useExpenses.correct(id, payload) sends `payload` straight through with no
    // transformation, so the received body already matches the mock's own shape.
    if (match) return { data: await correctMock(match[1], body) }
    throw new Error(`useApi fallback mock: unexpected POST ${url}`)
  }),
  patch: vi.fn(),
  put: vi.fn(),
  del: vi.fn(),
  raw: vi.fn()
}))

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

describe('CorrectExpenseModal (F6 Task 34)', () => {
  beforeEach(() => {
    stubUseExpenses()
    correctMock.mockReset()
  })

  async function mountModal(expenseOverrides: Partial<Record<string, unknown>> = {}) {
    const wrapper = await mountSuspended(CorrectExpenseModal, {
      global: { stubs },
      props: { open: false, expense: expense(expenseOverrides) }
    })
    await wrapper.setProps({ open: true })
    await flushPromises()
    return wrapper
  }

  it('disables submit until a non-empty reason is typed', async () => {
    const wrapper = await mountModal()
    const submitBtn = wrapper.findAll('button').find(b => b.text().includes('expenses.correct'))!
    expect(submitBtn.attributes('disabled')).toBeDefined()

    const reason = wrapper.findAllComponents({ name: 'UTextarea' })[0]!
    await reason.vm.$emit('update:modelValue', 'Wrong amount entered')
    await flushPromises()

    expect(submitBtn.attributes('disabled')).toBeUndefined()
    expect(correctMock).not.toHaveBeenCalled()
  })

  it('submits the audited correction with the edited fields and reason', async () => {
    correctMock.mockResolvedValue({ data: expense({ amount: '1300.000' }) })
    const wrapper = await mountModal()

    const amountInput = wrapper.findAllComponents({ name: 'UInput' })[0]!
    await amountInput.vm.$emit('update:modelValue', 1300)
    const reason = wrapper.findAllComponents({ name: 'UTextarea' })[0]!
    await reason.vm.$emit('update:modelValue', 'Wrong amount entered')
    await flushPromises()

    const submitBtn = wrapper.findAll('button').find(b => b.text().includes('expenses.correct'))!
    await submitBtn.trigger('click')
    await flushPromises()

    expect(correctMock).toHaveBeenCalledWith(
      'exp-1',
      expect.objectContaining({
        category: 'rent',
        amount: 1300,
        method: 'bank_transfer',
        reason: 'Wrong amount entered'
      })
    )
    expect(wrapper.emitted('corrected')).toBeTruthy()
    expect(wrapper.emitted('update:open')?.at(-1)).toEqual([false])
  })

  it('generates a real idempotency key even when mounted already open (the real app shape — root CLAUDE.md incident)', async () => {
    // Unlike mountModal() above (mounts closed, then toggles to open —
    // correctly fires a non-immediate `watch` on that transition), the
    // real page mounts this component with `v-if="correctTarget"` — the
    // component is created and destroyed each time `openCorrect()` runs,
    // so its very first render already has `open === true` baked in. A
    // non-immediate `watch(() => props.open, ...)` never fires for an
    // already-true initial value, so `idempotencyKey` stayed at its
    // initial `ref('')` on every expense's first-ever correction — and
    // the real backend schema (`min_length=1`) correctly 422'd it. Same
    // bug class found via a live Playwright E2E run first in treasury's
    // ReverseSettlementModal (F6 Task 43); this is the second instance,
    // caught by inspection of the identical mounting pattern rather than
    // a second live repro.
    correctMock.mockResolvedValue({ data: expense() })
    const wrapper = await mountSuspended(CorrectExpenseModal, {
      global: { stubs },
      props: { open: true, expense: expense() }
    })
    await flushPromises()

    const reason = wrapper.findAllComponents({ name: 'UTextarea' })[0]!
    await reason.vm.$emit('update:modelValue', 'Wrong amount entered')
    await flushPromises()
    const submitBtn = wrapper.findAll('button').find(b => b.text().includes('expenses.correct'))!
    await submitBtn.trigger('click')
    await flushPromises()

    expect(correctMock).toHaveBeenCalledTimes(1)
    const call = correctMock.mock.calls[0]![1] as { idempotency_key: string }
    expect(call.idempotency_key).toMatch(/^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i)
  })
})
