/**
 * The persistent staff alert inbox (GitHub #59/staff-push-infra) —
 * distinct from `useStaffPush.ts` (browser/OS Web Push subscription
 * management) and from a page-local toast: this is the one that survives
 * a closed Agenda tab, a denied notification permission, or a failed
 * push delivery, because it reads the same `CommunicationMessage` row
 * every channel already persists (see notifications/service.py's
 * `list_my_alerts`).
 *
 * App-wide polling (not Agenda-specific — root CLAUDE.md: "do not rely
 * exclusively on Agenda-specific 30-second polling for staff arrival
 * awareness"): wired once regardless of which page mounts `<NotificationBell>`,
 * same "wired" singleton-flag idiom `useAppointments.ts` already uses for
 * its own notes-indicator watcher. Pauses when the tab is hidden.
 */

const POLL_INTERVAL_MS = 45_000

interface MyAlert {
  id: string
  notification_type: string
  subject: string | null
  body_text: string | null
  status: string
  created_at: string
  read_at: string | null
  destination_path: string | null
}

export function useStaffAlerts() {
  const api = useApi()

  const alerts = useState<MyAlert[]>('staffAlerts:list', () => [])
  const unreadCount = useState<number>('staffAlerts:unread', () => 0)
  const isLoading = useState<boolean>('staffAlerts:loading', () => false)

  async function fetchAlerts(): Promise<void> {
    if (!import.meta.client) return
    isLoading.value = true
    try {
      const response = await api.get<{
        data: { items: MyAlert[], unread_count: number, has_more: boolean }
      }>('/api/v1/notifications/my-alerts', { errorToast: false })
      alerts.value = response.data.items
      unreadCount.value = response.data.unread_count
    } catch {
      // Polling failure is silent — the bell just shows stale data until
      // the next successful tick; never a toast for a background poll.
    } finally {
      isLoading.value = false
    }
  }

  async function markRead(id: string): Promise<void> {
    const previous = alerts.value
    const wasUnread = previous.find(a => a.id === id)?.read_at == null
    alerts.value = previous.map(a =>
      a.id === id ? { ...a, read_at: a.read_at ?? new Date().toISOString() } : a
    )
    if (wasUnread) unreadCount.value = Math.max(0, unreadCount.value - 1)
    try {
      await api.post(`/api/v1/notifications/my-alerts/${id}/read`, null, { errorToast: false })
    } catch {
      alerts.value = previous
      if (wasUnread) unreadCount.value += 1
    }
  }

  if (import.meta.client) {
    const wired = useState<boolean>('staffAlerts:polling-wired', () => false)
    if (!wired.value) {
      wired.value = true
      let timer: ReturnType<typeof setInterval> | null = null
      function start() {
        stop()
        timer = setInterval(() => {
          if (document.visibilityState === 'visible') void fetchAlerts()
        }, POLL_INTERVAL_MS)
      }
      function stop() {
        if (timer !== null) {
          clearInterval(timer)
          timer = null
        }
      }
      document.addEventListener('visibilitychange', () => {
        if (document.visibilityState === 'visible') void fetchAlerts()
      })
      void fetchAlerts()
      start()
    }
  }

  return {
    alerts: readonly(alerts),
    unreadCount: readonly(unreadCount),
    isLoading: readonly(isLoading),
    fetchAlerts,
    markRead
  }
}
