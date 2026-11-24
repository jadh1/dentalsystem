---
module: calendar_sync
last_verified_commit: d22eff27
---

# calendar_sync — permissions

Returned by `CalendarSyncModule.get_permissions()` (relative names; the
registry namespaces them as `calendar_sync.<name>`).

| Permission | Allows | Required by |
|------------|--------|-------------|
| `calendar_sync.settings.read` | View this clinic/user's per-provider calendar sync state | `GET /api/v1/calendar_sync/settings` |
| `calendar_sync.settings.write` | Connect, reconnect, or disconnect a calendar; triggers the OAuth flow | `GET /api/v1/calendar_sync/{provider}/connect`, `GET /api/v1/calendar_sync/{provider}/callback`, `DELETE /api/v1/calendar_sync/{provider}/connection` |

## Role assignment

Unlike most admin-only integrations, both permissions are granted to
**every** role in `manifest.role_permissions` (admin, dentist, hygienist,
assistant, receptionist) — this is a personal integration: each staff
member connects their own calendar, not a clinic-wide setting. The role
check only gates *whether a role may use calendar sync at all*; which
connection gets touched is always the signed-in user's own
(`ctx.user_id`), enforced in `router.py`/`service.py`, independent of the
permission grant.

See `backend/app/core/auth/permissions.py` for the canonical role table.

## Adding a new permission

1. Add the relative name to `get_permissions()` in
   `backend/app/modules/calendar_sync/__init__.py`.
2. Grant it to roles in `manifest.role_permissions`.
3. Add a row to the table above.
4. Annotate the endpoint(s) with `Depends(require_permission(...))`.
5. Add it to `frontend/app/config/permissions.ts` if it gates UI.
