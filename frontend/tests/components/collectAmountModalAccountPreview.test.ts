import { defineComponent, h } from 'vue'
import { flushPromises } from '@vue/test-utils'
import { mockNuxtImport, mountSuspended } from '@nuxt/test-utils/runtime'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import CollectAmountModal from '~/components/shared/CollectAmountModal.vue'

// UModal teleports its content behind a Dialog/Presence transition --
// not worth fighting in a unit test (same convention as
// tests/payments/refundConfirmModal.test.ts). Stubbed to render the
// body/footer slots directly in place.
const stubs = {
  UModal: defineComponent({
    setup(_props, { slots }) {
      return () => h('div', [slots.body?.(), slots.footer?.()])
    }
  })
}

/**
 * F6 Task 31: CollectAmountModal's read-only treasury-account preview.
 *
 * Display-only, by explicit product decision (master ledger F6 Task 31) —
 * this modal never offers an account override and never duplicates
 * treasury's own routing logic (`AccountRoutingService.resolve_account`,
 * `backend/app/modules/treasury/routing.py`). These tests mirror that
 * function's own three-case contract against the exact same data shape
 * `GET /treasury/accounts/eligible` returns, so a future change to either
 * side that drifts the other is caught here rather than live.
 *
 * The preview only refreshes on a real `open` false->true transition
 * (`watch(() => props.open, ...)`, not `immediate`) -- matching how
 * every real caller (BudgetCollectModal/InvoiceCollectModal) drives
 * this prop (`ref(false)` toggled to `true` on "Collect" click). Every
 * test below mounts closed and opens via `setProps`, not `open: true`
 * at mount, to exercise that same real transition rather than relying
 * on the ref's own initial default.
 */

const { getMock } = vi.hoisted(() => ({ getMock: vi.fn() }))

mockNuxtImport('useApi', () => () => ({
  get: getMock,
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

const modulesMock = vi.hoisted(() => ({ modules: { value: [] as { name: string }[] } }))
mockNuxtImport('useModules', () => () => modulesMock)

function account(id: string, name: string, isDefault: boolean) {
  return { id, name, is_default: isDefault }
}

async function mountClosed() {
  return mountSuspended(CollectAmountModal, {
    global: { stubs },
    props: { open: false, title: 'x', pendingAmount: 100 }
  })
}

describe('CollectAmountModal — treasury account preview (F6 Task 31)', () => {
  beforeEach(() => {
    getMock.mockReset()
    modulesMock.modules.value = [{ name: 'treasury' }]
  })

  it('shows nothing at all when the treasury module is not installed', async () => {
    modulesMock.modules.value = []
    getMock.mockResolvedValue({ data: [] })
    const wrapper = await mountClosed()
    await wrapper.setProps({ open: true })
    await flushPromises()

    expect(getMock).not.toHaveBeenCalled()
    expect(wrapper.text()).not.toContain('shared.collect.accountPreview')
    expect(wrapper.text()).not.toContain('shared.collect.accountAutoAssigned')
    expect(wrapper.text()).not.toContain('shared.collect.accountRoutingAmbiguous')
  })

  it('shows the auto-assign message when zero accounts are eligible (resolve_account just-in-time creates one)', async () => {
    getMock.mockResolvedValue({ data: [] })
    const wrapper = await mountClosed()
    await wrapper.setProps({ open: true })
    await flushPromises()

    expect(wrapper.text()).toContain('shared.collect.accountAutoAssigned')
    expect(wrapper.text()).not.toContain('shared.collect.accountRoutingAmbiguous')
  })

  it('names the account when exactly one is eligible', async () => {
    getMock.mockResolvedValue({ data: [account('A', 'Main Bank USD', false)] })
    const wrapper = await mountClosed()
    await wrapper.setProps({ open: true })
    await flushPromises()

    expect(wrapper.text()).toContain('shared.collect.accountPreview')
    expect(wrapper.text()).toContain('Main Bank USD')
  })

  it('names the flagged default account when more than one is eligible', async () => {
    getMock.mockResolvedValue({
      data: [account('A', 'Secondary', false), account('B', 'Primary Default', true)]
    })
    const wrapper = await mountClosed()
    await wrapper.setProps({ open: true })
    await flushPromises()

    expect(wrapper.text()).toContain('Primary Default')
    expect(wrapper.text()).not.toContain('Secondary')
  })

  it('shows a distinct ambiguous-routing warning (never a guess, never the calm auto-assign copy) when more than one account is eligible and none is flagged default', async () => {
    // This is resolve_account's own "data-integrity state" branch — it
    // raises ValueError rather than auto-creating, so this case must
    // never be collapsed into the same copy as the zero-eligible case.
    getMock.mockResolvedValue({
      data: [account('A', 'Account A', false), account('B', 'Account B', false)]
    })
    const wrapper = await mountClosed()
    await wrapper.setProps({ open: true })
    await flushPromises()

    expect(wrapper.text()).toContain('shared.collect.accountRoutingAmbiguous')
    expect(wrapper.text()).not.toContain('shared.collect.accountAutoAssigned')
    expect(wrapper.text()).not.toContain('Account A')
    expect(wrapper.text()).not.toContain('Account B')
  })

  it('shows nothing (no guess) when the eligible-accounts request fails', async () => {
    getMock.mockRejectedValue(new Error('network down'))
    const wrapper = await mountClosed()
    await wrapper.setProps({ open: true })
    await flushPromises()

    expect(wrapper.text()).not.toContain('shared.collect.accountPreview')
    expect(wrapper.text()).not.toContain('shared.collect.accountRoutingAmbiguous')
    // Zero-eligible and a failed request both leave resolvedAccountName
    // null and accountRoutingAmbiguous false -- same observable render
    // as the auto-assign case. That's acceptable here (both genuinely
    // mean "no reliable guess"); what must never happen is rendering a
    // guessed account name on a failed request.
  })

  it('re-resolves when the selected method changes', async () => {
    getMock.mockResolvedValueOnce({ data: [account('A', 'Cash Drawer', true)] })
    const wrapper = await mountClosed()
    await wrapper.setProps({ open: true })
    await flushPromises()
    expect(wrapper.text()).toContain('Cash Drawer')

    getMock.mockResolvedValueOnce({ data: [account('B', 'Wire Account', true)] })
    await wrapper.findAll('button').find(b => b.text().includes('payments.methods.bank_transfer'))!.trigger('click')
    await flushPromises()

    expect(wrapper.text()).toContain('Wire Account')
    expect(wrapper.text()).not.toContain('Cash Drawer')
  })
})

describe('CollectAmountModal — submit label precedence (F6 Task 31)', () => {
  beforeEach(() => {
    getMock.mockReset()
    getMock.mockResolvedValue({ data: [] })
    modulesMock.modules.value = []
  })

  it('a staged method always shows the staged copy, overriding a caller-supplied submit-label', async () => {
    const wrapper = await mountSuspended(CollectAmountModal, {
      global: { stubs },
      props: { open: false, title: 'x', pendingAmount: 100, submitLabel: 'Collect budget' }
    })
    await wrapper.setProps({ open: true })
    await flushPromises()

    await wrapper.findAll('button').find(b => b.text().includes('payments.methods.bank_transfer'))!.trigger('click')
    await flushPromises()

    expect(wrapper.text()).toContain('shared.collect.stage')
    expect(wrapper.text()).not.toContain('Collect budget')
  })

  it('a non-staged method keeps the caller-supplied submit-label', async () => {
    const wrapper = await mountSuspended(CollectAmountModal, {
      global: { stubs },
      props: { open: false, title: 'x', pendingAmount: 100, submitLabel: 'Collect budget' }
    })
    await wrapper.setProps({ open: true })
    await flushPromises()
    // Default method is cash -- non-staged.

    expect(wrapper.text()).toContain('Collect budget')
    expect(wrapper.text()).not.toContain('shared.collect.stage')
  })

  it('a non-staged method with no caller label falls back to the generic submit copy', async () => {
    const wrapper = await mountSuspended(CollectAmountModal, {
      global: { stubs },
      props: { open: false, title: 'x', pendingAmount: 100 }
    })
    await wrapper.setProps({ open: true })
    await flushPromises()

    expect(wrapper.text()).toContain('shared.collect.submit')
  })
})
