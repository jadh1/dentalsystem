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
| GET | `/readiness` | `whatsapp_kapso.settings.read` |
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

## Central-platform multi-org onboarding (built 2026-12-07, backend complete; frontend + usage quotas pending)

One centrally-managed Dentisflow Kapso account; each clinic connects its own WhatsApp number
without ever creating a Kapso account, generating an API key, or configuring webhooks itself. Built
via Kapso's "Kapso's Meta app" tech-provider-lite path — no Meta Tech Provider verification needed,
Free-plan-compatible. Backend implementation, migration verification, and 29 new regression tests
are done and passing; **the admin-facing frontend ("Connect WhatsApp Business" flow) and the
app-side usage-quota mechanism are not yet built** — do not describe this item as fully closed.

### Credential modes (`WhatsappKapsoSettings.credential_mode`, derived, never stored)

- **`self_managed`** — unchanged from before this work: the clinic's own Kapso account,
  `api_key_encrypted`/`webhook_secret_encrypted` set, `kapso_customer_id` null. Zero behavior
  change, zero migration needed for any pre-2026-12-07 row — proven by the full existing suite
  passing unmodified throughout this work.
- **`centrally_managed`** — `kapso_customer_id` set instead; credentials resolve to the deployment's
  own `KAPSO_API_KEY`/`KAPSO_WEBHOOK_SECRET` (`app/config.py`). A DB check constraint
  (`ck_whatsapp_kapso_settings_single_credential_mode`) makes mixing the two modes on one row
  impossible, not just discouraged.
- **`unconfigured`** — neither set.

All credential access goes through **one function**, `KapsoService.resolve_credentials()` —
every prior direct `decrypt_password(settings.api_key_encrypted)` call site (`adapter.py`,
`verify_signature`, `sync_templates`, `test_connection`) was migrated to it. Precedence is atomic
per clinic: self-managed always wins when present, central only when `kapso_customer_id` is also
set — never a partial mix.

### Connection lifecycle (`WhatsappKapsoSettings.connection_status`, explicit, independent of credential mode)

`unconfigured → pending → connected`, plus `error`/`disconnected`. A centrally-managed clinic
defaults `is_active=True` the instant its Kapso customer is created — **before** a number exists —
so `adapter._active_settings()` (gating whether a clinic "supports" sending) now also requires
`phone_number_id IS NOT NULL`, closing a real gap this work found and fixed (confirmed via a
dedicated regression test, `test_pending_central_onboarding_does_not_support_sending`).

### Real pre-existing defect closed in the same migration

`phone_number_id` had **no uniqueness constraint at all** before this work — nothing prevented two
clinics from silently sharing one Kapso number (the webhook handler's `scalar_one_or_none()` would
have raised at runtime on a collision, but the bad state itself was never prevented at write time).
Now a partial unique index (`uq_whatsapp_kapso_settings_phone_number_id`), plus an explicit
application-level collision check in `_on_phone_number_created` as defense in depth.

### Onboarding (`KapsoService.onboard_clinic` / `POST /onboard`)

Idempotent and durable against partial failure: before creating a Kapso customer, it always
searches by this clinic's own deterministic `external_customer_id`
(`f"{ENVIRONMENT}:{clinic_id}"`, server-derived, **never** accepted from a request body) via
`list_customers` — recovers correctly if a prior attempt's Kapso-side create succeeded but the
local commit never landed, and makes a repeated onboarding request (a re-click after an expired
link) naturally idempotent. The row is locked `FOR UPDATE` for the duration, serializing concurrent
onboarding requests for the same clinic. `POST /onboard/disconnect` clears the local number only —
never deletes the customer on Kapso's own platform, so reconnecting later reuses it.

### Central platform webhook (`POST /platform-webhook`, project-level — NOT the per-number one)

**Confirmed via Kapso's own docs: the project-level webhook carries only account/phone-lifecycle
events — never message/conversation events.** This was a real near-miss during this investigation:
the product owner was mid-way through configuring message delivery on that exact wrong dashboard
screen before this was caught. `/webhook` (per-number, existing) stays the only message-event path;
`/platform-webhook` is new and handles `whatsapp.phone_number.{created,disconnected,reconnected}`
and `whatsapp.account.{disabled,restricted,reinstated,violation}` only. Same hex-HMAC-SHA256
scheme as the per-number webhook (confirmed identical, not assumed), but always the one central
`KAPSO_WEBHOOK_SECRET` — there's no per-clinic secret to resolve before a customer id is matched.

Staged in its own table, `whatsapp_kapso_platform_events` (nullable `clinic_id` — resolved during
processing, not staging, since the payload only carries Kapso's `customer.id`), idempotent on
Kapso's own event id, processed by a dedicated scheduler job every 10s — same staged-then-processed
shape as the existing inbound-message pipeline. `whatsapp.phone_number.created` automatically
registers the number-scoped message webhook (`kind: kapso`) pointing back at `/webhook` — the
entire point of central onboarding is that no human ever touches Kapso's dashboard.

**Gotcha found and fixed during implementation**: do not mutate `event.clinic_id` *inside* the
per-event `SAVEPOINT` that a handler failure rolls back — SQLAlchemy expires the touched attributes
on rollback, and reading them afterward for the failure log line crashes with `MissingGreenlet`
(caught by a live test failure, not inferred). Fixed by resolving the clinic and setting
`event.clinic_id` in the caller, strictly before opening the nested transaction.

### Known gaps, not silently closed

- **Frontend**: no "Connect WhatsApp Business" UI yet. `KapsoSettingsPage.vue` still only exposes
  the self-managed form.
- **Usage/quota tracking**: Kapso's managed billing doesn't expose per-customer spend — this must
  stay app-side (count `communication_messages` per clinic) and is not yet built.
- **`KAPSO_WEBHOOK_BASE_URL`**: required for automatic number-webhook registration to work at all;
  empty on any deployment that hasn't set it (this dev session uses an ngrok tunnel URL). As of
  the "fully managed WhatsApp" mandate's Phase 1 (2026-12-08/09), this and `KAPSO_API_KEY`/
  `KAPSO_WEBHOOK_SECRET` are forwarded by both `docker-compose.prod.yml` and
  `docker-compose.coolify.yml` (previously absent from both — see this module's CHANGELOG), and
  the value itself is validated once in `app/config.py` (must be empty or a real `https://` URL).
  An operator still has to actually set it for their deployment; nothing here makes it default to
  anything derived from `PUBLIC_URL`/`BACKEND_FQDN` (deliberate — see `config.py`'s own comment).
- Live E2E of the *centralized* path specifically (vs. the per-clinic-key path already verified
  2026-12-07 for Lion Tech/QA clinic) has not been run — doing so needs a second real organization,
  per the master ledger's own "do not fabricate live verification" standard.

Full writeup and test list: `DENTISFLOW_MASTER_SYSTEM_RECONCILIATION_REPORT.md` §Q.52.

Full writeup: `DENTISFLOW_MASTER_SYSTEM_RECONCILIATION_REPORT.md` (WhatsApp/Kapso multi-org
investigation, 2026-12-07 pass).

## Connection readiness (`readiness.py`, Phase 2 — "fully managed WhatsApp" mandate, 2026-12-09)

`GET /readiness` answers "is this clinic's WhatsApp actually operational" from real,
evidence-backed signals — never from configuration alone. Mandatory invariant, stated
directly in `readiness.py`'s own docstring: **a connected number, a registered webhook, a
positive Kapso balance, or an HTTP 200 from Kapso's `/messages` endpoint must never by
themselves prove operational readiness.**

Every dimension reports one of six states (`ReadinessState`): `configured` (structurally
set up, no outcome evidence yet), `verified` (confirmed by real evidence), `degraded`
(working evidence exists but is mixed/partial/stale), `blocked` (the most recent signal is
a known provider-reported hard block), `unknown` (no supported signal exists, or no
evidence either way), `not_applicable`. Eleven dimensions: `connection`, `ownership`,
`webhook_registration`, `outbound_evidence`, `inbound_evidence`, `payment_eligibility`,
`templates`, `provider_availability`, `funding_configuration`, `display_name`,
`organization_quota` — plus an `operational` rollup and its `operational_detail`.

**Why `outbound_evidence` reaching `verified` is already complete proof the webhook
pipeline works**: it requires a `delivered`/`read` status on a real `CommunicationMessage`
row, which can only be set by `NotificationGateway.record_delivery_status` — which can only
run from a staged, signature-verified `/webhook` delivery this backend actually received.
This is the direct answer to "do not claim that successful Meta/Kapso messaging proves
successful Dentisflow backend webhook processing" (2026-12-09 instruction): a send being
accepted by Kapso (`sent`) is NOT the same claim, and reports as `configured`, not
`verified`, specifically because acceptance alone proves nothing about this backend ever
hearing back. `inbound_evidence` is the same proof for patient-initiated messages, but its
absence never gates `operational` — a one-way-reminder clinic may legitimately never
receive a reply.

**Funding/payment eligibility, grounded in live evidence, not invented APIs**: direct Meta
payment-method lookup is deliberately never used as a signal anywhere in this module — the
2026-12-09 live investigation found it reporting "no payment method" immediately before (and
after) a Kapso-funded send succeeded, with no corresponding change on Meta's side. Kapso
also exposes no confirmed, documented REST signal for funding configuration to an API-key
holder as of this investigation, so `funding_configuration` and `display_name` stay
`unknown` by construction — never inferred from anything else, per the explicit instruction
not to assume missing information means failure. `payment_eligibility` is instead derived
from real send outcomes with a most-recent-evidence-wins rule: the one Meta error code this
investigation has live confirmed evidence for, `131042`, is treated as `blocked` only until
a more recent successful delivery supersedes it — exactly mirroring the live sequence
(rejected → funding activated → succeeded, no payment-method change visible). Extend
`_KNOWN_PAYMENT_ELIGIBILITY_ERROR_CODES` only from a similarly confirmed, documented code —
never a guess or a broad text pattern.

**Evidence freshness — one documented per-dimension policy table (`EVIDENCE_FRESHNESS_DAYS`),
not one constant reused everywhere**: `outbound_evidence`/`payment_eligibility`/
`provider_availability` share the tightest window (7 days, matching `NotificationService
.message_counts_by_status`'s existing B24 convention) because live delivery and billing
health can change within hours — a funding lapse, an account restriction. `inbound_evidence`
gets 30 days (a one-way-reminder clinic may legitimately go weeks without a patient reply —
low inbound volume isn't a health signal the way low outbound success is, and this window
only affects the reported `stale` flag, never `operational`). `templates` gets 90 days —
Meta template approval doesn't time-decay; a short window would mislabel a long-stable,
simply-unsynced-recently template as stale for no real reason. The point of keeping these
separate rather than one shared number: a months-old successful send can't silently keep
reporting `verified` forever on the *time-sensitive* dimensions specifically, without
punishing the genuinely slow-changing ones (templates, inbound-reply cadence) for not
matching that same clock. A scheduled health check never needs to send a new message to
find any of this out — it only re-reads already-recorded real traffic data.

**Organization-quota integration contract — the worktree boundary, enforced by code
structure, not just convention**: `organization_quota_provider_registry` is a tiny registry
(mirrors `notifications.channels.registry.ChannelRegistry`'s exact shape — idempotent
`register()`, safe default when nothing has registered) that the dedicated
`whatsapp-platform-admin` work is expected to call from its own module's `on_activate()`,
exactly like `KapsoAdapter` registering into `channel_registry`. Until it does,
`organization_quota` always reports `not_applicable` with an explicit "not yet available"
detail — never a fabricated pass or fail. **No quota logic lives in this module** — per-clinic
webhook secret isolation, platform RBAC, and organization quota enforcement itself remain
exclusively that worktree's to build; this file only defines the seam they plug into.

**Deliberately not required for `operational`**: a non-blocking `degraded`
`provider_availability` (transport-level Kapso failures — DNS/TCP/timeout, detected via
`client.py`'s own `"HTTP error talking to Kapso"` error-formatting prefix, distinct from a
provider-returned HTTP 4xx/5xx) never gates the rollup on its own; only `blocked` does.
`templates` only gates `operational` when `blocked` (synced but zero approved) — `unknown`
(never synced) does not block, since a clinic might only ever send free-form session
messages.

**A real, pre-existing gap this investigation found and fixed as a direct consequence of
building this mechanism**: `WhatsappKapsoSettings`'s own docstring documents "a self-managed
clinic goes straight from unconfigured to connected once PUT /settings is called with valid
values," but `KapsoService.upsert_settings` never actually set `connection_status` — every
self-managed row sat at its `'unconfigured'` default forever, even while fully configured
and actively sending. Fixed at the source in `service.py`; `wak_0005` backfills existing rows
written before the fix. `readiness.py`'s own `_connection_status`/`_webhook_registration_status`
additionally never key off `connection_status` for a self-managed row at all — `phone_number_id`
presence is the one signal every write path (the fixed `upsert_settings`, a test fixture, an
admin script) sets consistently, so relying on it is defense in depth, not a workaround for a
gap that's now fixed at the source.

**Known limitation, explicitly not addressed by this phase**: `provider_availability` and
`payment_eligibility` are derived only from this clinic's own last ~20 outbound messages —
there is no cross-clinic Kapso-outage detection, and a clinic that has never sent anything
reports `unknown` for both, correctly, but unhelpfully for a brand-new connection. Also not
built: any UI surfacing this endpoint (Phase 7, doctor-facing UI simplification, per the
mandate's own phase split) and any alerting on a `blocked`/`degraded` transition (Phase 6,
monitoring/reconciliation).

### Phase 2 final-acceptance audit (2026-12-09) — real defects found and fixed, not patches

A dedicated review pass against this mechanism found and fixed four genuine, root-cause
issues (not just confirmed the design):

1. **Status-aware evidence ordering (`_ts`)**: the original fallback chain
   (`read_at or delivered_at or sent_at or updated_at`) could pick a message's stale,
   now-superseded `sent_at` instead of the moment it actually failed, for any message that
   was first `sent` and only later `failed` via an async webhook (`record_delivery_status`'s
   `failed` branch sets no dedicated timestamp of its own, only touches `updated_at`).
   This could misorder a genuinely newer failure as older evidence than an intervening
   success. Fixed: `_ts` now keys off the message's *current* `status`, picking the one
   timestamp that actually corresponds to that outcome.
2. **A real pre-existing bug in `NotificationGateway.record_delivery_status` itself** (not
   this module's own code, but found via this audit): its `failed` branch had zero
   protection against regressing an already-`delivered`/`read` message — unlike `delivered`,
   which already refuses to undo `read`. A stale/delayed/out-of-order `failed` webhook could
   silently flip a message's status backward. Fixed at the source (`notifications/gateway.py`);
   see that module's own CHANGELOG.
3. **Per-dimension evidence freshness (`EVIDENCE_FRESHNESS_DAYS`)**: replaced a single
   7-day constant reused for every dimension with a documented table — `templates` (90
   days, Meta approval doesn't time-decay) and `inbound_evidence` (30 days, low reply
   volume isn't a health signal) no longer share the tight 7-day window that
   `outbound_evidence`/`payment_eligibility`/`provider_availability` correctly keep, so a
   historical success can't borrow a more lenient window than the dimension it's actually
   evidencing.
4. **Response-surface redaction**: raw provider `error_message` text and the raw
   `kapso_customer_id` were removed from `/readiness`'s own response bodies — both are
   already correctly exposed (or not) under other permissions
   (`notifications.logs.read`, and `/settings`'s `has_kapso_customer` boolean-only choice);
   duplicating them here would have exposed data to any role granted
   `whatsapp_kapso.settings.read` without those other permissions. The raw text is now only
   `logger.debug`-logged server-side.

Also addressed, confirmed already correct by construction (no code change needed, each
proven by a dedicated test): the full truth table (every non-`configured`/`verified`
`connection`/`webhook_registration` state — `unknown`, `blocked`, `not_applicable`,
`degraded` — correctly keeps `operational` False); `organization_quota`'s unregistered
default now logs an observable warning (once per process) so "no provider registered" is
never silently indistinguishable from "verified clear"; `funding_configuration` and
`payment_eligibility` never cross-contaminate (a verified delivery only ever proves the
latter); and a new composite index (`notif_0014`,
`idx_communication_messages_channel_direction` on `communication_messages`) keeps this
mechanism's per-clinic queries index-backed rather than scanning past a clinic's other-
channel traffic.

**Phase 2 status, precisely**: Implementation — COMPLETE. Automated verification — PASSED
(31 tests in `test_readiness.py`, 4 new tests in `test_notifications_gateway.py`;
full regression across `whatsapp_kapso` + `test_integration_health.py` +
`test_notifications_gateway.py` + `sms_gateway`/`notifications` module suites + both
structural guards + alembic model-parity/roundtrip/boot-upgrade checks: 302 passed, 5
deselected, 0 failed; lint/format clean). Live application-
level verification — PENDING (no production topology to observe real Kapso traffic against).
External dependency verification (Kapso's actual API surface for funding/display-name,
beyond what this investigation already confirmed does not exist) — PENDING.

## Related ADRs

- `docs/adr/0016-channel-adapter-architecture.md`
- `docs/adr/0017-inbound-conversation.md`

## CHANGELOG

See `./CHANGELOG.md`.
