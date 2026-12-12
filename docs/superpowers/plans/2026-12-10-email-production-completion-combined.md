# Email Architecture Completion — Combined Plan

One file covering everything needed to finish the Dentisflow email architecture: the reconciliation audit, the three remaining implementation plans (updated SUB-A, SUB-J, SUB-K — now incorporating the 2026-12-11 security/architecture review's mandatory corrections), the final acceptance checklist, and the documentation catch-up closing task. Review this single file top to bottom; the individual plan files it was assembled from still exist on disk at the paths noted in each part's heading, and execution reads from those (unchanged) — this combined file is for one-pass review only.

**Execution order, forced by dependency, one subsystem at a time, each verified before the next starts:** SUB-A → SUB-J → SUB-K → documentation catch-up.

**Migration numbering, reconciled across all three plans (the original combined draft had a stale/colliding numbering — fixed here):**

| Plan | Migration(s) | Table(s) |
|---|---|---|
| SUB-A | `notif_0015`, `notif_0016`, `notif_0019` | `email_webhook_events`, `email_suppressions`, (retention support) |
| SUB-J | `notif_0017`, `notif_0018` | `organization_email_settings` + `organization_email_quota`, `org_email_quota_reservation` |
| SUB-K | `notif_0020` | `organization_email_domains` (+ deferred FK on `organization_email_settings.active_domain_id`) |

Confirm `notif_0014_channel_direction_index.py` is still the real current head at implementation time before chaining the first of these — if anything else has landed on the notifications branch since this document was written, renumber from the actual head, not from this table blindly.

---

## 0. Reconciliation audit (2026-12-10, unchanged by the 2026-12-11 correction round — this is ground truth about what already exists on `main`, not about this plan's own design)

| Subsystem | Verdict | Evidence |
|---|---|---|
| SUB-A — native Resend provider + webhooks | **NOT STARTED** | zero `"resend"` hits anywhere in `backend/app/core/email/` |
| SUB-B — email verification lifecycle | **VERIFIED COMPLETE** | `POST /verify-email`, `/resend-verification-email` live; 13/13 tests passed |
| SUB-C — defect repairs (header injection, rate limit) | **VERIFIED COMPLETE** | 13/13 tests passed; password-reset confirmed exempt from the rate limit |
| SUB-D — Mailpit integration tests | **VERIFIED COMPLETE** | 2/2 passed — real round-trip SMTP delivery |
| SUB-E — workflow coverage | **VERIFIED COMPLETE** | 24 real `enqueue()` call sites wired |
| SUB-F — branding/templates/white-label | **VERIFIED COMPLETE** | 28/28 tests passed, EN/FR/AR+pt-BR parity |
| SUB-G — frontend (template editor, delivery log) | **VERIFIED COMPLETE** | pages wired, endpoints real |
| SUB-H — direct-send consolidation | **VERIFIED COMPLETE** | verifactu alerts now go through the outbox |
| SUB-I — documentation reconciliation | **GAP FOUND** | feature doc and module CHANGELOG never caught up to shipped work |

**Two genuinely new requirements beyond the original Dec 2 2026 "Email Integration Plan":** an **organization-level configuration hierarchy** (SUB-J) and a **domain-verification lifecycle** (SUB-K) — confirmed absent from every existing plan doc and the current schema.

**2026-12-11 security/architecture review found eleven further corrections needed to SUB-A, eight to SUB-J, and eight to SUB-K before any of the three is safe to execute** — detailed in each Part below and summarized in the standalone correction report delivered alongside this document. None of these corrections change the audit above; they change what SUB-A/J/K themselves must build.

---

## Part 1 — Resend Provider & Production Delivery (SUB-A)

*Lives on disk at `docs/superpowers/plans/2026-12-02-email-resend-provider.md` (updated 2026-12-11).*

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add `ResendProvider` as a third `EmailProvider` implementation, make it the default production email provider, and give the email channel a real, durable, security-hardened delivery/bounce/complaint/suppression feedback loop via a signed, idempotent, timestamp-fresh webhook — without touching the existing console/SMTP/Mailpit path or the per-clinic SMTP override.

**Architecture:** `ResendProvider` is a sibling of `ConsoleProvider`/`SMTPProvider` behind the unchanged `EmailProvider` ABC; `EmailService._initialize` gains one new `elif` branch. A new signed webhook endpoint (Svix-format) calls the *already-existing* `NotificationGateway.record_delivery_status`, extended with an explicit state-transition policy (not a numeric rank) and a durable pending-apply/reconciliation path for events that race ahead of our own `provider_message_id` persistence. Suppression is enforced at the one authoritative send chokepoint (`EmailService`), not only recorded. No parallel queue, no parallel settings system, no parallel webhook endpoint (`domain.*` events route through this same endpoint and are handed off to SUB-K's handler — see Task 3).

**Tech Stack:** FastAPI, SQLAlchemy 2.0 (async), Alembic (per-module branch), Pydantic v2 `SecretStr`, `httpx`, `hmac`/`hashlib` stdlib for signature verification.

**Spec:** Email Integration Plan (coordinator artifact, Dec 2 2026), subsystem SUB-A, as corrected by the product owner's 2026-12-10 and 2026-12-11 review rounds.

> **Reconciliation note, 2026-12-10:** Resend's webhook catalog also includes `email.suppressed`, `suppression.added`, `suppression.removed` — folded into Task 3/Task 2. `domain.*` events share this plan's endpoint but are handled by SUB-K.

> **Reconciliation note, 2026-12-11 (mandatory corrections):** replaced a numeric delivery-status rank with an explicit transition table (Task 4), added durable outbound idempotency and real retry classification wired into the outbox worker (Task 7), added send-path suppression enforcement (Task 6 — the original plan only ever *recorded* suppressions, never *checked* them), completed suppression-event handling and webhook durability (timestamp-freshness, reconciliation sweep for events that race ahead of our own `provider_message_id` write — Task 5), completed production config validation (unknown providers, placeholder credentials), separated least-privileged sending credentials from domain-management credentials and fixed a resulting `health_check` bug (Task 1), **renumbered this plan's migrations from the stale `notif_0010`/`notif_0011` (already taken by unrelated shipped work) to `notif_0015`/`notif_0016`** (plus `notif_0019` for retention support), added webhook data-minimization/retention/access-control (Task 9), and hardened the live-sandbox test guard (Task 10). Six tasks became ten because three corrections are each a genuinely separate unit of work, not a sub-step of an existing task.

### Global Constraints

- No push, no deploy, no release tag, no activating production email delivery as part of implementing this plan.
- Never send to a real patient address. Any live Resend call in a test uses an address from `RESEND_TEST_RECIPIENT_ALLOWLIST` — enforced in code, and re-checked against `settings.ENVIRONMENT` itself (Task 10).
- Never expose `RESEND_API_KEY` / `RESEND_DOMAINS_API_KEY` / `RESEND_WEBHOOK_SECRET` in logs, error responses, or committed files.
- Never log a webhook's raw payload or any recipient email address at `INFO` or louder — persist it in `email_webhook_events` (an internal, non-API-exposed audit table) only (Task 9).
- No commit without separate explicit authorization beyond this plan's approval.
- Do not implement Brevo, SES, or any provider beyond Resend — out of scope, still deferred.
- Every existing provider keeps working unmodified; every existing WhatsApp delivery-status test must still pass byte-for-byte after Task 4's rewrite.
- One webhook endpoint, one suppression table, one `record_delivery_status` function — SUB-K's domain-event handling extends this plan's endpoint, it does not duplicate it.
- `ruff check` / `ruff format --check` clean on every touched file. Type hints required throughout.
- Every new DB column/table is additive — no destructive migration.

### Review Focus

1. **Malformed or partial webhook payload** — logged and acknowledged (200), never crashes or silently drops.
2. **Replayed webhook delivery, including two genuinely concurrent deliveries of the same `svix-id`** — a no-op on every delivery after the first, enforced by a DB-level unique constraint.
3. **Out-of-order delivery, and a webhook arriving before our own `send()` call has persisted `provider_message_id`** — never regresses by arrival order; an early-arriving event is durably retried, never silently dropped.
4. **An ambiguous network failure during send followed by an automatic retry** — must never produce two real deliveries at Resend; the retry reuses a stable idempotency key tied to the outbox row.
5. **A recipient already on the suppression list** — `EmailService.send()` itself refuses to call any provider for that address.

---

#### Task 1: `ResendProvider`, scoped credentials, and complete production-boot validation

**Files:** Create `backend/app/core/email/providers/resend.py`; modify `providers/__init__.py`, `service.py:96-159,510-517,519-526`, `config.py:222-240,376-394`; test `tests/test_resend_provider.py`, extend `tests/test_email_provider_production.py`.

**Interfaces:** `ResendProvider(sending_api_key: str, webhook_secret: str, sending_domain: str, default_from_email: str, default_from_name: str, test_recipient_allowlist: list[str] | None = None, environment: str = "production")` — renamed first parameter (`sending_api_key`, never a domain-management key). `send(message: EmailMessage, idempotency_key: str | None = None) -> EmailResult`. `health_check() -> bool`.

**Credential scoping (mandatory correction):** two settings, not one — `RESEND_API_KEY` (sending-only scope, used by `ResendProvider`) and `RESEND_DOMAINS_API_KEY` (full/domain-management scope, used only by SUB-K's client, falling back to `RESEND_API_KEY` if unset). `health_check()`'s original `GET /domains` design is a bug under this correction (a sending-scoped key may not be authorized to call it) — fix by confirming a sending-scope-compatible endpoint against live docs, or degrading to a no-network-call "configured" check if none exists.

**Complete production-boot validation (mandatory correction):** `EMAIL_PROVIDER` not in `{"console","smtp","resend"}` in production → boot failure, not a silent console fallback. Active credential equal to this project's own documented placeholder string → boot failure ("placeholder credentials").

- [ ] Step 1: Write failing tests (`test_send_success_sets_message_id`, `test_send_429_...retryable`, `test_send_to_non_allowlisted_recipient...rejected_loudly`, `test_send_passes_idempotency_key_header_when_provided`, `test_send_omits_idempotency_key_header_when_not_provided`, `test_health_check_does_not_require_domain_management_scope`; extend production tests with `test_unrecognized_email_provider_refuses_to_boot_in_production`, `test_placeholder_resend_api_key_refuses_to_boot_in_production`, plus the two original boot tests). Add `respx` dev dependency first.
- [ ] Step 2: Run to verify failure.
- [ ] Step 3: Implement `ResendProvider` — `Idempotency-Key` header when provided; allowlist check before any network call off-production; 429/401/403/other classification; `EmailResult.provider_metadata`.
- [ ] Step 4: Run to verify pass.
- [ ] Step 5: Wire into `EmailService`/`config.py`; write both validators; change `EMAIL_SMTP_USER`/`PASSWORD` to `SecretStr`.
- [ ] Step 6: Run both test files, zero regressions.
- [ ] Step 7: Verify Docker/Coolify/CI surfaces (both new credential vars, four compose files + two env examples); **explicitly assign and confirm the CI gap** (production-boot tests actually run in CI).
- [ ] Step 8: Commit (prepared, not executed).

---

#### Task 2: Webhook event store and suppression table (migrations `notif_0015`/`notif_0016`)

**Files:** Create `notif_0015_email_webhook_events.py`, `notif_0016_email_suppressions.py`; modify `models.py`; test `test_email_webhook_models.py`.

**Interfaces:** `EmailWebhookEvent(id, provider, event_id, event_type, received_at, applied: bool=False, pending_reason: str|None, applied_at, raw_payload)` — unique on `(provider, event_id)`; `applied`/`pending_reason` split "recorded" from "successfully applied" (the durability correction). `EmailSuppression(id, clinic_id, provider, email_address [lower-cased], reason, created_at)` — unique on `(provider, email_address)`, written via upsert (not plain insert) since `email.suppressed` and `suppression.added` can both reference the same fact. `normalize_email_address()` helper, used everywhere.

- [ ] Step 1: Write failing tests (unique-constraint, starts-unapplied, upsert-not-duplicate, lower-cased-storage, nullable clinic_id).
- [ ] Step 2: Run to verify failure.
- [ ] Step 3: Add models, write both migrations as `notif_0015`/`notif_0016` chained from the real current head.
- [ ] Step 4: Run to verify pass. Step 5: Alembic round-trip check. Step 6: Commit (prepared).

---

#### Task 3: Signed, idempotent, timestamp-fresh Resend webhook endpoint

**Files:** `public_router.py`, `webhook_verify.py`; test `test_resend_webhook.py`.

**Interfaces:** `verify_resend_signature(secret, svix_id, svix_timestamp, raw_body, svix_signature_header, *, max_age_seconds: int = 300) -> bool` — the freshness correction: reject stale/future timestamps in addition to the HMAC check. Route `POST /api/v1/notifications/public/resend-webhook` handles `email.*` directly and dispatches `domain.*` to an injectable `domain_event_handler` SUB-K registers.

**Durable pending-apply design (mandatory correction):** one transaction — upsert-log into `email_webhook_events` (conflict = replay, 200 no-op); resolve `CommunicationMessage` by `provider_message_id`; found → apply + `applied=True` + 200; not found (early-arrival race) → `applied=False, pending_reason=...`, still 200, still durably saved. Task 5 retries these later.

- [ ] Step 1: Write failing tests (valid/invalid signature, stale/future timestamp, replay, **genuinely concurrent** duplicate delivery, unrecognized type, bounced/complained/suppressed/suppression.added/suppression.removed, early-arrival-saved-unapplied).
- [ ] Step 2: Run to verify failure.
- [ ] Step 3: Implement signature+freshness verification and the route with pending-apply.
- [ ] Step 4: Run to verify pass. Step 5: Rate-limit (mirror whatsapp_kapso's number). Step 6: Full regression run incl. WhatsApp's own webhook. Step 7: Commit (prepared).

---

#### Task 4: Explicit state-transition policy in `record_delivery_status` (replaces numeric rank)

**Files:** `gateway.py:570-628`; test `test_notifications_gateway.py` (extend).

**Interfaces:** signature unchanged. `_ALLOWED_TRANSITIONS: dict[str, frozenset[str]]` — an explicit map, not arithmetic:

```python
_ALLOWED_TRANSITIONS = {
    "queued": frozenset({"sending","sent","delivered","read","failed","bounced","complained"}),
    "sending": frozenset({"sent","delivered","read","failed","bounced","complained"}),
    "sent": frozenset({"delivered","read","failed","bounced","complained"}),
    "delivered": frozenset({"read","bounced","complained"}),
    "read": frozenset({"bounced","complained"}),
    "failed": frozenset(), "bounced": frozenset(), "complained": frozenset(),
}
```

Confirmed to reproduce today's exact observable behavior for the three pre-existing statuses. **Idempotent same-status handling (closes a second defect):** a same-status call is a no-op *before* consulting the table at all — fixes a latent bug where a duplicate `delivered`/`read` webhook today re-stamps `delivered_at`/`read_at` with a fresh timestamp on every call.

- [ ] Step 1: Write failing tests (bounced-terminal, delivered-after-bounced-no-regress, complained-after-delivered-accepted, duplicate-no-republish, duplicate-no-timestamp-shift, **existing WhatsApp sequences re-asserted verbatim unchanged**).
- [ ] Step 2: Run to verify failure. Step 3: Implement same-status short-circuit + transition lookup, replacing the `if/elif` chain. Step 4: Run full file, zero regressions. Step 5: Commit (prepared).

---

#### Task 5: Webhook reconciliation sweep (durable retry for the early-arrival race)

**Files:** `webhook_reconciliation.py`; modify `scheduler.py`; test `test_webhook_reconciliation.py`.

**Interfaces:** `reconcile_pending_webhook_events(db, limit=100, give_up_after_minutes=60) -> dict[str,int]` — retries unapplied rows younger than the window; rows older than it get a terminal `pending_reason` and surface via this project's existing manual-review convention, never a silent permanent stall.

- [ ] Steps 1–5: failing tests (applied-once-exists, still-pending-within-window, gives-up-and-flags, never-reprocesses-already-applied) → implement → pass → commit (prepared).

---

#### Task 6: Suppression enforcement in the authoritative send path

**Files:** `service.py` (`send`); test `test_email_suppression_enforcement.py`.

**Interfaces:** `EmailService.send()` gains a suppression check as its first step, before resolving any provider — the mandatory correction closing "recorded but never checked."

- [ ] Steps 1–5: failing tests (skipped-no-provider-call via monkeypatched-raise, case-insensitive match, non-suppressed proceeds, applies regardless of resolved provider) → implement → regression run → commit (prepared).

---

#### Task 7: Durable outbound idempotency and precise retry classification wired into the outbox worker

**Files:** `providers/base.py`, `gateway.py` (outbox dispatch loop), `channels/email_adapter.py`; test `test_email_idempotent_retry.py`.

**Interfaces:** `EmailProvider.send(message, idempotency_key: str | None = None)` (ABC-wide, optional, backward-compatible). `EmailResult.failure_classification: Literal["permanent","transient","rate_limited","ambiguous"] | None`. Outbox passes `idempotency_key=str(message.id)` — stable across every retry of the same row. Classification drives the retry loop: `permanent` → no further retries; `rate_limited` → honor `Retry-After`; `transient` → existing backoff; `ambiguous` → idempotent retry only, never a fresh send. **Idempotency-window limit (mandatory correction):** confirm Resend's documented idempotency retention window against this project's own outbox retry ceiling — state the comparison explicitly in this task's completion note, don't silently assume they're compatible.

- [ ] Steps 1–5: failing tests (same-row-reuses-key, permanent-stops-retrying, rate-limited-waits-retry-after, ambiguous-timeout-then-success-is-exactly-one-sent) → implement → regression run → commit (prepared).

---

#### Task 8: Local usage accounting, distinguished from provider-reported quota

Unchanged from the original design (renumbered from Task 5 to Task 8) — `get_local_email_usage`, `EmailUsageSummary` with `local_counts`/`provider_reported`, `GET /notifications/email-usage`.

---

#### Task 9: Webhook data minimization, retention, and access control

**Files:** `notif_0019_email_webhook_retention.py`, `webhook_retention.py`, `scheduler.py`; test `test_webhook_data_minimization.py`.

**Interfaces:** `purge_expired_webhook_events(db, retention_days=90) -> int`. Static test asserting no router response schema anywhere under `notifications/` exposes `raw_payload`. Test asserting webhook processing never logs at INFO+ with a recipient address.

- [ ] Steps 1–5: failing tests → implement purge job + confirm no-log/no-expose guarantees → pass → commit (prepared).

---

#### Task 10: Guarded live sandbox verification (hardened)

Same `skipif` convention as the original Task 6, **plus** an explicit `assert settings.ENVIRONMENT != "production"` as the test's own first line of logic — defense-in-depth so an env-var misconfiguration alone can never be sufficient to risk a real send against a production-configured `settings` object.

### Self-Review — Part 1

Spec coverage, step scan, type consistency, Review Focus mapping, and proportion all re-verified against the eleven corrections — see the full self-review in the source plan file. Open items: exact sending-scope health-check endpoint; Resend's idempotency-window duration vs. this project's retry ceiling; the 90-day/60-minute defaults are this plan's own proposals, not sourced from an existing policy.

---

## Part 2 — Organization-Level Email Configuration Hierarchy (SUB-J)

*Lives on disk at `docs/superpowers/plans/2026-12-10-email-organization-config-hierarchy.md` (updated 2026-12-11).*

**Goal:** Insert one new, optional "organization" tier between the global platform default and the per-clinic override, with platform-controlled entitlements kept structurally separate from what an organization can edit about itself.

**Architecture:** **Two** new tables, not one — `OrganizationEmailSettings` (org-editable) and `OrganizationEmailQuota` (platform-controlled), mirroring the already-shipped `WhatsappKapsoSettings`/`WhatsappOrganizationQuota` split. `EmailService.resolve_email_availability` gains one resolution step governed by an explicit matrix.

> **Reconciliation note, 2026-12-11 (mandatory corrections):** the original single-table design let an org's own endpoint write platform-controlled quota fields directly — a genuine **privilege-escalation bug**, fixed by splitting the table (Task 1). Quota reservation is now idempotent per outbox message (Task 6), not a bare increment. Credential encryption is an extensible, retirable keyring (Task 3), not a hardcoded two-version scheme. A complete resolution matrix replaces prose (Task 4). The org sender-identity feature is now domain-gated — no arbitrary `from_email` domain before SUB-K grants a verified one (Task 4) — closing a real spoofing window in the SUB-J→SUB-K sequencing gap. The clinic-side explanation now touches the existing clinic SMTP endpoint (Task 8). Migration renumbered to `notif_0017`/`notif_0018`.

### Global Constraints

- Byte-identical behavior for every org/clinic that never configures this feature.
- No organization-supplied Resend credential, ever — structurally enforced (no such field exists on the schema; Task 7 tests this).
- Platform-controlled entitlements live in a table an org's own RBAC role can never write to.
- One encryption keyring, one resolution function — no second mechanism.
- Strict tenant isolation; `ruff`/typing clean; every migration additive; no commit without separate authorization.

### Review Focus

1. Org admin attempts to set their own quota/unlimited flag via the org-scoped endpoint — structurally impossible, not merely permission-checked.
2. Org disables clinic override while a clinic has an active row — must stop immediately, with a visible explanation.
3. The same outbox message retried — quota must not double-count.
4. Org sets `from_email` to a domain it doesn't own, with no verified domain yet — rejected at the write boundary.
5. An org that never touches this feature — resolves exactly as if neither table existed.

---

#### Task 1: `OrganizationEmailSettings` + `OrganizationEmailQuota` — two tables, migration `notif_0017`

Org-editable table has **no** quota/allowance/usage field at all (the structural fix for Review Focus #1) — `from_name`/`from_email`/`reply_to`/`smtp_*`/`allow_clinic_smtp_override`/`active_domain_id`. Platform-controlled table — `monthly_allowance_override`/`is_unlimited`/`bonus_allowance_this_period`/`custom_domains_enabled`/`max_domains`/`period_start`/`emails_sent_this_period` — editable only via a platform-scoped router (Task 5).

- [ ] Steps 1–5: failing tests (default-state ×2, override-defaults-true, **schema-has-no-quota-field introspection test**) → models + migration `notif_0017` chained from SUB-A's real head → pass + round-trip → commit (prepared).

---

#### Task 2: Mandatory-email quota bypass, made explicit and tested

No production code change expected — the bypass is already true by construction (Task 6's guard only activates with `clinic_id`, and mandatory emails never pass it). This task's job is to **lock the guarantee in** with a regression test against the real auth-module call sites, not a hand-rolled approximation — and to report rather than silently patch if the test fails on first run.

- [ ] Steps 1–4: failing-then-passing test (`test_password_reset_email_bypasses_org_quota_even_when_org_at_limit`, `test_email_verification_send_bypasses_...`) → confirm PASS by construction or stop and report → commit (prepared).

---

#### Task 3: Extensible, retirable versioned credential keyring

`EMAIL_ENCRYPTION_KEYRING: dict[int, SecretStr]` (JSON env var — adding a version is a config edit, not a code change: the "extensible" correction), `EMAIL_ENCRYPTION_KEY_CURRENT_VERSION`, `EMAIL_ENCRYPTION_RETIRED_VERSIONS: list[int]` — decrypting a retired version raises `RetiredKeyError` instead of silently succeeding (the "retirement" correction), forcing a new `reencrypt_email_credentials.py` CLI migration pass before retirement is safe to flip.

- [ ] Steps 1–5: failing tests (legacy decrypts, new ciphertext versioned, third version needs no code change, retired version raises, re-encryption script round-trips) → implement → regression run → commit (prepared).

---

#### Task 4: Complete resolution matrix and domain-gated sender identity in `EmailService`

Full 9-row matrix (clinic absent/active/invalid/disabled × override policy × org absent/SMTP/identity-only × mandatory-email bypass) — every row gets its own test. **Domain-gated sender identity (mandatory correction):** an org's `from_email` must match the platform's own sending domain unless `active_domain_id` references a currently-`verified` `OrganizationEmailDomain` (SUB-K) — enforced at both the write boundary and defensively again at send time.

- [ ] Steps 1–5: one test per matrix row + domain-gate tests + `test_no_org_row_behaves_exactly_as_today` → implement → full regression run → commit (prepared).

---

#### Task 5: Platform-scoped quota/entitlement endpoints and org-scoped settings endpoint (RBAC-separated)

`GET/PUT /api/v1/organizations/email-settings` (org-scoped, settings only, no quota field reachable) vs. `GET/PUT /api/v1/platform/email-quota/{organization_id}` (platform-scoped, mirroring `platform.whatsapp_quota.*`'s existing convention) — confirm whether a shared platform router module already exists before creating a new one.

- [ ] Steps 1–4: failing tests (org read/write own, **cannot write quota via org endpoint**, only platform admin writes quota, cannot read another org's) → implement → commit (prepared).

---

#### Task 6: Idempotent, concurrency-safe organization quota reservation

`OrganizationEmailQuotaReservation(communication_message_id: UUID [PK], organization_id, period_start, created_at)` — PK **is** the outbox message's own id, so a retry's second reservation attempt is a caught `IntegrityError`, not a second increment. Same row-lock shape as `OrganizationWhatsappQuotaGuard`.

- [ ] Steps 1–6: failing tests (unlimited-never-blocked, at-limit-blocks, concurrent-no-overcount, **retry-of-same-message-does-not-double-count**, period-rollover) → implement reservation table + migration `notif_0018` + guard → wire into `send` → regression run → commit (prepared).

---

#### Task 7: Structural no-credential guarantee (regression test only)

Introspects both the model and the Pydantic schemas for any credential-shaped field beyond the already-reviewed SMTP password.

---

#### Task 8: Clinic-side "why isn't my SMTP being used" explanation

`SmtpSettingsResponse` gains `override_disabled_by_organization: bool` + a fixed, translatable reason string — the existing clinic SMTP settings page renders a visible banner instead of showing a form whose values are silently no longer used.

### Self-Review — Part 2

See the full self-review in the source plan file. Open items: whether a shared platform router module already exists (confirm before creating a new one).

---

## Part 3 — Resend Domain Verification Lifecycle (SUB-K)

*Lives on disk at `docs/superpowers/plans/2026-12-10-email-domain-verification.md` (updated 2026-12-11).*

**Goal:** Let an organization register, verify, monitor, and remove its own custom sending domain, structurally guaranteeing positive, continuously-verified sender authorization, globally safe hostname ownership, platform-controlled entitlements, and recoverable creation/deletion against a real external API.

**Architecture:** `OrganizationEmailDomain` (globally unique on hostname) wraps a thin Resend Domains API client using the domain-management-scoped credential. Domain lifecycle events route through SUB-A's one shared webhook endpoint via its injectable handler — no second endpoint.

**Resend API shapes confirmed live, 2026-12-10 — re-confirm at implementation time:** create/get/verify domain shapes, DNS record shape `{record, name, type, ttl, status, value, priority}`, status values `not_started`/`pending`/`verified`/`failed` (`temporary_failure` unconfirmed), webhook catalog includes `domain.created`/`updated`/`deleted`.

> **Reconciliation note, 2026-12-11 (mandatory corrections):** the original design let two organizations each hold a row for the same hostname (per-org unique constraint) — fixed to **global** uniqueness (Task 1). Monitoring only polled non-verified domains and never consumed `domain.*` webhooks — fixed with continuous monitoring of verified domains too, plus real webhook consumption (Task 5). Create/delete had no recovery story for a crash between the external call and the local write — fixed with a pending-state + reconciliation design (Task 3). Custom-domain capability and the platform's total-domain ceiling had no enforcement — fixed via `OrganizationEmailQuota`'s new entitlement fields plus a new platform-wide `PlatformSetting` cap (Task 6). Migration renumbered to `notif_0020`.

### Global Constraints

- Depends on SUB-A Task 1 and SUB-J Task 1 landing first.
- Never send from a domain whose current, freshly-read local status is not `verified` — default-deny, never default-allow.
- Tenant isolation: mismatched lookup → 404, never 403.
- Hostname ownership globally unique at the database level.
- Platform's real Resend plan limit and each org's entitlement enforced locally, before any Resend call.
- No subscription changes, no cost incurred outside Task 9's guarded test.
- One webhook endpoint (SUB-A's), no duplicate mechanism.

### Review Focus

1. A verified domain stops being verified between polls — caught by webhook, and send-time check independently distrusts staleness.
2. Two orgs register the same hostname — rejected by a DB constraint, no information disclosure.
3. A crash between a Resend API call and the local write — detectable and recoverable, never silently orphaned.
4. An org without entitlement, over its cap, or pushing the platform over its ceiling — rejected locally, never passed through to fail at Resend.
5. Org A requests org B's domain by ID — 404 on every operation independently.

---

#### Task 1: `OrganizationEmailDomain` with globally unique hostname, and the `active_domain_id` FK

**Unique constraint on `hostname` alone**, not `(organization_id, hostname)` — the mandatory correction. `status` gains two local-only transient values, `creating`/`deleting`, for Task 3's reconciliation design.

---

#### Task 2: Resend Domains API client (domain-management-scoped credential)

Uses `RESEND_DOMAINS_API_KEY`, falling back to `RESEND_API_KEY`. Test explicitly asserts the domains key (not the sending key) is what's sent when both are configured differently.

---

#### Task 3: Recoverable, idempotent domain creation and deletion (pending-state + reconciliation)

Create: write local row first (`status="creating"`, no `resend_domain_id` yet) → call Resend → update with real ID/status, or mark `failed`. Delete: mark `"deleting"` → call Resend → remove row, or leave for retry. `reconcile_stuck_domain_operations()` — for stuck `"creating"` rows, cross-references `ResendDomainsClient.list()` by name to adopt an orphaned Resend-side domain our own write never recorded; for stuck `"deleting"` rows, retries the delete; gives up to manual review past a window.

---

#### Task 4: Org-scoped domain management endpoints with entitlement enforcement

Checks, **before any Resend call**: org's `custom_domains_enabled` entitlement → 403; org's `max_domains` → 409; platform's total-domain cap (`PlatformSetting["email.max_total_domains"]`) → 409. Hostname conflict returns a generic 409 that never names the other organization.

---

#### Task 5: Continuous monitoring — periodic reconciliation of ALL domains plus `domain.*` webhook consumption

**Two-pass refresh** (the mandatory correction): non-verified domains every cycle (original design), **verified domains too, on a longer interval** (e.g. 24h) — closing the "silently un-verifies between polls" gap. Plus `handle_domain_webhook_event()` registered as SUB-A's `domain_event_handler`, updating status immediately on `domain.created`/`updated`/`deleted`, clearing a dangling `active_domain_id` on delete.

---

#### Task 6: Platform-wide domain cap (`PlatformSetting`)

Reuses the existing key-value table directly — key `"email.max_total_domains"`, platform-admin-editable only.

---

#### Task 7: Positive, continuously-fresh sender authorization in `EmailService`

Requires **both** `status == "verified"` **and** `last_checked_at` within a documented staleness ceiling (e.g. 48h) — a `verified` label with no recent confirmation is treated as unverified for send-time purposes. Explicit positive authorization: absence of fresh proof is itself sufficient reason to deny.

---

#### Task 8: Frontend — domain management page

Status badges including `creating`/`deleting`/**stuck**; set-active disabled for anything not currently verified-and-fresh; a visible entitlement message (not a hidden button) when `custom_domains_enabled` is false.

---

#### Task 9: Guarded live-sandbox domain verification — scope explicitly bounded

**Scope correction (mandatory):** this test can only exercise Resend's API lifecycle (create/read/delete) — it cannot prove a domain reaches `verified` end-to-end (that needs real DNS at a real registrar). Stated directly in the test's own docstring; the full DNS lifecycle is explicitly deferred to the product owner's not-yet-written Phase 11 live-verification plan.

### Self-Review — Part 3

See the full self-review in the source plan file. Open items: exact domain status enum; platform cap's real default value (match Resend's actual plan limit, don't invent one); the 24h/48h/30-minute constants are this plan's proposals.

---

## Final Acceptance Checklist (new — assigned per execution requirement #4)

The email architecture program is not "complete" until every row below is true. Distinguish these five states explicitly when reporting status, per the product owner's own mandate (Phase 12): **Implemented** (code exists, wired) / **Automatically tested** (a test proves it, has been run, passes) / **Locally live-tested** (exercised against real Mailpit or a real-but-sandboxed Resend call) / **Production live-tested** (exercised against the real production Resend account — requires explicit authorization, not covered by this plan) / **Blocked** (an external dependency, decision, or credential this plan cannot supply on its own).

| Requirement | State required before program closure |
|---|---|
| SUB-A Tasks 1–9 (not Task 10) | Automatically tested, zero regressions, on the real notifications test suite |
| SUB-A Task 10 (live sandbox) | Written, explicitly NOT run — running it is a human, post-authorization action (Blocked by design, not a defect) |
| SUB-J Tasks 1–8 | Automatically tested, zero regressions |
| SUB-K Tasks 1–8 (not Task 9) | Automatically tested, zero regressions |
| SUB-K Task 9 (live sandbox) | Written, explicitly NOT run — same as SUB-A Task 10 |
| CI | SUB-A Task 1 Step 7's production-config tests confirmed actually running in the real CI workflow, not merely present as files |
| Documentation | Part 4 below complete — feature doc and module CHANGELOG reflect the real, final state |
| Full DNS lifecycle | Explicitly **Blocked** — requires a human-run Phase 11 live-verification plan (not yet written) against a real registrar; this program's automated scope cannot close this row |
| Production activation (`EMAIL_PROVIDER=resend` live) | Explicitly **Blocked** — requires separate authorization per every plan's own Global Constraints; not part of this program's automated deliverable |

Nothing in this checklist may be marked complete on the strength of a plan document alone — every "Automatically tested" row requires an actual, current test run shown as evidence, per the product owner's own standing instruction not to classify something as complete solely because documentation or source code exists.

---

## Part 4 — Documentation Catch-Up (SUB-I closing task)

*Unchanged from the prior round — amendment lives on disk at the bottom of `docs/superpowers/plans/2026-12-02-email-documentation-reconciliation.md`.*

Scoped narrowly to `docs/features/email-notifications.md` and `backend/app/modules/notifications/CHANGELOG.md` — deliberately not the sprawling `RECONCILIATION_PROGRESS_LEDGER.md` apparatus (this repo's own separate, already-flagged meta-problem). Sequenced after SUB-A/J/K all land:

- [ ] Rewrite `docs/features/email-notifications.md` to describe the final system: provider abstraction, organization→clinic hierarchy, domain verification, webhooks, suppression, branding, EN/FR/AR, verification lifecycle, delivery log/template frontend.
- [ ] Add one `## Unreleased` CHANGELOG entry per shipped subsystem (SUB-B/C/D/F/G/H retroactively, SUB-A/J/K as each lands).
- [ ] Confirm the SUB-G user-manual screen docs actually happened.
- [ ] Do not create any new ledger or tracking document.

---

## Execution handoff

Subagent-driven development is approved, one agent at a time, independent review between tasks. Execution begins with Part 1 (SUB-A), Task 1, once this corrected combined plan itself is approved. No commits, pushes, deployments, production activation, live email sends, external domain changes, or secret exposure without separate explicit authorization, exactly as stated in every part's own Global Constraints.
