---
module: calendar_sync
last_verified_commit: d22eff27
---

# Calendar sync

This optional module lets you connect your **personal Google Calendar or
Microsoft Outlook calendar** to Dentisflow. Once connected, your Dentisflow
appointments appear on that calendar automatically.

Dentisflow's own schedule is always the source of truth. Sync only goes
**one way**: Dentisflow → your external calendar. If you edit or delete
the event directly in Google Calendar or Outlook, Dentisflow does not see
that change — the next update made inside Dentisflow will overwrite it.

## Screens

- [Connect a calendar](./screens/connect.md) — connect, view status, and
  disconnect Google Calendar / Outlook.

## Before you start

- This feature must first be configured by your clinic's administrator
  (it needs a one-time setup in Google Cloud Console or Microsoft Entra).
  If you see "Not configured" next to a provider, ask your administrator.
- Each staff member connects their **own** calendar — there is no
  clinic-wide calendar connection. A dentist and a hygienist in the same
  clinic each connect their own account independently.
