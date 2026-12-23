---
module: whatsapp_kapso
last_verified_commit: 7268a3e4
---

# whatsapp_kapso — permissions

Namespaced by the registry from the module's `get_permissions()`.

| Permission | Gates | Endpoints |
|------------|-------|-----------|
| `whatsapp_kapso.settings.read` | View connection status | `GET /api/v1/whatsapp_kapso/settings`, `GET /api/v1/whatsapp_kapso/readiness`, `GET /api/v1/whatsapp_kapso/connection`, `GET /api/v1/whatsapp_kapso/quota`, `GET /api/v1/whatsapp_kapso/provider-usage`, `GET /api/v1/whatsapp_kapso/shared-sender/participation` |
| `whatsapp_kapso.settings.write` | Manage credentials, sync + map templates, test send, onboard/disconnect, request assisted setup, refresh Kapso-reported usage, request migration off the shared sender | `PUT /settings`, `POST /templates/sync`, `POST /templates/map`, `POST /test`, `POST /onboard`, `POST /onboard/disconnect`, `POST /assisted-onboarding-request`, `POST /provider-usage/refresh`, `POST /shared-sender/migrate-to-dedicated` |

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
| `platform.whatsapp_shared_sender.read` | View the shared platform number's status (GitHub #389, 2026-12-23) | `GET /platform/shared-sender/numbers/{purpose}` |
| `platform.whatsapp_shared_sender.write` | Register/enable/disable the shared platform number, provision/sync its templates, authorize/activate a clinic's participation (GitHub #389, 2026-12-23) | `POST /platform/shared-sender/numbers`, `PUT /platform/shared-sender/numbers/{number_id}/enabled`, `POST /platform/shared-sender/numbers/{number_id}/templates/provision` (also gated by `WHATSAPP_KAPSO_AUTO_PROVISION_TEMPLATES`), `POST /platform/shared-sender/numbers/{number_id}/templates/sync`, `POST /platform/shared-sender/clinics/{clinic_id}/authorize`, `PUT /platform/shared-sender/clinics/{clinic_id}/active` |

Default role mapping: `platform_owner` (`*`) and `platform_admin` (all five rows above —
`platform_admin` explicitly does **not** get `platform.admins.manage`, which stays
`platform_owner`-only).

## Public endpoints (no permission)

- `POST /api/v1/whatsapp_kapso/webhook` is unauthenticated by design (vendor
  callback). It is protected by a per-clinic HMAC signature
  (`X-Webhook-Signature`) and clinic resolution via `phone_number_id`, plus a
  rate limit. Never trust a `clinic_id` in the payload. Since GitHub #389
  (2026-12-23) this same route also resolves the shared platform number
  (its own signature, keyed by its own secret) when no dedicated-clinic
  `phone_number_id` matches.
- `GET /api/v1/whatsapp_kapso/shared/action/{token}` (GitHub #389) — a
  patient-facing secure action link, unauthenticated by design: its own
  signed JWT payload (`WHATSAPP_KAPSO_SHARED_ACTION_SECRET_KEY`) names the
  clinic/patient directly, so no clinic/staff session is needed or checked.
