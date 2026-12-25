/**
 * Shared staff Web Push subscription management (GitHub #59/
 * staff-push-infra). One composable, usable by any current or future
 * staff notification type — never a per-feature subscription manager.
 *
 * Wraps the existing backend self-service endpoints (`push/staff-
 * subscriptions`, `push/staff-vapid-public-key`, B35a-dep.multichannel —
 * these pre-date this composable, zero prior frontend consumer) and the
 * hand-rolled service worker at `/sw.js`.
 *
 * State is a module-level `useState` singleton: every component calling
 * `useStaffPush()` shares one `isLoading`/`isSubscribed`/`permission`
 * rather than racing independent copies, and `enable()`/`disable()` are
 * guarded against re-entry so rendering the bell and the settings card on
 * the same page at once never double-subscribes.
 */

export type StaffPushState
  = | 'unsupported'
    | 'permission-denied'
    | 'permission-not-requested'
    | 'disabled'
    | 'enabled'
    | 'unavailable'

export function useStaffPush() {
  const api = useApi()

  const isLoading = useState<boolean>('staffPush:loading', () => false)
  const isSubscribed = useState<boolean>('staffPush:subscribed', () => false)
  const permission = useState<NotificationPermission>(
    'staffPush:permission',
    () => (import.meta.client && 'Notification' in window ? Notification.permission : 'default')
  )
  const error = useState<string | null>('staffPush:error', () => null)
  // Set once a GET /push/staff-vapid-public-key 503s — "the deployment
  // has no VAPID key configured," distinct from "the browser can't do
  // push at all." Neither is the user's fault; both disable the toggle,
  // but the settings card explains them differently.
  const vapidUnavailable = useState<boolean>('staffPush:vapidUnavailable', () => false)

  const isSupported = computed(
    () =>
      import.meta.client
        && 'serviceWorker' in navigator
        && 'PushManager' in window
        && 'Notification' in window
  )

  const state = computed<StaffPushState>(() => {
    if (!isSupported.value) return 'unsupported'
    if (vapidUnavailable.value) return 'unavailable'
    if (permission.value === 'denied') return 'permission-denied'
    if (isSubscribed.value) return 'enabled'
    if (permission.value === 'default') return 'permission-not-requested'
    return 'disabled'
  })

  // Standard Web Push helper: the VAPID public key arrives as an
  // unpadded base64url string; `PushManager.subscribe` needs it as a
  // raw `Uint8Array<ArrayBuffer>` — `BufferSource` excludes the wider
  // `Uint8Array<ArrayBufferLike>` the static `.from()` method infers
  // (its backing buffer type includes `SharedArrayBuffer`, which
  // `ArrayBuffer`-only `BufferSource` rejects). The `new Uint8Array(n)`
  // constructor form is always backed by a real `ArrayBuffer`.
  function urlBase64ToUint8Array(base64: string): Uint8Array<ArrayBuffer> {
    const padding = '='.repeat((4 - (base64.length % 4)) % 4)
    const normalized = (base64 + padding).replace(/-/g, '+').replace(/_/g, '/')
    const raw = atob(normalized)
    const bytes = new Uint8Array(raw.length)
    for (let i = 0; i < raw.length; i++) bytes[i] = raw.charCodeAt(i)
    return bytes
  }

  async function getRegistration(): Promise<ServiceWorkerRegistration | null> {
    if (!isSupported.value) return null
    return (await navigator.serviceWorker.getRegistration('/')) ?? null
  }

  /** Registers the worker only if nothing is registered yet — never a
   * duplicate registration for the same scope (the browser itself is
   * idempotent here too, but this also avoids the extra round trip). */
  async function ensureRegistration(): Promise<ServiceWorkerRegistration | null> {
    if (!isSupported.value) return null
    const existing = await getRegistration()
    if (existing) return existing
    return await navigator.serviceWorker.register('/sw.js', { scope: '/' })
  }

  async function backendSubscriptionEndpoints(): Promise<string[]> {
    const response = await api.get<{ data: Array<{ endpoint: string }> }>(
      '/api/v1/notifications/push/staff-subscriptions'
    )
    return response.data.map(s => s.endpoint)
  }

  /** Runs on mount — never requests permission or registers the worker
   * on its own. If a subscription already exists (the user enabled this
   * on a previous visit), re-registers it with the backend only when the
   * backend doesn't already know about it (self-healing after e.g. a
   * server-side row cleanup), so returning users never get silently
   * dropped. Safe to call repeatedly; it only ever reads state. */
  async function reconcile(): Promise<void> {
    if (!isSupported.value || permission.value !== 'granted') {
      isSubscribed.value = false
      return
    }
    try {
      const registration = await getRegistration()
      const subscription = await registration?.pushManager.getSubscription()
      if (!subscription) {
        isSubscribed.value = false
        return
      }
      const known = await backendSubscriptionEndpoints()
      if (!known.includes(subscription.endpoint)) {
        await registerWithBackend(subscription)
      }
      isSubscribed.value = true
    } catch {
      // Reconciliation is best-effort background bookkeeping — never
      // surface this as a user-facing error.
    }
  }

  async function registerWithBackend(subscription: PushSubscription): Promise<void> {
    const json = subscription.toJSON()
    await api.post('/api/v1/notifications/push/staff-subscriptions', {
      endpoint: json.endpoint,
      keys: { p256dh: json.keys?.p256dh, auth: json.keys?.auth },
      user_agent: import.meta.client ? navigator.userAgent.slice(0, 500) : undefined
    })
  }

  /** Explicit user action only — never call this from a mounted hook or
   * on login (root CLAUDE.md: permission requests must follow an
   * explicit user action). */
  async function enable(): Promise<boolean> {
    if (!isSupported.value || isLoading.value || isSubscribed.value) return isSubscribed.value
    isLoading.value = true
    error.value = null
    try {
      const granted = await Notification.requestPermission()
      permission.value = granted
      if (granted !== 'granted') return false

      const registration = await ensureRegistration()
      if (!registration) {
        error.value = 'serviceWorkerRegistrationFailed'
        return false
      }

      let keyResponse: { data: { public_key: string } }
      try {
        keyResponse = await api.get('/api/v1/notifications/push/staff-vapid-public-key')
      } catch {
        vapidUnavailable.value = true
        error.value = 'vapidUnavailable'
        return false
      }
      vapidUnavailable.value = false

      const existing = await registration.pushManager.getSubscription()
      const subscription
        = existing
          ?? (await registration.pushManager.subscribe({
            userVisibleOnly: true,
            applicationServerKey: urlBase64ToUint8Array(keyResponse.data.public_key)
          }))

      await registerWithBackend(subscription)
      isSubscribed.value = true
      return true
    } catch {
      error.value = 'subscribeFailed'
      return false
    } finally {
      isLoading.value = false
    }
  }

  /** Unsubscribes the browser AND removes the backend row — both halves
   * matter for the shared-device case (GitHub #59 §8): leaving only the
   * backend row deleted would still let a stale browser subscription
   * silently keep this device registered against a push service that no
   * longer has a server to answer it; leaving only the browser
   * unsubscribed would leave a dead endpoint for the adapter to prune on
   * its own schedule instead of immediately. */
  async function disable(): Promise<void> {
    if (isLoading.value) return
    isLoading.value = true
    error.value = null
    try {
      const registration = await getRegistration()
      const subscription = await registration?.pushManager.getSubscription()
      if (subscription) {
        try {
          const known = await api.get<{ data: Array<{ id: string, endpoint: string }> }>(
            '/api/v1/notifications/push/staff-subscriptions'
          )
          const match = known.data.find(s => s.endpoint === subscription.endpoint)
          if (match) {
            await api.del(`/api/v1/notifications/push/staff-subscriptions/${match.id}`)
          }
        } finally {
          await subscription.unsubscribe()
        }
      }
      isSubscribed.value = false
    } catch {
      error.value = 'unsubscribeFailed'
    } finally {
      isLoading.value = false
    }
  }

  return {
    isSupported,
    isSubscribed: readonly(isSubscribed),
    isLoading: readonly(isLoading),
    permission: readonly(permission),
    error: readonly(error),
    state,
    reconcile,
    enable,
    disable
  }
}
