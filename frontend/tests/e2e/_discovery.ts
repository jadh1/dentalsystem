import type { Page } from '@playwright/test'
import { login } from './_fixtures'

/**
 * GitHub #131 (DF-127): `accessibility.spec.ts`'s own route-discovery
 * helpers (which patient/budget/invoice/etc. id to scan, which modules
 * are actually active) used to collapse EVERY kind of failure —
 * authorization, rate limiting, a 500, a malformed payload — into the
 * exact same shape as a genuinely empty, successful response: an empty
 * `Set`/`undefined`. The caller then read that as "not installed in
 * this environment" or "no seeded row available" and silently skipped
 * the route — a real infrastructure failure got mislabeled as a
 * legitimate, uninteresting skip, and worse, the empty-module-set case
 * was memoized, so one bad response permanently suppressed coverage
 * for every authenticated/dynamic route in the run.
 *
 * `fetchJsonArray` is the one place that distinction is made: a 401
 * gets exactly one retry behind a forced re-login (the pre-existing,
 * already-correct behaviour); a 429 gets a few retries with backoff
 * (rate limiting is transient, not a reason to give up); any other
 * non-2xx, or a 2xx with a body that isn't the expected shape, throws
 * a clearly-labelled `DiscoveryError` instead of returning a value a
 * caller could mistake for "the list really is empty". A caller never
 * needs to catch this — an uncaught throw inside an `await` in a test
 * body fails that test loudly, with the real cause in the message,
 * rather than `test.skip`ing past it.
 */
export class DiscoveryError extends Error {
  constructor(message: string) {
    super(`SETUP FAILURE: ${message}`)
    this.name = 'DiscoveryError'
  }
}

const MAX_RATE_LIMIT_RETRIES = 3
const RATE_LIMIT_BACKOFF_MS = 500

async function getWithRetries(page: Page, url: string) {
  let res = await page.context().request.get(url)
  if (res.status() === 401) {
    await login(page, 'admin', true)
    res = await page.context().request.get(url)
  }
  for (let attempt = 1; res.status() === 429 && attempt <= MAX_RATE_LIMIT_RETRIES; attempt++) {
    await new Promise(resolve => setTimeout(resolve, RATE_LIMIT_BACKOFF_MS * attempt))
    res = await page.context().request.get(url)
  }
  return res
}

/**
 * ADR 0023/#353: auth is an HttpOnly session cookie, so an unsafe
 * (`POST`/`PUT`/`PATCH`/`DELETE`) request also needs the double-submit
 * `X-CSRF-Token` header echoing the JS-readable `dp_csrf` cookie the
 * login response set — `useSessionRequest.ts`'s `csrfHeaders`, done by
 * hand here since this file drives the backend directly rather than
 * going through `useApi`. Read fresh on every attempt: a forced
 * re-login can rotate the cookie.
 */
async function csrfHeaders(page: Page): Promise<Record<string, string>> {
  const csrf = (await page.context().cookies()).find(c => c.name === 'dp_csrf')?.value
  return csrf ? { 'X-CSRF-Token': csrf } : {}
}

async function postWithRetries(page: Page, url: string, data?: unknown) {
  const buildOpts = async () => ({
    headers: await csrfHeaders(page),
    ...(data === undefined ? {} : { data })
  })
  let res = await page.context().request.post(url, await buildOpts())
  if (res.status() === 401) {
    await login(page, 'admin', true)
    res = await page.context().request.post(url, await buildOpts())
  }
  for (let attempt = 1; res.status() === 429 && attempt <= MAX_RATE_LIMIT_RETRIES; attempt++) {
    await new Promise(resolve => setTimeout(resolve, RATE_LIMIT_BACKOFF_MS * attempt))
    res = await page.context().request.post(url, await buildOpts())
  }
  return res
}

/** Fetches `{ <arrayKey>: T[] }` from `url`, throwing `DiscoveryError` for
 * anything that isn't a genuinely successful response with that shape —
 * never silently coercing a failure into an empty array. */
export async function fetchJsonArray<T>(page: Page, url: string, arrayKey = 'data'): Promise<T[]> {
  const res = await getWithRetries(page, url)
  if (!res.ok()) {
    const body = await res.text().catch(() => '<unreadable body>')
    throw new DiscoveryError(`GET ${url} returned HTTP ${res.status()} — ${body.slice(0, 300)}`)
  }
  let parsed: unknown
  try {
    parsed = await res.json()
  } catch (e) {
    throw new DiscoveryError(`GET ${url} returned a 2xx with a non-JSON body: ${String(e)}`)
  }
  const arr = (parsed as Record<string, unknown> | null)?.[arrayKey]
  if (!Array.isArray(arr)) {
    throw new DiscoveryError(`GET ${url} returned a 2xx body with no "${arrayKey}" array — malformed payload`)
  }
  return arr as T[]
}

/** Fetches `{ data: T }` (a single-object `ApiResponse[T]`) from `url` —
 * the GET counterpart to `postJson` below, same failure contract as
 * `fetchJsonArray`. */
export async function fetchJson<T>(page: Page, url: string): Promise<T> {
  const res = await getWithRetries(page, url)
  if (!res.ok()) {
    const body = await res.text().catch(() => '<unreadable body>')
    throw new DiscoveryError(`GET ${url} returned HTTP ${res.status()} — ${body.slice(0, 300)}`)
  }
  let parsed: unknown
  try {
    parsed = await res.json()
  } catch (e) {
    throw new DiscoveryError(`GET ${url} returned a 2xx with a non-JSON body: ${String(e)}`)
  }
  const value = (parsed as Record<string, unknown> | null)?.data
  if (value === undefined) {
    throw new DiscoveryError(`GET ${url} returned a 2xx body with no "data" key — malformed payload`)
  }
  return value as T
}

let activeModuleNamesPromise: Promise<Set<string>> | null = null

/**
 * The real, authoritative "is this module actually active" signal is
 * the backend's own active-module list (`GET /api/v1/modules/-/active`
 * — what `useModules()` and the module-gate middleware itself read),
 * not the frontend's static `modules.json` baked-layer snapshot this
 * used to read. The two diverge for every `auto_install: False`
 * module (most of them): its frontend layer is baked (so it appears
 * in `modules.json`) long before anyone installs it in this backend's
 * DB. Reading the static file said "reachable" while the real route
 * still 404ed under the module-gate middleware (issue #326) — axe was
 * silently scanning the 404 page instead of the real screen for most
 * of the catalog. Fetched once per run (an authenticated call),
 * memoized — including a failure, deliberately: re-fetching per route
 * on every one of 100+ tests would turn one broken backend into a
 * retry storm instead of one clear, immediately-visible failure.
 */
export async function activeModuleNames(page: Page, apiBase: string): Promise<Set<string>> {
  activeModuleNamesPromise ??= fetchJsonArray<{ name: string }>(
    page,
    `${apiBase}/api/v1/modules/-/active`
  ).then(items => new Set(items.map(m => m.name)))
  return activeModuleNamesPromise
}

/** Test-only: clears the memoized active-module promise between test files. */
export function resetActiveModuleNamesCache(): void {
  activeModuleNamesPromise = null
}

/**
 * A 401 gets exactly one retry behind a forced real re-login rather
 * than being silently read as "no seeded row available."
 *
 * Correction (2026-12-12): this was originally written on the theory
 * that the cached login cookie outlives `ACCESS_TOKEN_EXPIRE_MINUTES`
 * (15) on a full-catalog run, since this raw API probe bypasses the
 * app's own client-side refresh-on-401 flow. Measured directly against
 * a live login (curl, same credentials) instead of assumed: the actual
 * cause of every one of these 5 routes skipping was three wrong URLs
 * in `resolveDynamicPath` below (missing module prefixes — budget/
 * billing/treatment_plan all mount under their own module segment, not
 * bare `/api/v1/<resource>`), fixed there directly; the real responses
 * were 404s, never 401s. Kept this retry anyway — a real token expiry
 * on a slower run is still plausible and this is a correct, harmless
 * defense against it — but it was not what these 5 skips were.
 */
export async function firstId(page: Page, apiBase: string, path: string): Promise<string | undefined> {
  const items = await fetchJsonArray<{ id: string }>(page, `${apiBase}${path}?page=1&page_size=1`)
  return items[0]?.id
}

/** Posts `data` to `url` and returns the parsed `{data: T}` envelope's `data`,
 * throwing `DiscoveryError` for anything that isn't a genuinely successful
 * response with that shape — same contract as `fetchJsonArray`, for the
 * single-object `ApiResponse[T]` shape instead of the paginated one. */
export async function postJson<T>(page: Page, url: string, data?: unknown): Promise<T> {
  const res = await postWithRetries(page, url, data)
  if (!res.ok()) {
    const body = await res.text().catch(() => '<unreadable body>')
    throw new DiscoveryError(`POST ${url} returned HTTP ${res.status()} — ${body.slice(0, 300)}`)
  }
  let parsed: unknown
  try {
    parsed = await res.json()
  } catch (e) {
    throw new DiscoveryError(`POST ${url} returned a 2xx with a non-JSON body: ${String(e)}`)
  }
  const value = (parsed as Record<string, unknown> | null)?.data
  if (value === undefined) {
    throw new DiscoveryError(`POST ${url} returned a 2xx body with no "data" key — malformed payload`)
  }
  return value as T
}

/**
 * GitHub #45 (DF-44): mints a real, live check-in token for a seeded
 * appointment via the same staff endpoint the app itself uses
 * (`agenda/CLAUDE.md`'s "QR check-in"), so the accessibility suite can
 * scan the public check-in page's actual populated/successful state —
 * previously only ever exercised with a deliberately invalid token.
 *
 * Minted with `source=reminder`, not the staff-mint default
 * (`counter`): a `counter` token auto-submits the real check-in POST
 * the instant `/p/check-in/<token>` loads (ADR 0037), which would
 * mutate a shared seeded appointment's status as a side effect of
 * running an accessibility scan. `reminder` renders the same real
 * page in its "press to confirm" state instead, with no write.
 */
export async function mintCheckinToken(
  page: Page,
  apiBase: string,
  appointmentId: string
): Promise<string> {
  const { token } = await postJson<{ token: string }>(
    page,
    `${apiBase}/api/v1/agenda/appointments/${appointmentId}/check-in-token?source=reminder`
  )
  return token
}

/**
 * GitHub #45 (DF-44): mints a real, single-use push-subscribe token
 * for a seeded patient via the staff endpoint
 * (`notifications.router.mint_push_subscribe_token`), so the
 * accessibility suite can scan `/p/push/<token>`'s real populated
 * state. The scan only ever GETs the validate endpoint (never redeems
 * it), so minting here has no side effect beyond the token row itself.
 */
export async function mintPushSubscribeToken(
  page: Page,
  apiBase: string,
  patientId: string
): Promise<string> {
  const { token } = await postJson<{ token: string }>(
    page,
    `${apiBase}/api/v1/notifications/push/subscribe-tokens`,
    { patient_id: patientId }
  )
  return token
}
