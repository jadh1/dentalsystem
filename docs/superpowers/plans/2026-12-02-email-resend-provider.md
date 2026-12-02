# Resend Provider & Production Delivery (SUB-A) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add `ResendProvider` as a third `EmailProvider` implementation, make it the default production email provider, and give the email channel — for the first time — a real delivery/bounce/complaint feedback loop via a signed, idempotent webhook, without touching the existing console/SMTP/Mailpit path or the per-clinic SMTP override.

**Architecture:** `ResendProvider` is a sibling of `ConsoleProvider`/`SMTPProvider` behind the unchanged `EmailProvider` ABC; `EmailService._initialize` gains one new `elif` branch. A new signed webhook endpoint (Svix-format, matching Resend's delivery) calls the *already-existing* `NotificationGateway.record_delivery_status`, extended with two new terminal statuses and an idempotency/ordering guard — the same function already wired for WhatsApp. No parallel queue, no parallel settings system.

**Tech Stack:** FastAPI, SQLAlchemy 2.0 (async), Alembic (per-module branch), Pydantic v2 `SecretStr`, `httpx` for outbound calls to Resend's REST API, `hmac`/`hashlib` stdlib for signature verification (or Resend's own Python SDK verify helper if it exposes one — confirmed during Task 3).

**Spec:** Email Integration Plan (coordinator artifact, Dec 2 2026), subsystem SUB-A. Corrections from the product owner's authorization message incorporated below: bounce/complaint classification is verified against Resend's actual docs rather than assumed; webhook replay protection does not rely on `communication_messages` alone; quota/rate-limit design distinguishes provider-reported from locally-accounted usage; production never silently falls back to console/Mailpit.

## Global Constraints

- No push, no deploy, no release tag, no activating production email delivery as part of implementing this plan.
- Never send to a real patient address. Any live Resend call in a test uses an address from `RESEND_TEST_RECIPIENT_ALLOWLIST` (new setting, Task 1) — enforced in code, not left to convention.
- Never expose `RESEND_API_KEY` / `RESEND_WEBHOOK_SECRET` in logs, error responses, or committed files.
- No commit without separate explicit authorization beyond this plan's approval — every task's "Commit" step is prepared (exact message drafted) but not run automatically.
- Do not implement Brevo, SES, or any provider beyond Resend — out of scope, still deferred.
- Every existing provider (`ConsoleProvider`, `SMTPProvider`, per-clinic `ClinicSmtpSettings` override) keeps working unmodified; `EmailAvailability` resolution order is unchanged except for which provider "global" now means.
- `ruff check` / `ruff format --check` clean on every touched file. Type hints required throughout (project convention).
- Every new DB column/table is additive (nullable or has a safe default) — no destructive migration.

## Review Focus

1. **Malformed or partial webhook payload** (missing `data.email_id`, unexpected `type` value from a future Resend event) — must be logged and acknowledged (200) rather than crashing or silently dropping; a reasonable operator expects "we don't know what to do with this event" to be visible, not swallowed.
2. **Replayed webhook delivery** (Resend/Svix retries reuse the same `svix-id`) — must be a no-op on the second delivery, not a double state-transition or a double-published `NOTIFICATION_DELIVERED` event.
3. **Out-of-order delivery** (a `bounced` webhook arrives after a `delivered` one already landed, or vice versa, due to network reordering) — the terminal/latest-known state must never regress to an earlier one just because of arrival order.
4. **Resend 429 (quota or rate-limit exhaustion) on a mandatory security email** (password reset) — must not silently discard the send; must surface as a clearly classified retryable failure, same as any other transient provider error, never "SKIPPED" or "SUCCESS".
5. **Missing or placeholder `RESEND_API_KEY` with `EMAIL_PROVIDER=resend` in production** — must refuse to boot, loudly, the same way the existing `EMAIL_FROM_ADDRESS` validator already does — not fall back to console and report success.

---

### Task 1: `ResendProvider`, typed config, and production-boot enforcement

**Files:**
- Create: `backend/app/core/email/providers/resend.py`
- Modify: `backend/app/core/email/providers/__init__.py` (export `ResendProvider`)
- Modify: `backend/app/core/email/service.py:96-159` (`_initialize`), `:510-517` (`health_check`), `:519-526` (`get_provider_name`) — no signature changes, new branch only
- Modify: `backend/app/config.py:222-240` (EMAIL_* block), `:376-394` (`_validate_email_from_address` validator area — add a sibling validator)
- Test: `backend/tests/test_resend_provider.py`
- Test: `backend/tests/test_email_provider_production.py` (extend — mirror the existing console-in-production tests for the resend-missing-key case)

**Interfaces:**
- Consumes: `EmailProvider` ABC, `EmailMessage`, `EmailResult`, `EmailStatus` — all unchanged, from `backend/app/core/email/providers/base.py`.
- Produces: `ResendProvider(api_key: str, webhook_secret: str, sending_domain: str, default_from_email: str, default_from_name: str, test_recipient_allowlist: list[str] | None = None, environment: str = "production")` — constructor signature later tasks and SUB-G's frontend plan may reference. `ResendProvider.name -> "resend"`. `ResendProvider.send(message: EmailMessage) -> EmailResult` sets `EmailResult.provider_message_id`-equivalent via the existing `EmailResult.message_id` field (already present, no new field needed — confirmed by reading `base.py`). `ResendProvider.health_check() -> bool` calls Resend's `GET /domains` (confirms the API key is valid and reachable; does not require a specific domain to be verified).

- [ ] **Step 1: Write the failing tests**

```python
# backend/tests/test_resend_provider.py
import pytest
from app.core.email.providers.resend import ResendProvider
from app.core.email.providers.base import EmailMessage, EmailStatus

@pytest.mark.asyncio
async def test_send_success_sets_message_id(respx_mock):
    # respx_mock (or httpx_mock) intercepts POST https://api.resend.com/emails
    # returning {"id": "re_abc123"} — asserts EmailResult.status == SUCCESS
    # and EmailResult.message_id == "re_abc123".
    ...

@pytest.mark.asyncio
async def test_send_429_quota_exceeded_is_classified_retryable_not_skipped():
    # Mock a 429 with body {"name": "daily_quota_exceeded"} and a
    # `retry-after` header. Assert EmailResult.status == EmailStatus.FAILED
    # (never SKIPPED/SUCCESS) and that the result carries the retry-after
    # value somewhere the caller (NotificationGateway) can read — add a
    # `retry_after_seconds: int | None = None` field to `EmailResult`
    # (base.py) if it does not already have an equivalent; confirm by
    # reading `EmailResult` first, this plan does not assume.
    ...

@pytest.mark.asyncio
async def test_send_to_non_allowlisted_recipient_in_staging_is_rejected_loudly():
    # ResendProvider constructed with environment="staging",
    # test_recipient_allowlist=["qa@dentisflow.com"]. Sending to
    # "someone.else@example.com" must raise or return FAILED with an
    # explicit error_message naming the allowlist reason — never silently
    # send and never silently skip.
    ...

def test_health_check_calls_domains_endpoint(respx_mock):
    ...
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `cd backend && python -m pytest tests/test_resend_provider.py -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'app.core.email.providers.resend'`

- [ ] **Step 3: Implement `ResendProvider` in `backend/app/core/email/providers/resend.py`**

Use `httpx.AsyncClient` for the outbound call (project does not currently depend on Resend's own Python SDK — adding a new third-party dependency requires `uv add` + `uv lock`, which this task should do explicitly if the implementer decides the SDK is worth it over raw `httpx`; either choice is acceptable, but if the SDK is added, update `backend/pyproject.toml` and re-run `uv lock` per `CLAUDE.md`'s own instruction that `uv.lock` drift fails CI). `send()` POSTs to `https://api.resend.com/emails` with the standard send payload (`from`, `to`, `subject`, `html`, `text`, `reply_to`, `cc`, `bcc`, `headers`) built from `EmailMessage` — map `EmailMessage.headers` through unchanged (Task elsewhere in SUB-C adds CRLF sanitization at the `EmailMessage` construction boundary, upstream of this provider — do not duplicate that sanitization here). On a 2xx response, read the monthly/daily quota headers (`x-resend-monthly-quota`, `x-resend-daily-quota` where present) and the rate-limit headers (`ratelimit-remaining`, `ratelimit-reset`) and pass them back on the `EmailResult` (extend `EmailResult` with `provider_metadata: dict | None = None` rather than one new field per header — simpler to extend later). On a non-2xx response, classify: `429` → retryable (map `retry-after` header into the result), `401`/`403` → terminal auth failure (log loudly, never retry blindly), anything else → retryable by default, matching `SMTPProvider`'s existing exception-to-`FAILED` mapping style (`smtp.py:129-227`) for consistency. Enforce `test_recipient_allowlist` as the very first check in `send()`, before any network call, when `environment != "production"`.

- [ ] **Step 4: Run tests to verify they pass**

Run: `cd backend && python -m pytest tests/test_resend_provider.py -v`
Expected: PASS

- [ ] **Step 5: Wire into `EmailService` and `config.py`**

In `config.py`, add alongside the existing `EMAIL_SMTP_*` block:
```python
RESEND_API_KEY: SecretStr = SecretStr("")
RESEND_WEBHOOK_SECRET: SecretStr = SecretStr("")
RESEND_SENDING_DOMAIN: str = ""
RESEND_TEST_RECIPIENT_ALLOWLIST: list[str] = []  # comma-separated in env; staging/dev only
```
Also change the existing `EMAIL_SMTP_USER: str = ""` / `EMAIL_SMTP_PASSWORD: str = ""` to `SecretStr` in this same task (closes the "global SMTP creds not SecretStr" defect noted in the audit — do not leave this as a separate PR, it is one-line-adjacent to the fields being added here). Update every current reader of `settings.EMAIL_SMTP_PASSWORD`/`settings.RESEND_API_KEY`-to-be in `service.py` to call `.get_secret_value()` at the point of use, never log the `SecretStr` object directly (it already redacts `repr()`, but callers must not work around that).

In `service.py:_initialize`, add:
```python
elif settings.EMAIL_PROVIDER == "resend":
    self._provider = ResendProvider(
        api_key=settings.RESEND_API_KEY.get_secret_value(),
        webhook_secret=settings.RESEND_WEBHOOK_SECRET.get_secret_value(),
        sending_domain=settings.RESEND_SENDING_DOMAIN,
        default_from_email=settings.EMAIL_FROM_ADDRESS,
        default_from_name=settings.EMAIL_FROM_NAME,
        test_recipient_allowlist=settings.RESEND_TEST_RECIPIENT_ALLOWLIST or None,
        environment=settings.ENVIRONMENT,
    )
```
placed as a new `elif` branch before the existing `else:` (unknown-provider) fallback — do not reorder the existing `console`/`smtp` branches.

Add a new `model_validator` in `config.py`, following the exact shape of `_validate_email_from_address` (`config.py:376-394`): if `ENVIRONMENT == "production"` and `EMAIL_PROVIDER == "resend"` and `RESEND_API_KEY` is empty, raise `ValueError` — the same loud-boot-failure pattern, never a silent console fallback. Also make `EMAIL_PROVIDER`'s default-in-production expectation explicit: if `ENVIRONMENT == "production"` and `EMAIL_PROVIDER` is still `"console"` (the field default), raise the same way — this is the "production must explicitly reject ConsoleProvider as the effective provider" requirement; today's validator only checks the From-address, not the provider choice itself.

- [ ] **Step 6: Extend the existing production-boot test, write a new one, run both**

Extend `backend/tests/test_email_provider_production.py` with: `test_resend_provider_missing_api_key_in_production_refuses_to_boot`, `test_console_provider_in_production_refuses_to_boot` (the new provider-choice check — confirm this doesn't already exist under a different name before adding; the audit found the *console send path* already logs an error and returns FAILED, but confirm whether boot-time rejection of `EMAIL_PROVIDER=console` in production already exists or is new).

Run: `cd backend && python -m pytest tests/test_email_provider_production.py tests/test_resend_provider.py -v`
Expected: PASS, including the pre-existing tests in that file (no regressions)

- [ ] **Step 7: Verify Docker/Coolify/CI surfaces per the product owner's explicit instruction**

Add `RESEND_API_KEY`, `RESEND_WEBHOOK_SECRET`, `RESEND_SENDING_DOMAIN`, `RESEND_TEST_RECIPIENT_ALLOWLIST` to the `environment:` block of `docker-compose.yml`, `docker-compose.prod.yml`, and `docker-compose.coolify.yml`, in the same place the existing `EMAIL_*` vars are forwarded (`docker-compose.yml:127-134` and the equivalent lines in the other two files) — follow the exact `${VAR:-default}` style already there, defaulting to empty strings. Add the four new vars to `.env.example` and `.env.prod.example` with the same explanatory-comment style the existing `EMAIL_*` block already uses. There is currently no CI workflow step that validates email configuration at all (confirmed: `grep -rn -i "email" .github/workflows/*.yml` returns zero hits) — do not add one in this task; flag it explicitly as a gap for `SUB-D` (automated Mailpit/production-config testing) to pick up rather than silently expanding this task's scope.

- [ ] **Step 8: Commit** (prepared, not executed without separate authorization)

```bash
git add backend/app/core/email/providers/resend.py backend/app/core/email/providers/__init__.py \
  backend/app/core/email/service.py backend/app/config.py \
  backend/tests/test_resend_provider.py backend/tests/test_email_provider_production.py \
  docker-compose.yml docker-compose.prod.yml docker-compose.coolify.yml .env.example .env.prod.example
git commit -m "feat(email): add ResendProvider and production-boot enforcement (SUB-A task 1)"
```

---

### Task 2: Webhook idempotency store and suppression table (migrations)

**Files:**
- Create: `backend/app/modules/notifications/migrations/versions/notif_0010_email_webhook_events.py`
- Create: `backend/app/modules/notifications/migrations/versions/notif_0011_email_suppressions.py`
- Modify: `backend/app/modules/notifications/models.py` (new `EmailWebhookEvent`, `EmailSuppression` models)
- Test: `backend/tests/modules/notifications/test_email_webhook_models.py`

**Interfaces:**
- Produces: `EmailWebhookEvent(id: UUID, provider: str, event_id: str, event_type: str, processed_at: datetime, raw_payload: dict)` — table `email_webhook_events`, **unique constraint on `(provider, event_id)`** (not `event_id` alone — a future second provider's IDs are not guaranteed globally unique). `EmailSuppression(id: UUID, clinic_id: UUID | None, email_address: str, reason: str, created_at: datetime)` — table `email_suppressions`, `reason` one of `"bounce" | "complaint" | "manual"` (plain `String`, not a DB enum, matching this codebase's existing convention of string-typed status columns like `CommunicationMessage.status`). Index on `(email_address)` for the suppression-check query Task 4 adds.

Confirmed by reading `communication_messages` directly: `provider_message_id` **already exists** (`models.py`, `String(255)`) — no migration needed for it, contrary to an earlier open question in the coordinator's plan. Do not add it again.

- [ ] **Step 1: Write the failing test**

```python
# backend/tests/modules/notifications/test_email_webhook_models.py
@pytest.mark.asyncio
async def test_webhook_event_unique_per_provider_and_event_id(db_session):
    first = EmailWebhookEvent(provider="resend", event_id="msg_abc", event_type="email.delivered", raw_payload={})
    db_session.add(first)
    await db_session.commit()
    dup = EmailWebhookEvent(provider="resend", event_id="msg_abc", event_type="email.delivered", raw_payload={})
    db_session.add(dup)
    with pytest.raises(IntegrityError):
        await db_session.commit()

@pytest.mark.asyncio
async def test_suppression_allows_null_clinic_id_for_platform_wide(db_session):
    row = EmailSuppression(clinic_id=None, email_address="bounced@example.com", reason="bounce")
    db_session.add(row)
    await db_session.commit()  # must not raise
```

- [ ] **Step 2: Run to verify failure**

Run: `cd backend && python -m pytest tests/modules/notifications/test_email_webhook_models.py -v`
Expected: FAIL — `ImportError`, models don't exist yet

- [ ] **Step 3: Add the two models to `models.py` and write both migrations**

Follow this file's own established conventions exactly (UUID PKs via `uuid4` default, `TimestampMixin` for `created_at`/`updated_at` where the model needs both — `EmailWebhookEvent.processed_at` is a distinct field from `created_at`, keep both). Both migrations go on the `notifications` Alembic branch (`branch_labels` already set for this module — follow `notif_0009_manual_review_resolution.py` as the template for a new additive migration on this branch, including its `down_revision` chaining to the current head).

- [ ] **Step 4: Run to verify pass**

Run: `cd backend && docker-compose exec backend python -m app.cli db upgrade && python -m pytest tests/modules/notifications/test_email_webhook_models.py -v`
Expected: migration applies cleanly, both tests PASS

- [ ] **Step 5: Alembic round-trip check**

Run: `cd backend && python -m pytest tests/test_alembic_model_parity.py tests/test_alembic_roundtrip.py -v` (exact test file names per this project's own migration-safety convention — confirm the exact names by listing `backend/tests/test_alembic*` first; the Reconciliation Ledger's §6.46 entry names `test_alembic_model_parity.py` as the live-schema-vs-`Base.metadata` diff check and an "`alembic_roundtrip`" set covering the whole 61-module graph — use whichever exact test invocation that entry's own verification command used.)
Expected: PASS, zero regressions elsewhere in the migration graph

- [ ] **Step 6: Commit** (prepared, not executed without separate authorization)

```bash
git add backend/app/modules/notifications/models.py \
  backend/app/modules/notifications/migrations/versions/notif_0010_email_webhook_events.py \
  backend/app/modules/notifications/migrations/versions/notif_0011_email_suppressions.py \
  backend/tests/modules/notifications/test_email_webhook_models.py
git commit -m "feat(notifications): add email_webhook_events and email_suppressions tables (SUB-A task 2)"
```

---

### Task 3: Signed, idempotent Resend webhook endpoint

**Files:**
- Create: `backend/app/modules/notifications/public_router.py` — add a new route (extend the existing file, do not create a second public router module)
- Create: `backend/app/core/email/webhook_verify.py` (signature verification helper, kept separate from the route handler so it can be unit-tested without FastAPI's `TestClient`)
- Test: `backend/tests/test_resend_webhook.py`

**Interfaces:**
- Consumes: `EmailWebhookEvent`, `EmailSuppression` (Task 2), `NotificationGateway.record_delivery_status` (Task 4's extended version — this task's tests should be written against Task 4's *planned* signature; implement Task 4 first if the ordering turns out cleaner, noting the dependency here explicitly rather than silently reordering without a note).
- Produces: `verify_resend_signature(secret: str, svix_id: str, svix_timestamp: str, raw_body: bytes, svix_signature_header: str) -> bool` in `webhook_verify.py`. Route: `POST /api/v1/notifications/public/resend-webhook`.

**Before writing the handler**, fetch and read Resend's current webhook documentation (`https://resend.com/docs/webhooks/verify-webhooks-requests` and the event-types reference) to confirm: (a) the exact three header names (`svix-id`, `svix-timestamp`, `svix-signature` were confirmed this session, but the implementer must re-confirm against live docs since this plan may be executed well after Dec 2 2026), (b) whether Resend's secret is prefixed `whsec_` and base64-encoded beneath that prefix (standard Svix convention — confirm, do not assume), (c) the exact JSON shape of `data` for `email.bounced` and `email.complained` specifically — **this session's research found Resend's docs describe `email.bounced` as "the recipient's mail server permanently rejected the email" without a confirmed hard/soft distinction in the payload; do not invent a `bounce_type` field that may not exist.** Parse defensively: always extract `type` and `data.email_id` (present on every email event per Resend's documented envelope shape), log the full `raw_payload` into `EmailWebhookEvent` regardless, and only branch additional logic on fields confirmed present by this step's own doc-read.

- [ ] **Step 1: Write the failing tests**

```python
# backend/tests/test_resend_webhook.py
async def test_valid_signature_accepted(client, db_session):
    # Construct a real payload, sign it with the test webhook secret using
    # the same algorithm verify_resend_signature implements, POST it,
    # assert 200 and that an EmailWebhookEvent row was created.
    ...

async def test_invalid_signature_rejected(client):
    # Same payload, tampered signature header -> 401, no EmailWebhookEvent
    # row created (verify this with a DB query, not just the status code).
    ...

async def test_replayed_event_id_is_idempotent_noop(client, db_session):
    # POST the same (svix-id, payload) twice with valid signatures both
    # times. Assert exactly one EmailWebhookEvent row exists after both,
    # and that record_delivery_status's side effect (communication_messages
    # status change) only happened once — assert on updated_at not
    # changing between the two requests, not just row count.
    ...

async def test_unrecognized_event_type_is_acknowledged_not_crashed(client):
    # type: "email.some_future_event_this_code_has_never_seen" -> 200,
    # EmailWebhookEvent row created with that raw type, no exception.
    ...

async def test_bounced_event_creates_suppression_row(client, db_session):
    ...

async def test_complained_event_creates_suppression_row(client, db_session):
    ...
```

- [ ] **Step 2: Run to verify failure**

Run: `cd backend && python -m pytest tests/test_resend_webhook.py -v`
Expected: FAIL — route/module don't exist

- [ ] **Step 3: Implement `verify_resend_signature` and the route**

The route reads the **raw request body** (`await request.body()`, before any Pydantic parsing — signature verification must happen against the exact bytes Resend sent, matching the pattern already established in `whatsapp_kapso`'s webhook at `router.py:195-197`, which reads `raw` before verifying). On success: insert into `email_webhook_events` first inside the same transaction as the state update (so a crash between verification and processing cannot silently drop the event without a trace) — on a unique-constraint violation on `(provider, event_id)`, catch it, return 200 immediately without reprocessing (idempotent no-op, satisfies Review Focus #2). Then branch on `type`: `email.delivered`/`email.opened` → `record_delivery_status(..., status="delivered")`; `email.bounced` → `record_delivery_status(..., status="bounced")` (new status, Task 4) + insert `EmailSuppression(reason="bounce")`; `email.complained` → same shape with `reason="complaint"`; anything else → acknowledge (200) and do nothing further. Resolve `clinic_id` for the `record_delivery_status` call by looking up the `CommunicationMessage` row via `provider_message_id` first (the webhook payload itself has no clinic context — `data.email_id` is the only correlation key) — do not attempt to decode clinic identity out of the webhook payload itself.

- [ ] **Step 4: Run to verify pass**

Run: `cd backend && python -m pytest tests/test_resend_webhook.py -v`
Expected: PASS

- [ ] **Step 5: Rate-limit the public endpoint**

Add `@limiter.limit(...)` matching the existing public-route convention (`core/auth/router.py`'s `limiter`, same import other public routes already use) — a public webhook endpoint with no auth beyond signature verification is itself a target; a generous but present limit (e.g. `120/minute`, matching the order of magnitude of `whatsapp_kapso`'s own webhook limit — confirm that exact number by reading `test_webhook_rate_limit.py` before picking one, don't invent a number unrelated to this codebase's existing precedent) prevents it from becoming an amplification vector.

- [ ] **Step 6: Run full notifications test suite for regressions**

Run: `cd backend && python -m pytest tests/test_notifications_gateway.py tests/test_resend_webhook.py tests/modules/whatsapp_kapso/test_webhook.py -v`
Expected: PASS, zero regressions in the existing WhatsApp webhook (shares `record_delivery_status`)

- [ ] **Step 7: Commit** (prepared, not executed without separate authorization)

```bash
git add backend/app/modules/notifications/public_router.py backend/app/core/email/webhook_verify.py backend/tests/test_resend_webhook.py
git commit -m "feat(email): signed, idempotent Resend delivery webhook (SUB-A task 3)"
```

---

### Task 4: Extend `record_delivery_status` with bounce/complaint and never-regress ordering

**Files:**
- Modify: `backend/app/modules/notifications/gateway.py:570-628` (`record_delivery_status`)
- Modify: `backend/app/modules/notifications/models.py` — `CommunicationMessage.status` comment/docstring only (the column is already a free-form `String(20)`, no migration needed to add new string values `bounced`/`complained`)
- Test: `backend/tests/test_notifications_gateway.py` (extend)

**Interfaces:**
- Consumes: the existing `record_delivery_status(db, clinic_id, provider_message_id, status, *, commit=True)` signature — **unchanged signature**, only the accepted `status` values and internal ordering logic change, so the WhatsApp call sites (`whatsapp_kapso/router.py:258`, `whatsapp_kapso/service.py:465`) need zero modification.
- Produces: an internal `_STATUS_RANK` ordering (e.g. `{"sent": 0, "delivered": 1, "read": 2, "failed": 1, "bounced": 1, "complained": 1}` — `read` strictly after `delivered`; `failed`/`bounced`/`complained` are terminal and equal-rank to `delivered` since any of them can legitimately be the final word on a message that was briefly marked delivered before a late bounce, but a `delivered` arriving after a terminal failure must NOT un-fail it). Exact rank table is this task's own design decision — write it down in a comment next to `_STATUS_RANK`, since Review Focus #3 depends on it being correct and visible to the next reader, not implicit in a chain of `if` statements the way the current, smaller version is.

- [ ] **Step 1: Write the failing tests**

```python
# in backend/tests/test_notifications_gateway.py
@pytest.mark.asyncio
async def test_bounced_status_is_accepted_and_terminal(db_session, ...):
    # queued -> sent -> record_delivery_status(..., status="bounced")
    # asserts final status == "bounced"
    ...

@pytest.mark.asyncio
async def test_delivered_after_bounced_does_not_regress(db_session, ...):
    # record_delivery_status(..., status="bounced") then
    # record_delivery_status(..., status="delivered") on the same row —
    # asserts final status is still "bounced", not overwritten.
    ...

@pytest.mark.asyncio
async def test_complained_after_delivered_is_accepted(db_session, ...):
    # a complaint arriving after delivery is a legitimate later-terminal
    # state, not a regression — asserts it DOES apply.
    ...

@pytest.mark.asyncio
async def test_duplicate_same_status_webhook_does_not_republish_event(db_session, ...):
    # calling record_delivery_status twice with the identical status
    # (simulating two webhook deliveries that both already got deduped
    # upstream by email_webhook_events, but defense-in-depth here too)
    # must only publish NOTIFICATION_DELIVERED once — assert on a mock/spy
    # of NotificationGateway._publish call count, not just final state.
```

- [ ] **Step 2: Run to verify failure**

Run: `cd backend && python -m pytest tests/test_notifications_gateway.py -k "bounced or complained or regress" -v`
Expected: FAIL — current code has no `bounced`/`complained` branch, treats unknown status as a no-op (confirm this by reading the current `elif` chain — if it currently does something else for an unrecognized string, document the actual current behavior here rather than assuming)

- [ ] **Step 3: Implement the rank table and rewrite the status-branch logic**

Replace the current `if/elif` chain (`gateway.py:608-619`) with a lookup against `_STATUS_RANK`, applying the new status only when `_STATUS_RANK[new_status] >= _STATUS_RANK[msg.status]` (using the row's *current* status, matching the existing lock-then-compare pattern already in this function — the `with_for_update()` lock is already correct for this, no change needed there). Keep the existing `delivered_at`/`read_at` timestamp-setting behavior exactly as-is for those two statuses; add `msg.error_message` population for `bounced`/`complained` (e.g. `"Bounced: see email_suppressions"`) so the existing `GET /logs` endpoint's `error_message` column (already surfaced to the frontend per the audit) shows something meaningful without any frontend change.

- [ ] **Step 4: Run to verify pass**

Run: `cd backend && python -m pytest tests/test_notifications_gateway.py -v`
Expected: PASS, full file, zero regressions in the existing A1/A1c/A7/A2-era tests this file already carries

- [ ] **Step 5: Commit** (prepared, not executed without separate authorization)

```bash
git add backend/app/modules/notifications/gateway.py backend/tests/test_notifications_gateway.py
git commit -m "feat(notifications): bounce/complaint states with non-regressing delivery ordering (SUB-A task 4)"
```

---

### Task 5: Local usage accounting, distinguished from provider-reported quota

**Files:**
- Create: `backend/app/modules/notifications/usage.py`
- Modify: `backend/app/modules/notifications/router.py` (new read-only endpoint, e.g. `GET /notifications/email-usage`)
- Test: `backend/tests/test_email_usage.py`

**Interfaces:**
- Produces: `get_local_email_usage(db, clinic_id, since: datetime) -> EmailUsageSummary` (counts `communication_messages` rows where `channel="email"`, grouped by status, in the window) and `EmailUsageSummary` Pydantic model with two clearly-labeled sub-sections: `local_counts: dict[str, int]` (source: our own DB, always available, any provider) and `provider_reported: dict | None` (source: the most recent Resend response headers captured in Task 1's `EmailResult.provider_metadata`, `None` whenever the active provider isn't Resend or no send has happened yet in the process — this field is explicitly best-effort and process-local, not a guarantee of the account's true current quota; document this caveat directly in the Pydantic field's docstring, not just here).

- [ ] **Step 1: Write the failing test**

```python
# backend/tests/test_email_usage.py
async def test_local_usage_counts_by_status(db_session, ...):
    # seed a few communication_messages rows with different statuses,
    # assert get_local_email_usage returns correct per-status counts
    # scoped to the given clinic_id only (cross-tenant row must not count).
    ...

async def test_provider_reported_is_none_when_provider_not_resend():
    ...
```

- [ ] **Step 2: Run to verify failure**

Run: `cd backend && python -m pytest tests/test_email_usage.py -v`
Expected: FAIL — module doesn't exist

- [ ] **Step 3: Implement `usage.py` and the endpoint**

`GET /notifications/email-usage` behind `require_permission("notifications.settings.read")` (reuse the existing permission, do not invent a new one for a read-only diagnostic view), scoped by `ctx.clinic_id` per this project's mandatory multi-tenancy rule (`CLAUDE.md`: every query filters by `clinic_id`). Returns `ApiResponse[EmailUsageSummary]`.

- [ ] **Step 4: Run to verify pass**

Run: `cd backend && python -m pytest tests/test_email_usage.py -v`
Expected: PASS

- [ ] **Step 5: Commit** (prepared, not executed without separate authorization)

```bash
git add backend/app/modules/notifications/usage.py backend/app/modules/notifications/router.py backend/tests/test_email_usage.py
git commit -m "feat(notifications): local email usage accounting, distinct from provider-reported quota (SUB-A task 5)"
```

---

### Task 6: Live sandbox verification (guarded, authorized recipients only)

**Files:**
- Create: `backend/tests/integration/test_resend_live_sandbox.py`

**Interfaces:**
- Consumes: `ResendProvider` (Task 1), `settings.RESEND_TEST_RECIPIENT_ALLOWLIST`.

- [ ] **Step 1: Write the guarded test**

```python
# backend/tests/integration/test_resend_live_sandbox.py
import os
import pytest

pytestmark = pytest.mark.skipif(
    not os.environ.get("RESEND_LIVE_TEST_RECIPIENT"),
    reason="live Resend sandbox test requires RESEND_LIVE_TEST_RECIPIENT "
           "to be set to an explicitly authorized test address; never runs "
           "in ordinary CI or unattended test runs",
)

@pytest.mark.asyncio
async def test_real_send_to_authorized_recipient_only():
    recipient = os.environ["RESEND_LIVE_TEST_RECIPIENT"]
    assert recipient in settings.RESEND_TEST_RECIPIENT_ALLOWLIST, (
        "refusing to send: recipient not in the configured allowlist"
    )
    # real ResendProvider().send(...) call, asserts EmailStatus.SUCCESS
    ...
```

- [ ] **Step 2: Do not run this automatically.** This test is excluded from the default `pytest` collection path by its own `skipif` and must only be run manually, by a human, with `RESEND_LIVE_TEST_RECIPIENT` exported to an address that person has explicitly authorized for this purpose. Document this in a one-line comment at the top of the file. This plan's own execution must NOT set that environment variable or run this file — it exists for a human to run later, outside this plan's automated steps.

- [ ] **Step 3: Commit** (prepared, not executed without separate authorization)

```bash
git add backend/tests/integration/test_resend_live_sandbox.py
git commit -m "test(email): guarded live Resend sandbox test, manual-only (SUB-A task 6)"
```

---

## Self-Review Notes (completed by the plan author)

1. **Spec coverage**: every SUB-A bullet from the Email Integration Plan maps to a task — provider (1), domain/sender/reply-to config (1, via `EmailMessage.reply_to` already present + `RESEND_SENDING_DOMAIN`), health checks (1), message-ID persistence (confirmed already exists, no task needed), webhook + signature + replay + idempotent processing (2, 3), delivery/bounce/complaint tracking (3, 4), rate-limit/quota handling (1 classification, 5 accounting), suppression (2 table, 3 population), retry classification (1), secure error reporting (1, 3 — never logging secrets).
2. **Step scan**: no step says "handle appropriately" without naming the exact behavior; Task 3's doc-read requirement is explicit about what to verify and what NOT to invent (bounce sub-type), rather than leaving it as an unmentioned assumption.
3. **Type consistency**: `record_delivery_status`'s signature is explicitly called out as unchanged across Tasks 3 and 4 so neither task's author invents a divergent call shape. `ResendProvider`'s constructor parameter names in Task 1 are the ones Task 1's own tests use — no renaming between steps.
4. **Review Focus**: all five items each have an owning test (malformed payload → Task 3 step 1's fourth test; replay → Task 3's third test; out-of-order → Task 4's second/third tests; 429-on-mandatory-email → Task 1's second test plus Task 4's terminal-status handling; missing-key-in-prod → Task 1's sixth step).
5. **Proportion**: six tasks against a nine-bullet spec section is proportionate; no task's code body is written out in full — only signatures, exact config keys, and the specific values (rank table shape, header names, status strings) the spec and prior investigation pin down.

**Open items flagged for the coordinator**, not resolved unilaterally here:
- Whether to add Resend's official Python SDK as a dependency vs. raw `httpx` is left as an implementer choice in Task 1 Step 3, with the `uv lock` consequence spelled out either way.
- The exact webhook rate-limit number in Task 3 Step 5 should mirror `whatsapp_kapso`'s own existing webhook limit once the implementer reads it — not guessed here.
- Task 2 Step 5's exact Alembic verification command names should be confirmed against `backend/tests/test_alembic*` at execution time; this plan names the ledger's own description of them rather than guaranteeing the literal filenames.
