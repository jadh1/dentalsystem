---
module: whatsapp_kapso
last_verified_commit: 01fb367f
---

# whatsapp_kapso — permissions

Namespaced by the registry from the module's `get_permissions()`.

| Permission | Gates | Endpoints |
|------------|-------|-----------|
| `whatsapp_kapso.settings.read` | View connection status | `GET /api/v1/whatsapp_kapso/settings`, `GET /api/v1/whatsapp_kapso/readiness`, `GET /api/v1/whatsapp_kapso/connection`, `GET /api/v1/whatsapp_kapso/quota`, `GET /api/v1/whatsapp_kapso/provider-usage` |
| `whatsapp_kapso.settings.write` | Manage credentials, sync + map templates, test send, onboard/disconnect, request assisted setup, refresh Kapso-reported usage | `PUT /settings`, `POST /templates/sync`, `POST /templates/map`, `POST /test`, `POST /onboard`, `POST /onboard/disconnect`, `POST /assisted-onboarding-request`, `POST /provider-usage/refresh` |

Default role mapping: **admin only** (`role_permissions = {"admin": ["*"]}`).

## Platform-scoped permissions (not module-namespaced)

These are **core-level** permissions (`app/core/auth/permissions.py`, `PLATFORM_ROLE_PERMISSIONS`,
ADR 0051) checked via `require_platform_permission`, not this module's own `get_permissions()` —
documented here because the endpoints they gate live in this module's router (platform
administration foundation, Stages 3–4, 2026-12-10).

| Permission | Gates | Endpoints |
|------------|-------|-----------|
| `platform.whatsapp_quota.read` | View the default/per-organization WhatsApp quota | `GET /platform/quota/default`, `GET /platform/quota/organizations` |
| `platform.whatsapp_quota.write` | Edit the default/per-organization WhatsApp quota | `PUT /platform/quota/default`, `PUT /platform/quota/organizations/{organization_id}` |
| `platform.whatsapp_usage.read` | View platform-wide WhatsApp usage totals | `GET /platform/usage` |

Default role mapping: `platform_owner` (`*`) and `platform_admin` (all three rows above —
`platform_admin` explicitly does **not** get `platform.admins.manage`, which stays
`platform_owner`-only).

## Public endpoint (no permission)

`POST /api/v1/whatsapp_kapso/webhook` is unauthenticated by design (vendor
callback). It is protected by a per-clinic HMAC signature
(`X-Webhook-Signature`) and clinic resolution via `phone_number_id`, plus a
rate limit. Never trust a `clinic_id` in the payload.
