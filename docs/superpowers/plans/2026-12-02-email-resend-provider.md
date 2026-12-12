# Resend Provider & Production Delivery (SUB-A) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add `ResendProvider` as a third `EmailProvider` implementation, make it the default production email provider, and give the email channel a real, durable, security-hardened delivery/bounce/complaint/suppression feedback loop via a signed, idempotent, timestamp-fresh webhook — without touching the existing console/SMTP/Mailpit path or the per-clinic SMTP override.

**Architecture:** `ResendProvider` is a sibling of `ConsoleProvider`/`SMTPProvider` behind the unchanged `EmailProvider` ABC; `EmailService._initialize` gains one new `elif` branch. A new signed webhook endpoint (Svix-format) calls the *already-existing* `NotificationGateway.record_delivery_status`, extended with an explicit state-transition policy (not a numeric rank) and a durable pending-apply/reconciliation path for events that race ahead of our own `provider_message_id` persistence. Suppression is enforced at the one authoritative send chokepoint (`EmailService`), not only recorded. No parallel queue, no parallel settings system, no parallel webhook endpoint (`domain.*` events route through this same endpoint and are handed off to SUB-K's handler — see Task 3).

**Tech Stack:** FastAPI, SQLAlchemy 2.0 (async), Alembic (per-module branch), Pydantic v2 `SecretStr`, `httpx`, `hmac`/`hashlib` stdlib for signature verification.

**Spec:** Email Integration Plan (coordinator artifact, Dec 2 2026), subsystem SUB-A, as corrected by the product owner's 2026-12-10 and 2026-12-11 review rounds (incorporated throughout — see the dated reconciliation notes below for exactly what changed and why).

> **Reconciliation note, 2026-12-10:** re-checked against current `main` and Resend's live docs. Resend's webhook catalog also includes `email.suppressed`, `suppression.added`, `suppression.removed` (Resend maintains its own suppression list automatically) — folded into Task 3/Task 2 below. `domain.*` events are explicitly out of scope for this plan's *handling* but share this plan's webhook *endpoint* (Task 3) — SUB-K owns their processing.

> **Reconciliation note, 2026-12-11 (product-owner security/architecture review — mandatory corrections):** this round replaced a numeric delivery-status rank with an explicit transition table (Task 4), added durable outbound idempotency and real retry classification wired into the outbox worker (Task 7), added send-path suppression enforcement (Task 6 — the original plan only ever *recorded* suppressions, never *checked* them), completed suppression-event handling (`email.suppressed`/`suppression.added` were missing; normalization/uniqueness/removal semantics were underspecified) and webhook durability (timestamp-freshness, and a reconciliation sweep for events that race ahead of our own `provider_message_id` write — Task 5), completed production config validation (unknown providers, placeholder credentials), separated least-privileged sending credentials from domain-management credentials and fixed a resulting `health_check` bug this would otherwise cause (Task 1), **renumbered this plan's two migrations from the stale `notif_0010`/`notif_0011` (already taken by unrelated, already-shipped work — `notif_0010_staff_push_subscriptions.py`, `notif_0011_failure_alert_throttle.py`) to `notif_0015`/`notif_0016`**, the lowest numbers actually free given this plan now executes first in the SUB-A→SUB-J→SUB-K order (SUB-J's and SUB-K's own migrations shift to `notif_0017`/`notif_0018` accordingly — see those plans), added webhook data-minimization/retention/access-control (Task 9), and hardened the live-sandbox test guard to refuse to run at all against a production-configured `settings` object, not only gate on an env var (Task 10). None of this changes the plan's six-task shape superficially — it is now ten tasks because three of the corrections (suppression enforcement, retry classification + idempotency, data minimization) are each a genuinely separate unit of work with its own test cycle, not a sub-step of an existing task.

## Global Constraints

- No push, no deploy, no release tag, no activating production email delivery as part of implementing this plan.
- Never send to a real patient address. Any live Resend call in a test uses an address from `RESEND_TEST_RECIPIENT_ALLOWLIST` — enforced in code, not left to convention, and re-checked against `settings.ENVIRONMENT` itself (Task 10).
- Never expose `RESEND_API_KEY` / `RESEND_DOMAINS_API_KEY` / `RESEND_WEBHOOK_SECRET` in logs, error responses, or committed files.
- Never log a webhook's raw payload or any recipient email address at `INFO` or louder — persist it in `email_webhook_events` (an internal, non-API-exposed audit table) only (Task 9).
- No commit without separate explicit authorization beyond this plan's approval.
- Do not implement Brevo, SES, or any provider beyond Resend — out of scope, still deferred.
- Every existing provider (`ConsoleProvider`, `SMTPProvider`, per-clinic `ClinicSmtpSettings` override) keeps working unmodified; every existing WhatsApp delivery-status test in `tests/test_notifications_gateway.py` and `tests/modules/whatsapp_kapso/` must still pass byte-for-byte after Task 4's rewrite.
- One webhook endpoint, one suppression table, one `record_delivery_status` function — this plan must not create a second gateway, queue, or configuration resolver; SUB-K's domain-event handling extends this plan's endpoint, it does not duplicate it.
- `ruff check` / `ruff format --check` clean on every touched file. Type hints required throughout.
- Every new DB column/table is additive (nullable or has a safe default) — no destructive migration.

## Review Focus

1. **Malformed or partial webhook payload** — logged and acknowledged (200), never crashes or silently drops.
2. **Replayed webhook delivery, including two genuinely concurrent deliveries of the same `svix-id`** — a no-op on every delivery after the first, enforced by a DB-level unique constraint (not a check-then-insert race).
3. **Out-of-order delivery, and a webhook arriving before our own `send()` call has persisted `provider_message_id`** — the terminal/latest-known state never regresses by arrival order, and an early-arriving event is durably retried, never silently dropped.
4. **An ambiguous network failure during send (timeout — we don't know if Resend received it) followed by an automatic retry** — must never produce two real deliveries at Resend; the retry reuses a stable idempotency key tied to the outbox row.
5. **A recipient already on the suppression list** — `EmailService.send()` itself refuses to call any provider for that address; a webhook that only *records* a suppression without the send path *checking* it is not suppression enforcement.

---

### Task 1: `ResendProvider`, scoped credentials, and complete production-boot validation

**Files:**
- Create: `backend/app/core/email/providers/resend.py`
- Modify: `backend/app/core/email/providers/__init__.py` (export `ResendProvider`)
- Modify: `backend/app/core/email/service.py:96-159` (`_initialize`), `:510-517` (`health_check`), `:519-526` (`get_provider_name`)
- Modify: `backend/app/config.py:222-240` (EMAIL_* block), `:376-394` (validator area — add sibling validators)
- Test: `backend/tests/test_resend_provider.py`
- Test: `backend/tests/test_email_provider_production.py` (extend)

**Interfaces:**
- Produces: `ResendProvider(sending_api_key: str, webhook_secret: str, sending_domain: str, default_from_email: str, default_from_name: str, test_recipient_allowlist: list[str] | None = None, environment: str = "production")` — note the renamed first parameter (`sending_api_key`, not `api_key`): this plan's credential-scoping correction (below) means the provider's constructor never accepts a domain-management-scoped key, so the name says so. `ResendProvider.name -> "resend"`. `ResendProvider.send(message: EmailMessage, idempotency_key: str | None = None) -> EmailResult` — the `idempotency_key` parameter is new (Task 7 is what actually supplies a real value; this task just adds the parameter and, when present, sends it as Resend's `Idempotency-Key` header). `ResendProvider.health_check() -> bool`.

**Credential scoping (mandatory correction):** Resend API keys support a restricted "sending access" permission level distinct from full/domain-management access (confirm the exact permission names against Resend's current dashboard/docs at implementation time — do not assume the UI wording from this note). Add **two** settings instead of one:
```python
RESEND_API_KEY: SecretStr = SecretStr("")              # sending-only scope — used by ResendProvider.send()
RESEND_DOMAINS_API_KEY: SecretStr = SecretStr("")      # full/domain-management scope — used only by SUB-K's ResendDomainsClient
RESEND_WEBHOOK_SECRET: SecretStr = SecretStr("")
RESEND_SENDING_DOMAIN: str = ""
RESEND_TEST_RECIPIENT_ALLOWLIST: list[str] = []
```
If `RESEND_DOMAINS_API_KEY` is empty, SUB-K falls back to `RESEND_API_KEY` (so a deployment that hasn't bothered to scope its keys separately keeps working) — but `ResendProvider` itself (this task) must **never** read `RESEND_DOMAINS_API_KEY`, only `RESEND_API_KEY`, so that a deployment *that has* scoped them keeps its sending path least-privileged. This is why the original plan's `health_check()` design (`GET /domains`) is a bug under this correction: listing domains is a domain-management operation a sending-only-scoped key may not be authorized to call, which would make a correctly-scoped deployment's health check always report unhealthy. Fix: `health_check()` must call an endpoint Resend documents as available to a sending-scoped key — confirm the exact endpoint against live docs at implementation time (a reasonable candidate is a lightweight authenticated GET that doesn't touch domains/API-key management, e.g. retrieving the key's own API-key metadata if Resend exposes that at the sending scope; do not default back to `/domains` without confirming the key's scope would actually permit it). If no such endpoint exists for a sending-scoped key, `health_check()` must degrade to "configured, not network-verified" (return `True` without a network call, matching `EmailProvider`'s own abstract default) rather than silently depending on a domain-management permission the sending key may not have — document whichever choice is made and why, in a code comment.

**Complete production-boot validation (mandatory correction — the original plan only checked for an empty `RESEND_API_KEY` and a bare `EMAIL_PROVIDER=="console"`):**
- `EMAIL_PROVIDER` not in `{"console", "smtp", "resend"}` while `ENVIRONMENT == "production"` → raise at boot (today's code silently falls back to console for an unrecognized value — in production that must be a boot failure, not a silent downgrade).
- `RESEND_API_KEY`/`EMAIL_SMTP_PASSWORD` (whichever the active provider needs) equal to any of this project's own documented placeholder strings — read the literal placeholder values from `.env.example`/`.env.prod.example` at validator-write time and reject an exact match against them in production (closes "placeholder credentials" — a deployment that copy-pasted the example file without editing it must fail loudly, not boot with a non-functional key that looks present).
- Everything the original Task 1 already specified (empty-key and bare-console checks) stays, folded into the same validator rather than duplicated.

- [ ] **Step 1: Write the failing tests**

Add `respx` as a dev dependency first: `cd backend && uv add --dev respx && uv lock`.

```python
# backend/tests/test_resend_provider.py
async def test_send_success_sets_message_id(respx_mock): ...
async def test_send_429_quota_exceeded_is_classified_retryable_not_skipped(): ...
async def test_send_to_non_allowlisted_recipient_in_staging_is_rejected_loudly(): ...
async def test_send_passes_idempotency_key_header_when_provided(respx_mock):
    # asserts the outbound request actually carries "Idempotency-Key" with
    # the exact value passed in, when idempotency_key is not None
    ...
async def test_send_omits_idempotency_key_header_when_not_provided(respx_mock): ...
def test_health_check_does_not_require_domain_management_scope(respx_mock):
    # mocks whatever endpoint Task 1's implementer chose; asserts it is
    # NOT a /domains call, or (if the no-network-call fallback was chosen)
    # asserts health_check() returns True with zero respx routes mocked
    ...
```

```python
# backend/tests/test_email_provider_production.py (extend)
def test_unrecognized_email_provider_refuses_to_boot_in_production(): ...
def test_placeholder_resend_api_key_refuses_to_boot_in_production(): ...
def test_resend_provider_missing_api_key_in_production_refuses_to_boot(): ...
def test_console_provider_in_production_refuses_to_boot(): ...
```

- [ ] **Step 2: Run to verify failure**

Run: `cd backend && python -m pytest tests/test_resend_provider.py tests/test_email_provider_production.py -v`
Expected: FAIL — module/validators don't exist

- [ ] **Step 3: Implement `ResendProvider`**

`send()` POSTs to `https://api.resend.com/emails` with the standard payload built from `EmailMessage`, setting the `Idempotency-Key` header from `idempotency_key` when not `None`. Enforce `test_recipient_allowlist` as the first check, before any network call, when `environment != "production"`. Classify responses: `429` → retryable, carry `retry-after`; `401`/`403` → terminal auth failure; anything else non-2xx → retryable by default (matching `SMTPProvider`'s existing mapping style). Extend `EmailResult` with `provider_metadata: dict | None = None` for quota/rate-limit response headers.

- [ ] **Step 4: Run to verify pass**

- [ ] **Step 5: Wire into `EmailService`, `config.py`, and write the validators described above**

Also change `EMAIL_SMTP_USER`/`EMAIL_SMTP_PASSWORD` to `SecretStr` in this same task (pre-existing defect, one-line-adjacent to this change).

- [ ] **Step 6: Run both test files to verify pass, zero regressions**

- [ ] **Step 7: Verify Docker/Coolify/CI surfaces**

Add `RESEND_API_KEY`, `RESEND_DOMAINS_API_KEY`, `RESEND_WEBHOOK_SECRET`, `RESEND_SENDING_DOMAIN`, `RESEND_TEST_RECIPIENT_ALLOWLIST` to the `environment:` block of `docker-compose.yml`, `docker-compose.prod.yml`, `docker-compose.coolify.yml`, `.env.example`, `.env.prod.example`. Do **not** change the live `.env.prod`'s `EMAIL_PROVIDER` value — that stays a later, separately-authorized activation step. **Assign the CI gap explicitly** (the original plan flagged "no CI step validates email configuration" and deferred it to SUB-D without anyone actually picking it up — SUB-D has since shipped without it): add this task's new production-boot tests (`test_email_provider_production.py`) to whatever test-selection the existing CI workflow already runs for `backend/tests/` (confirm the exact workflow file/job under `.github/workflows/` and that it isn't excluding this file by pattern — if the workflow already runs the full `backend/tests/` directory, no YAML change is needed beyond confirming it, which must be stated explicitly in this step's own completion note rather than assumed).

- [ ] **Step 8: Commit** (prepared, not executed without separate authorization)

```bash
git add backend/app/core/email/providers/resend.py backend/app/core/email/providers/__init__.py \
  backend/app/core/email/service.py backend/app/config.py \
  backend/tests/test_resend_provider.py backend/tests/test_email_provider_production.py \
  docker-compose.yml docker-compose.prod.yml docker-compose.coolify.yml .env.example .env.prod.example
git commit -m "feat(email): add ResendProvider, scoped credentials, complete production-boot validation (SUB-A task 1)"
```

---

### Task 2: Webhook event store and suppression table (migrations `notif_0015`/`notif_0016`)

**Files:**
- Create: `backend/app/modules/notifications/migrations/versions/notif_0015_email_webhook_events.py`
- Create: `backend/app/modules/notifications/migrations/versions/notif_0016_email_suppressions.py`
- Modify: `backend/app/modules/notifications/models.py` (new `EmailWebhookEvent`, `EmailSuppression` models)
- Test: `backend/tests/modules/notifications/test_email_webhook_models.py`

**Interfaces:**
- Produces: `EmailWebhookEvent(id: UUID, provider: str, event_id: str, event_type: str, received_at: datetime, applied: bool [default False], pending_reason: str | None, applied_at: datetime | None, raw_payload: dict)` — table `email_webhook_events`, **unique constraint on `(provider, event_id)`**. The `applied`/`pending_reason`/`applied_at` fields are the durability correction: a row is inserted exactly once per real event (idempotent on the unique constraint), but recording it and *successfully applying* it to a `CommunicationMessage` are now two separately-tracked facts — Task 3 sets `applied=False, pending_reason="communication_message_not_found"` when the referenced message can't yet be resolved (the early-arrival race — Task 5 owns retrying these), and `applied=True, applied_at=now()` once a later pass succeeds.
- Produces: `EmailSuppression(id: UUID, clinic_id: UUID | None, provider: str, email_address: str [always stored lower-cased — normalize before every write and every lookup], reason: str ["bounce" | "complaint" | "manual"], created_at: datetime)` — table `email_suppressions`, **unique constraint on `(provider, email_address)`** (not scoped by `clinic_id` — a suppression is about the recipient address and the provider's willingness to deliver to it, not about which clinic happened to trigger the bounce; `clinic_id` is kept only as an informational "first observed via this clinic" pointer, nullable for platform-wide/no-clinic-context observations). Index on `(email_address)` for the suppression-check query Task 6 adds. Writing a suppression row uses an upsert (`INSERT ... ON CONFLICT (provider, email_address) DO UPDATE SET reason = EXCLUDED.reason` or equivalent) — not a plain insert — because Resend's `email.suppressed` and `suppression.added` events can both reference the same underlying suppression, and a plain insert would raise `IntegrityError` on the second one.

Confirmed by reading `communication_messages` directly: `provider_message_id` already exists — no migration needed for it.

- [ ] **Step 1: Write the failing test**

```python
async def test_webhook_event_unique_per_provider_and_event_id(db_session): ...
async def test_webhook_event_starts_unapplied_with_reason(db_session): ...
async def test_suppression_upsert_on_conflict_updates_reason_not_duplicate_row(db_session):
    # insert reason="bounce", then upsert the same (provider, email_address)
    # with reason="complaint" — exactly one row remains, reason is now "complaint"
    ...
async def test_suppression_email_address_is_stored_lowercased(db_session):
    row = await create_suppression(db_session, email_address="Bounced@Example.COM", reason="bounce")
    assert row.email_address == "bounced@example.com"
async def test_suppression_allows_null_clinic_id_for_platform_wide(db_session): ...
```

- [ ] **Step 2: Run to verify failure**

- [ ] **Step 3: Add the two models and write both migrations as `notif_0015`/`notif_0016`**

Chain `down_revision` from the current real head (`notif_0014_channel_direction_index.py`, confirmed via `ls backend/app/modules/notifications/migrations/versions/` at implementation time in case something else has landed on this branch since). Add a module-level `normalize_email_address(value: str) -> str` helper (lower-case + strip) used by both the model's own write path and Task 6's lookup, so the normalization rule lives in exactly one place.

- [ ] **Step 4: Run to verify pass**

Run: `cd backend && docker-compose exec backend python -m app.cli db upgrade && python -m pytest tests/modules/notifications/test_email_webhook_models.py -v`

- [ ] **Step 5: Alembic round-trip check**

Run: `cd backend && python -m pytest tests/test_alembic_model_parity.py tests/test_alembic_roundtrip.py -v` (confirm exact file names first)

- [ ] **Step 6: Commit** (prepared, not executed without separate authorization)

```bash
git add backend/app/modules/notifications/models.py \
  backend/app/modules/notifications/migrations/versions/notif_0015_email_webhook_events.py \
  backend/app/modules/notifications/migrations/versions/notif_0016_email_suppressions.py \
  backend/tests/modules/notifications/test_email_webhook_models.py
git commit -m "feat(notifications): add email_webhook_events and email_suppressions tables (SUB-A task 2)"
```

---

### Task 3: Signed, idempotent, timestamp-fresh Resend webhook endpoint

**Files:**
- Create: `backend/app/modules/notifications/public_router.py` — add a new route
- Create: `backend/app/core/email/webhook_verify.py`
- Test: `backend/tests/test_resend_webhook.py`

**Interfaces:**
- Produces: `verify_resend_signature(secret: str, svix_id: str, svix_timestamp: str, raw_body: bytes, svix_signature_header: str, *, max_age_seconds: int = 300) -> bool` — the new `max_age_seconds` parameter is the timestamp-freshness correction: reject (return `False`, route returns 401) when `svix_timestamp` is older than `max_age_seconds` or more than a small forward-clock-skew allowance (e.g. 60s) in the future, **in addition to** the existing HMAC check — both must pass. `300` is this plan's own choice (5 minutes), documented here as a deliberate default, not copied from an unconfirmed source; re-confirm whether Resend/Svix publish their own recommended tolerance at implementation time and use that instead if it differs. Route: `POST /api/v1/notifications/public/resend-webhook`, handling both `email.*` events (this task) and `domain.*` events (dispatched to a handler SUB-K's own plan supplies — this task calls an injectable `domain_event_handler: Callable[[dict], Awaitable[None]] | None` so SUB-K can register itself without this file importing SUB-K's module directly in violation of dependency order; if SUB-K hasn't shipped yet, `domain.*` events are acknowledged and logged as "no handler registered" exactly like any other unrecognized type).

**Durable pending-apply design (mandatory correction):** inside one transaction: upsert-log the raw event into `email_webhook_events` (unique on `(provider, event_id)`; on conflict, this is a replay — return 200 immediately, do not reprocess). Then attempt to resolve the referenced `CommunicationMessage` by `provider_message_id`. If found: apply via Task 4's transition function, set `applied=True, applied_at=now()`, commit, return 200. If **not** found (the early-arrival race — our own `send()` hasn't persisted `provider_message_id` yet): set `applied=False, pending_reason="communication_message_not_found"`, commit anyway (the raw event is durably saved — nothing is lost), return 200 (not an error to Resend — the fault is on our side, not the payload's). Task 5 is what later finds and retries these.

- [ ] **Step 1: Write the failing tests**

```python
async def test_valid_signature_accepted(client, db_session): ...
async def test_invalid_signature_rejected(client): ...
async def test_stale_timestamp_rejected_even_with_valid_signature(client):
    # svix-timestamp 10 minutes in the past, otherwise-valid signature -> 401
    ...
async def test_future_timestamp_beyond_clock_skew_allowance_rejected(client): ...
async def test_replayed_event_id_is_idempotent_noop(client, db_session): ...
async def test_concurrent_identical_delivery_is_idempotent(client, db_session):
    # fire two requests with the same payload/signature genuinely concurrently
    # (asyncio.gather, not sequential) — exactly one EmailWebhookEvent row,
    # proving the DB unique constraint (not an app-level check) is what protects this
    ...
async def test_unrecognized_event_type_is_acknowledged_not_crashed(client): ...
async def test_bounced_event_creates_suppression_row_and_marks_applied(client, db_session): ...
async def test_complained_event_creates_suppression_row(client, db_session): ...
async def test_suppressed_event_upserts_suppression_row(client, db_session): ...
async def test_suppression_added_event_upserts_same_as_suppressed(client, db_session):
    # confirms handling both event names for the same underlying fact
    # doesn't create two rows or raise
    ...
async def test_suppression_removed_event_deletes_suppression_row_idempotently(client, db_session):
    # removing twice is a no-op the second time, not an error
    ...
async def test_webhook_arriving_before_provider_message_id_persisted_is_saved_unapplied(client, db_session):
    # no matching CommunicationMessage row exists yet -> 200, EmailWebhookEvent
    # row created with applied=False, pending_reason set, nothing crashes
    ...
```

- [ ] **Step 2: Run to verify failure**

- [ ] **Step 3: Implement `verify_resend_signature` (with freshness) and the route (with pending-apply)**

Read the raw request body before any Pydantic parsing (matching `whatsapp_kapso`'s webhook pattern). Resolve `clinic_id` for `record_delivery_status` by looking up `CommunicationMessage` via `provider_message_id` — never decode clinic identity from the payload itself.

- [ ] **Step 4: Run to verify pass**

- [ ] **Step 5: Rate-limit the public endpoint**

Mirror `whatsapp_kapso`'s own webhook limit (confirm the exact number via `test_webhook_rate_limit.py` first).

- [ ] **Step 6: Run full notifications test suite for regressions**

Run: `cd backend && python -m pytest tests/test_notifications_gateway.py tests/test_resend_webhook.py tests/modules/whatsapp_kapso/test_webhook.py -v`

- [ ] **Step 7: Commit** (prepared, not executed without separate authorization)

```bash
git add backend/app/modules/notifications/public_router.py backend/app/core/email/webhook_verify.py backend/tests/test_resend_webhook.py
git commit -m "feat(email): signed, idempotent, timestamp-fresh Resend webhook with durable pending-apply (SUB-A task 3)"
```

---

### Task 4: Explicit state-transition policy in `record_delivery_status` (replaces numeric rank)

**Files:**
- Modify: `backend/app/modules/notifications/gateway.py:570-628` (`record_delivery_status`)
- Modify: `backend/app/modules/notifications/models.py` — `CommunicationMessage.status` docstring only
- Test: `backend/tests/test_notifications_gateway.py` (extend)

**Interfaces:**
- Consumes: the existing `record_delivery_status(db, clinic_id, provider_message_id, status, *, commit=True)` signature — **unchanged**, so WhatsApp's call sites need zero modification.
- Produces: `_ALLOWED_TRANSITIONS: dict[str, frozenset[str]]`, an explicit map from current status to the set of statuses it may move to — not a numeric comparison. This is the mandatory correction: a numeric rank table (the original plan's design) lets a careless future edit silently reorder two statuses' relative priority by changing one number; an explicit transition table makes every allowed move a named fact a reviewer can check against the actual business rule, not an emergent property of arithmetic.

```python
_ALLOWED_TRANSITIONS: dict[str, frozenset[str]] = {
    "queued":     frozenset({"sending", "sent", "delivered", "read", "failed", "bounced", "complained"}),
    "sending":    frozenset({"sent", "delivered", "read", "failed", "bounced", "complained"}),
    "sent":       frozenset({"delivered", "read", "failed", "bounced", "complained"}),
    "delivered":  frozenset({"read", "bounced", "complained"}),
    "read":       frozenset({"bounced", "complained"}),
    "failed":     frozenset(),       # terminal
    "bounced":    frozenset(),       # terminal
    "complained": frozenset(),       # terminal
}
```

Confirmed to reproduce today's exact observable behavior for the three pre-existing statuses: `delivered` is reachable from everything except `read` itself (today's `not in ("read",)` guard) and from `delivered`/`read` it is not reachable again (new-status==current-status is handled as an explicit same-status no-op *before* consulting this table, below — not a "transition" at all); `read` was previously applied unconditionally regardless of current status — this plan tightens that slightly (bounced/complained block it, matching the terminal-state intent elsewhere) but every status this codebase has ever actually produced before `bounced`/`complained` existed (`queued`/`sending`/`sent`/`delivered`) still reaches `read` exactly as before, so no existing call site's observed behavior changes; `failed` was previously blocked from overriding `delivered`/`read` (today's `not in ("delivered", "read")` guard) — unchanged here (`failed` is not in either's allowed set).

**Idempotent same-status handling (closes a second, smaller defect found while making this explicit):** today's `delivered` branch re-stamps `delivered_at = now()` and today's `read` branch re-stamps `read_at = now()` on every call, *even when the status is already that value* — a duplicate webhook delivery (not caught by Task 3's idempotency key, e.g. because it's two different `event_id`s describing the same ultimate delivery) would silently shift the recorded timestamp forward and — combined with Task 3's own `applied` flag not existing today — could double-count in anything keyed off "did the status just change." Fix: when `new_status == msg.status`, return the row unchanged with no write and no event publish at all, before touching `_ALLOWED_TRANSITIONS`. This is what "preserve existing WhatsApp behavior" must mean under the "fix the whole defect family, not just the new part" instruction — the fix applies uniformly to every status, old and new.

- [ ] **Step 1: Write the failing tests**

```python
async def test_bounced_status_is_accepted_and_terminal(db_session, ...): ...
async def test_delivered_after_bounced_does_not_regress(db_session, ...): ...
async def test_complained_after_delivered_is_accepted(db_session, ...): ...
async def test_duplicate_same_status_webhook_does_not_republish_event(db_session, ...): ...
async def test_duplicate_same_status_webhook_does_not_shift_delivered_at(db_session, ...):
    # the specific timestamp-drift defect this task fixes — assert
    # delivered_at is identical (not just "close") across two calls
    ...
async def test_existing_whatsapp_delivered_read_failed_sequences_unchanged(db_session, ...):
    # re-run the exact prior-behavior assertions this file already had for
    # delivered/read/failed before this task touched the function, to
    # prove the rewrite didn't change their outcomes — copy the existing
    # assertions verbatim rather than re-deriving them
    ...
```

- [ ] **Step 2: Run to verify failure**

Run: `cd backend && python -m pytest tests/test_notifications_gateway.py -k "bounced or complained or regress or duplicate" -v`

- [ ] **Step 3: Implement the transition table and same-status short-circuit**

Replace the current `if/elif` chain with: same-status check first (no-op, return unchanged); else look up `new_status in _ALLOWED_TRANSITIONS.get(msg.status, frozenset())`; if not allowed, log at `info` ("out-of-order or regressing webhook ignored: {msg.status} -> {new_status}") and return the row unchanged, no publish; if allowed, apply (keep existing `delivered_at`/`read_at` timestamp logic for those two statuses, add `error_message` population for `bounced`/`complained`), publish, return. The existing `with_for_update()` lock needs no change — it already serializes this correctly.

- [ ] **Step 4: Run to verify pass, full file, zero regressions**

- [ ] **Step 5: Commit** (prepared, not executed without separate authorization)

```bash
git add backend/app/modules/notifications/gateway.py backend/tests/test_notifications_gateway.py
git commit -m "feat(notifications): explicit state-transition policy, replacing numeric rank (SUB-A task 4)"
```

---

### Task 5: Webhook reconciliation sweep (durable retry for the early-arrival race)

**Files:**
- Create: `backend/app/modules/notifications/webhook_reconciliation.py`
- Modify: `backend/app/core/scheduler.py` (register the periodic job, same row-claim convention as every other scheduled job)
- Test: `backend/tests/modules/notifications/test_webhook_reconciliation.py`

**Interfaces:**
- Consumes: `EmailWebhookEvent` rows where `applied=False` (Task 2/3).
- Produces: `async def reconcile_pending_webhook_events(db: AsyncSession, limit: int = 100, give_up_after_minutes: int = 60) -> dict[str, int]` (returns `{"applied": N, "still_pending": N, "given_up": N}`). For each unapplied row younger than `give_up_after_minutes`: re-attempt the exact lookup-and-apply Task 3's route does inline; on success, mark `applied=True, applied_at=now()`. For rows **older** than `give_up_after_minutes` and still unresolved: mark a terminal `pending_reason="give_up_communication_message_never_found"` (distinct from the original reason, so an operator can tell "still retrying" from "gave up") and surface it the same way this project's other dead-letter/manual-review states are already surfaced (confirm the existing convention — e.g. `CommunicationMessage`'s own `needs_manual_review` status — and follow it rather than inventing a new one) so this never becomes a silent, permanently-stuck row nobody sees. `give_up_after_minutes=60` is this plan's own choice — an hour is ample time for a normal send-then-webhook race (seconds in practice) while still catching a genuine problem (our own send crashed before persisting `provider_message_id` at all) well before it looks like routine latency.

- [ ] **Step 1: Write the failing tests**

```python
async def test_pending_event_is_applied_once_message_exists(db_session): ...
async def test_still_missing_message_within_window_stays_pending(db_session): ...
async def test_gives_up_after_window_and_flags_for_manual_review(db_session): ...
async def test_already_applied_rows_are_never_reprocessed(db_session): ...
```

- [ ] **Step 2: Run to verify failure**

- [ ] **Step 3: Implement the sweep and register it on the scheduler**

- [ ] **Step 4: Run to verify pass**

- [ ] **Step 5: Commit** (prepared, not executed without separate authorization)

```bash
git add backend/app/modules/notifications/webhook_reconciliation.py backend/app/core/scheduler.py \
  backend/tests/modules/notifications/test_webhook_reconciliation.py
git commit -m "feat(notifications): durable reconciliation sweep for early-arriving webhooks (SUB-A task 5)"
```

---

### Task 6: Suppression enforcement in the authoritative send path

**Files:**
- Modify: `backend/app/core/email/service.py` (`send`)
- Test: `backend/tests/test_email_suppression_enforcement.py`

**Interfaces:**
- Consumes: `EmailSuppression` (Task 2), `normalize_email_address` (Task 2).
- Produces: `EmailService.send()` gains a suppression check as its **first** step after the existing `EMAIL_ENABLED` check and before resolving any provider (clinic, org, or global) — this is deliberate: suppression is about the recipient, not which provider would have been used, so it must gate every path uniformly. On a match: `EmailResult(status=SKIPPED, provider="suppressed", error_message="recipient is suppressed: {reason}")`, no network call to any provider at all. This closes the mandatory correction that the original plan only ever *wrote* suppression rows (via the webhook) without ever *reading* them before a send — recording a bounce without ever checking it again makes the whole suppression table decorative.

- [ ] **Step 1: Write the failing tests**

```python
async def test_send_to_suppressed_address_is_skipped_no_provider_call(db_session, monkeypatch):
    # patch the active provider's send() to raise if called at all —
    # proves the check happens strictly before any provider dispatch
    ...
async def test_send_to_suppressed_address_is_case_insensitive(db_session):
    # suppression stored as "bounced@example.com", send() called with
    # "Bounced@Example.com" -> still skipped
    ...
async def test_send_to_non_suppressed_address_proceeds_normally(db_session): ...
async def test_suppression_check_applies_regardless_of_resolved_provider(db_session):
    # a clinic with its own SMTP override still gets the suppression skip —
    # confirms this isn't accidentally scoped to only the global/Resend path
    ...
```

- [ ] **Step 2: Run to verify failure**

- [ ] **Step 3: Implement the check**

- [ ] **Step 4: Run to verify pass, then run the full email suite for regressions**

Run: `cd backend && python -m pytest tests/test_email_suppression_enforcement.py tests/test_email_provider_production.py tests/test_email_branding.py -v`

- [ ] **Step 5: Commit** (prepared, not executed without separate authorization)

```bash
git add backend/app/core/email/service.py backend/tests/test_email_suppression_enforcement.py
git commit -m "feat(email): enforce suppression list at the authoritative send path, not only record it (SUB-A task 6)"
```

---

### Task 7: Durable outbound idempotency and precise retry classification wired into the outbox worker

**Files:**
- Modify: `backend/app/core/email/providers/base.py` (`EmailProvider.send` signature, `EmailResult`)
- Modify: `backend/app/modules/notifications/gateway.py` (the outbox dispatch loop — confirm the exact function, likely `dispatch_outbox`, by reading the file first; this task's steps assume that name)
- Modify: `backend/app/modules/notifications/channels/email_adapter.py` (thread the idempotency key through)
- Test: `backend/tests/test_email_idempotent_retry.py`

**Interfaces:**
- Produces: `EmailProvider.send(self, message: EmailMessage, idempotency_key: str | None = None) -> EmailResult` — the ABC gains the optional parameter (backward-compatible; `ConsoleProvider`/`SMTPProvider` ignore it, documented as such in each). `EmailResult` gains `failure_classification: Literal["permanent", "transient", "rate_limited", "ambiguous"] | None = None`. The outbox dispatch loop, which already loads the `CommunicationMessage` row before calling the channel adapter, passes `idempotency_key=str(message.id)` through `EmailAdapter.send` → `EmailService.send` → `provider.send` — **stable across every retry attempt of the same outbox row**, which is what makes a retry after an ambiguous timeout safe: if Resend actually received attempt 1, attempt 2's identical idempotency key makes Resend return the original result instead of sending twice.

**Retry classification wired into the actual retry loop (the original plan's gap — classification existed inside `ResendProvider` but nothing downstream read it):** the outbox loop's existing retry/backoff logic must branch on `EmailResult.failure_classification`: `"permanent"` (401/403, or a 400 the provider will never accept on retry) → do not consume remaining retry attempts at all, mark `failed`/`needs_manual_review` immediately; `"rate_limited"` → retry, but the next attempt's delay must be at least the provider's `Retry-After` value (not just the generic backoff curve, which could retry sooner than the provider is willing to accept); `"transient"` → the existing generic exponential-backoff-with-jitter; `"ambiguous"` (a request timeout — we never got a response at all) → retry **only** through the idempotent path above, never treated as a fresh send.

**Idempotency-window limit (mandatory correction — "including provider idempotency-window expiration"):** Resend's idempotency guarantee has a documented retention window (confirm the exact duration against live docs at implementation time — do not assume a number). This task's outbox retry ceiling (whatever `max_attempts`/total-retry-duration this project's existing outbox already enforces — confirm by reading the current retry/backoff constants before changing anything) must be verified to stay comfortably inside that window; if it does not, that is itself a defect to raise explicitly to the coordinator rather than silently widen the retry window past what the idempotency key can still protect — do not ship this task without that comparison stated in the task's own completion note.

- [ ] **Step 1: Write the failing tests**

```python
async def test_retry_of_same_outbox_row_reuses_same_idempotency_key(db_session, respx_mock): ...
async def test_permanent_failure_does_not_consume_further_retry_attempts(db_session): ...
async def test_rate_limited_failure_waits_at_least_retry_after(db_session): ...
async def test_ambiguous_timeout_retry_is_idempotent_not_a_fresh_send(db_session, respx_mock):
    # simulate a timeout on attempt 1 (no response captured), then a normal
    # success on attempt 2 with the SAME idempotency key — assert exactly
    # one CommunicationMessage ends up "sent", not an error from a
    # hypothetical duplicate-detection path
    ...
```

- [ ] **Step 2: Run to verify failure**

- [ ] **Step 3: Implement the signature change, the classification branch in the outbox loop, and the idempotency-window comparison note**

- [ ] **Step 4: Run to verify pass, then run the full outbox/gateway suite for regressions**

- [ ] **Step 5: Commit** (prepared, not executed without separate authorization)

```bash
git add backend/app/core/email/providers/base.py backend/app/modules/notifications/gateway.py \
  backend/app/modules/notifications/channels/email_adapter.py backend/tests/test_email_idempotent_retry.py
git commit -m "feat(email): durable outbound idempotency and retry classification wired into the outbox worker (SUB-A task 7)"
```

---

### Task 8: Local usage accounting, distinguished from provider-reported quota

**Files:**
- Create: `backend/app/modules/notifications/usage.py`
- Modify: `backend/app/modules/notifications/router.py` (new read-only endpoint)
- Test: `backend/tests/test_email_usage.py`

**Interfaces:**
- Produces: `get_local_email_usage(db, clinic_id, since: datetime) -> EmailUsageSummary` with `local_counts: dict[str, int]` and `provider_reported: dict | None` (from Task 1's `EmailResult.provider_metadata`, explicitly best-effort/process-local, documented as such in the field's own docstring).

- [ ] **Step 1: Write the failing test** — `test_local_usage_counts_by_status`, `test_provider_reported_is_none_when_provider_not_resend`

- [ ] **Step 2: Run to verify failure**

- [ ] **Step 3: Implement `usage.py` and `GET /notifications/email-usage`** behind `require_permission("notifications.settings.read")`, scoped by `ctx.clinic_id`.

- [ ] **Step 4: Run to verify pass**

- [ ] **Step 5: Commit** (prepared, not executed without separate authorization)

```bash
git add backend/app/modules/notifications/usage.py backend/app/modules/notifications/router.py backend/tests/test_email_usage.py
git commit -m "feat(notifications): local email usage accounting, distinct from provider-reported quota (SUB-A task 8)"
```

---

### Task 9: Webhook data minimization, retention, and access control

**Files:**
- Create: `backend/app/modules/notifications/migrations/versions/notif_0019_email_webhook_retention.py` (a scheduled-cleanup-supporting index only — no destructive change)
- Create: `backend/app/modules/notifications/webhook_retention.py`
- Modify: `backend/app/core/scheduler.py`
- Test: `backend/tests/test_webhook_data_minimization.py`

**Interfaces:**
- Produces: `async def purge_expired_webhook_events(db: AsyncSession, retention_days: int = 90) -> int` — deletes `email_webhook_events` rows older than `retention_days` (this plan's own choice, flagged for the coordinator to confirm against any actual data-retention policy this project has elsewhere rather than assumed authoritative here), run on the scheduler's existing cadence convention. Separately, a static test asserts no router anywhere in `backend/app/modules/notifications/` ever includes `raw_payload` in a response schema (grep-based check against every `*Response` Pydantic model in the module, not a hand-picked subset) — the access-control half of this task: this table is an internal audit trail, never API-exposed.

- [ ] **Step 1: Write the failing tests**

```python
async def test_purge_deletes_rows_older_than_retention_window(db_session): ...
async def test_purge_keeps_rows_within_retention_window(db_session): ...
def test_no_response_schema_exposes_raw_webhook_payload():
    # grep/introspect every Pydantic response model under
    # backend/app/modules/notifications/ for a field literally named
    # raw_payload or typed as EmailWebhookEvent directly
    ...
def test_webhook_processing_never_logs_at_info_or_louder_with_recipient_address(caplog):
    # exercise Task 3's route with caplog capturing INFO+; assert no
    # captured record contains an '@' in a way that matches an email shape
    ...
```

- [ ] **Step 2: Run to verify failure**

- [ ] **Step 3: Implement the purge job and register it; confirm (don't newly introduce) that Task 3's route never logs the raw payload above DEBUG**

- [ ] **Step 4: Run to verify pass**

- [ ] **Step 5: Commit** (prepared, not executed without separate authorization)

```bash
git add backend/app/modules/notifications/migrations/versions/notif_0019_email_webhook_retention.py \
  backend/app/modules/notifications/webhook_retention.py backend/app/core/scheduler.py \
  backend/tests/test_webhook_data_minimization.py
git commit -m "feat(notifications): webhook payload retention policy and response-schema access-control test (SUB-A task 9)"
```

---

### Task 10: Guarded live sandbox verification (hardened)

**Files:**
- Create: `backend/tests/integration/test_resend_live_sandbox.py`

**Interfaces:**
- Consumes: `ResendProvider` (Task 1), `settings.RESEND_TEST_RECIPIENT_ALLOWLIST`, `settings.ENVIRONMENT`.

- [ ] **Step 1: Write the guarded test**

Same `skipif` convention as before, **plus** a hardening correction: the test's own first line of actual logic (after the `skipif` gate has already passed) must assert `settings.ENVIRONMENT != "production"` and raise/fail immediately if that assertion doesn't hold — defense-in-depth so a misconfigured environment variable alone can never be sufficient to make this test attempt a real send against a production-configured `settings` object, regardless of what `RESEND_LIVE_TEST_RECIPIENT` was set to.

```python
pytestmark = pytest.mark.skipif(
    not os.environ.get("RESEND_LIVE_TEST_RECIPIENT"),
    reason="live Resend sandbox test requires RESEND_LIVE_TEST_RECIPIENT ...",
)

async def test_real_send_to_authorized_recipient_only():
    assert settings.ENVIRONMENT != "production", (
        "refusing to run a live-send test against a production-configured settings object"
    )
    recipient = os.environ["RESEND_LIVE_TEST_RECIPIENT"]
    assert recipient in settings.RESEND_TEST_RECIPIENT_ALLOWLIST
    ...
```

- [ ] **Step 2: Do not run this automatically.**

- [ ] **Step 3: Commit** (prepared, not executed without separate authorization)

```bash
git add backend/tests/integration/test_resend_live_sandbox.py
git commit -m "test(email): guarded live Resend sandbox test, hardened against production misconfiguration (SUB-A task 10)"
```

## Self-Review Notes (completed by the plan author, 2026-12-11 revision)

1. **Spec coverage:** every one of the eleven mandatory SUB-A corrections maps to a named task — state-transition policy (4), outbound idempotency + retry classification (7), suppression enforcement (6), complete suppression-event handling (2, 3), webhook freshness/atomicity/replay/reconciliation (3, 5), retry classification wired into the outbox (7), complete production config validation (1), credential scoping + health-check fix (1), migration renumbering (2, header note), data minimization/retention/access control (9), hardened live-test guard (10).
2. **Step scan:** no step says "handle appropriately" without naming the exact table/function/behavior; every open external-fact question (idempotency window duration, sending-scope health-check endpoint, Svix timestamp tolerance convention) is flagged as "confirm at implementation time," not assumed.
3. **Type consistency:** `EmailProvider.send`'s new `idempotency_key` parameter and `EmailResult.failure_classification` are defined once (Task 7) and referenced with the same names everywhere else they're mentioned; `record_delivery_status`'s signature is explicitly unchanged across Tasks 3–5.
4. **Review Focus:** malformed payload → Task 3; replay incl. concurrent → Task 3's concurrent test; out-of-order + early-arrival → Task 4 + Task 5; ambiguous-timeout retry duplication → Task 7; suppressed recipient not enforced → Task 6.
5. **Proportion:** ten tasks against eleven corrections plus the original nine-bullet spec is proportionate given three corrections (suppression enforcement, idempotency+retry, data minimization) are genuinely separate units of work, not sub-steps.

**Open items flagged for the coordinator, not resolved unilaterally here:** the exact Resend sending-scope health-check endpoint (Task 1); Resend's documented idempotency-key retention window, compared against this project's own outbox retry ceiling (Task 7); the 90-day webhook-retention default and 60-minute reconciliation give-up window (Tasks 9, 5) are this plan's own proposed values, not sourced from an existing policy — confirm or override.
