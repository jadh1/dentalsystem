# whatsapp_kapso module

WhatsApp delivery for the notifications gateway, via **Kapso** (a SaaS over the
Meta WhatsApp Cloud API). Community, installable/removable. The thin "wire":
adapter + signed webhook + connect/settings + template sync. All comms logic
(routing, consent, outbox, conversation) lives in `notifications`.

Issue #63. ADR 0016 (channel adapters), ADR 0017 (inbound/conversation).

## Public API

Routes at `/api/v1/whatsapp_kapso/`:

| Method | Path | Auth |
|---|---|---|
| GET/PUT | `/settings` | `whatsapp_kapso.settings.read` / `.write` |
| POST | `/templates/sync` | `whatsapp_kapso.settings.write` |
| POST | `/templates/map` | `whatsapp_kapso.settings.write` |
| POST | `/test` | `whatsapp_kapso.settings.write` |
| POST | `/webhook` | **PUBLIC** — per-clinic HMAC signature |

## Dependencies

`manifest.depends = ["notifications", "patients"]`. The ONLY cross-module
import is `app.modules.notifications.channels` + `notifications` services/gateway
(all in `depends`). `notifications` does NOT depend on this module — the adapter
registers into the runtime registry.

## Permissions

`whatsapp_kapso.settings.read`, `whatsapp_kapso.settings.write` (admin only).

## Channel adapter

`KapsoAdapter` (`adapter.py`) registers into `notifications.channels.channel_registry`
at **import time**; `uninstall()` unregisters it. `supports()` = an active
`WhatsappKapsoSettings` row exists. `send()` posts a template (HSM) or free-form
text (session) to Kapso and returns the `wamid` as `provider_message_id`.

## Webhook (trust boundary)

`POST /webhook` is public (auth is per-route; no global gate). It:
1. resolves the clinic by `phone_number_id` (NEVER trusts a payload clinic_id),
2. verifies `X-Webhook-Signature` = HMAC-SHA256(raw_body, clinic webhook_secret),
3. **stages** the verified event durably (`WhatsappKapsoInboundEvent`,
   `KapsoService.stage_event`), committed before anything else, and acks —
   Kapso is acknowledged only after that commit succeeds; a genuinely
   unreachable DB surfaces as 5xx so Kapso's own retry (+10s/+40s) handles
   it, rather than swallowing a real outage into a fake success. Ack
   latency depends only on this: signature + one INSERT + one commit —
   never on business-processing correctness or speed.

**Cutover complete**: `router.webhook()` no longer calls the legacy
synchronous interpreter (`_process_event`, retired — see Rollback below).
A scheduler job, `whatsapp_kapso_process_staged_events` (every 10s,
`KapsoService.process_staged_events`), is the **sole authoritative**
business-processing path: it drains staged rows with per-row `SAVEPOINT`
isolation under a `FOR UPDATE SKIP LOCKED` batch lock (same shape as
`notifications.dispatch_outbox`'s poller — safe across multiple app
instances by construction, no custom claim/heartbeat bookkeeping). A
tick's own failure is caught and logged (`tasks.py`), never propagated —
one bad tick can't kill the scheduler or risk tripping **Kapso's webhook
auto-pause** (`docs/platform/webhooks/advanced`: ≥40 deliveries, ≥10
failures, ≥85% failure rate within any 15-minute window — manual
re-enable required afterward), since the webhook itself never runs any
of this interpretation logic anymore.

### Rollback

Restore the call to `_process_event(db, settings.clinic_id, payload)`
(still defined in `router.py`, retained specifically as the tested
rollback artifact — see `tests/modules/whatsapp_kapso/
test_cutover_rollback.py`) right after the `stage_event`/`commit` in
`webhook()`. **This is a partial fallback, not equivalent coverage**:
`_process_event` never understood batch envelopes or BSUID-only
identities (it still won't after rollback — see Gotchas), so a rollback
means losing synchronous handling of those two shapes, not regaining
full parity. The processor keeps running independently throughout a
rollback (nothing about re-adding the call stops or disables it), so
batch/BSUID events — and everything else — continue being handled
asynchronously exactly as before the rollback; only the *synchronous*
path is what partially returns. Pending/staged rows are unaffected by
either direction of this change: nothing about `stage_event`'s shape or
the processor's read side depends on whether the synchronous call is
wired up.

The staged-event processor is what understands:
- **Batch envelopes** (`{batch: true, data: [...]}`) — expanded to one call
  per inner item, each in its own sibling `SAVEPOINT` (not nested inside
  one row-level savepoint): a permanently malformed item's repeated
  failure cannot roll back, lose, or block its already-processed good
  siblings, even after the row itself exhausts `max_attempts` and stops
  being retried for good. Unparseable JSON (the envelope itself, not an
  inner item) fails the row permanently on the spot — no retry count will
  ever make it parse.
- **BSUID-identified, phone-optional payloads** — per Kapso's docs, a
  missing phone number is never a reason to drop a message. Resolved via
  `WhatsappContactIdentity` (clinic-scoped, one partial-unique index per
  identifier type: phone / BSUID / username), created unlinked
  (`patient_id=None`) when new. **Never auto-merged** into an existing
  patient from an unverified identifier alone — linking is a separate,
  explicit action.
- **Per-item dedup** via one authoritative resolver,
  `KapsoService._resolve_idempotency_key(clinic_id, item, message)`. The
  retired `router._process_event` called this identically too, so a
  rollback (restoring that call) can never disagree with the processor
  on a message's identity even while both run. Precedence: `message.id`
  (Meta's wamid, provider-verified
  unique-per-message), else a deterministic hash of the item's own content
  scoped by clinic (stable across retries without relying on batch
  position). The request-level `X-Idempotency-Key` header is deliberately
  **not** part of this precedence — it identifies one HTTP delivery, not
  any one logical item inside it; using it per-item is what let a shared
  batch header collapse distinct messages into one (fixed). Wired through
  `NotificationGateway.record_inbound_reply`'s `dedup_key` param. Status
  events (delivered/read/failed) never go through this resolver — they key
  on `wamid` via `record_delivery_status`'s own idempotent state machine,
  where re-applying "delivered" is a no-op but "read" after "delivered" is
  a distinct, legitimate transition.

Idempotent on `dedup_key` (unique index, partial on non-null) — a
concurrent duplicate racing the pre-check resolves via a caught
`IntegrityError`, not an unhandled 500.

## Retention (raw inbound payloads)

`whatsapp_kapso_inbound_events.raw_body`/`headers` can carry patient
message content. `KapsoService.purge_processed_inbound_events`
(scheduled daily, `whatsapp_kapso_purge_inbound_events`) redacts those two
columns — clears them, never deletes the row — under **two independent
policies**, each separately configurable (`0` disables either one):

1. `status='done'` events older than `WHATSAPP_KAPSO_INBOUND_RETENTION_DAYS`
   (default 30) — the common, successfully-processed case.
2. `status='failed'` events that have exhausted `max_attempts` (so are no
   longer retryable) older than `WHATSAPP_KAPSO_FAILED_EVENT_RETENTION_DAYS`
   (default 90, deliberately longer — an operator needs time to review a
   dead-lettered row before its payload disappears). `error_message` is
   never touched by this policy even then — it's the diagnostic signal
   the row exists to preserve.

The row itself (status, timestamps, attempts, clinic_id, error_message)
stays indefinitely as the audit trail under both policies. Neither ever
touches a `pending`/`processing` row, nor a `failed` row still eligible
for retry (`attempts < max_attempts`), regardless of age — a `done` row
only exists once its processing transaction commits, and a
permanently-`failed` row is one the staged-event processor's own query
(`attempts < max_attempts`) will never select again, so there is no
window where this sweep and the processor could contend for the same
row. No HTTP endpoint currently exposes `raw_body`/`headers`/
`error_message`; if one is added later it must gate on an admin-only
permission like the existing `/settings` routes.

## Events

Emits none directly. Drives `notification.reply_received` / `notification.delivered`
through the notifications gateway. `patient_timeline` records replies.

## Secrets

`api_key` + `webhook_secret` are Fernet-encrypted at rest via
`app.core.email.encryption` (project-wide util). Never returned by the API.

## Lifecycle

- `installable=True`, `auto_install=False`, `removable=True`.
- Own Alembic branch `whatsapp_kapso` (`wak_0001`). Round-trip uninstall test
  (`tests/modules/whatsapp_kapso/test_uninstall_roundtrip.py`) drops only
  `whatsapp_kapso_*`.

## Gotchas

- **Proactive WhatsApp ⇒ approved template (HSM).** Free-form only inside the
  patient's 24h session window (enforced by the gateway via `last_inbound_at`).
- **Templates use NAMED variables** matching the notification context keys
  (`{{patient_name}}`). Positional `{{1}}` templates need order mapping (v2).
- **Kapso is a data processor** ⇒ DPA + per-clinic WABA with Meta billing.
  Minimal PII in payloads; never clinical free text.

## Standing architecture note (2026-12-07): central-platform multi-org onboarding — investigated, not yet built

Target architecture: one centrally-managed Dentisflow Kapso account; each clinic connects its own
WhatsApp number without creating a Kapso account, generating an API key, or configuring webhooks
itself. **Confirmed buildable today, Free-plan-compatible, no Meta Tech Provider verification
needed** — via Kapso's "Kapso's Meta app" tech-provider-lite path: one Kapso **customer** per
clinic (`external_customer_id` = clinic UUID), a per-customer hosted setup link
(`POST /platform/v1/customers/{id}/setup_links`), completion via `success_redirect_url` and/or the
project webhook event `whatsapp.phone_number.created`. Live-verified in this project 2026-12-07
(Lion Tech, `+1 202-908-7551`, onboarded via this exact mechanism, running on Kapso's own Meta app
`1087358919742996`).

**Current code is per-clinic-key only, confirmed by direct grep, no fallback anywhere**:
`adapter.py`/`service.py` decrypt `WhatsappKapsoSettings.api_key_encrypted` fresh per call;
`client.py`'s `send_message`/`list_templates` take `api_key` as a required positional arg from that
row. There is no platform-level key today.

**Proposed additive repair (NOT implemented — requires authorization, Stage-C-shaped new
functionality, not a bug fix)**: central `KAPSO_API_KEY` env/config; nullable
`WhatsappKapsoSettings.kapso_customer_id` column (own branch migration); credential resolution
clinic-key-wins-else-platform-key (preserves today's self-managed path as an option, not a
competing second architecture); new onboarding endpoint wrapping `create_customer` +
`create_whatsapp_number_setup_link` server-side; webhook secret likely centralizable to one
project-level secret too, since the handler already resolves clinic strictly by `phone_number_id`
from the payload (never a client-supplied clinic_id) — that part of the design already matches this
model with zero changes needed. Per-org usage/quota tracking is not exposed per-customer by Kapso's
managed billing and must stay app-side (count `communication_messages` per clinic).

Full writeup: `DENTISFLOW_MASTER_SYSTEM_RECONCILIATION_REPORT.md` (WhatsApp/Kapso multi-org
investigation, 2026-12-07 pass).

## Related ADRs

- `docs/adr/0016-channel-adapter-architecture.md`
- `docs/adr/0017-inbound-conversation.md`

## CHANGELOG

See `./CHANGELOG.md`.
