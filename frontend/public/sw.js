/**
 * Dentisflow staff notification service worker (GitHub #59/staff-push-infra).
 *
 * One centralized worker for every current and future staff notification
 * type — never one per feature (root CLAUDE.md: "do not create a separate
 * service worker for each feature"). Scope is `/` (served from the Nuxt
 * `public/` root), registered lazily by `useStaffPush.ts` — never eagerly
 * on every page load.
 *
 * Deliberately minimal: push + notificationclick only. No `fetch` handler,
 * so this worker never intercepts, caches, or serves any app shell route,
 * API response, or patient data — there is no offline cache to go stale or
 * to leak clinical information from (explicitly excluded scope).
 */

self.addEventListener('install', () => {
  // No cached assets to version — nothing to gain from waiting for every
  // open tab to close before this worker takes over.
  self.skipWaiting()
})

self.addEventListener('activate', (event) => {
  event.waitUntil(self.clients.claim())
})

self.addEventListener('push', (event) => {
  let payload = {}
  try {
    payload = event.data ? event.data.json() : {}
  } catch {
    // Malformed/non-JSON payload: the browser still delivered a real
    // push, so show something generic rather than silently dropping it.
    payload = {}
  }

  const title = typeof payload.title === 'string' && payload.title ? payload.title : 'Dentisflow'
  const body = typeof payload.body === 'string' ? payload.body : ''
  const data = payload.data && typeof payload.data === 'object' ? payload.data : {}

  event.waitUntil(
    self.registration.showNotification(title, {
      body,
      data,
      // Same id replaces its own stale notification instead of stacking
      // a duplicate — relevant if a retry ever redelivers the same push.
      tag: typeof data.id === 'string' ? data.id : undefined
    })
  )
})

/** Mirrors `safe_internal_destination` in notifications/service.py — the
 * backend already validates this, but a payload is still untrusted input
 * by the time it reaches here, so the worker never navigates anywhere
 * that isn't unambiguously an internal path. */
function safeDestination(path) {
  if (typeof path !== 'string' || !path.startsWith('/') || path.startsWith('//')) return '/'
  return path
}

self.addEventListener('notificationclick', (event) => {
  event.notification.close()
  const targetPath = safeDestination(event.notification.data && event.notification.data.destination_path)

  event.waitUntil(
    (async () => {
      const allClients = await self.clients.matchAll({ type: 'window', includeUncontrolled: true })
      for (const client of allClients) {
        if ('focus' in client) {
          await client.focus()
          if ('navigate' in client) {
            try {
              await client.navigate(targetPath)
            } catch {
              // Cross-origin or unsupported (notably older Firefox) —
              // the window is still focused, just not navigated; better
              // than failing the whole click.
            }
          }
          return
        }
      }
      // Nothing focusable was open — open a fresh window at the target.
      await self.clients.openWindow(targetPath)
    })()
  )
})
