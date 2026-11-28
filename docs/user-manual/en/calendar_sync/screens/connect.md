---
module: calendar_sync
screen: connect
route: /settings/integrations/calendar-sync
related_endpoints:
  - GET /api/v1/calendar_sync/settings
  - GET /api/v1/calendar_sync/{provider}/connect
  - GET /api/v1/calendar_sync/{provider}/callback
  - DELETE /api/v1/calendar_sync/{provider}/connection
related_permissions:
  - calendar_sync.settings.read
  - calendar_sync.settings.write
last_verified_commit: d22eff27
---

# Connect a calendar

Page at **Settings → Integrations → Calendar sync**. Every staff role can
use this page for their own account.

## Steps

1. Find the provider you want to connect — **Google Calendar** or
   **Microsoft Outlook**.
2. If it shows **Not configured**, your administrator needs to complete a
   one-time setup first (see the module's technical documentation);
   there is nothing you can do on this page until then.
3. Click **Connect**. You are taken to the provider's own sign-in and
   consent screen. Review the permissions requested and approve.
4. You are returned to this page. If everything worked, the provider now
   shows **Connected**. If something went wrong, it shows **Error** with
   a short explanation — click **Reconnect** to try again.
5. New appointments you're assigned to, reschedules, and cancellations
   now appear on that calendar automatically within about a minute.

## Disconnecting

Click **Disconnect** next to a connected provider. Dentisflow stops
syncing to it immediately; existing events already on that calendar are
left as they are (not deleted).

## Things to know

- Sync is **one-way**: Dentisflow → your calendar, never the other
  direction. Editing the event directly on Google/Outlook does not
  change anything in Dentisflow.
- A cancelled appointment removes the matching event from your external
  calendar.
- This is personal: connecting your calendar never shares your schedule
  with other staff members beyond what they could already see in
  Dentisflow's agenda.
