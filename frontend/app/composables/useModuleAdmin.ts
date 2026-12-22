/**
 * Admin-only composable for the module lifecycle API.
 *
 * Distinct from `useModules` (backend-driven nav for the sidebar). This
 * one powers the /settings/modules page: install / uninstall / upgrade /
 * restart, plus status and doctor polling.
 */

import { RESTRICTED_MODULE_IDS } from '~/config/restrictedModules'
import { errorMessage } from '~/utils/error'
import type {
  ApiResponse,
  ModuleDoctorReport,
  ModuleInfo,
  ModuleOperationLogEntry,
  ModuleOperationResult,
  ModuleStatus
} from '~/types'

const MODULES_BASE = '/api/v1/modules'

/**
 * Excluded/deferred modules hidden from the module admin UI by an
 * explicit, final product decision (GitHub #208) — not removed, not
 * uninstalled, just never shown or activatable here. The backend
 * independently rejects activation through every path regardless of
 * this list (`core/plugins/restricted.py`); this is the UI-hiding half.
 */
const HIDDEN_MODULE_IDS = RESTRICTED_MODULE_IDS

/** Grace period after `restart()` so SIGTERM has time to take effect. */
const POLL_INITIAL_DELAY_MS = 1_500
/** Backoff schedule between polls (ms), capped at the last entry. */
const POLL_BACKOFF_SCHEDULE_MS = [2_000, 2_000, 3_000, 5_000, 5_000, 10_000]
/**
 * Bounded ceiling on total poll time. Not a correctness signal — reaching
 * it means "the client stopped waiting", not "the install failed". Sized
 * with margin over a worst-case restart; real failures are detected far
 * earlier via `error_message`, not by waiting this long.
 */
const POLL_MAX_TOTAL_MS = 180_000

export type ModuleInstallProgressStatus = 'completed' | 'applying' | 'failed' | 'unknown'

export interface ModuleInstallProgress {
  status: ModuleInstallProgressStatus
  moduleStatus: ModuleStatus | null
  attempts: number
}

/** Outcome of a bulk install/uninstall — never throws, always reports per-name results. */
export interface BulkModuleOperationResult {
  succeeded: string[]
  failed: Array<{ name: string, error: string }>
}

/**
 * Classify a `/modules/-/status` snapshot (or `null` when it couldn't be
 * read at all). The backend's `core_module`/`core_module_operation_log`
 * state is the only authority here: `errored` is only ever populated from
 * a persisted `error_message` (see `ModuleService.status()`), so "failed"
 * is never inferred from a timeout, a network error, or an empty response
 * — those all have to go through `status === null` → `'unknown'`.
 *
 * GitHub #149: `status.pending`/`.errored` are system-wide — every module
 * currently mid-operation or erroring, not just the one(s) a caller just
 * requested. Passing `requestedNames` scopes both checks to that set: an
 * unrelated module's pre-existing or concurrent error no longer overrides
 * *this* operation's own result, and an unrelated module still pending no
 * longer blocks this one's own `'completed'` the moment its own requested
 * names have cleared. Omitting `requestedNames` (or passing `[]`) keeps
 * the original system-wide behavior for any caller that genuinely wants
 * overall health rather than one operation's own outcome.
 */
export function classifyModuleStatus(
  status: ModuleStatus | null,
  requestedNames: string[] = []
): ModuleInstallProgressStatus {
  if (status === null) return 'unknown'
  const errored = requestedNames.length > 0
    ? status.errored.filter(name => requestedNames.includes(name))
    : status.errored
  if (errored.length > 0) return 'failed'
  const pending = requestedNames.length > 0
    ? status.pending.filter(name => requestedNames.includes(name))
    : status.pending
  if (pending.length === 0) return 'completed'
  return 'applying'
}

function backoffDelayMs(attempt: number): number {
  const index = Math.min(attempt - 1, POLL_BACKOFF_SCHEDULE_MS.length - 1)
  return POLL_BACKOFF_SCHEDULE_MS[index]!
}

export function useModuleAdmin() {
  const api = useApi()

  const modules = ref<ModuleInfo[]>([])
  const status = ref<ModuleStatus | null>(null)
  const doctor = ref<ModuleDoctorReport | null>(null)
  // Starts true (not false): the page's own loading-skeleton guard is
  // `loading.value && modules.value.length === 0`. SSR never calls
  // refresh() (that only happens in the page's onMounted), so a `false`
  // default let the server render the real, empty-data FilterBar/list
  // once before the client synchronously flipped this to `true` on mount
  // — a real mount-unmount-remount of the search box and card list on
  // every load (#settings-modules e2e flake, root-caused via a live
  // browser trace: the SSR'd SearchBar's typed value was lost the instant
  // the client-side loading state swapped it for the skeleton).
  const loading = ref(true)
  const applying = ref(false)
  const error = ref<string | null>(null)

  async function refresh(): Promise<void> {
    loading.value = true
    error.value = null
    try {
      // Failures render via the page's error alert + the caller's toast.
      const [listResp, statusResp, doctorResp] = await Promise.all([
        api.get<ApiResponse<ModuleInfo[]>>(MODULES_BASE, { errorToast: false }),
        api.get<ApiResponse<ModuleStatus>>(`${MODULES_BASE}/-/status`, { errorToast: false }),
        api.get<ApiResponse<ModuleDoctorReport>>(`${MODULES_BASE}/-/doctor`, { errorToast: false })
      ])
      modules.value = listResp.data.filter(m => !HIDDEN_MODULE_IDS.has(m.name))
      status.value = statusResp.data
      doctor.value = doctorResp.data
    } catch (err: unknown) {
      error.value = errorMessage(err, 'unknown error')
      throw err
    } finally {
      loading.value = false
    }
  }

  /**
   * Refresh after a mutation that already succeeded on the server
   * (GitHub #148, DF-147). `install`/`uninstall`/`upgrade` all persist
   * and schedule their change in the same request that returns 202 —
   * by the time this runs, there is nothing left to reject. A failure
   * here (the backend mid-restart, a transient network blip) is a
   * stale read, never evidence the mutation itself was rejected, so it
   * must never propagate as one: `refresh()`'s own `throw` is right
   * for a direct, explicit "reload the page" retry, but wrong for a
   * refresh that merely trails an already-accepted write. `error`
   * (set inside `refresh()` before it throws) is left in place so a
   * caller can still surface "accepted, but the list may be stale."
   */
  async function refreshAfterMutation(): Promise<void> {
    try {
      await refresh()
    } catch {
      // Swallowed by design — see the docstring above.
    }
  }

  async function install(name: string, force = false): Promise<string[]> {
    const response = await api.post<ApiResponse<ModuleOperationResult>>(
      `${MODULES_BASE}/${encodeURIComponent(name)}/install${force ? '?force=true' : ''}`,
      // Confirm modal renders the failure inline (confirmError).
      null,
      { errorToast: false }
    )
    await refreshAfterMutation()
    return response.data.scheduled
  }

  async function uninstall(name: string, force = false): Promise<void> {
    await api.post<ApiResponse<ModuleOperationResult>>(
      `${MODULES_BASE}/${encodeURIComponent(name)}/uninstall${force ? '?force=true' : ''}`,
      null,
      { errorToast: false }
    )
    await refreshAfterMutation()
  }

  /**
   * Bulk install/uninstall: the backend only exposes single-name endpoints
   * (install/uninstall just schedule a DB state change — the real effect
   * happens at the existing `/-/restart` step), so bulk is N sequential
   * calls to those same endpoints followed by exactly one `refresh()`,
   * rather than one `refresh()` per item like the single-name methods do.
   */
  async function bulkOperate(
    op: 'install' | 'uninstall',
    names: string[],
    force = false
  ): Promise<BulkModuleOperationResult> {
    const succeeded: string[] = []
    const failed: Array<{ name: string, error: string }> = []
    for (const name of names) {
      try {
        await api.post<ApiResponse<ModuleOperationResult>>(
          `${MODULES_BASE}/${encodeURIComponent(name)}/${op}${force ? '?force=true' : ''}`,
          null,
          { errorToast: false }
        )
        succeeded.push(name)
      } catch (err: unknown) {
        failed.push({ name, error: errorMessage(err, 'unknown error') })
      }
    }
    await refreshAfterMutation()
    return { succeeded, failed }
  }

  function bulkInstall(names: string[], force = false): Promise<BulkModuleOperationResult> {
    return bulkOperate('install', names, force)
  }

  function bulkUninstall(names: string[], force = false): Promise<BulkModuleOperationResult> {
    return bulkOperate('uninstall', names, force)
  }

  async function upgrade(name: string): Promise<string[]> {
    const response = await api.post<ApiResponse<ModuleOperationResult>>(
      `${MODULES_BASE}/${encodeURIComponent(name)}/upgrade`,
      null,
      { errorToast: false }
    )
    await refreshAfterMutation()
    return response.data.scheduled
  }

  async function restart(): Promise<void> {
    applying.value = true
    try {
      await api.post<ApiResponse<{ pid: number }>>(`${MODULES_BASE}/-/restart`, null, { errorToast: false })
    } catch (err: unknown) {
      applying.value = false
      throw err
    }
  }

  /**
   * Poll `/-/status` with backoff until the backend reports a definitive
   * outcome, or until `maxTotalMs` is exhausted. Never throws and never
   * reports `'failed'` on a timeout or a network error — both of those
   * collapse to `'unknown'`, since the only evidence of a real failure is
   * a persisted `error_message` on the backend (`classifyModuleStatus`).
   * Bounded by design: callers that want to keep waiting call it again,
   * rather than this looping forever on its own.
   *
   * GitHub #149: `names` — the module(s) this specific restart was
   * actually requested for, captured by the caller *before* the restart
   * — scopes the pending/errored check to them (`classifyModuleStatus`),
   * so an unrelated module's own error or still-pending state can no
   * longer override this operation's own result.
   */
  async function pollUntilSettled(
    { names = [], maxTotalMs = POLL_MAX_TOTAL_MS }: { names?: string[], maxTotalMs?: number } = {}
  ): Promise<ModuleInstallProgress> {
    const startedAt = Date.now()
    let attempts = 0
    await sleep(POLL_INITIAL_DELAY_MS)

    while (Date.now() - startedAt < maxTotalMs) {
      attempts += 1
      let current: ModuleStatus | null = null
      try {
        // Expected to fail while the backend restarts — never toast.
        const resp = await api.get<ApiResponse<ModuleStatus>>(`${MODULES_BASE}/-/status`, { errorToast: false })
        current = resp.data
      } catch {
        // 502/503/connection-refused while the backend restarts is
        // expected; it is NOT evidence of failure, just missing evidence.
        current = null
      }

      if (current) status.value = current
      const classification = classifyModuleStatus(current, names)

      if (classification === 'completed' || classification === 'failed') {
        applying.value = false
        return { status: classification, moduleStatus: current, attempts }
      }

      await sleep(backoffDelayMs(attempts))
    }

    applying.value = false
    return { status: 'unknown', moduleStatus: status.value, attempts }
  }

  async function operations(name: string, limit = 20): Promise<ModuleOperationLogEntry[]> {
    const resp = await api.get<ApiResponse<ModuleOperationLogEntry[]>>(
      `${MODULES_BASE}/${encodeURIComponent(name)}/-/operations?limit=${limit}`,
      // Detail modal renders the failure inline (logError).
      { errorToast: false }
    )
    return resp.data
  }

  return {
    modules,
    status,
    doctor,
    loading,
    applying,
    error,
    refresh,
    install,
    uninstall,
    upgrade,
    bulkInstall,
    bulkUninstall,
    restart,
    pollUntilSettled,
    operations
  }
}

function sleep(ms: number): Promise<void> {
  return new Promise(resolve => setTimeout(resolve, ms))
}
