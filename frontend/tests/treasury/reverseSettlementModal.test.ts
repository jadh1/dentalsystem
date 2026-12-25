import { defineComponent, h } from 'vue'
import { flushPromises } from '@vue/test-utils'
import { mockNuxtImport, mountSuspended } from '@nuxt/test-utils/runtime'
import { beforeEach, describe, expect, it, vi } from 'vitest'
// Module-layer Vue SFC, same convention as
// tests/treasury/confirmSettlementModal.test.ts.
import ReverseSettlementModal from '../../module_layers/treasury/frontend/components/ReverseSettlementModal.vue'

/**
 * F6 Task 33: a settlement reversal must never be submittable without an
 * explicit reversal_type — and, for a "correction," without an explicit
 * answer to whether the fee was actually incurred. Both have no default
 * anywhere in this form, mirroring the backend's own
 * SettlementReverseRequest (no default for reversal_type either).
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

const { reverseSettlementMock } = vi.hoisted(() => ({ reverseSettlementMock: vi.fn() }))
function stubUseTreasury() {
  vi.stubGlobal('useTreasury', () => ({ reverseSettlement: reverseSettlementMock }))
}
stubUseTreasury()
// Defense-in-depth (same CI flake class as tests/treasury/treasuryAccountSwitch.test.ts's
// own documented 2026-12-22 finding): if the stubGlobal binding above isn't active on some
// run, the real composable's own api.post call lands here instead of a real socket.
mockNuxtImport('useApi', () => () => ({
  get: vi.fn(),
  post: vi.fn(async (url: string, body: Record<string, unknown>) => {
    const match = url.match(/^\/api\/v1\/treasury\/settlements\/([^/]+)\/reverse$/)
    if (match) {
      return {
        data: await reverseSettlementMock(match[1], {
          reversalIdempotencyKey: body.reversal_idempotency_key,
          reversalType: body.reversal_type,
          reason: body.reason,
          // Composable sends `fee_was_incurred: payload.feeWasIncurred ?? null` — its own
          // type only ever accepts boolean|undefined, so a wire `null` can only have come
          // from `undefined` (never a real null input); safe to invert exactly.
          feeWasIncurred: body.fee_was_incurred === null ? undefined : body.fee_was_incurred,
          feeWaivedAmount: body.fee_waived_amount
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

const settlement = {
  id: 'settlement-1',
  card_clearing_account_id: 'clearing-1',
  bank_account_id: 'bank-1',
  currency: 'USD',
  gross_amount: '200.000',
  fee_amount: '5.000',
  net_amount: '195.000',
  status: 'confirmed' as const,
  settled_at: '2026-01-01T00:00:00Z',
  confirmed_by: 'user-1',
  reversed_amount: '0.000',
  fee_reversed_amount: '0.000',
  reversal_type: null,
  reversal_reason: null,
  reversed_at: null,
  reversed_by: null
}

async function mountModal() {
  const wrapper = await mountSuspended(ReverseSettlementModal, {
    global: { stubs },
    props: { open: false, settlement }
  })
  await wrapper.setProps({ open: true })
  await flushPromises()
  return wrapper
}

function submitButton(wrapper: Awaited<ReturnType<typeof mountModal>>) {
  return wrapper.findAll('button').find(b => b.text().includes('treasury.reverse'))!
}

describe('ReverseSettlementModal (F6 Task 33)', () => {
  beforeEach(() => {
    stubUseTreasury()
    reverseSettlementMock.mockReset()
  })

  it('blocks submit until a reversal_type is chosen, even with a reason already typed', async () => {
    const wrapper = await mountModal()
    const reason = wrapper.findAllComponents({ name: 'UTextarea' })[0]!
    await reason.vm.$emit('update:modelValue', 'Recorded it wrong')
    await flushPromises()

    expect(submitButton(wrapper).attributes('disabled')).toBeDefined()
    expect(reverseSettlementMock).not.toHaveBeenCalled()
  })

  it('"correction" additionally blocks submit until fee_was_incurred is explicitly answered', async () => {
    const wrapper = await mountModal()
    const reversalType = wrapper.findAllComponents({ name: 'USelectMenu' })[0]!
    await reversalType.vm.$emit('update:modelValue', 'correction')
    await flushPromises()
    const reason = wrapper.findAllComponents({ name: 'UTextarea' })[0]!
    await reason.vm.$emit('update:modelValue', 'Recorded it wrong')
    await flushPromises()

    // feeWasIncurred select has rendered now that reversalType === 'correction',
    // but nothing has been chosen on it yet.
    expect(submitButton(wrapper).attributes('disabled')).toBeDefined()

    const feeWasIncurred = wrapper.findAllComponents({ name: 'USelectMenu' })[1]!
    await feeWasIncurred.vm.$emit('update:modelValue', false)
    await flushPromises()

    expect(submitButton(wrapper).attributes('disabled')).toBeUndefined()
    await submitButton(wrapper).trigger('click')
    await flushPromises()

    expect(reverseSettlementMock).toHaveBeenCalledWith(
      'settlement-1',
      expect.objectContaining({
        reversalType: 'correction',
        reason: 'Recorded it wrong',
        feeWasIncurred: false,
        feeWaivedAmount: undefined
      })
    )
  })

  it('"processor_reversal" never requires fee_was_incurred and submits an optional fee_waived_amount', async () => {
    reverseSettlementMock.mockResolvedValue({
      settlement, reopened_amount: '195.000', fee_reversed: '0', partial: false, blocking_refund_ids: []
    })
    const wrapper = await mountModal()
    const reversalType = wrapper.findAllComponents({ name: 'USelectMenu' })[0]!
    await reversalType.vm.$emit('update:modelValue', 'processor_reversal')
    await flushPromises()
    const reason = wrapper.findAllComponents({ name: 'UTextarea' })[0]!
    await reason.vm.$emit('update:modelValue', 'Processor clawed it back')
    await flushPromises()

    // No feeWasIncurred select exists for this type — submit is already enabled.
    expect(wrapper.findAllComponents({ name: 'USelectMenu' })).toHaveLength(1)
    expect(submitButton(wrapper).attributes('disabled')).toBeUndefined()

    const feeWaived = wrapper.findAllComponents({ name: 'UInput' })[0]!
    await feeWaived.vm.$emit('update:modelValue', '5.00')
    await flushPromises()
    await submitButton(wrapper).trigger('click')
    await flushPromises()

    expect(reverseSettlementMock).toHaveBeenCalledWith(
      'settlement-1',
      expect.objectContaining({
        reversalType: 'processor_reversal',
        reason: 'Processor clawed it back',
        feeWasIncurred: undefined,
        feeWaivedAmount: '5.00'
      })
    )
    expect(wrapper.emitted('reversed')).toBeTruthy()
    expect(wrapper.emitted('update:open')?.at(-1)).toEqual([false])
  })

  it('generates a real idempotency key even when mounted already open (the real app shape — root CLAUDE.md incident)', async () => {
    // Unlike `mountModal()` above (mounts closed, then toggles to open —
    // which correctly fires a non-immediate `watch` on that transition),
    // the real page mounts this component with `v-if="reversingSettlement"`
    // — the component is created and destroyed each time, so its very
    // first render already has `open === true` baked in. A non-immediate
    // `watch(() => props.open, ...)` never fires for an already-true
    // initial value, so `idempotencyKey` stayed at its initial `ref('')`
    // on every settlement's first-ever reversal — and the real backend
    // schema (`min_length=1`) correctly 422s an empty key. Found via a
    // live Playwright E2E run (`f6-treasury-settlements.spec.ts`), not
    // guessed: captured the actual outgoing request body
    // (`reversal_idempotency_key: ""`) before tracing it to this
    // component's watcher missing `{ immediate: true }`.
    const wrapper = await mountSuspended(ReverseSettlementModal, {
      global: { stubs },
      props: { open: true, settlement }
    })
    await flushPromises()

    const reversalType = wrapper.findAllComponents({ name: 'USelectMenu' })[0]!
    await reversalType.vm.$emit('update:modelValue', 'processor_reversal')
    await flushPromises()
    const reason = wrapper.findAllComponents({ name: 'UTextarea' })[0]!
    await reason.vm.$emit('update:modelValue', 'Processor clawed it back')
    await flushPromises()
    await submitButton(wrapper).trigger('click')
    await flushPromises()

    expect(reverseSettlementMock).toHaveBeenCalledTimes(1)
    const call = reverseSettlementMock.mock.calls[0]![1] as { reversalIdempotencyKey: string }
    expect(call.reversalIdempotencyKey).toMatch(/^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i)
  })
})
