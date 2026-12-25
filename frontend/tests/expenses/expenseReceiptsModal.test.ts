import { defineComponent, h } from 'vue'
import { flushPromises } from '@vue/test-utils'
import { mockNuxtImport, mountSuspended } from '@nuxt/test-utils/runtime'
import { beforeEach, describe, expect, it, vi } from 'vitest'
// Module-layer Vue SFC, same convention as other treasury/payments tests.
import ExpenseReceiptsModal from '../../module_layers/expenses/frontend/components/ExpenseReceiptsModal.vue'

/**
 * F6 Task 34: receipts are append-only (no replace/delete) — this test
 * covers listing on open, upload calling useExpenses().uploadReceipt,
 * and a refreshed list afterward.
 */

const stubs = {
  UModal: defineComponent({
    setup(_props, { slots }) {
      return () => h('div', [slots.body?.(), slots.footer?.()])
    }
  })
}

mockNuxtImport('useI18n', () => () => ({ t: (key: string) => key }))
mockNuxtImport('useOrgDateTime', () => () => ({ formatDateTime: (iso: string) => iso }))
mockNuxtImport('useToast', () => () => ({ add: vi.fn() }))
// Only needed for the $fetch defense-in-depth below (uploadReceipt's own dependencies,
// per useExpenses.ts) — not required on the normal stubUseExpenses() path.
mockNuxtImport('useSessionRequest', () => () => ({ csrfHeaders: () => ({}) }))
mockNuxtImport('useAuth', () => () => ({ refresh: vi.fn(async () => true), logout: vi.fn() }))

const { listReceiptsMock, uploadReceiptMock, downloadReceiptMock } = vi.hoisted(() => ({
  listReceiptsMock: vi.fn(),
  uploadReceiptMock: vi.fn(),
  downloadReceiptMock: vi.fn()
}))
function stubUseExpenses() {
  vi.stubGlobal('useExpenses', () => ({
    listReceipts: listReceiptsMock,
    uploadReceipt: uploadReceiptMock,
    downloadReceipt: downloadReceiptMock
  }))
}
stubUseExpenses()
// Defense-in-depth (same CI flake class as tests/treasury/treasuryAccountSwitch.test.ts's
// own documented 2026-12-22 finding, confirmed live on this file by PR #404's own CI run):
// if the stubGlobal binding above isn't active on some run, the real composable's own
// api.get call lands here instead of a real socket.
mockNuxtImport('useApi', () => () => ({
  // useExpenses.listReceipts(id) returns api.get(...)'s result directly (no .data
  // extraction) — listReceiptsMock's own resolved value already IS the full envelope
  // (`{ data: [...] }`), so this must not wrap it again.
  get: vi.fn(async (url: string) => {
    const match = url.match(/^\/api\/v1\/expenses\/([^/]+)\/receipts$/)
    if (match) return await listReceiptsMock(match[1])
    throw new Error(`useApi fallback mock: unexpected GET ${url}`)
  }),
  post: vi.fn(),
  patch: vi.fn(),
  put: vi.fn(),
  del: vi.fn(),
  raw: vi.fn()
}))
// Same defense, for uploadReceipt specifically — it bypasses useApi entirely and
// calls the global `$fetch` directly (FormData body useApi doesn't model, per
// useExpenses.ts's own comment), the same established pattern as
// tests/composables/useDocumentsUploadAuth.test.ts's `vi.stubGlobal('$fetch', ...)`.
vi.stubGlobal('$fetch', vi.fn(async (url: string, options: { body: FormData }) => {
  const match = url.match(/^\/api\/v1\/expenses\/([^/]+)\/receipts$/)
  if (match) {
    const file = options.body.get('file')
    return { data: await uploadReceiptMock(match[1], file) }
  }
  throw new Error(`$fetch fallback mock: unexpected call to ${url}`)
}))

function expense() {
  return {
    id: 'exp-1',
    clinic_id: 'clinic-1',
    category: 'rent',
    amount: '1200.000',
    expense_date: '2026-01-01',
    description: null,
    created_by: 'user-1',
    created_at: '2026-01-01T00:00:00Z',
    updated_at: '2026-01-01T00:00:00Z',
    currency: 'USD',
    method: 'bank_transfer',
    payment_status: 'paid',
    source_ref: null
  }
}

function receipt(id: string, filename: string) {
  return {
    id,
    expense_id: 'exp-1',
    original_filename: filename,
    mime_type: 'application/pdf',
    file_size: 1024,
    uploaded_by: 'user-1',
    created_at: '2026-01-01T00:00:00Z'
  }
}

describe('ExpenseReceiptsModal (F6 Task 34)', () => {
  beforeEach(() => {
    stubUseExpenses()
    listReceiptsMock.mockReset()
    uploadReceiptMock.mockReset()
    downloadReceiptMock.mockReset()
  })

  it('lists existing receipts when opened', async () => {
    listReceiptsMock.mockResolvedValue({ data: [receipt('r1', 'invoice.pdf')] })
    const wrapper = await mountSuspended(ExpenseReceiptsModal, {
      global: { stubs },
      props: { open: false, expense: expense() }
    })
    await wrapper.setProps({ open: true })
    await flushPromises()

    expect(listReceiptsMock).toHaveBeenCalledWith('exp-1')
    expect(wrapper.text()).toContain('invoice.pdf')
  })

  it('shows the empty state when there are no receipts', async () => {
    listReceiptsMock.mockResolvedValue({ data: [] })
    const wrapper = await mountSuspended(ExpenseReceiptsModal, {
      global: { stubs },
      props: { open: false, expense: expense() }
    })
    await wrapper.setProps({ open: true })
    await flushPromises()

    expect(wrapper.text()).toContain('expenses.noReceipts')
  })

  it('uploads a selected file through useExpenses().uploadReceipt and refreshes the list', async () => {
    listReceiptsMock.mockResolvedValueOnce({ data: [] })
    uploadReceiptMock.mockResolvedValue(receipt('r2', 'new-receipt.pdf'))
    listReceiptsMock.mockResolvedValueOnce({ data: [receipt('r2', 'new-receipt.pdf')] })
    const wrapper = await mountSuspended(ExpenseReceiptsModal, {
      global: { stubs },
      props: { open: false, expense: expense() }
    })
    await wrapper.setProps({ open: true })
    await flushPromises()

    const fileInput = wrapper.find('input[type="file"]')
    const file = new File(['content'], 'new-receipt.pdf', { type: 'application/pdf' })
    Object.defineProperty(fileInput.element, 'files', { value: [file] })
    await fileInput.trigger('change')
    await flushPromises()

    expect(uploadReceiptMock).toHaveBeenCalledWith('exp-1', file)
    expect(listReceiptsMock).toHaveBeenCalledTimes(2)
    expect(wrapper.text()).toContain('new-receipt.pdf')
  })

  it('loads existing receipts even when mounted already open (the real app shape — root CLAUDE.md incident)', async () => {
    // Unlike the other tests above (mount closed, then toggle to open —
    // correctly fires a non-immediate `watch` on that transition), the
    // real page mounts this component with `v-if="receiptsTarget"` — the
    // component is created and destroyed each time `openReceipts()`
    // runs, so its very first render already has `open === true` baked
    // in. A non-immediate `watch(() => props.open, ...)` never fires
    // for an already-true initial value, so `load()` never ran — every
    // real first open of this modal showed the empty state even when
    // receipts already existed. Same bug class as treasury's
    // ReverseSettlementModal and expenses' own CorrectExpenseModal (F6
    // Task 43) — this is the third instance, caught by inspection of
    // the identical mounting pattern.
    listReceiptsMock.mockResolvedValue({ data: [receipt('r1', 'invoice.pdf')] })
    const wrapper = await mountSuspended(ExpenseReceiptsModal, {
      global: { stubs },
      props: { open: true, expense: expense() }
    })
    await flushPromises()

    expect(listReceiptsMock).toHaveBeenCalledWith('exp-1')
    expect(wrapper.text()).toContain('invoice.pdf')
  })
})
