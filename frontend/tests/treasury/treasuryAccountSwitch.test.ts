import { flushPromises } from '@vue/test-utils'
import { mockNuxtImport, mountSuspended } from '@nuxt/test-utils/runtime'
import { beforeEach, describe, expect, it, vi } from 'vitest'
// Module-layer Vue SFCs are imported through the `module_layers/<name>`
// symlink (resolved by Nuxt's layer extension), matching the convention
// in tests/payments/refundConfirmModal.test.ts — not the `#module-layers`
// alias, which only resolves plain .ts utilities for vitest.
import TreasuryIndexPage from '../../module_layers/treasury/frontend/pages/treasury/index.vue'
// Type-only — erased at build time, so this adds no runtime coupling to
// the stubbed composable below. Pins `statementResult`'s return shape to
// the real `statement()` signature so a future drift is at least a
// visible type error to anyone running a scoped `vue-tsc`/editor check
// against this file. **Not currently CI-enforced**: confirmed directly
// that neither existing typecheck mechanism actually covers this file —
// `.nuxt/tsconfig.json`'s `include` only picks up `tests/nuxt/**/*`, not
// this file's own `tests/treasury/**/*`, and `vitest.config.ts` has no
// `typecheck` block, so plain `vitest run` (what `npm run test`/CI's
// `frontend-test` job actually runs) never type-checks any `.test.ts`
// file at all. Verified empirically: deliberately breaking this file's
// types produced zero errors from either `nuxt typecheck` or a direct
// `vue-tsc --noEmit -p .` run. That gap is real and repo-wide — tracked
// separately (CI repair #203/#204/#384's engineering-enforcement item),
// not papered over here with a false claim of enforcement.
import type { useTreasury } from '../../module_layers/treasury/frontend/composables/useTreasury'

type StatementResult = Awaited<ReturnType<ReturnType<typeof useTreasury>['statement']>>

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

// GitHub #197: `useTreasury().statement()` returns `{ entries, hasMore }`,
// not a bare array — statementMock must match that shape, or the page's
// own `result.entries` destructure silently reads the mock array's own
// built-in `.entries` iterator method instead of any real data.
function statementResult(entries: ReturnType<typeof entry>[], hasMore = false): StatementResult {
  return { entries, hasMore }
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
const { statementMock, listAccountsMock, listSettlementsMock } = vi.hoisted(() => ({
  statementMock: vi.fn(),
  listAccountsMock: vi.fn(),
  listSettlementsMock: vi.fn()
}))
function stubUseTreasury() {
  vi.stubGlobal('useTreasury', () => ({
    listAccounts: listAccountsMock,
    createAccount: vi.fn(),
    updateAccount: vi.fn(),
    // F6 Task 33: setDefaultAccount/listSettlements/confirmSettlement are
    // called unconditionally on mount (the latter two by this page's own
    // onMounted + the always-rendered ConfirmSettlementModal child, even
    // while its own `open` prop is false) — must be present or mounting
    // the page throws "... is not a function", not merely untested.
    setDefaultAccount: vi.fn(),
    transfer: vi.fn(),
    statement: statementMock,
    correct: vi.fn(),
    listSettlements: listSettlementsMock,
    confirmSettlement: vi.fn(),
    reverseSettlement: vi.fn()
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
// Defense-in-depth (CI, 2026-12-22): this suite passes in isolation and in
// every smaller combination tried locally, but failed intermittently inside
// the full 99-file suite with a REAL network call reaching `useApi()`'s
// $fetch — proof the `vi.stubGlobal('useTreasury', ...)` binding above was
// not the active one for that run on some runs. Root cause not pinned down
// with certainty (tried re-asserting the stub in `beforeEach`; that alone
// did not resolve it on the next CI run either). Routing a mocked `useApi`
// through the SAME `statementMock`/`listAccountsMock` spies means that even
// if the real `useTreasury()` ever runs in place of the stub above, it
// still calls through to these exact spies (via the real composable's own
// `api.get()` calls) instead of ever reaching a real socket — every
// assertion below observes the same calls either way, and a genuine escape
// now fails loudly (`unexpected GET ...`) instead of timing out on a
// network connection that was never going to succeed in a test environment.
mockNuxtImport('useApi', () => () => ({
  get: vi.fn(async (url: string) => {
    if (url === '/api/v1/treasury/accounts') return { data: await listAccountsMock() }
    const entries = url.match(/^\/api\/v1\/treasury\/accounts\/([^/]+)\/entries$/)
    if (entries) return { data: await statementMock(entries[1]) }
    throw new Error(`useApi fallback mock: unexpected GET ${url}`)
  }),
  post: vi.fn(),
  patch: vi.fn(),
  put: vi.fn(),
  del: vi.fn(),
  raw: vi.fn()
}))

describe('treasury/index.vue account switching (GitHub #196)', () => {
  beforeEach(() => {
    // Re-assert the global stub before every test too, not just once at
    // file load — free, and closes one more possible failure mode even
    // though it alone did not resolve the CI flake described above.
    stubUseTreasury()
    statementMock.mockReset()
    listAccountsMock.mockReset()
    listSettlementsMock.mockReset()
    listAccountsMock.mockResolvedValue([account('A', 'Caja A'), account('B', 'Caja B')])
    listSettlementsMock.mockResolvedValue([])
  })

  it('loads the first account on mount without a duplicate statement call', async () => {
    statementMock.mockResolvedValueOnce(statementResult([entry('A', 'opening')]))
    const wrapper = await mountSuspended(TreasuryIndexPage, {
      global: { stubs: { ConfirmSettlementModal: true, ReverseSettlementModal: true } }
    })
    await flushPromises()

    expect(statementMock).toHaveBeenCalledTimes(1)
    expect(statementMock).toHaveBeenCalledWith('A')
    expect(wrapper.text()).toContain('Caja A')
    expect(wrapper.text()).toContain('opening')
  })

  it('an older in-flight request never overwrites a newer selection, however it resolves', async () => {
    statementMock.mockResolvedValueOnce(statementResult([entry('A', 'a-entry-1')])) // initial load of A
    const wrapper = await mountSuspended(TreasuryIndexPage, {
      global: { stubs: { ConfirmSettlementModal: true, ReverseSettlementModal: true } }
    })
    await flushPromises()
    expect(wrapper.text()).toContain('a-entry-1')

    // Select B — request #2, left pending.
    const forB = deferred<ReturnType<typeof statementResult>>()
    statementMock.mockReturnValueOnce(forB.promise)
    await wrapper.findAll('button').find(b => b.text().includes('Caja B'))!.trigger('click')
    await flushPromises()

    // Select A again before B resolves — request #3 (the newest), also pending.
    const forA2 = deferred<ReturnType<typeof statementResult>>()
    statementMock.mockReturnValueOnce(forA2.promise)
    await wrapper.findAll('button').find(b => b.text().includes('Caja A'))!.trigger('click')
    await flushPromises()

    // The stale #2 (B) resolves AFTER the newer #3 (A) request started —
    // it must be discarded, not shown under A's own heading.
    forB.resolve(statementResult([entry('B', 'b-entry')]))
    await flushPromises()
    expect(wrapper.text()).toContain('Caja A')
    expect(wrapper.text()).not.toContain('b-entry')

    // #3 (A) finally resolves and is the one actually displayed.
    forA2.resolve(statementResult([entry('A', 'a-entry-2')]))
    await flushPromises()
    expect(wrapper.text()).toContain('Caja A')
    expect(wrapper.text()).toContain('a-entry-2')
    expect(wrapper.text()).not.toContain('b-entry')
  })

  it('a rejected request for the newly-selected account shows an error, not the previous account\'s stale entries', async () => {
    statementMock.mockResolvedValueOnce(statementResult([entry('A', 'a-entry')]))
    const wrapper = await mountSuspended(TreasuryIndexPage, {
      global: { stubs: { ConfirmSettlementModal: true, ReverseSettlementModal: true } }
    })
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
