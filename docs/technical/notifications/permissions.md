---
module: notifications
last_verified_commit: 0000000
---

# Notifications — permissions

> _Scaffolded stub — replace with proper documentation when this module is next touched._

Returned by `NotificationsModule.get_permissions()`
(relative names; the registry namespaces them as `notifications.<name>`).

| Permission | Allows | Required by |
|------------|--------|-------------|
| `notifications.templates.read` | List/view email templates (catalog + clinic overrides + custom), preview a template, and view a template's version history (GitHub #155). | `GET /notifications/templates`, `GET /notifications/templates/{id}`, `POST /notifications/templates/preview`, `GET /notifications/templates/{id}/versions` |
| `notifications.templates.write` | Create/override/update/delete a template, and its full GitHub #155 lifecycle: duplicate, publish, archive, restore a past version. | `POST`/`PUT`/`DELETE /notifications/templates[/{id}]`, `POST /notifications/templates/{id}/duplicate`, `.../publish`, `.../archive`, `POST .../versions/{version_id}/restore` |
| `notifications.preferences.read` | _Describe what this allows._ | _List the endpoints._ |
| `notifications.preferences.write` | _Describe what this allows._ | _List the endpoints._ |
| `notifications.logs.read` | Read message logs, a patient's conversation thread, and which channels are configured for the clinic. | `GET /notifications/conversations/{patient_id}`, `GET /notifications/channels` (#207), plus the log-listing endpoints. |
| `notifications.logs.resolve` | Resolve a `needs_manual_review` message (confirm it sent, or requeue it) — admin-only via `role_permissions`. | `POST /notifications/logs/{message_id}/resolve` |
| `notifications.unassigned.read` | View the unassigned-communications inbox — inbound replies never attributed to a patient (GitHub #119, DF-116) — admin-only via `role_permissions`. | `GET /notifications/unassigned` |
| `notifications.unassigned.resolve` | Assign an unassigned inbound message to a patient, or dismiss it as never-assignable (GitHub #119, DF-116) — admin-only via `role_permissions`. | `POST /notifications/unassigned/{message_id}/assign`, `POST /notifications/unassigned/{message_id}/dismiss` |
| `notifications.send` | Manually send a notification now, schedule one for a future time (GitHub #52), cancel an already-scheduled one before it dispatches, or explicitly send a published template by id to a patient (GitHub #155 — the only way to reach a custom, non-catalog template at all). | `POST /notifications/send`, `POST /notifications/logs/{message_id}/cancel-scheduled`, `POST /notifications/templates/{id}/send-to-patient` |
| `notifications.push.read` | View a patient's push subscriptions + the deployment VAPID public key. | `GET /api/v1/notifications/push/subscriptions`, `GET /api/v1/notifications/push/vapid-public-key` |
| `notifications.push.write` | Register/remove a patient's browser push subscription; mint patient subscribe tokens. | `POST /api/v1/notifications/push/subscriptions`, `DELETE /api/v1/notifications/push/subscriptions/{id}`, `POST /api/v1/notifications/push/subscribe-tokens` |
| _(none — B35a-dep.multichannel)_ | Self-service: a staff member manages only their OWN push subscription (never another's — id+clinic+caller-user_id scoped). Deliberately not gated by `notifications.push.*`, which `hygienist`/`receptionist` don't hold and which would otherwise block exactly the roles this exists for. | `POST`/`GET /api/v1/notifications/push/staff-subscriptions`, `DELETE /api/v1/notifications/push/staff-subscriptions/{id}`, `GET /api/v1/notifications/push/staff-vapid-public-key` |
| `notifications.settings.read` | Read clinic notification settings, incl. `preferred_channel` / `manual_channels` / computed `available_channels` — every manual-send surface needs it to render its channel buttons (#287), so all staff roles except hygienist hold it. | `GET /api/v1/notifications/settings` |
| `notifications.settings.write` | Change clinic notification settings (per-type toggles + channel configuration). Admin only. | `PUT /api/v1/notifications/settings` |

## Role assignment

See `backend/app/core/auth/permissions.py` for the canonical role table.

## Adding a new permission

1. Add the relative name to `get_permissions()` in
   `backend/app/modules/notifications/__init__.py` (or `module.py`).
2. Add the namespaced form to the relevant role(s) in
   `backend/app/core/auth/permissions.py`.
3. Add a row to the table above.
4. Annotate the endpoint(s) with `Depends(require_permission(...))`.
5. Update `frontend/app/config/permissions.ts` if it gates UI.
