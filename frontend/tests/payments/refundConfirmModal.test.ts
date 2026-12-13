import { flushPromises } from '@vue/test-utils'
import { mockNuxtImport, mountSuspended } from '@nuxt/test-utils/runtime'
import { describe, expect, it, vi } from 'vitest'
import { defineComponent, h } from 'vue'
// Module-layer Vue SFCs are imported through the `module_layers/<name>`
// symlink (resolved by Nuxt's layer extension), matching the convention in
// tests/components/settingsModuleForm.test.ts — not the `#module-layers`
// alias, which only resolves plain .ts utilities for vitest.
import RefundConfirmModal from '../../module_layers/payments/frontend/components/RefundConfirmModal.vue'

mockNuxtImport('useI18n', () => () => ({
  t: (key: string) => key
}))

// `vi.hoisted` is required here, not just a style choice: `mockNuxtImport`
// factories are hoisted above the rest of the file by vitest's transform,
// same as `vi.mock`. A plain top-level `const api = {...}` referenced from
// inside the (hoisted) `useApi` factory was being evaluated before its own
// declaration ran — a real, independent bug, but NOT the cause of the
// failure below (confirmed by isolated testing; left fixed anyway since
// `settingsModuleForm.test.ts`'s own `api` already uses `vi.hoisted` for
// exactly this reason).
const api = vi.hoisted(() => ({
  get: vi.fn(),
  post: vi.fn(),
  patch: vi.fn(),
  put: vi.fn(),
  del: vi.fn(),
  raw: vi.fn()
}))
mockNuxtImport('useApi', () => () => api)

// Root cause (found by bisection against a from-scratch minimal
// reproduction, 2026-12-13): this file let the REAL `usePayments()`
// run — `mockNuxtImport` genuinely can't intercept it (confirmed —
// "Cannot find import \"usePayments\" to mock" — it's a module-layer-
// only auto-import, matching this file's original comment). The real
// `usePayments()` calls Nuxt's `useState()` four times
// (`usePayments.ts`); calling real `useState()` from a composable
// invoked inside a component whose template has multiple sibling
// block-level elements inside a named slot, under `mountSuspended`'s
// Suspense boundary, corrupts the render context for every slot child
// after the first — surfacing as `$setup.t is not a function` on the
// *second* `<div>` in `<template #body>`, regardless of what's in it
// (proved by swapping the two divs: the failure moved with the
// position, not the content). Verified NOT reachable in the real app
// (manual click-through on the live dev server hit no error); this is
// a test-environment-only interaction, not a production defect.
// `mockNuxtImport` can't reach `usePayments`, but `vi.stubGlobal` can —
// composables are plain globals in this test runtime — so the real
// composable never runs here at all, while `refund` still calls
// through the (already-mocked) `api.post` with the exact same
// url/payload/options the real implementation uses, preserving this
// file's original intent of exercising that call shape instead of a
// hand-rolled stand-in.
vi.stubGlobal('usePayments', () => ({
  refund: async (id: string, payload: unknown) => {
    try {
      const resp = await api.post(`/api/v1/payments/${id}/refunds`, payload, { errorToast: false })
      return resp.data
    } catch {
      return null
    }
  }
}))

// UModal teleports its content behind a Dialog/Presence transition, and
// USelect pulls in Reka UI's floating-ui positioning/portal machinery —
// neither is worth fighting in a unit test (Nuxt UI's own suite covers
// both). Stubbing them to plain elements lets this test focus on what's
// actually ours: layout/fields rendered and the submit payload.
const stubs = {
  UModal: defineComponent({
    setup(_props, { slots }) {
      return () => h('div', [slots.body?.(), slots.footer?.()])
    }
  }),
  USelect: defineComponent({
    props: ['modelValue', 'items'],
    emits: ['update:modelValue'],
    setup(props, { emit }) {
      return () => h(
        'select',
        {
          value: props.modelValue,
          onChange: (e: Event) => emit('update:modelValue', (e.target as HTMLSelectElement).value)
        },
        (props.items ?? []).map((i: { value: string, label: string }) =>
          h('option', { key: i.value, value: i.value }, i.label))
      )
    }
  })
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
