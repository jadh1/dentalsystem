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
- **Usage/quota tracking — corrected and closed, 2026-12-22 (GitHub #38, DF-37).** This line
  originally claimed "Kapso's managed billing doesn't expose per-customer spend" — stale,
  confirmed wrong against Kapso's own current, directly-fetched API reference:
  `GET /platform/v1/whatsapp/accounts/{waba_id}/usage` exists and returns real, Meta-billed
  per-WABA usage. `service.KapsoProviderUsageService.refresh` + `GET/POST
  /provider-usage[/refresh]` now reconcile against it for centrally-managed clinics (a
  self-managed clinic's own separate Kapso project is still genuinely unreachable by this
  deployment's platform key — that part of the original claim was never wrong). The app-side
  `communication_messages` count this line described is still the only source of
  `WhatsappOrganizationQuota`'s own enforcement counters — Kapso's real usage is reported
  alongside it for reconciliation, never substituted in as the enforcement source itself.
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

**Resolved, 2026-12-10 (platform administration foundation, Stage 1):** the per-clinic
message-webhook secret gap this section originally left open above is closed —
`_on_phone_number_created` now generates and registers a fresh secret per clinic instead
of the single shared `KAPSO_WEBHOOK_SECRET`. See this module's `CHANGELOG.md` and ADR 0051
for the full record.

## Platform administration foundation (Stages 2–5, 2026-12-10)

**Correction:** the Stage 1 note above used to say "this module has no platform or quota
logic of its own" — true when it was written, no longer true once Stages 3–4 landed the
same day. Documented here since it never got its own section.

- **Stage 2 — RBAC foundation itself.** Lives entirely in `app/core/auth/` (ADR 0051), not
  in this module: a new `platform` role scope orthogonal to `clinic`/`organization`,
  `platform_memberships`/`platform_audit_logs`/`platform_settings` tables, seeded
  `platform_owner` (`*`)/`platform_admin` roles, `PlatformContext`/
  `require_platform_permission`, and a break-glass CLI bootstrap
  (`python -m app.cli platform grant-owner <email>`). This module is simply the first (and,
  as of this writing, only) consumer of `require_platform_permission` — see Stage 4.
- **Stage 3 — organization-level WhatsApp quota, the data model and clinic-facing read.**
  New `WhatsappOrganizationQuota` model (`whatsapp_kapso_organization_quotas`, migration
  `wak_0010`) — one row per organization, lazily created on first send, never per clinic.
  New `OrganizationWhatsappQuotaGuard` (`service.py`) — row-locked (`SELECT ... FOR UPDATE`),
  mirrors `copilot.service.ClinicBudgetGuard`'s exact shape: a `self_managed`/`unconfigured`
  connection is tracked but never gated; a `centrally_managed` one is checked against the
  effective limit (`monthly_allowance_override` if set, else the platform default, plus
  `bonus_allowance_this_period`) and only increments on an accepted send (reserve-on-success).
  New clinic-facing `GET /whatsapp_kapso/quota` — a clinic's own organization's current
  allowance/usage, no platform permission needed (design §9.4: a clinic can always see its
  own numbers).
- **Stage 4 — platform-admin quota management + closing Phase 2's dormant seam.** New
  platform-gated endpoints on this module's own router: `GET/PUT
  /whatsapp_kapso/platform/quota/default` and `GET /whatsapp_kapso/platform/quota/organizations`
  / `PUT .../organizations/{id}` (`platform.whatsapp_quota.read`/`.write`), `GET
  /whatsapp_kapso/platform/usage` (`platform.whatsapp_usage.read`) — Dentisflow's own
  authoritative counts only, not Kapso's project-level billing figures (confirmed not
  reliably available, same finding as Phase 2). Every mutation writes a `PlatformAuditLog`
  row in the same transaction. New `RealOrganizationQuotaProvider`, registered into
  `readiness.organization_quota_provider_registry` from this module's own `on_activate()` —
  this is what closes the seam Phase 2 built and left inert: the `organization_quota`
  readiness dimension now reports real state instead of `not_applicable` for every clinic.
  Deliberately read-only/no-lock/no-lazy-create, so a readiness poll can never contend with
  or race ahead of a real send's own guard.
- **Stage 5 — verification pass.** Found and fixed a stale `KAPSO_TABLES` set in
  `__init__.py` (missing `whatsapp_kapso_platform_events` and
  `whatsapp_kapso_organization_quotas`, both added by later migrations) used by the
  round-trip uninstall test — would have left those two tables behind on an uninstall
  without the test catching it.

35 new tests across Stages 1/3/4 in this module's own test directory:
`test_platform_admin_stage1_webhook_secrets.py` (13),
`test_platform_admin_stage3_organization_quota.py` (15),
`test_platform_admin_stage4_quota_readiness_integration.py` (7). Stage 2's own RBAC tests
live under `app/core/auth/`'s test suite, not this module's.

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

## Onboarding lifecycle (Phase 3 — "fully managed WhatsApp" mandate, 2026-12-09)

### Audit: what Kapso's multi-tenant setup-link API actually supports

Confirmed directly against Kapso's own current documentation (docs.kapso.ai) before writing
any code — not assumed:

- **`allowed_connection_types` has exactly two values**: `dedicated` (API-only, up to 1000
  msg/s, disables WhatsApp Business App access — covers both a brand-new number and an
  existing number already released from any other registration) and `coexistence` (the
  WhatsApp Business App stays usable in parallel, fixed at 20 msg/s, some app features
  disabled). **There is no third "migration" value.**
- **A true WABA-preserving migration from another BSP (keeping templates/history) is a
  documented capability — but a different one.** `docs.kapso.ai/docs/migrate/
  from-another-provider` describes it explicitly as "embedded signup flow — not
  setup_links; setup_links are explicitly for multi-tenant scenarios." It is
  provider-initiated, single-tenant, and requires direct dashboard/API actions (disconnect
  from the old provider, wait ~10 minutes, reconnect via embedded signup, recreate
  templates on the new WABA unless the same WABA is kept, manually set Kapso as Meta's
  conversation router). **This mechanism is incompatible with this architecture**: Dentisflow
  is the multi-tenant "customer" layer over one central Kapso project, with each clinic a
  Kapso "customer" under it — not a single-tenant Kapso account per clinic. There is no
  code path through `setup_links` that preserves an existing WABA/templates.
  - **What this means for a clinic with an existing WhatsApp Business Platform number,
    stated honestly rather than invented**: the realistic path through this architecture is
    `dedicated` connection type, same as a brand-new number — but only after the clinic (or
    Dentisflow, with the clinic's explicit authorization, since this touches a live
    production number) manually disconnects it from its current provider first (requires
    direct Meta Business Settings/WhatsApp Manager access, and the old provider's
    cooperation to revoke any credit line attached to the WABA). This is a **lossy
    reconnection, not a migration**: a new WABA is created under Dentisflow's central
    Kapso project, so existing templates do not carry over and need re-approval (Kapso's
    own docs: "usually within 24 hours"), and there is a messaging downtime window during
    the switch. **Never present this to a doctor as seamless** — the UI copy (Phase 7) must
    say exactly this.
- **Kapso's own docs explicitly warn that onboarding completion does not confirm
  billing**: "a completed setup link or `meta_billing_mode: 'partner_managed'` does not
  confirm that Kapso billing was attached" (docs.kapso.ai/docs/platform/setup-links/
  create-and-configure). This independently confirms Phase 2's design decision —
  `funding_configuration` staying `unknown` by construction, never derived from onboarding
  completion — was correct, not just cautious. No "funding configuration verification"
  step is added to onboarding for this exact, now doubly-confirmed reason.
- **Capacity**: the Free plan (this deployment's current plan) includes exactly one
  production WhatsApp number, already occupied by the number this investigation's live
  evidence verified working. Live onboarding of a genuine second customer is
  **structurally blocked by provider capacity**, not by anything in this code — report it
  as such; do not upgrade the plan or disconnect the working number to manufacture a test
  slot.

### What this phase actually built

- **`connection_type` parameter** on `onboard_clinic`/`POST /onboard`, validated against
  `KapsoService.VALID_CONNECTION_TYPES = ("dedicated", "coexistence")` — a `ValueError`
  (400 at the router) for anything else, including a plausible-sounding but unsupported
  `"migration"`. Defaults to `"dedicated"`, matching every pre-existing call site's
  behavior exactly (no behavior change for an existing integration that doesn't pass it).
  Stored on the row (`connection_type` column, `wak_0006`) for audit/display — Meta's own
  hosted signup flow is what actually enforces the choice; this column never gates
  anything here.
- **Setup-link expiry tracking** (`setup_link_id`/`setup_link_expires_at`, `wak_0006`) —
  captured from `create_setup_link`'s own response on every successful link issuance.
  Fixed a latent bug while doing this: `connection_status` was previously only set to
  `'pending'` the *first* time a customer was created, so a clinic retrying after an
  earlier link had gone stale never got flipped back from a terminal state — now set
  unconditionally on every successful link issuance.
- **Abandoned/expired-session reconciliation** (`KapsoService.reconcile_pending_onboarding`,
  scheduled every 15 minutes via `reconcile_whatsapp_kapso_onboarding` in `tasks.py`) —
  Kapso's own documented reconciliation pattern: "read the link when you need to reconcile
  state or debug a setup that never reported back." Polls only rows genuinely due
  (`connection_status='pending'` AND `setup_link_expires_at` already passed — filtered in
  SQL, never polling a link still within its window) and flips `connection_status` to the
  new `'expired'` value when Kapso's own `GET .../setup_links` confirms the link itself is
  `expired`/`revoked` or `whatsapp_setup_status` is `failed`. A clinic can always simply
  re-onboard afterward — the same Kapso customer is reused, never recreated.
  - **The other half of Kapso's own reconciliation guidance — recovering a session whose
    `whatsapp_setup_status` is `completed` but whose `phone_number.created` webhook never
    arrived — is now implemented** (`_reconcile_completed_without_webhook`), closed out in
    the Phase 3 final-acceptance pass (2026-12-09) once the identifier question below was
    actually resolved against Kapso's own API reference, not left as an open risk:
    `GET /whatsapp/phone_numbers?customer_id=...` (new `client.list_phone_numbers`) returns
    each number's `id`/`phone_number_id` fields, both explicitly documented by Kapso as
    "Meta phone number ID" — the *same* identifier webhook payloads and
    `/{phone_number_id}/messages` use. This is a genuinely different, separately-named
    field from `internal_id` (Kapso's own config UUID, the same shape as a setup link's
    `provisioned_phone_number.id`) — confirming they are NOT interchangeable, and that the
    real identifier needed for safe recovery is the one `list_phone_numbers` returns, not
    the setup-link response's own field. The `customer_id` query filter is itself the
    ownership check (Kapso sets it server-side at provisioning). Recovery reuses
    `_on_phone_number_created` directly — the exact authoritative completion path a real
    webhook drives, including its cross-organization collision guard — re-locked and
    rechecked (`FOR UPDATE`, `connection_status == 'pending'` and `phone_number_id is None`)
    immediately before applying, so a real webhook winning the race is detected and
    skipped, never double-applied. A customer reporting more than one phone number (an
    anomaly under this architecture's one-number-per-customer assumption) is logged, not
    auto-resolved — never guesses which number is the right one.
- **`_on_phone_number_created` now clears `setup_link_id`/`setup_link_expires_at`** once a
  webhook actually completes onboarding, so a connected row is never reconsidered by the
  reconciliation sweep.
- New `client.list_setup_links(api_key, customer_id)` — `GET .../customers/{id}/setup_links`.

### Lifecycle checklist, mapped to what already existed vs. what this phase added

| Requirement | Status |
|---|---|
| Connection initiation | Already built (`onboard_clinic`) |
| Secure, expiring onboarding sessions | **New this phase** — `setup_link_expires_at` tracked |
| Organization and clinic binding | Already built (server-derived `external_customer_id`) |
| Meta authorization and consent | Handled entirely by Meta's own hosted signup flow |
| Number verification | Handled entirely by Meta/Kapso's hosted flow |
| Onboarding completion events | Already built (`whatsapp.phone_number.created` webhook) |
| Funding configuration verification | **Confirmed not possible** — see audit above; `payment_eligibility` (Phase 2) is the real signal |
| Webhook registration | Already built (`_on_phone_number_created`) |
| Connection readiness evaluation | Already built (Phase 2, `readiness.py`) |
| Abandoned and expired sessions | **New this phase** — `reconcile_pending_onboarding` |
| Duplicate and out-of-order callbacks | Already built (idempotent on `kapso_event_id`); **dropped/delayed/duplicated/out-of-order completion webhook recovery new this phase** — see below |
| Safe reconnect and disconnect | Already built (`disconnect_centrally_managed` + customer-id reuse) |
| Recovery from partial onboarding failures | Already built (search-before-create + row lock); extended this phase to a webhook that never arrived at all, not just a crash mid-request |

### Existing WhatsApp API-number migration — assisted onboarding, not automated migration

Nothing here is automated, and nothing should be built to automate step 1 below without a
separate, explicit decision. See `docs/checklists/whatsapp-existing-number-assisted-onboarding.md`
for the full, mandatory-before-attempting checklist (written authorization, informed clinic
consent, a dated migration assessment). In one sentence: an existing Business Platform number
moves onto this architecture only via manual external disconnection followed by the ordinary
`dedicated` connection type — a new WABA, lost templates needing re-approval, a downtime
window — never presented to a doctor or in product copy as "migration" or "seamless."

### Security re-verification (no gaps found, confirmed not just assumed)

- `_external_customer_id` remains the only source of the Kapso customer id — still
  server-derived from `clinic_id`, never accepted from a request body. `connection_type`
  is validated against a closed allowlist, not an identifier of anything.
- Cross-organization number collision guard (`_on_phone_number_created`) is untouched, and
  the dropped-webhook recovery path routes through it too — proven directly by a test that
  constructs a real collision and confirms recovery refuses to apply, not just by
  inspection.
- `reconcile_pending_onboarding` is a background sweep, not a request handler — no new
  frontend-facing trust boundary; each row is still resolved and updated independently by
  its own `clinic_id`/`kapso_customer_id`. `list_phone_numbers`'s `customer_id` filter is
  Kapso's own server-side ownership check, not a client-supplied claim.
- Centralized funding (`meta_billing_mode="partner_managed"`) is requested unconditionally
  on every setup link regardless of `connection_type` — there is no code path that omits it
  or falls back to `customer_managed` (Kapso's own default when the field is absent).
  Locked in by a dedicated regression test, not just read from the source.

### Phase 3 final-acceptance pass (2026-12-09)

Resolved the one open item from the initial Phase 3 report: the dropped-webhook recovery
path, previously deferred as unsafe, is now implemented (see above) once the identifier
question was actually investigated and confirmed against Kapso's own API reference rather
than left as an assumption either way. Added: the assisted-onboarding checklist for an
existing number (above), the explicit centralized-funding regression test, and 8 more
reconciliation tests (recovered-success, number-not-yet-visible, duplicated-tick, the real
out-of-order race, multiple-numbers anomaly, cross-tenant collision).

**Status, precisely**: Implementation — COMPLETE, including the dropped-webhook recovery.
Automated verification — PASSED. Live application-level verification (a real onboarding
session, end to end, against production topology) — PENDING, same as every other phase so
far in this dev-only environment. Live second-customer onboarding specifically — BLOCKED by
Kapso Free-plan capacity (one number, already occupied), not attempted.

## Authoritative multilingual template provisioning (Phase 4 — "fully managed WhatsApp" mandate, 2026-12-09)

### Audit first (before any code)

Confirmed directly against Kapso's own current API reference
(`docs.kapso.ai/api/meta/whatsapp/templates/create-or-update-message-template`, plus the
Meta template-categorization docs) rather than assumed:

- Template creation is `POST {KAPSO_BASE}/{business_account_id}/message_templates` —
  `name`/`language`/`category`/`components` required, `parameter_format: NAMED` with a
  `body_text_named_params` example per parameter. Omitting `hsm_id` means create, never
  update — this module's own `client.create_message_template` never passes one.
- Meta's three category values: `AUTHENTICATION`, `MARKETING`, `UTILITY`. Confirmed
  language codes for the three this phase supports, straight from Meta's own docs: English
  → `en_US`, French → `fr`, Arabic → `ar`.
- **No existing infrastructure defines actual template content anywhere in this
  codebase** — confirmed by reading, not assumed. `notifications.NotificationTemplate`
  maps a notification type to whichever Meta template name a *clinic* already chose
  (clinic-editable mapping, zero content authorship); `whatsapp_kapso.WhatsappKapsoTemplate`
  is a read-only *cache* of whatever already exists on Meta, synced via `sync_templates`.
  `template_registry.py` is a genuinely new, third thing — the content Dentisflow itself
  authors and submits — not a duplicate of either.
- The one real production template, `qa_appointment_test` (`template_id
  992498590232013`, submitted and later approved against the live QA clinic's WABA), was
  sent via the manual `/test` endpoint's own, separate, zero-parameter payload path — never
  touched by anything in this phase, confirmed by a dedicated preservation test.

### What was built

- **`template_registry.py`** — `TEMPLATE_REGISTRY`, one `NotificationTemplateSpec` per
  applicable notification type, each carrying English/French/Arabic body text sharing one
  parameter contract (the exact context keys a real handler passes — confirmed against
  `handlers.py`/`tasks.py` directly, not guessed). Covers all 14
  `PATIENT_NOTIFICATION_TYPES`; the five staff-only types are correctly excluded (every
  staff-facing send is email-only per `notifications/CLAUDE.md`, so WhatsApp never applies).
  Every entry is `UTILITY` — each follows up on an action already taken, never a
  promotional push — but the data model expresses all three Meta categories, not just the
  one currently used.
- **PII minimization, enforced in code, not just policy**: `prescription_issued` never
  references a medication name (naming a specific drug in a fixed template can itself
  reveal a diagnosis) — only that a prescription exists. No spec references a list-shaped
  context key (`treatments`/`items`/`medications`) at all — Meta's NAMED parameter format
  can't represent one anyway. `KapsoAdapter.send()`'s new `_template_context` helper
  filters the real outbound context down to exactly a spec's declared parameters before
  building the Kapso payload — a genuine, independently-necessary correctness fix found
  while building this: before it, EVERY context key a handler happened to build was
  forwarded as a named WhatsApp parameter regardless of what the approved template
  actually declared, which both over-exposed data and risked Meta's own NAMED-parameter
  validation rejecting a send with an undeclared extra parameter. Only filters when the
  registry has an entry for that `template_key` — an admin-mapped custom template outside
  the registry keeps today's unfiltered behavior, never silently broken by a registry that
  doesn't know about it.
- **`KapsoService.provision_templates_for_clinic`** — discovers-or-creates every
  `(notification_type, locale)` pair against one clinic's own WABA. Three outcomes per
  pair: `adopted` (an existing template's category and body text match the registry
  definition exactly — normalized-whitespace comparison — reused, never resubmitted),
  `created` (genuinely new), `conflict` (same name+language, different content — e.g. an
  operator's own hand-written template — never overwritten, never duplicated, logged for
  investigation). Resumable by construction: each pair is independently discovered-or-
  created against the existing `WhatsappKapsoTemplate` cache first, so a prior partial run
  (crash, timeout) picks up exactly where it left off. Duplicate submission under
  concurrency is prevented by the table's own `(clinic_id, name, language)` unique
  constraint plus an `IntegrityError`-catch-and-re-read, the identical idiom
  `NotificationGateway.record_inbound_reply` already uses for the same shape of race —
  proven by a genuine two-concurrent-session test, not a simulated one.
- **Tracking extended on the existing cache, not a new table**: `WhatsappKapsoTemplate`
  gains `provider_template_id`, `rejection_reason`, `registry_notification_type`,
  `registry_version` (`wak_0007`) — a row with `registry_notification_type IS NULL` is
  organic (synced but not registry-managed, e.g. `qa_appointment_test`) and is never
  touched by provisioning.
- **Integrates with Phase 2's readiness mechanism by construction, not by a new code
  path**: provisioning writes into the exact same table `readiness.py`'s `_templates_status`
  already reads — an approved registry template makes `templates` report `verified` with
  zero changes needed to `readiness.py` itself, proven by a dedicated test.
- **Automatic provisioning after onboarding — real and wired, inert by design**:
  `KapsoService.auto_provision_newly_connected`, a scheduled sweep (every 15 min,
  mirrors `reconcile_pending_onboarding`'s own shape) for `connection_status == 'connected'`
  clinics never yet attempted (`templates_auto_provisioned_at IS NULL`, `wak_0007`) — NOT
  wired as a direct call inside `_on_phone_number_created`, because that function always
  runs inside a caller-owned nested `SAVEPOINT` and `provision_templates_for_clinic` commits
  on its own, which would improperly end that outer scope early. Gated by
  `settings.WHATSAPP_KAPSO_AUTO_PROVISION_TEMPLATES` (`config.py`, default `False`) — **this
  flag staying off is this phase's "do not submit live templates yet."** The mechanism is
  fully implemented and tested; the flag is the explicit, separate authorization gate for
  turning it on in a real deployment.
- **Deliberately NOT built — Phase 5's own responsibility, a clean contract left for it,
  not duplicated here**: automatic approval-driven activation (flipping a notification type
  over to actually use a newly-approved template for live sending) and scheduled approval-
  status reconciliation. This phase only tracks provisioning/approval *state* in
  `WhatsappKapsoTemplate`; mapping a notification type to a template for live use still
  goes through the existing, unchanged `POST /templates/map` admin action.

### Language coverage and parameter contracts

All 14 types, all 3 languages (42 template definitions). See `template_registry
.TEMPLATE_REGISTRY` for the authoritative body text/parameters; summarized:

| notification_type | parameters |
|---|---|
| appointment_confirmation | patient_name, professional_name, clinic_name, appointment_date, appointment_time |
| appointment_reminder | patient_name, professional_name, clinic_name, appointment_date, appointment_time |
| appointment_cancelled | patient_name, clinic_name, appointment_date, appointment_time |
| appointment_reschedule | patient_name, professional_name, clinic_name, appointment_date, appointment_time |
| budget_sent | patient_name, budget_number, total, clinic_name |
| budget_accepted | patient_name, budget_number, total, clinic_name |
| budget_reminder | patient_name, budget_number, total, valid_until, clinic_name |
| invoice_sent | patient_name, invoice_number, total, clinic_name |
| recall_reminder | patient_name, due_month, clinic_name |
| welcome | patient_name, clinic_name |
| prescription_issued | patient_name, issued_date, clinic_name |
| payment_recorded | patient_name, amount, currency, clinic_name |
| credit_note_issued | patient_name, credit_note_number, total, clinic_name |
| treatment_completed | patient_name, treatment_name, clinic_name |

### Verification

25 new tests (`tests/modules/whatsapp_kapso/test_template_provisioning.py`): registry
self-validation (coverage of every patient-facing type, exclusion of every staff-only
type, category/locale/placeholder validation, no list-shaped parameter anywhere,
`prescription_issued`'s deliberate medication-name exclusion), the adapter's parameter
filtering (both the filtered and backward-compatible-unfiltered cases), the Kapso client
payload shape, every `provision_templates_for_clinic` outcome (create-everything,
adopt-existing, conflict-detected, `qa_appointment_test` preservation, resumability after a
simulated partial interruption, a genuine two-concurrent-session race), the full
`auto_provision_newly_connected` eligibility/flag/once-only matrix, and the Phase 2
readiness-integration proof. Full regression: `whatsapp_kapso` + `notifications` module
suites + `test_integration_health.py` + both structural guards + alembic model parity +
scheduled jobs + `test_notifications_gateway.py` + env-key tests — 379 passed, 2
deselected, 0 failed. Lint/format clean. Migration `wak_0007` applied cleanly.

**Phase 4 status**: Implementation — COMPLETE. Automated verification — PASSED. Live
template submission — NOT attempted (every test mocks `client`;
`WHATSAPP_KAPSO_AUTO_PROVISION_TEMPLATES` defaults off), per explicit instruction.

## Approval-driven activation + scheduled approval reconciliation (Phase 5 — "fully managed WhatsApp" mandate, 2026-12-09)

### The one real gate, confirmed by reading the gateway, not assumed

`notifications/gateway.py`'s own channel-resolution check (`_resolve_channel`, the `Channel
.WHATSAPP` branch) is the ONLY thing that decides whether a WhatsApp send is actually
attempted for a notification type: `NotificationTemplate.provider_template_status ==
"approved"`. "Activation" is therefore not a new concept — it is keeping that one existing
field mirrored to Meta's real, current status for every registry-managed template,
automatically. No second "is this template active" mechanism was built; none was needed.

### What was built

- **`KapsoService.sync_and_activate_registry_templates`**: for every clinic with at least
  one registry-managed template (`WhatsappKapsoTemplate.registry_notification_type IS NOT
  NULL`), re-syncs from Meta via the existing, unchanged `sync_templates`, then mirrors each
  registry-managed row's current status into `NotificationTemplate` via the existing,
  unchanged `map_template` — the same write path `POST /templates/map` already uses. Works
  in both directions with no extra branching: a template that just became `approved` makes
  WhatsApp viable on the very next send attempt (the gateway re-reads fresh every time, no
  cache to invalidate); a previously-approved template Meta later revokes stops WhatsApp
  being offered the same way, automatically.
- **Scheduled, not request-triggered** (`sync_and_activate_whatsapp_kapso_templates`, every
  30 minutes) — mirrors every other reconciliation job's shape in this module. Isolated
  per clinic: one clinic's transport failure never blocks another's reconciliation, proven
  directly with two real clinics in one test.
- **Not gated by `WHATSAPP_KAPSO_AUTO_PROVISION_TEMPLATES`** — this job only ever re-syncs
  and re-mirrors templates that already exist (created by a human via the pre-existing
  `/templates/sync` + manual mapping, or by Phase 4's provisioning once that flag is
  explicitly turned on). It never submits anything new to Meta, so there is nothing for that
  flag to gate here.

### A real, independently-discovered pre-existing bug, found and fixed

`KapsoService.map_template` (used by the pre-existing, never-before-tested `POST
/templates/map` admin action) compared `WhatsappKapsoTemplate.language` — always a Meta
language code (`en_US`/`fr`/`ar`/...) — directly against its own `locale` parameter, which
the frontend (`KapsoSettingsPage.vue`) always sends as our *internal* 2-letter code
(`mapping.locale` defaults to `'es'`). Confirmed directly: `gateway.py`'s own lookup uses
`prefs.preferred_locale`/`resolve_clinic_communication_locale`, always the internal code —
so a mismatch here means a locale can never resolve to its real status.

**This went unnoticed because French/Arabic/Spanish happen to be string-identical in both
code systems — only English (`en` vs `en_US`) actually differs.** Every mapping of an
English template therefore silently wrote `status='pending'` into `NotificationTemplate`
regardless of the template's real, possibly-`approved` status, keeping WhatsApp permanently
unavailable for English notifications no matter what an admin did. Found as a direct
byproduct of building this phase's own activation logic (it hit the exact same comparison).
Fixed by translating `locale` through the same `template_registry.LOCALE_TO_META_LANGUAGE`
table Phase 4 already defined, falling back to the locale unchanged for anything outside
the three Meta languages this investigation confirmed — so any other locale an admin had
already manually mapped (which was only ever coincidentally correct) is untouched.

### Deliberately NOT built — Phase 4's own stated boundary, honored

No new submission/creation logic — this phase only ever reads Meta's current state and
mirrors it. `rejection_reason` (added in Phase 4) stays unpopulated: checked directly
against Kapso's own documented schema for both the list and get-by-id template endpoints —
neither exposes a rejection-reason field as of this investigation, so there is genuinely
nothing to read; the column is kept for if/when Kapso's proxy ever surfaces it.

### Verification

10 new tests (`test_template_activation.py`): the core activate-on-approval case (checked
against the real gateway-facing field, not an internal detail), the explicit revoke-
deactivates-automatically direction, multiple templates for one clinic, per-clinic failure
isolation (two genuinely separate clinics), the defensive unsupported-language skip, the
`LOCALE_TO_META_LANGUAGE`/`META_LANGUAGE_TO_LOCALE` inverse-mapping check, and three
dedicated regression tests for the `map_template` locale/language bug (English fixed,
Spanish unaffected, through both the service method and the real HTTP endpoint). Full
regression: `whatsapp_kapso` + `notifications` module suites + `test_integration_health.py`
+ both structural guards + alembic model parity + scheduled jobs + `test_notifications_
gateway.py` — 377 passed, 2 deselected, 0 failed. Lint/format clean. No schema migration
needed — this phase only reads/writes existing columns.

**Phase 5 status**: Implementation — COMPLETE. Automated verification — PASSED. Live
reconciliation against a real Meta-approved template — NOT ATTEMPTED (every test mocks the
Kapso client entirely).

## Monitoring (Phase 6 — "fully managed WhatsApp" mandate, 2026-12-09)

### The gap, flagged but not built during Phases 1/2

`process_staged_platform_events` (and the matching inbound-event poller) correctly stop
retrying a row once `attempts >= max_attempts` — that row is permanently dead-lettered, by
design. But until now nothing surfaced that fact anywhere: a clinic's `phone_number.created`
webhook could dead-letter permanently and the clinic would sit silently stuck at
`connection_status='pending'` with zero visible signal for up to 30 days, until
`reconcile_pending_onboarding`'s setup-link-expiry sweep happened to notice via a completely
different path (`list_phone_numbers`). This phase closes that one visibility gap — detection
only, no new retry/recovery logic (the existing pollers and Phase 3's reconciliation already
own recovery) and no alerting/escalation (that needs platform RBAC to know who to notify —
the dedicated `whatsapp-platform-admin` worktree's exclusive territory, not touched here).

### What was built

- `KapsoService.count_dead_lettered_events(db, clinic_id)` — counts
  `WhatsappKapsoInboundEvent`/`WhatsappKapsoPlatformEvent` rows for this clinic where
  `status == 'failed' and attempts >= max_attempts`. Tenant-scoped; read-only.
- `readiness.py` gained a twelfth dimension, `event_processing_health` — `VERIFIED` when
  nothing is dead-lettered, `BLOCKED` (with the exact counts in its `detail`) otherwise.
  Deliberately **not** added to `_rollup`'s blockers list: one dead-lettered inbound message
  among a healthy stream doesn't mean the integration is down, and a dead-lettered
  `phone_number.created` event only matters for a clinic that isn't already connected — the
  `connection`/`webhook_registration` dimensions already independently reflect that case. This
  is visibility, not a new operational gate.
- `integration_health.py` merges the same counts into the existing, already free-form
  `IntegrationHealthStatus.counts` dict (documented as "the channel's own vocabulary" —
  no second contract introduced) — only when non-zero, so a clinic with nothing dead-lettered
  (the overwhelming majority) keeps the exact pre-Phase-6 `counts or None` collapse behaviour.
  An otherwise-`operational` clinic with a dead-lettered event now reports `state="degraded"`
  instead of silently `"ok"`.
- `/whatsapp_kapso/readiness`'s response schema gained the matching `event_processing_health`
  field.

### Verification

10 new tests (`test_monitoring_phase6.py`): dead-letter counting excludes still-retryable rows
(`attempts < max_attempts`) and succeeded rows; tenant isolation; the new dimension reports
`VERIFIED`/`BLOCKED` correctly and never gates `operational` by itself (constructed an
otherwise-fully-healthy clinic with a dead-lettered event and asserted `operational is True`);
`integration_health` omits the new keys when zero (regression guard against the
`counts or None` collapse breaking) and degrades an otherwise-`ok` clinic when they're
non-zero; the `/readiness` endpoint exposes the new field end-to-end. Full regression:
`whatsapp_kapso` + `notifications` module suites + `test_integration_health.py` + both
scheduled-jobs suites + alembic model parity — 353 passed, 2 deselected, 0 failed. Lint/format
clean on every file this phase touched. No schema migration needed — purely computed from
existing columns.

**Phase 6 status**: Implementation — COMPLETE. Automated verification — PASSED. Live
confirmation that a real dead-lettered row renders correctly on a live dashboard — NOT
ATTEMPTED (no live Kapso webhook traffic was generated this session).

## Doctor-facing connection experience (Phase 7 — "fully managed WhatsApp" mandate, 2026-12-10)

### Audit first

Read every existing piece this phase had to build on top of rather than duplicate: the old
`KapsoSettingsPage.vue` (raw API key/webhook secret/phone-number-ID fields, a manual
notification-type → template-name mapper, a raw test-send form — exactly what this phase
removes); `readiness.get_readiness` (Phase 2, reused as the *only* source of truth, never
re-derived); the onboarding/setup-link lifecycle (Phase 3); the template registry (Phase 4,
confirmed: template selection/language/provisioning stay fully automatic, no UI needed);
activation (Phase 5); dead-letter visibility (Phase 6, `event_processing_health`); and — the
key discovery that reshaped section F's scope — the notifications module's own
`/settings/communications/notifications` page already owns per-type channel/auto-send
preferences and already links *to* this page when WhatsApp isn't connected
(`notifications.channels.whatsappConnect`). This page links back rather than duplicating that
table.

### What was built

- **A new clinic-safe contract.** `GET /whatsapp_kapso/connection` returns exactly
  `status` (a 9-value `DoctorFacingStatus` enum), `business_name`, `display_phone_number`,
  `connection_type`, `can_reconnect`/`can_disconnect`, `central_onboarding_available`, and a
  `quota` object — never a raw `phone_number_id`/`business_account_id`/credential.
  `readiness.derive_doctor_facing_status(readiness, settings)` is a pure function mapping the
  existing `WhatsappReadiness` + `WhatsappKapsoSettings` down to that enum — it reuses Phase
  2/3/6 evidence, never recomputes it. `POST /onboard/disconnect` now returns this same
  contract instead of the raw-identifier-carrying `KapsoSettingsResponse` it used to.
- **The status vocabulary is deliberately asymmetric about blame.** Every internal/provider
  problem this derivation can see — payment eligibility, no approved template yet, transport
  failures, a dead-lettered platform event, an account-level Kapso/Meta restriction — maps to
  `limited` or `temporarily_unavailable`, never to an instruction aimed at the clinic.
  `action_required` is reserved for the one case that genuinely needs the clinic to act: a
  hosted authorization session that expired before they finished it. Verified by a dedicated
  test parametrized over every internal blocker (`test_connected_with_an_internal_blocker_is_
  limited_never_action_required`).
- **A completely rewritten `KapsoSettingsPage.vue`.** No raw inputs at all — a status card,
  a "Connect WhatsApp" flow that asks once (coexistence vs. a new dedicated number, the two
  Kapso's setup-link API actually supports), a disconnect confirmation (`UModal`, never a
  native `confirm()`), a notification-preferences card linking to the existing settings page,
  and a message-allowance card that reads `quota.available` honestly (`unavailable` text, not
  a fabricated number, until the quota worktree registers a real provider).
- **"Request assisted setup."** `POST /assisted-onboarding-request` +
  `KapsoService.request_assisted_onboarding` durably record (new
  `assisted_onboarding_requested_at` column) that a clinic wants to move an existing
  WhatsApp API-provider number — nothing is automated; per `docs/checklists/whatsapp-
  existing-number-assisted-onboarding.md`, that remains a human, explicitly-authorized
  process.
- **`verified_business_name`.** Confirmed via Kapso's own documented phone-number-listing
  schema (2026-12-10 investigation) that a real `verified_name` field exists — captured
  best-effort (never blocks onboarding on failure) in `_on_phone_number_created` and the
  dropped-webhook reconciliation path, so the doctor-facing card can show a real business
  name instead of inventing one.
- **A real, independently-discovered bug fixed as a byproduct.** The dropped-webhook recovery
  path (`_reconcile_completed_without_webhook`) read `number.get("name")` into
  `display_phone_number` — per Kapso's documented schema, `name` is the number's own internal
  *label*, not the phone number; `display_phone_number` is the correct field. Any clinic
  recovered through that specific path would have had the wrong (or empty) displayed number.
  Fixed, with a regression test asserting a deliberately different `name` vs.
  `display_phone_number` value in the fixture.

### Deliberately not built — worktree boundaries honored

No platform-admin role, permission, or dashboard. The old `/settings`/`/readiness` raw
endpoints are untouched (still admin/diagnostic-reachable exactly as before) — Phase 7 adds a
*new*, narrower contract alongside them rather than restricting the old ones, since actually
restricting them to a "platform administrator" tier requires the real RBAC the dedicated
whatsapp-platform-admin worktree owns. The self-managed (bring-your-own-Kapso-account)
credential form is removed from this clinic-facing page — its raw fields are exactly what
section H requires hidden — but the backend capability, model columns, and `PUT /settings`
endpoint are untouched; no self-managed clinic's stored connection is affected, only the UI
path to edit it, which has no replacement surface in this phase (flagged as an explicit gap
below, not silently dropped). The organization-quota numeric fields
(`allowance`/`used`/`remaining`/`reset_at`) stay `None` — no fabrication — until
`organization_quota_provider_registry` has a real registered provider (Phase 8).

### Verification

Backend: 19 new tests (`test_phase7_doctor_facing.py`) — the full `DoctorFacingStatus`
decision table (including the two tests enforcing section J's never-blame-the-clinic rule),
`/connection`'s raw-identifier leak check (asserts the secret-marker strings never appear in
the response text), `/onboard/disconnect`'s new contract, and the assisted-onboarding
request's tenant isolation. Full backend regression (`whatsapp_kapso` + `notifications` +
`test_integration_health.py` + both scheduled-jobs suites + alembic model parity): 372
passed, 0 failed.

Frontend: new `useKapsoConnection.ts` composable (clinic-safe contract only — the old
`useKapso.ts` is untouched for whatever, if anything, still needs it) with 5 new tests
(`useKapsoConnection.test.ts`) including an explicit assertion that the fetched connection
object never carries `phone_number_id`/`business_account_id`/`api_key`. Full frontend
regression (lint, typecheck, `vitest run`, production `nuxt build`): lint and typecheck
clean; `vitest run` 624 passed, 2 failed — both pre-existing and unrelated to this phase
(`clinicalNotes.title`/`schedules.overrides.title`/`orthodontics.title` i18n keys; a
billing/budget native-date-input guard) — confirmed by name against files this phase never
touched. Production build completed with zero errors/warnings. Fixed, as a direct
consequence of the rewrite, two static-allowlist regressions this phase's removal of the old
raw-input UI correctly triggered: `uinput-width-convention.test.ts` and
`dropdown-width-convention.test.ts` had 8 stale entries for form fields that no longer exist;
`locale-parity.test.ts`'s module-partial-keys allowlist and the 9 non-EN/FR/AR module locale
files (`es`/`pt`/`ta`/`te`/`hi`/`de`/`pl`/`it`/`hu`) still carried the old technical key tree
after it was removed from `en.json`/`fr.json`/`ar.json`, which the locale-parity orphan check
correctly flagged — removed from all of them rather than re-added to `en.json`. One
unrelated stray `whatsapp_kapso` key fragment in the *host* app's `pt-BR.json` overlay (3
leftover keys) was also cleaned up for the same reason.

**Not attempted**: a live, rendered screenshot of the actual interface — this sandbox has no
headless browser available (the same, already-documented constraint as this repo's own
Playwright E2E specs). Verified instead via the full automated chain above plus direct
reading of the final template/i18n output.

**Phase 7 status**: Implementation — COMPLETE, UNCOMMITTED (awaiting explicit authorization
to commit, per standing instruction). Automated verification — PASSED. Live-browser visual
verification — NOT ATTEMPTED (no headless browser in this environment). Live Meta/Kapso
onboarding through the new UI — NOT ATTEMPTED (no live send/submission without separate
authorization).

## Shared Dentisflow-owned WhatsApp sender (GitHub #389, approved 2026-12-23)

### Provider confirmation, stated precisely (never overclaim this)

Kapso confirmed in writing that its own Terms of Service permit this
architecture — one Dentisflow-owned number serving multiple independent,
separately-disclosed clinics. **Meta's own specific policy position on this
remains unconfirmed.** The product owner accepted that enforcement risk (a
Meta-side account action against the shared number) knowingly, not as
something this code resolves. Every doc comment, error message, and UI string
touching this feature must preserve that distinction — Kapso's Terms
permission is not Meta approval.

### Status: fully implemented, dormant by design

Three independent gates must all agree before a shared-sender send is even
attempted:
1. `settings.WHATSAPP_KAPSO_SHARED_SENDER_ENABLED` (config flag, default
   `False` — the same "mechanism built, flag off" shape as
   `WHATSAPP_KAPSO_AUTO_PROVISION_TEMPLATES`).
2. `WhatsappKapsoPlatformNumber.is_enabled` (DB flag, default `False` —
   doubles as the emergency kill switch once flipped back off).
3. The clinic's own `WhatsappSharedSenderParticipation` row:
   `contractually_authorized` AND `is_active` both `True`.

No platform number row is inserted by the migration. In every environment
until a platform owner deliberately registers a number and flips every gate,
`KapsoAdapter.supports()`/`.send()` behave identically to before this work —
proven by the full existing dedicated-number test suite passing unmodified
(565 passed across `whatsapp_kapso` + `notifications`, 0 failed).

### What was built

- **`WhatsappKapsoPlatformNumber`** (new table, no `clinic_id`) — a
  Dentisflow-owned number belonging to no clinic. `purpose` (`"qa"` |
  `"production_shared"`) keeps the pre-existing QA/live-verification number
  explicitly distinguishable from a future real shared number — never
  inferred, never silently repurposed. Registered via a new platform-admin
  endpoint (`POST /platform/shared-sender/numbers`) that records a number's
  already-known connection details — it never calls Kapso's own provisioning
  API (no `create_setup_link`/customer-creation), per the standing
  instruction not to purchase capacity or provision a new live number this
  phase.
- **`WhatsappSharedSenderParticipation`** (new table) — one clinic's
  contractual authorization + active/inactive toggle + migration tracking.
  Independent of `WhatsappKapsoSettings` (the dedicated/self-managed model) —
  a dedicated settings row always wins when one exists, mirroring how
  `credential_mode` already prefers self-managed over centrally-managed.
- **Patient opt-in — `notifications.NotificationPreference
  .whatsapp_shared_sender_opt_in`** (new column on the *existing* preference
  table, not a new one). Deliberately **opt-in** (default `False`), unlike
  the existing opt-**out** `whatsapp_enabled` (default `True`) — a number
  shared across clinics is materially more privacy-sensitive than a clinic's
  own dedicated number. `KapsoAdapter._send_shared` checks this as a hard,
  independent gate — clinic-level authorization never implies any one
  patient has opted in.
- **Disclosure** — every session-kind (free-form, 24h-window) shared-sender
  message is wrapped in `shared_sender.DISCLOSURE_TEMPLATE` ("Dentisflow, on
  behalf of `<clinic>`: `<body>`"). **Template (HSM) sends, corrected
  2026-12-23 (GitHub #389 reconciliation):** an earlier pass unconditionally
  refused every template-kind shared-sender send on the theory that Meta's
  template-fidelity rule blocked disclosure. That reasoning was imprecise.
  Meta never re-reviews a NAMED parameter's runtime VALUE, only the approved
  body text/placeholder structure — this is exactly how `patient_name`
  already works for every dedicated-number send today, substituted per
  message with no re-approval. Every registry template already declares
  `clinic_name` as a NAMED parameter, so disclosure is satisfiable with the
  EXISTING registry content by formatting that parameter's value
  (`"Dentisflow, on behalf of <clinic>"`) at send time — no new template body
  needs authoring. The real, narrower prerequisite: a template must be
  approved against the SENDING number's own WABA before Meta will deliver
  it, and the shared platform number's WABA is necessarily different from
  any clinic's, so none of the per-clinic approved templates exist on it
  regardless of parameter content. `WhatsappSharedSenderTemplate` (new
  table, platform-number-scoped, mirrors `WhatsappKapsoTemplate`) plus
  `SharedSenderTemplateAdmin.provision_templates`/`sync_templates` (reusing
  `KapsoService._resolve_or_create_on_waba`, the pure Meta-interaction core
  extracted from `_provision_one` for exactly this reuse, with zero
  behavior change to the dedicated path — proven by the existing 35-test
  `test_template_provisioning.py`/`test_template_activation.py` suite
  passing unmodified) let that real prerequisite actually be satisfied once
  a platform number exists. `KapsoAdapter._send_shared` now sends a
  template-kind message whenever `SharedSenderTemplateAdmin
  .get_active_template` finds an approved row for that notification type/
  locale, and refuses with the accurate reason (no approved template on
  this WABA yet) otherwise — never the earlier, inaccurate "disclosure not
  possible" message. Two new platform-admin endpoints (`POST .../numbers/
  {id}/templates/provision`, gated by the existing
  `WHATSAPP_KAPSO_AUTO_PROVISION_TEMPLATES` flag — reused, not duplicated —
  since this is a real Meta submission; `POST .../numbers/{id}/templates/
  sync`) drive this. **Still not live**: no template has actually been
  submitted anywhere in this work — every test mocks `client.list_templates`/
  `create_message_template` — and no real platform number exists to submit
  against regardless.
- **Reply attribution + quarantine** — `WhatsappSharedSenderInboundEvent`
  (new table, nullable `resolved_clinic_id`, unlike the per-clinic inbound
  table whose `clinic_id` is known immediately). The `/webhook` route falls
  through to `shared_sender.resolve_platform_number_by_phone_number_id` only
  when no `WhatsappKapsoSettings` row matches — a dedicated-number clinic's
  resolution is completely unaffected, checked first and exclusively.
  Attribution matches Meta's `context.id` (present only via Kapso's
  `kind: "meta"` raw-forwarding webhook — the currently-configured
  `kind: "kapso"` webhook strips it, unchanged by this work) against
  `CommunicationMessage.provider_message_id`. **No match, or no `context.id`
  at all, is always quarantined — never guessed.** A secure, signed action
  link (`shared_sender.generate_action_link_token`/`decode_action_link_token`,
  same JWT convention as `budget.public_router`'s established pattern, its
  own `WHATSAPP_KAPSO_SHARED_ACTION_SECRET_KEY`) is the other supported
  attribution path — its own payload names the clinic/patient directly, so
  tapping it needs no webhook correlation. The primitive (generate/decode +
  a public resolve endpoint, `GET /shared/action/{token}`) is built; wiring
  it to a specific business action (e.g. confirm/cancel an appointment) is
  not — see Known gaps below.
- **Migration mechanism** — `SharedSenderParticipationAdmin
  .migrate_to_dedicated` deactivates shared routing for a clinic (history
  preserved, not deleted) so `KapsoAdapter` falls through to a dedicated
  number the clinic connects via the existing, unchanged `onboard_clinic`/
  `POST /onboard` flow.
- **Limits, quality, emergency disable** —
  `WhatsappKapsoPlatformNumber.daily_message_limit`/`daily_message_count`/
  `daily_count_date` (a simple calendar-day counter, same reset-at-day-
  boundary convention as notifications' own `sms_daily_limit`) and
  `quality_rating`/`quality_checked_at` (best-effort cache, never
  fabricated). `is_enabled` is the same column for both initial activation
  and the emergency kill switch — flipping it off takes effect on the very
  next send attempt (read fresh, no caching).
- **Tenant isolation** — proven directly, not just asserted: a dedicated
  regression test constructs two clinics sharing one platform number with
  colliding patient phone numbers and confirms a reply's `context.id`
  attributes to the correct clinic only (`test_attribution_never_crosses_
  clinics_sharing_one_platform_number`).

### New public API

| Method | Path | Auth |
|---|---|---|
| POST | `/platform/shared-sender/numbers` | `platform.whatsapp_shared_sender.write` |
| GET | `/platform/shared-sender/numbers/{purpose}` | `platform.whatsapp_shared_sender.read` |
| PUT | `/platform/shared-sender/numbers/{number_id}/enabled` | `platform.whatsapp_shared_sender.write` |
| POST | `/platform/shared-sender/numbers/{number_id}/templates/provision` | `platform.whatsapp_shared_sender.write` (also gated by `WHATSAPP_KAPSO_AUTO_PROVISION_TEMPLATES`) |
| POST | `/platform/shared-sender/numbers/{number_id}/templates/sync` | `platform.whatsapp_shared_sender.write` |
| POST | `/platform/shared-sender/clinics/{clinic_id}/authorize` | `platform.whatsapp_shared_sender.write` |
| PUT | `/platform/shared-sender/clinics/{clinic_id}/active` | `platform.whatsapp_shared_sender.write` |
| GET | `/shared-sender/participation` | `whatsapp_kapso.settings.read` |
| POST | `/shared-sender/migrate-to-dedicated` | `whatsapp_kapso.settings.write` |
| GET | `/shared/action/{token}` | **PUBLIC** — signed token, no clinic/staff auth |

### Known gaps, not silently closed

- **No frontend at all** — no platform-admin UI for registering/enabling a
  number or authorizing clinic participation, and no clinic-facing UI for
  viewing shared-sender participation status or requesting migration. Every
  endpoint above is backend-only, reachable via direct API call. This mirrors
  the already-documented gap for the WhatsApp platform-admin quota frontend
  (same "backend shipped, frontend not" shape as Stage 3/4's own quota work).
- **Secure action links are a primitive, not a wired business action.** The
  JWT generate/decode + public resolve endpoint exist; no caller generates a
  real link for a real appointment/budget action yet, and no handler
  consumes the resolved `{clinic_id, patient_id, action, resource_id}` to
  actually perform anything. Building the first real consumer (e.g.
  "confirm appointment via WhatsApp link") is calendar/agenda-module scope,
  not touched here.
- **No live Kapso webhook `kind: "meta"` switch was made** — this is a
  Kapso-side dashboard/API config change for a *real* platform number, which
  does not exist yet (no capacity purchased, per standing instruction).
  `_extract_context_id` is written against Meta's documented raw payload
  shape but has never been exercised against a real `kind: "meta"` delivery.
- **Sender-quality monitoring has no live data source wired in** —
  `SharedSenderLimitGuard.record_quality` exists and is tested, but nothing
  calls it on a schedule yet (would need a live Kapso health-check call
  against a real number, which doesn't exist).
- **No real platform number exists and no template has actually been
  submitted anywhere** — the template-provisioning mechanism (above) is
  code-complete and tested with mocks, but is only usable once a platform
  owner registers a real platform number (which requires purchasing
  additional Kapso capacity — not done) and explicitly authorizes a real
  submission. Proactive business notifications (appointment confirmation/
  reminder/cancellation/reschedule, payment reminders, and the other
  patient-facing types) are therefore architecturally supported by the
  shared sender now, but not actually usable until that two-step real-world
  prerequisite is satisfied — tracked as its own follow-up, not silently
  implied to be ready.
- **E2E (Playwright) coverage is backend-API-level only** — no frontend
  exists to drive, so there is no browser-level E2E for any shared-sender
  scenario. All 39 new tests are backend pytest (`tests/modules/
  whatsapp_kapso/test_shared_sender.py`): platform-number admin
  (register/duplicate-guard/enable-disable), participation
  (authorize/activate/migrate/cross-clinic-isolation), template
  provisioning/sync/activation against the platform number's own WABA
  (create/adopt/conflict/cached-fast-path outcomes, reusing the refactored
  shared core), the adapter's full decision tree (dedicated-always-wins,
  patient opt-in, global flag, disabled number, unauthorized clinic,
  disclosure content on both session and template sends, accurate refusal
  when no template is approved yet, daily limit + reset), webhook
  resolution/signature/staging, and attribution/quarantine (matched,
  missing `context.id`, unmatched `context.id`, cross-clinic
  non-collision).
- **No live Kapso capacity was purchased and no real patient messaging was
  activated** — every provider call in every test is mocked
  (`kapso_client.send_message`/`list_templates`/`create_message_template`
  monkeypatched); nothing here talks to a real Kapso account.

### Verification

Full regression after the GitHub #389 reconciliation pass (template
provisioning generalized to the platform number's own WABA): `whatsapp_kapso`
+ `notifications` module suites — 572 passed, 1 deselected, 0 failed (zero
regressions on the dedicated-number path; the existing 35-test
`test_template_provisioning.py`/`test_template_activation.py` suite in
particular passed unmodified both before and after the `_resolve_or_create_
on_waba` extraction, proving the refactor changed no clinic-path behavior).
Structural guards re-run: `test_alembic_model_parity.py`,
`test_manifest_validator.py`, `test_core_permission_catalog_consumption.py`
(confirms the two new `platform.whatsapp_shared_sender.*` permissions are
genuinely consumed by real `require_platform_permission(...)` call sites, not
orphaned catalog entries), `test_route_permissions.py`,
`test_jwt_algorithm_pinning.py` — all passed. `alembic_roundtrip`-marked
tests (excluded from the default run, must drive real `alembic upgrade
heads`): migrations `wak_0012`/`wak_0013` up/down round-trip cleanly, the
module's own `test_uninstall_roundtrip.py` passes (branch-scoped downgrade
drops exactly the 4 new tables and nothing else), `test_cli_db_check_drift.py`
and `test_alembic_model_parity.py` confirm the live schema matches the ORM
models exactly.

**Two real defects found and fixed during this same verification pass, not
silently worked around:**
1. `test_uninstall_roundtrip.py` keeps its own hand-copied `KAPSO_TABLES`
   set — this module's own `__init__.py` already warned "kept in sync ...
   by hand, since nothing currently does [import it]." Updating
   `__init__.py`'s set (correctly) and forgetting the test's separate copy
   produced a false-positive "downgrade leaked into other modules" failure.
   Fixed at the root, not just the symptom: the test now imports
   `KAPSO_TABLES` from `app.modules.whatsapp_kapso` directly — the same
   architectural fix this file's own docstring already documents applying
   to a hardcoded-downgrade-step-count bug of the identical shape.
2. The three new tables' `created_at`/`updated_at` columns were declared in
   the migration with a `server_default` but no `nullable=False`, while the
   ORM `TimestampMixin` types them `Mapped[datetime]` (NOT NULL). Caught by
   `test_cli_db_check_drift.py` reporting a real `modify_nullable` schema
   disagreement right after a full upgrade — not a false alarm. Fixed by
   adding `nullable=False` to match every other migration's own convention
   in this module (confirmed against `wak_0001`'s own `create_table` calls
   before fixing, not guessed).

## Related ADRs

- `docs/adr/0016-channel-adapter-architecture.md`
- `docs/adr/0017-inbound-conversation.md`

## CHANGELOG

See `./CHANGELOG.md`.
