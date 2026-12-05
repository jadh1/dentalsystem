# Changelog - sms_gateway module

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

- feat: B24 unified cross-channel integration health view —
  `get_integration_health` owns the `sms` entry (real-vendor-connected
  check + message counts via `notifications.NotificationService`,
  already a `depends`). No `verified` concept exists for this module
  yet, so that field stays `None` rather than a fabricated `False`.
- feat(i18n): Hindi (`hi`) locale for the module's frontend layer.
### Added

- feat(i18n): Telugu (`te`) locale for the module's frontend layer.

### Changed

- chore(#557): slot/settings permission gates now reference PERMISSIONS constants (no behavior change).
- `GET /settings` creates the per-clinic row inactive; the admin enables the channel explicitly from the settings page.

### Added

- Settings surface (issue #392 review): `GET /providers` (registered
  backends only), 422 on unregistered provider names, admin settings
  page under Settings → Integrations (`registerSettingsPage`), 10
  layer locales, user-manual screens en/es. `POST /notifications/send`
  accepts `sms` recipients with a patient phone (notifications).
- Initial module (roadmap issue #231, PR2): SMS delivery via pluggable
  providers on the notifications `ChannelAdapter` contract.
- `sms_gateway_settings` table (own Alembic branch `smg_0001`):
  per-clinic provider key, Fernet-encrypted credentials, from-number,
  active flag.
- `log` placeholder backend (records + reports success, sends
  nothing) + provider registry for future Twilio-style backends;
  unimplemented providers fail honestly at send and `/test` time.
- System SMS templates (`smg_0002`, 9 keys x es/en): template-kind sends
  render body text instead of dispatching empty; downgrade removes only
  seeded rows.
- RBAC: `sms_gateway.settings.read/write`, admin-only. No agent tools.
