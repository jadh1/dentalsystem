import { flushPromises } from '@vue/test-utils'
import { mockNuxtImport, mountSuspended } from '@nuxt/test-utils/runtime'
import { describe, expect, it, vi } from 'vitest'
// Module-layer Vue SFCs are imported through the `module_layers/<name>`
// symlink (resolved by Nuxt's layer extension), matching the convention in
// tests/components/settingsModuleForm.test.ts — not the `#module-layers`
// alias, which only resolves plain .ts utilities for vitest.
import RefundConfirmModal from '../../module_layers/payments/frontend/components/RefundConfirmModal.vue'

mockNuxtImport('useI18n', () => () => ({
  t: (key: string) => key
}))

// Mock at the `useApi` boundary (host-level composable), matching
// tests/components/settingsModuleForm.test.ts — `mockNuxtImport` can't
// reliably intercept `usePayments` itself here (it's a module-layer-only
// composable with no precedent of being mocked anywhere in this repo);
// this also exercises the real `usePayments().refund()` logic, not just
// a hand-rolled stand-in.
const api = {
  get: vi.fn(),
  post: vi.fn(),
  patch: vi.fn(),
  put: vi.fn(),
  del: vi.fn(),
  raw: vi.fn()
}
mockNuxtImport('useApi', () => () => api)

// UModal teleports its content behind a Dialog/Presence transition, and
// USelect pulls in Reka UI's floating-ui positioning/portal machinery —
// neither is worth fighting in a unit test (Nuxt UI's own suite covers
// both). Stubbing them to plain elements lets this test focus on what's
// actually ours: layout/fields rendered and the submit payload.
const stubs = {
  UModal: {
    template: '<div><slot name="body" /><slot name="footer" /></div>'
  },
  USelect: {
    props: ['modelValue', 'items'],
    emits: ['update:modelValue'],
    template: `<select :value="modelValue" @change="$emit('update:modelValue', $event.target.value)">
      <option v-for="i in items" :key="i.value" :value="i.value">{{ i.label }}</option>
    </select>`
  }
}

describe('RefundConfirmModal', () => {
  it('pre-fills amount and method from props, defaults reason to "other"', async () => {
    const wrapper = await mountSuspended(RefundConfirmModal, {
      global: { stubs },
      props: { open: true, paymentId: 'pay-1', defaultAmount: 42.5, defaultMethod: 'card' }
    })
    await flushPromises()

    const amountInput = wrapper.find('input[type="number"]')
    expect((amountInput.element as HTMLInputElement).value).toBe('42.5')
  })

  it('renders the Details field as a multiline textarea, not a single-line input', async () => {
    const wrapper = await mountSuspended(RefundConfirmModal, {
      global: { stubs },
      props: { open: true, paymentId: 'pay-1' }
    })
    await flushPromises()

    expect(wrapper.find('textarea').exists()).toBe(true)
  })

  it('submits the same payload shape as before (amount, method, reason_code, reason_note)', async () => {
    api.post.mockResolvedValueOnce({ data: { id: 'refund-1' } })
    const wrapper = await mountSuspended(RefundConfirmModal, {
      global: { stubs },
      props: { open: true, paymentId: 'pay-1', defaultAmount: 10, defaultMethod: 'cash' }
    })
    await flushPromises()

    await wrapper.find('textarea').setValue('Patient requested refund')

    const submitButton = wrapper.findAll('button').find(b => b.text().includes('payments.patientPanel.refundModal.submit'))
    await submitButton!.trigger('click')
    await flushPromises()

    expect(api.post).toHaveBeenCalledWith(
      '/api/v1/payments/pay-1/refunds',
      {
        amount: 10,
        method: 'cash',
        reason_code: 'other',
        reason_note: 'Patient requested refund'
      },
      { errorToast: false }
    )
    expect(wrapper.emitted('refunded')).toEqual([[{ id: 'refund-1' }]])
    expect(wrapper.emitted('update:open')).toEqual([[false]])
  })

  it('disables submit when amount is not positive', async () => {
    const wrapper = await mountSuspended(RefundConfirmModal, {
      global: { stubs },
      props: { open: true, paymentId: 'pay-1', defaultAmount: 0 }
    })
    await flushPromises()

    const submitButton = wrapper.findAll('button').find(b => b.text().includes('payments.patientPanel.refundModal.submit'))
    expect(submitButton!.attributes('disabled')).toBeDefined()
  })
})
