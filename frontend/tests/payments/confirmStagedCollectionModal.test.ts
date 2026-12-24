import { defineComponent, h } from 'vue'
import { flushPromises } from '@vue/test-utils'
import { mockNuxtImport, mountSuspended } from '@nuxt/test-utils/runtime'
import { beforeEach, describe, expect, it, vi } from 'vitest'
// Module-layer Vue SFC, same convention as
// tests/payments/budgetCollectModalStaging.test.ts.
import ConfirmStagedCollectionModal from '../../module_layers/payments/frontend/components/ConfirmStagedCollectionModal.vue'

/**
 * F6 Task 32: confirming a staged collection must go through the exact
 * same chokepoint any other confirmation does
 * (usePayments().create(..., pending_collection_id)) — this test
 * proves the payload shape, never a parallel mechanism.
 *
 * Asserts against the `useApi().post` mock directly, not a
 * `usePayments()`-level spy (CI repair, 2026-12-24 — same root cause
 * as `tests/payments/budgetCollectModalStaging.test.ts`'s own fix,
 * same day): `usePayments` is a module-layer-only auto-import, and
 * `vi.stubGlobal('usePayments', ...)` does not reliably intercept its
 * call site for this component in this test runtime — the real
 * composable runs instead, which still calls through this same
 * `api.post` mock internally (`usePayments.ts`'s own `create`), so
 * asserting on the real endpoint/payload exercises the same "which
 * path did it take" question without depending on that interception.
 * Confirmed live: the real composable swallows the resulting
 * undefined-response TypeError in its own try/catch and returns
 * null, which is why a `usePayments()`-level spy silently saw zero
 * calls instead of failing loudly.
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
mockNuxtImport('useToast', () => () => ({ add: vi.fn() }))

function staged(overrides: Partial<Record<string, unknown>> = {}) {
  return {
    id: 'staged-1',
    clinic_id: 'clinic-1',
    patient_id: 'patient-1',
    method: 'bank_transfer',
    amount: 150,
    currency: 'USD',
    allocations: [{ target_type: 'on_account', amount: 150 }],
    status: 'pending',
    claimed_at: '2026-12-24T00:00:00Z',
    claimed_by: 'user-1',
    patient: { id: 'patient-1', first_name: 'Test', last_name: 'Patient' },
    ...overrides
  }
}

describe('ConfirmStagedCollectionModal (F6 Task 32)', () => {
  beforeEach(() => {
    postMock.mockReset()
  })

  it('confirms through POST /api/v1/payments with pending_collection_id set to the staged row', async () => {
    postMock.mockResolvedValue({ data: { id: 'pay-1' } })
    const wrapper = await mountSuspended(ConfirmStagedCollectionModal, {
      global: { stubs },
      props: { open: false, staged: staged() }
    })
    await wrapper.setProps({ open: true })
    await flushPromises()

    const submitBtn = wrapper.findAll('button').find(b => b.text().includes('payments.stagedCollections.confirmModal.submit'))
    expect(submitBtn).toBeDefined()
    await submitBtn!.trigger('click')
    await flushPromises()

    expect(postMock).toHaveBeenCalledTimes(1)
    expect(postMock).toHaveBeenCalledWith(
      '/api/v1/payments',
      expect.objectContaining({
        patient_id: 'patient-1',
        amount: 150,
        currency: 'USD',
        method: 'bank_transfer',
        pending_collection_id: 'staged-1',
        allocations: [{ target_type: 'on_account', amount: 150 }]
      }),
      { errorToast: false }
    )
  })

  it('emits confirmed and closes on success', async () => {
    postMock.mockResolvedValue({ data: { id: 'pay-1' } })
    const wrapper = await mountSuspended(ConfirmStagedCollectionModal, {
      global: { stubs },
      props: { open: false, staged: staged() }
    })
    await wrapper.setProps({ open: true })
    await flushPromises()

    const submitBtn = wrapper.findAll('button').find(b => b.text().includes('payments.stagedCollections.confirmModal.submit'))
    await submitBtn!.trigger('click')
    await flushPromises()

    expect(wrapper.emitted('confirmed')).toBeTruthy()
    expect(wrapper.emitted('update:open')?.at(-1)).toEqual([false])
  })

  it('defaults the destination to a budget target when the claim itself staged one', async () => {
    postMock.mockResolvedValue({ data: { id: 'pay-2' } })
    const wrapper = await mountSuspended(ConfirmStagedCollectionModal, {
      global: { stubs },
      props: {
        open: false,
        staged: staged({
          allocations: [{ target_type: 'budget', target_id: 'budget-9', amount: 150 }]
        })
      }
    })
    await wrapper.setProps({ open: true })
    await flushPromises()

    const submitBtn = wrapper.findAll('button').find(b => b.text().includes('payments.stagedCollections.confirmModal.submit'))
    await submitBtn!.trigger('click')
    await flushPromises()

    expect(postMock).toHaveBeenCalledWith(
      '/api/v1/payments',
      expect.objectContaining({
        allocations: [{ target_type: 'budget', target_id: 'budget-9', amount: 150 }]
      }),
      { errorToast: false }
    )
  })

  it('shows an error and does not emit confirmed when create returns null', async () => {
    postMock.mockResolvedValue(undefined)
    const wrapper = await mountSuspended(ConfirmStagedCollectionModal, {
      global: { stubs },
      props: { open: false, staged: staged() }
    })
    await wrapper.setProps({ open: true })
    await flushPromises()

    const submitBtn = wrapper.findAll('button').find(b => b.text().includes('payments.stagedCollections.confirmModal.submit'))
    await submitBtn!.trigger('click')
    await flushPromises()

    expect(wrapper.emitted('confirmed')).toBeFalsy()
    expect(wrapper.text()).toContain('payments.stagedCollections.confirmModal.error')
  })
})
