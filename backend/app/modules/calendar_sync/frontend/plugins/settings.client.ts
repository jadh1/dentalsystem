/**
 * Registers the calendar_sync settings page under Settings → Integrations.
 * Same boundary as whatsapp_kapso/telephony: `~~` reaches the host shell only.
 */
import { registerSettingsPage } from '~~/app/composables/useSettingsRegistry'
import { PERMISSIONS } from '~~/app/config/permissions'

export default defineNuxtPlugin(() => {
  registerSettingsPage({
    path: 'calendar-sync',
    category: 'integrations',
    labelKey: 'calendar_sync.settings.title',
    descriptionKey: 'calendar_sync.settings.description',
    icon: 'i-lucide-calendar-sync',
    permission: PERMISSIONS.calendarSync.settingsWrite,
    component: () => import('../components/CalendarSyncSettingsPage.vue'),
    searchKeywords: ['google', 'calendar', 'outlook', 'microsoft', 'sync', 'agenda'],
    order: 55
  })
})
