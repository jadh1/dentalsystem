import { flushPromises } from '@vue/test-utils'
import { mockNuxtImport, mountSuspended } from '@nuxt/test-utils/runtime'
import { beforeEach, describe, expect, it, vi } from 'vitest'
// Module-layer Vue SFCs are imported through the `module_layers/<name>`
// symlink (resolved by Nuxt's layer extension), matching the convention
// in tests/payments/refundConfirmModal.test.ts — not the `#module-layers`
// alias, which only resolves plain .ts utilities for vitest.
import TreasuryIndexPage from '../../module_layers/treasury/frontend/pages/treasury/index.vue'

interface Account {
  id: string
  name: string
  kind: string
  opening_balance: string
  is_active: boolean
  balance: string
}

function account(id: string, name: string): Account {
  return { id, name, kind: 'cash', opening_balance: '0.00', is_active: true, balance: '0.00' }
}

function entry(id: string, memo: string) {
  return { id, account_id: id, group_id: 'g', kind: 'correction_in', amount: '10.00', at: '2026-01-01T00:00:00Z', memo }
}

function deferred<T>() {
  let resolve!: (v: T) => void
  const promise = new Promise<T>((res) => {
    resolve = res
  })
  return { promise, resolve }
}

// `useTreasury` is a module-layer-only auto-import — the page's own
// source has no import statement for it at all (only a type-only
// import), so its compiled call site is a bare global reference, same
// as `usePayments()` in `tests/payments/refundConfirmModal.test.ts`.
// `vi.stubGlobal` intercepts that directly; `vi.mock` against the
// composable's file path does not, since nothing in the compiled
// output actually imports from that path (confirmed live:
// `vi.mock` here threw `ReferenceError: useTreasury is not defined`).
const statementMock = vi.fn()
const listAccountsMock = vi.fn()
function stubUseTreasury() {
  vi.stubGlobal('useTreasury', () => ({
    listAccounts: listAccountsMock,
    createAccount: vi.fn(),
    updateAccount: vi.fn(),
    transfer: vi.fn(),
    statement: statementMock,
    correct: vi.fn()
  }))
}
stubUseTreasury()
// Host-level composables resolve through Nuxt's `#imports` virtual module,
// which `mockNuxtImport` patches directly (unlike the module-layer case
// above, where the compiled call site points at a real file, not `#imports`).
mockNuxtImport('usePermissions', () => () => ({ can: () => true }))
mockNuxtImport('useOrgDateTime', () => () => ({ formatDateTime: (iso: string) => iso }))
mockNuxtImport('useCurrency', () => () => ({ format: (v: unknown) => String(v), symbol: () => '$' }))
mockNuxtImport('useToast', () => () => ({ add: vi.fn() }))
mockNuxtImport('useI18n', () => () => ({ t: (key: string) => key }))

describe('treasury/index.vue account switching (GitHub #196)', () => {
  beforeEach(() => {
    // Re-assert the global stub before every test, not just once at file
    // load (CI, 2026-12-22: this suite passes in isolation and in every
    // smaller combination tried, but fails intermittently inside the full
    // 99-file run with a REAL network call reaching `useApi()`'s $fetch —
    // proof the module-scope stub above was not the active `useTreasury`
    // binding for that run. Root cause not pinned down with certainty
    // (suspected: some other file's `vi.stubGlobal`/environment teardown
    // interaction under full-suite thread scheduling), but re-stubbing
    // per-test is free and closes the most likely failure mode regardless
    // of which mechanism clears it.
    stubUseTreasury()
    statementMock.mockReset()
    listAccountsMock.mockReset()
    listAccountsMock.mockResolvedValue([account('A', 'Caja A'), account('B', 'Caja B')])
  })

  it('loads the first account on mount without a duplicate statement call', async () => {
    statementMock.mockResolvedValueOnce([entry('A', 'opening')])
    const wrapper = await mountSuspended(TreasuryIndexPage)
    await flushPromises()

    expect(statementMock).toHaveBeenCalledTimes(1)
    expect(statementMock).toHaveBeenCalledWith('A')
    expect(wrapper.text()).toContain('Caja A')
    expect(wrapper.text()).toContain('opening')
  })

  it('an older in-flight request never overwrites a newer selection, however it resolves', async () => {
    statementMock.mockResolvedValueOnce([entry('A', 'a-entry-1')]) // initial load of A
    const wrapper = await mountSuspended(TreasuryIndexPage)
    await flushPromises()
    expect(wrapper.text()).toContain('a-entry-1')

    // Select B — request #2, left pending.
    const forB = deferred<ReturnType<typeof entry>[]>()
    statementMock.mockReturnValueOnce(forB.promise)
    await wrapper.findAll('button').find(b => b.text().includes('Caja B'))!.trigger('click')
    await flushPromises()

    // Select A again before B resolves — request #3 (the newest), also pending.
    const forA2 = deferred<ReturnType<typeof entry>[]>()
    statementMock.mockReturnValueOnce(forA2.promise)
    await wrapper.findAll('button').find(b => b.text().includes('Caja A'))!.trigger('click')
    await flushPromises()

    // The stale #2 (B) resolves AFTER the newer #3 (A) request started —
    // it must be discarded, not shown under A's own heading.
    forB.resolve([entry('B', 'b-entry')])
    await flushPromises()
    expect(wrapper.text()).toContain('Caja A')
    expect(wrapper.text()).not.toContain('b-entry')

    // #3 (A) finally resolves and is the one actually displayed.
    forA2.resolve([entry('A', 'a-entry-2')])
    await flushPromises()
    expect(wrapper.text()).toContain('Caja A')
    expect(wrapper.text()).toContain('a-entry-2')
    expect(wrapper.text()).not.toContain('b-entry')
  })

  it('a rejected request for the newly-selected account shows an error, not the previous account\'s stale entries', async () => {
    statementMock.mockResolvedValueOnce([entry('A', 'a-entry')])
    const wrapper = await mountSuspended(TreasuryIndexPage)
    await flushPromises()
    expect(wrapper.text()).toContain('a-entry')

    statementMock.mockRejectedValueOnce(new Error('network down'))
    await wrapper.findAll('button').find(b => b.text().includes('Caja B'))!.trigger('click')
    await flushPromises()

    expect(wrapper.text()).toContain('Caja B')
    expect(wrapper.text()).not.toContain('a-entry')
    expect(wrapper.text()).toContain('network down')
  })
})
