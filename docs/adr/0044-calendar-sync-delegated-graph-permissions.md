# 0044 — calendar_sync uses delegated (user) Microsoft Graph permissions, not application permissions

- **Status:** accepted
- **Date:** 2026-11-24
- **Deciders:** Dentisflow Core Team
- **Tags:** modules, calendar_sync, security, microsoft-graph

## Context

Microsoft Graph offers two permission models for calling its calendar
endpoints:

- **Delegated permissions** — the app acts *as the signed-in user*. The
  token is scoped to that one user's own mailbox; calls go through
  `/me/...`. Consent is per-user (`Calendars.ReadWrite`, `offline_access`).
- **Application permissions** — the app acts *as itself*, with no signed-
  in user. Calls go through `/users/{id}/...` for any mailbox in the
  tenant. Requires tenant-admin consent and, depending on the
  permission, can grant access to every mailbox in the organization.

`calendar_sync`'s `CalendarConnection` represents one staff member's own,
personal calendar connection (same OAuth shape as the Google side, which
has no application-permission equivalent at all for a consumer Google
Calendar account).

## Decision

`OutlookCalendarAdapter` uses **delegated** Graph permissions exclusively:
`/me/calendars`, `/me/calendars/{id}/events`, `/me/events/{id}`. The OAuth
scope requested is `offline_access Calendars.ReadWrite`. No code path in
this module requests or uses an application permission or a
`/users/{id}/...` endpoint.

## Consequences

### Good

- Matches the actual feature: "connect **your** calendar", not "give
  Dentisflow access to every mailbox in the organization."
- No tenant-admin consent is required to connect a single user's
  calendar (admin consent may still be required by the tenant's own
  policy for the `Calendars.ReadWrite` scope — that's between the
  clinic's IT admin and their own tenant settings, not something this
  module's permission model forces).
- Symmetric with the Google side, which has no application-permission
  concept for a personal account — one mental model for both providers.
- Smaller blast radius: a compromised `CalendarConnection` row exposes
  one person's calendar, never the whole tenant's.

### Bad / accepted trade-offs

- Cannot connect a calendar without that specific user going through the
  OAuth consent flow themselves — there is no "admin connects everyone's
  calendar at once" path, by design.
- The refresh token requires `offline_access`; if a tenant's conditional
  access policy blocks offline access entirely, that user's connection
  cannot stay connected without re-consenting periodically. This is a
  tenant-admin-controlled policy outside this module's control.

## Alternatives considered

- **Application permissions (`Calendars.ReadWrite` as an application
  permission, calling `/users/{id}/events`)** — rejected. Would need
  tenant-admin consent for an access grant far broader than "one
  person's calendar," and has no equivalent on the Google side, breaking
  the adapter's symmetry for no feature benefit in a personal-calendar
  use case.

## How to verify the rule still holds

- `grep -n "/users/" backend/app/modules/calendar_sync/adapters/outlook.py`
  should return nothing.
- The scope constant in `outlook.py` (`SCOPE`) never contains an
  application-permission-only scope.

## References

- `backend/app/modules/calendar_sync/adapters/outlook.py`
- Microsoft Graph permissions overview (delegated vs. application)
