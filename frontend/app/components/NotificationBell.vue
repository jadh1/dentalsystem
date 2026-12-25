<script setup lang="ts">
/**
 * App-shell notification bell (GitHub #59/staff-push-infra) — the
 * persistent staff alert inbox's one UI surface. Works regardless of
 * Web Push support/permission (root CLAUDE.md: "unsupported browsers
 * must retain functional in-app notifications") since it is backed by
 * plain polling (`useStaffAlerts`), not the browser Push API.
 *
 * Shared/host-level by design — not embedded in the agenda module, so
 * a future notification type (any module) shows up here for free.
 *
 * `USlideover` content follows this codebase's own convention (see
 * `HelpButton.vue`): one hand-built `#content` slot, not separate
 * `title`/`#header`/`#body`/`#footer` props/slots.
 */
const { t } = useI18n()
const { formatDateTime } = useOrgDateTime()
const { alerts, unreadCount, fetchAlerts, markRead } = useStaffAlerts()

const open = ref(false)

const badgeLabel = computed(() => (unreadCount.value > 9 ? '9+' : String(unreadCount.value)))

async function handleOpen(value: boolean) {
  open.value = value
  if (value) await fetchAlerts()
}

async function handleAlertClick(alert: { id: string, read_at: string | null, destination_path: string | null }) {
  if (!alert.read_at) await markRead(alert.id)
  open.value = false
  if (alert.destination_path) {
    await navigateTo(alert.destination_path)
  }
}
</script>

<template>
  <UButton
    variant="ghost"
    color="neutral"
    size="sm"
    icon="i-lucide-bell"
    :aria-label="t('notifications.bell.open', 'Notifications')"
    @click="handleOpen(true)"
  >
    <template
      v-if="unreadCount > 0"
      #trailing
    >
      <UBadge
        color="error"
        size="xs"
        variant="solid"
      >
        {{ badgeLabel }}
      </UBadge>
    </template>
  </UButton>

  <USlideover
    :open="open"
    side="right"
    :ui="{ content: 'w-[380px] max-w-[95vw] bg-surface' }"
    @update:open="handleOpen"
  >
    <template #content>
      <div class="flex flex-col h-full">
        <header class="flex items-center justify-between px-4 h-14 border-b border-default">
          <div class="flex items-center gap-2 min-w-0">
            <UIcon
              name="i-lucide-bell"
              class="w-4 h-4 text-subtle shrink-0"
            />
            <span class="text-h3 text-default truncate">
              {{ t('notifications.bell.title', 'Notifications') }}
            </span>
          </div>
          <UButton
            variant="ghost"
            color="neutral"
            size="sm"
            icon="i-lucide-x"
            :aria-label="t('actions.close', 'Close')"
            @click="handleOpen(false)"
          />
        </header>

        <div class="flex-1 min-h-0 overflow-y-auto px-2 py-2">
          <div
            v-if="alerts.length === 0"
            class="py-12 text-center text-muted"
          >
            <UIcon
              name="i-lucide-bell-off"
              class="w-8 h-8 mx-auto mb-2 text-subtle"
            />
            <p>{{ t('notifications.bell.empty', 'No notifications yet') }}</p>
          </div>

          <ul
            v-else
            class="space-y-1"
          >
            <li
              v-for="alert in alerts"
              :key="alert.id"
            >
              <button
                type="button"
                class="w-full text-start p-3 rounded-token-md transition-colors hover:bg-surface-muted"
                :class="!alert.read_at ? 'bg-[var(--color-primary-soft)]' : ''"
                @click="handleAlertClick(alert)"
              >
                <div class="flex items-start gap-2">
                  <span
                    v-if="!alert.read_at"
                    class="mt-1.5 w-2 h-2 rounded-full bg-primary shrink-0"
                    aria-hidden="true"
                  />
                  <div class="min-w-0 flex-1">
                    <p class="text-ui text-default truncate">
                      {{ alert.subject || alert.notification_type }}
                    </p>
                    <p class="text-caption text-muted line-clamp-2">
                      {{ alert.body_text }}
                    </p>
                    <p class="text-caption text-subtle mt-1">
                      {{ formatDateTime(alert.created_at) }}
                    </p>
                  </div>
                </div>
              </button>
            </li>
          </ul>
        </div>

        <!-- Personal browser-push toggle lives here rather than a
             settings page (GitHub #59/staff-push-infra): the clinic-wide
             notifications settings page redirects every non-admin away,
             but any role can manage their OWN subscription (same
             posture as the backend self-service endpoints) —
             co-located with the exact feature it controls, reachable by
             everyone, no new settings page needed. -->
        <footer class="border-t border-default p-2">
          <StaffPushSettingsCard />
        </footer>
      </div>
    </template>
  </USlideover>
</template>
