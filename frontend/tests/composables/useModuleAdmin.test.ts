import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { mockNuxtImport } from '@nuxt/test-utils/runtime'
import type { ApiResponse, ModuleStatus } from '~/types'

/**
 * A timeout, a network error, or an unknown response must never be
 * reported as a confirmed installation failure (#startup-perf). The
 * backend's own `core_module`/`core_module_operation_log` state — read
 * through `/modules/-/status` — is the only authority on success/failure;
 * the client's clock running out just means the client stopped waiting.
 */

const { getMock, postMock } = vi.hoisted(() => ({ getMock: vi.fn(), postMock: vi.fn() }))

mockNuxtImport('useApi', () => () => ({ get: getMock, post: postMock }))

function statusResponse(status: ModuleStatus): ApiResponse<ModuleStatus> {
  return { data: status, message: '' }
}

/** `refresh()` always fires list + status + doctor via `Promise.all`; make
 * `get` branch on the path so each resolves with the right shape. */
function mockRefreshGets() {
  getMock.mockImplementation((path: string) => {
    if (path.includes('/-/status')) return Promise.resolve(statusResponse(DONE))
    if (path.includes('/-/doctor')) {
      return Promise.resolve({ data: { ok: true, orphans: [], missing_dependencies: [], manifest_errors: [], errored_modules: [] }, message: '' })
    }
    return Promise.resolve({ data: [], message: '' })
  })
}

const APPLYING: ModuleStatus = { by_state: {}, pending: ['patients'], errored: [], total: 1 }
const DONE: ModuleStatus = { by_state: {}, pending: [], errored: [], total: 1 }
const FAILED: ModuleStatus = { by_state: {}, pending: [], errored: ['patients'], total: 1 }

describe('useModuleAdmin — classifyModuleStatus (pure)', () => {
  it('reports completed when nothing is pending and nothing errored', async () => {
    const { classifyModuleStatus } = await import('~/composables/useModuleAdmin')
    expect(classifyModuleStatus(DONE)).toBe('completed')
  })

  it('reports applying while something is pending and nothing errored', async () => {
    const { classifyModuleStatus } = await import('~/composables/useModuleAdmin')
    expect(classifyModuleStatus(APPLYING)).toBe('applying')
  })

  it('reports failed when the backend recorded an error, even if also pending', async () => {
    const { classifyModuleStatus } = await import('~/composables/useModuleAdmin')
    expect(classifyModuleStatus(FAILED)).toBe('failed')
  })

  it('reports unknown when no status could be read at all', async () => {
    const { classifyModuleStatus } = await import('~/composables/useModuleAdmin')
    expect(classifyModuleStatus(null)).toBe('unknown')
  })
})

describe('useModuleAdmin — classifyModuleStatus scoped to requested names (GitHub #149)', () => {
  it('an unrelated module\'s stale/concurrent error never overrides this operation\'s own result', async () => {
    const { classifyModuleStatus } = await import('~/composables/useModuleAdmin')
    // "patients" is being installed by THIS operation; "budget" errored
    // from something else entirely (a prior attempt, another admin).
    const status: ModuleStatus = { by_state: {}, pending: [], errored: ['budget'], total: 2 }
    expect(classifyModuleStatus(status, ['patients'])).toBe('completed')
  })

  it('an unrelated module still pending never blocks this operation\'s own "completed"', async () => {
    const { classifyModuleStatus } = await import('~/composables/useModuleAdmin')
    const status: ModuleStatus = { by_state: {}, pending: ['budget'], errored: [], total: 2 }
    expect(classifyModuleStatus(status, ['patients'])).toBe('completed')
  })

  it('still reports failed when the error genuinely belongs to a requested name', async () => {
    const { classifyModuleStatus } = await import('~/composables/useModuleAdmin')
    const status: ModuleStatus = { by_state: {}, pending: [], errored: ['patients', 'budget'], total: 2 }
    expect(classifyModuleStatus(status, ['patients'])).toBe('failed')
  })

  it('an empty requestedNames list falls back to the original system-wide behavior', async () => {
    const { classifyModuleStatus } = await import('~/composables/useModuleAdmin')
    expect(classifyModuleStatus(FAILED, [])).toBe('failed')
    expect(classifyModuleStatus(FAILED)).toBe('failed')
  })
})

describe('useModuleAdmin — pollUntilSettled', () => {
  beforeEach(() => {
    getMock.mockReset()
    vi.useFakeTimers()
  })

  afterEach(() => {
    vi.useRealTimers()
  })

  it('resolves completed as soon as the backend reports nothing pending', async () => {
    const { useModuleAdmin } = await import('~/composables/useModuleAdmin')
    getMock.mockResolvedValue(statusResponse(DONE))
    const admin = useModuleAdmin()

    const resultPromise = admin.pollUntilSettled()
    await vi.runAllTimersAsync()
    const result = await resultPromise

    expect(result.status).toBe('completed')
    expect(result.attempts).toBe(1)
  })

  it('keeps polling through several "applying" responses before completing (slow install)', async () => {
    const { useModuleAdmin } = await import('~/composables/useModuleAdmin')
    getMock
      .mockResolvedValueOnce(statusResponse(APPLYING))
      .mockResolvedValueOnce(statusResponse(APPLYING))
      .mockResolvedValueOnce(statusResponse(APPLYING))
      .mockResolvedValueOnce(statusResponse(DONE))
    const admin = useModuleAdmin()

    const resultPromise = admin.pollUntilSettled()
    await vi.runAllTimersAsync()
    const result = await resultPromise

    expect(result.status).toBe('completed')
    expect(getMock).toHaveBeenCalledTimes(4)
  })

  it('resolves failed only once the backend records an actual error', async () => {
    const { useModuleAdmin } = await import('~/composables/useModuleAdmin')
    getMock
      .mockResolvedValueOnce(statusResponse(APPLYING))
      .mockResolvedValueOnce(statusResponse(FAILED))
    const admin = useModuleAdmin()

    const resultPromise = admin.pollUntilSettled()
    await vi.runAllTimersAsync()
    const result = await resultPromise

    expect(result.status).toBe('failed')
  })

  it('tolerates network errors mid-poll without concluding failure (backend restarting)', async () => {
    const { useModuleAdmin } = await import('~/composables/useModuleAdmin')
    getMock
      .mockRejectedValueOnce(new Error('ECONNREFUSED'))
      .mockRejectedValueOnce(new Error('502'))
      .mockResolvedValueOnce(statusResponse(DONE))
    const admin = useModuleAdmin()

    const resultPromise = admin.pollUntilSettled()
    await vi.runAllTimersAsync()
    const result = await resultPromise

    expect(result.status).toBe('completed')
    expect(getMock).toHaveBeenCalledTimes(3)
  })

  it('returns "unknown", never "failed", once the bounded time budget is exhausted', async () => {
    const { useModuleAdmin } = await import('~/composables/useModuleAdmin')
    getMock.mockRejectedValue(new Error('backend unreachable'))
    const admin = useModuleAdmin()

    const resultPromise = admin.pollUntilSettled({ maxTotalMs: 10_000 })
    await vi.runAllTimersAsync()
    const result = await resultPromise

    expect(result.status).toBe('unknown')
    expect(result.status).not.toBe('failed')
  })

  it('resolves completed for the requested module even while an unrelated one is still pending (GitHub #149)', async () => {
    const { useModuleAdmin } = await import('~/composables/useModuleAdmin')
    const MIXED: ModuleStatus = { by_state: {}, pending: ['budget'], errored: [], total: 2 }
    getMock.mockResolvedValue(statusResponse(MIXED))
    const admin = useModuleAdmin()

    const resultPromise = admin.pollUntilSettled({ names: ['patients'] })
    await vi.runAllTimersAsync()
    const result = await resultPromise

    expect(result.status).toBe('completed')
  })

  it('does not report failed for a requested module when a DIFFERENT, unrelated module is the one erroring (GitHub #149)', async () => {
    const { useModuleAdmin } = await import('~/composables/useModuleAdmin')
    const UNRELATED_ERROR: ModuleStatus = { by_state: {}, pending: [], errored: ['budget'], total: 2 }
    getMock.mockResolvedValue(statusResponse(UNRELATED_ERROR))
    const admin = useModuleAdmin()

    const resultPromise = admin.pollUntilSettled({ names: ['patients'] })
    await vi.runAllTimersAsync()
    const result = await resultPromise

    expect(result.status).toBe('completed')
  })

  it('never exceeds the configured time budget (bounded, not indefinite)', async () => {
    const { useModuleAdmin } = await import('~/composables/useModuleAdmin')
    getMock.mockResolvedValue(statusResponse(APPLYING))
    const admin = useModuleAdmin()

    const resultPromise = admin.pollUntilSettled({ maxTotalMs: 10_000 })
    // Advance well past the budget; the loop must have stopped issuing
    // new requests once the bound was reached rather than continuing
    // to poll forever.
    await vi.advanceTimersByTimeAsync(60_000)
    const result = await resultPromise

    expect(result.status).toBe('unknown')
    const callsAtBound = getMock.mock.calls.length
    await vi.advanceTimersByTimeAsync(60_000)
    expect(getMock.mock.calls.length).toBe(callsAtBound)
  })
})

describe('useModuleAdmin — recovery when the browser was closed during an operation', () => {
  beforeEach(() => {
    getMock.mockReset()
    vi.useFakeTimers()
  })

  afterEach(() => {
    vi.useRealTimers()
  })

  const DOCTOR_OK = { data: { ok: true, orphans: [], missing_dependencies: [], manifest_errors: [], errored_modules: [] }, message: '' }

  it('a crash-interrupted install stays visible as both pending AND errored (real backend semantics)', async () => {
    // ModuleService.status(): `_mark_error` never advances `state` away
    // from to_install/to_upgrade/to_remove — only a successful finalize
    // does. So a failure recorded while nobody was watching leaves the
    // module in BOTH lists simultaneously, not just "errored".
    const FAILED_WHILE_AWAY: ModuleStatus = { by_state: {}, pending: ['patients'], errored: ['patients'], total: 1 }
    const { classifyModuleStatus } = await import('~/composables/useModuleAdmin')
    expect(classifyModuleStatus(FAILED_WHILE_AWAY)).toBe('failed')
  })

  it('reopening the page after a failure-while-away resumes polling and reaches the real "failed" outcome', async () => {
    const { useModuleAdmin } = await import('~/composables/useModuleAdmin')
    const FAILED_WHILE_AWAY: ModuleStatus = { by_state: {}, pending: ['patients'], errored: ['patients'], total: 1 }
    // refresh() fires 3 calls in order: modules list, status, doctor —
    // exactly what the page's onMounted awaits before deciding whether
    // to resume polling.
    getMock
      .mockResolvedValueOnce({ data: [], message: '' })
      .mockResolvedValueOnce(statusResponse(FAILED_WHILE_AWAY))
      .mockResolvedValueOnce(DOCTOR_OK)
      // The resumed poll's own /-/status call — still failed, nothing
      // changed server-side between the mount-time refresh and the poll.
      .mockResolvedValueOnce(statusResponse(FAILED_WHILE_AWAY))

    const admin = useModuleAdmin()
    await admin.refresh()
    expect(admin.status.value?.pending.length).toBeGreaterThan(0)

    // This is exactly what the page does when refresh() on mount finds a
    // non-empty `pending` list: resume polling instead of presenting a
    // stale view, with no new backend state needed to detect it.
    const resultPromise = admin.pollUntilSettled()
    await vi.runAllTimersAsync()
    const result = await resultPromise

    expect(result.status).toBe('failed')
  })

  it('reopening the page after a completion-while-away needs no resume — the fresh list already reflects it', async () => {
    const { useModuleAdmin } = await import('~/composables/useModuleAdmin')
    getMock
      .mockResolvedValueOnce({ data: [], message: '' })
      .mockResolvedValueOnce(statusResponse(DONE))
      .mockResolvedValueOnce(DOCTOR_OK)

    const admin = useModuleAdmin()
    await admin.refresh()

    // Nothing pending -> the page's onMounted correctly skips
    // pollUntilSettled() entirely; the just-fetched list is already the
    // settled truth, with no stale "still applying" state to recover from.
    expect(admin.status.value?.pending.length).toBe(0)
    expect(getMock).toHaveBeenCalledTimes(3)
  })
})

describe('useModuleAdmin — restricted modules stay hidden (GitHub #208)', () => {
  beforeEach(() => {
    getMock.mockReset()
  })

  it('refresh() filters out every one of the eight excluded/deferred modules', async () => {
    const { RESTRICTED_MODULE_IDS } = await import('~/config/restrictedModules')
    expect(RESTRICTED_MODULE_IDS.size).toBe(8)

    const allNames = [...RESTRICTED_MODULE_IDS, 'patients', 'billing']
    getMock.mockImplementation((path: string) => {
      if (path.includes('/-/status')) return Promise.resolve(statusResponse(DONE))
      if (path.includes('/-/doctor')) {
        return Promise.resolve({ data: { ok: true, orphans: [], missing_dependencies: [], manifest_errors: [], errored_modules: [] }, message: '' })
      }
      return Promise.resolve({
        data: allNames.map(name => ({ name, state: 'uninstalled' })),
        message: ''
      })
    })

    const { useModuleAdmin } = await import('~/composables/useModuleAdmin')
    const admin = useModuleAdmin()
    await admin.refresh()

    const visibleNames = admin.modules.value.map(m => m.name)
    expect(visibleNames).toEqual(['patients', 'billing'])
    for (const restricted of RESTRICTED_MODULE_IDS) {
      expect(visibleNames).not.toContain(restricted)
    }
  })
})

describe('useModuleAdmin — bulkInstall/bulkUninstall', () => {
  beforeEach(() => {
    getMock.mockReset()
    postMock.mockReset()
    mockRefreshGets()
  })

  it('installs every name and refreshes exactly once at the end', async () => {
    postMock.mockResolvedValue({ data: { scheduled: [], requires_restart: true }, message: '' })
    const { useModuleAdmin } = await import('~/composables/useModuleAdmin')
    const admin = useModuleAdmin()

    const result = await admin.bulkInstall(['patients', 'budget'])

    expect(result.succeeded).toEqual(['patients', 'budget'])
    expect(result.failed).toEqual([])
    expect(postMock).toHaveBeenCalledTimes(2)
    expect(postMock).toHaveBeenNthCalledWith(1, expect.stringContaining('/patients/install'), null, expect.anything())
    expect(postMock).toHaveBeenNthCalledWith(2, expect.stringContaining('/budget/install'), null, expect.anything())
    // Exactly one refresh (list + status + doctor), not one per installed name.
    expect(getMock).toHaveBeenCalledTimes(3)
  })

  it('splits succeeded/failed on partial failure, still refreshes once, and never throws', async () => {
    postMock.mockImplementation((path: string) => {
      if (path.includes('/billing/')) return Promise.reject(new Error('required by invoices'))
      return Promise.resolve({ data: { scheduled: [], requires_restart: true }, message: '' })
    })
    const { useModuleAdmin } = await import('~/composables/useModuleAdmin')
    const admin = useModuleAdmin()

    const result = await admin.bulkUninstall(['patients', 'billing'])

    expect(result.succeeded).toEqual(['patients'])
    expect(result.failed).toEqual([{ name: 'billing', error: 'required by invoices' }])
    expect(getMock).toHaveBeenCalledTimes(3)
  })

  it('reports every name as failed, with none succeeded, when every call rejects', async () => {
    postMock.mockRejectedValue(new Error('backend unreachable'))
    const { useModuleAdmin } = await import('~/composables/useModuleAdmin')
    const admin = useModuleAdmin()

    const result = await admin.bulkInstall(['patients', 'budget'])

    expect(result.succeeded).toEqual([])
    expect(result.failed).toEqual([
      { name: 'patients', error: 'backend unreachable' },
      { name: 'budget', error: 'backend unreachable' }
    ])
    expect(getMock).toHaveBeenCalledTimes(3)
  })

  it('passes force=true through to the uninstall endpoint', async () => {
    postMock.mockResolvedValue({ data: { scheduled: [], requires_restart: true }, message: '' })
    const { useModuleAdmin } = await import('~/composables/useModuleAdmin')
    const admin = useModuleAdmin()

    await admin.bulkUninstall(['legacy_module'], true)

    expect(postMock).toHaveBeenCalledWith(
      expect.stringContaining('/legacy_module/uninstall?force=true'),
      null,
      expect.anything()
    )
  })
})

// GitHub #148 (DF-147): the mutation itself (install/uninstall/upgrade)
// already succeeded by the time its own trailing `refresh()` runs — a
// failure in that refresh (list/status/doctor, fetched in parallel) is a
// stale read, never evidence the mutation was rejected. Before this fix,
// `install()` etc. awaited a plain `refresh()` and let its throw escape.
describe('useModuleAdmin — refresh failures never read back as a rejected mutation', () => {
  beforeEach(() => {
    getMock.mockReset()
    postMock.mockReset()
  })

  it('install() resolves with the scheduled list even when the trailing refresh fails', async () => {
    postMock.mockResolvedValue({ data: { scheduled: ['patients'], requires_restart: true }, message: '' })
    getMock.mockRejectedValue(new Error('502 Bad Gateway'))
    const { useModuleAdmin } = await import('~/composables/useModuleAdmin')
    const admin = useModuleAdmin()

    const scheduled = await admin.install('patients')

    expect(scheduled).toEqual(['patients'])
    // The failed refresh is still recorded, just not thrown.
    expect(admin.error.value).toBe('502 Bad Gateway')
  })

  it('uninstall() never throws when the trailing refresh fails', async () => {
    postMock.mockResolvedValue({ data: { scheduled: ['patients'], requires_restart: true }, message: '' })
    getMock.mockRejectedValue(new Error('network error'))
    const { useModuleAdmin } = await import('~/composables/useModuleAdmin')
    const admin = useModuleAdmin()

    await expect(admin.uninstall('patients')).resolves.toBeUndefined()
    expect(admin.error.value).toBe('network error')
  })

  it('upgrade() resolves with the scheduled list even when the trailing refresh fails', async () => {
    postMock.mockResolvedValue({ data: { scheduled: ['patients'], requires_restart: true }, message: '' })
    getMock.mockRejectedValue(new Error('timeout'))
    const { useModuleAdmin } = await import('~/composables/useModuleAdmin')
    const admin = useModuleAdmin()

    const scheduled = await admin.upgrade('patients')

    expect(scheduled).toEqual(['patients'])
    expect(admin.error.value).toBe('timeout')
  })

  it('bulkInstall() still reports per-item results when the trailing refresh fails', async () => {
    postMock.mockResolvedValue({ data: { scheduled: [], requires_restart: true }, message: '' })
    getMock.mockRejectedValue(new Error('backend restarting'))
    const { useModuleAdmin } = await import('~/composables/useModuleAdmin')
    const admin = useModuleAdmin()

    const result = await admin.bulkInstall(['patients', 'budget'])

    expect(result.succeeded).toEqual(['patients', 'budget'])
    expect(result.failed).toEqual([])
    expect(admin.error.value).toBe('backend restarting')
  })

  it('a genuine mutation rejection (the POST itself) still throws, unaffected by this fix', async () => {
    postMock.mockRejectedValue(new Error('Module is marked installable=False'))
    const { useModuleAdmin } = await import('~/composables/useModuleAdmin')
    const admin = useModuleAdmin()

    await expect(admin.install('legacy_module')).rejects.toThrow('Module is marked installable=False')
    // No refresh was reached, so no stale-read error either.
    expect(admin.error.value).toBeNull()
  })
})
