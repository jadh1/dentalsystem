# Email Direct-Send Consolidation (SUB-H) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Route the Verifactu module's rejected-record admin alert through the `NotificationGateway` outbox (retry/dedup/audit, and future Resend delivery-status tracking) instead of calling `email_service.send_templated()` directly, while preserving its existing 30-minute-per-clinic throttle semantics exactly. Leave the password-reset direct-send path unchanged, with the investigation and rationale for that decision recorded here.

**Architecture:** `verifactu/tasks.py::_notify_rejected` keeps its existing row-locked, 30-minute throttle check against `VerifactuSettings.last_rejected_alert_at` as the gate; only the final per-admin delivery call changes from a direct `email_service.send_templated()` to a `NotificationGateway.enqueue()` call so the send gets outbox retry, `dedup_key`-based idempotency, and (once SUB-A lands) real delivery-status tracking. No change to `hook.py`, the hash-chain invariant, or any AEAT-facing behavior.

**Tech Stack:** Python 3.11+, FastAPI, SQLAlchemy 2.0 (async), existing `NotificationGateway`/`communication_messages` outbox, pytest-asyncio.

**Spec:** Email Integration Plan (conversational, Dec 2 2026 authorization) — SUB-H section. Companion audit: Email Infrastructure Audit (conversational).

## Global Constraints

- No push, deploy, release tag, or production-activation action.
- No credential exposure in logs, tests, or committed files.
- No commit without separate explicit authorization beyond this plan's approval.
- Do not expand AEAT/compliance functionality — this plan touches delivery mechanism only, never VeriFactu business logic, XML, or hash-chain behavior.
- Preserve the chained-hash invariant and every existing security semantic of password reset (identity-level, global-provider-only, 30-minute JWT, single-use via `token_version`).
- `verifactu` manifest `category` is `"official"` (`backend/app/modules/verifactu/__init__.py`) — this is in-scope shared-architecture maintenance, not an excluded country-specific feature expansion.

## Review Focus

- A single AEAT batch response rejecting 50 records for one clinic in the same tick must still produce exactly one admin email, not up to 50 — the existing throttle collapses N rejections into 1 email today; a naive per-record gateway `enqueue()` call must not regress this by accident (e.g. via per-record `dedup_key`s that don't collide).
- The existing "one admin failing must not block others" behavior (`tasks.py:176-181`, a bare `except Exception` per admin) must survive the switch to `enqueue()` — a gateway enqueue failure for admin A must not prevent enqueueing for admin B.
- `settings.last_rejected_alert_at` must only be updated (and the throttle-gating commit only happen) after the enqueue calls are issued, matching current ordering — a crash between enqueue and the timestamp update must not either double-throttle (never alert again) or double-send (throttle window reset without ever having enqueued).
- The row lock (`with_for_update()` on `VerifactuSettings`) must still be held across the same critical section it is today — moving to `enqueue()` must not accidentally release the lock early or extend it across a network call (the gateway's `enqueue()` only `flush()`es, never commits or calls the network, per the existing architecture — confirm this holds for the new call site too).
- `on_rejected_event`'s synchronous bus-adapter wrapper (`asyncio.get_running_loop()` / `asyncio.run()` fallback) must continue to work unchanged — this plan does not touch event-bus wiring, only what happens inside `_notify_rejected`.

---

## Investigation record (completed before any task below — do not re-derive)

- **`_notify_rejected` (`backend/app/modules/verifactu/tasks.py:111-185`), read in full.** Already passes `db=db, clinic_id=clinic_id` into `email_service.send_templated()` (line 173-174) — tenant isolation is already correct; the gap is narrower than "tenant isolation," it is: (a) no outbox retry/dedup/audit, (b) no future Resend delivery-status tracking. The throttle is a row-locked, 30-minute-per-clinic gate on `VerifactuSettings.last_rejected_alert_at` — checked once per event (lines 135-140), not per-admin, and the timestamp is written once after the per-admin send loop (lines 183-185), still inside the same `with_for_update()` session/lock.
- **`hook.py`, read in full.** `VerifactuHook` (the hash-chain-sensitive path: `validate_before_issue`, `on_invoice_issued`/`_build_record`, `regenerate_record`, `can_edit_billing_party`) has zero interaction with `_notify_rejected` or email delivery of any kind. Confirmed: this consolidation is fully isolated from the chained-hash invariant. `CLAUDE.md`'s "Gotchas" section names the invariant only in connection with `on_invoice_issued`'s synchronous `BillingComplianceHook` registration — unaffected by this plan.
- **`communication_messages` schema (`backend/app/modules/notifications/models.py:325-420`).** `clinic_id: Mapped[UUID] = mapped_column(ForeignKey("clinics.id"), index=True)` — **NOT NULL**, no default. `dedup_key` is unique only via a partial index scoped `(clinic_id, dedup_key) WHERE dedup_key IS NOT NULL` — every row in this table requires a real clinic.
- **Password-reset path (`backend/app/core/auth/router.py:760-798`) and `service.py:308-314`'s own documented rationale**, read in full. Deliberate design: a `User` can hold `ClinicMembership` rows in zero, one, or many clinics; there is no principled "the" clinic to attribute a password-reset send to, and the system already refuses to let a per-clinic `disabled`/`invalid_config` SMTP override block identity-level mail (this is the exact behavior bugs A1/A1c/A7 fixed — a clinic must never be able to silently block another tenant's or a cross-clinic user's security email by misconfiguring its own SMTP). On failure, the current code already logs (`logger.warning(..., exc_info=True)`, line 796) and swallows the exception so the enumeration-safe 202 response is unaffected; the user's own self-service retry is simply submitting `/forgot-password` again (rate-limited `10/hour` at the route, confirmed at `router.py` decorator above this handler).

### Recommendation on reusing the outbox for password reset — do not do it

**Not safe or worth it to route password-reset through `communication_messages`.** Making `clinic_id` nullable to accommodate one identity-level sender would ripple into: the dedup partial-unique-index semantics (multiple `NULL` clinic_ids never collide under Postgres `UNIQUE`, silently defeating idempotency for this path only), every admin-facing log/list view that assumes a clinic to scope and permission-check against (`notifications.logs.read` is clinic-scoped RBAC), the dispatcher's per-clinic SMTP-override resolution (which must stay bypassed for this path, requiring a new conditional exactly where the bypass logic already lives today, net zero simplification), and retry/backoff bookkeeping that has no clinic-scoped settings row to throttle against. The blast radius is broad; the benefit is narrow — a password-reset token already expires in 30 minutes and the self-service retry (re-submit forgot-password) is simpler and faster for a user than waiting out a queued retry would be anyway. **Decision: leave password-reset exactly as-is.** The one incremental, low-risk improvement worth doing — a single immediate retry with short backoff around the existing direct `email_service.send()` call before logging and giving up — is included as Task 2 below, entirely inside the existing direct-send path, no schema or architecture change.

---

### Task 1: Route Verifactu rejected-record alerts through the gateway outbox

**Files:**
- Modify: `backend/app/modules/verifactu/tasks.py:111-185` (`_notify_rejected`)
- Test: `backend/tests/modules/verifactu/test_rejected_alert_gateway.py` (new)

**Interfaces:**
- Consumes: `app.modules.notifications.gateway.NotificationGateway.enqueue(db, clinic_id: UUID, channel: str, template_key: str, context: dict, to_email: str, to_name: str | None, dedup_key: str | None, subject: str | None = None, locale: str = "es") -> None` — **confirm this exact signature against the current `gateway.py` source before writing the test** (the audit's citations give line numbers but not the full parameter list; read `gateway.py`'s `enqueue` definition directly as the first step of this task, before writing anything, and adjust the call below to match reality rather than guessing).
- Produces: nothing consumed by a later task in this plan.

- [ ] **Step 1: Read `NotificationGateway.enqueue`'s real current signature**

Open `backend/app/modules/notifications/gateway.py` and read the `enqueue` method in full (both its signature and its first ~20 lines of body) to confirm parameter names, defaults, and what it does with `dedup_key`. Do not proceed to Step 2 until this is confirmed against the live source — the audit's own citations are line-number pointers, not a verified signature.

- [ ] **Step 2: Write the failing test proving one email per throttle window, not one per record**

```python
# backend/tests/modules/verifactu/test_rejected_alert_gateway.py
import pytest
from datetime import UTC, datetime, timedelta
from uuid import uuid4

from app.modules.notifications.models import CommunicationMessage
from app.modules.verifactu.tasks import _notify_rejected


@pytest.mark.asyncio
async def test_batch_of_rejections_in_one_window_enqueues_one_message_per_admin(
    db_session, clinic_with_admin, verifactu_settings_enabled,
):
    """50 rejection events for the same clinic inside the 30-min throttle
    window must still produce exactly one queued email per admin, routed
    through the outbox (not a direct send)."""
    clinic_id = clinic_with_admin.id
    for i in range(50):
        await _notify_rejected({
            "clinic_id": str(clinic_id),
            "serie_numero": f"F-{i}",
            "codigo_error": "123",
            "descripcion_error": "Error de prueba",
        })

    result = await db_session.execute(
        CommunicationMessage.__table__.select().where(
            CommunicationMessage.clinic_id == clinic_id,
            CommunicationMessage.template_key == "verifactu_record_rejected",
        )
    )
    rows = result.fetchall()
    # one admin in clinic_with_admin fixture -> exactly one row, not 50
    assert len(rows) == 1


@pytest.mark.asyncio
async def test_one_admin_failing_does_not_block_another(
    db_session, clinic_with_two_admins, verifactu_settings_enabled, monkeypatch,
):
    """Existing per-admin isolation (tasks.py's bare except per admin) must
    survive the switch to gateway.enqueue()."""
    from app.modules.notifications import gateway as gateway_module

    calls = []
    original_enqueue = gateway_module.NotificationGateway.enqueue

    async def flaky_enqueue(self, *args, **kwargs):
        calls.append(kwargs.get("to_email") or args)
        if len(calls) == 1:
            raise RuntimeError("simulated enqueue failure for first admin")
        return await original_enqueue(self, *args, **kwargs)

    monkeypatch.setattr(gateway_module.NotificationGateway, "enqueue", flaky_enqueue)

    await _notify_rejected({
        "clinic_id": str(clinic_with_two_admins.id),
        "serie_numero": "F-1",
        "codigo_error": "123",
        "descripcion_error": "Error de prueba",
    })

    assert len(calls) == 2  # both admins attempted despite the first raising
```

Note: `clinic_with_admin`, `clinic_with_two_admins`, and `verifactu_settings_enabled` are new fixtures this task adds to a local `conftest.py` under `backend/tests/modules/verifactu/` if they don't already exist there — check first; reuse existing clinic/admin fixtures from `backend/tests/conftest.py` if equivalent ones are already present, rather than duplicating.

- [ ] **Step 3: Run tests to verify they fail**

Run: `docker-compose exec backend python -m pytest backend/tests/modules/verifactu/test_rejected_alert_gateway.py -v`
Expected: FAIL (no such test file ran before; `_notify_rejected` still calls `email_service.send_templated` directly, so the `CommunicationMessage` query in test 1 returns 0 rows, and test 2's `enqueue` is never called).

- [ ] **Step 4: Replace the direct send with a gateway enqueue in `_notify_rejected`**

In `backend/app/modules/verifactu/tasks.py`, inside the `for admin in admins:` loop (currently lines 163-181), replace the `try: await email_service.send_templated(...)` block with a call to `NotificationGateway.enqueue(...)` using the signature confirmed in Step 1, passing the same `ctx`, `template_key="verifactu_record_rejected"`, `locale="es"`, `to_email=admin.email`, `to_name=admin.full_name`, and a `dedup_key` that scopes to **the throttle window, not the individual record** — e.g. derived from `clinic_id` + the throttle window's start timestamp (not from `payload.get("record_id")`, which would defeat the one-email-per-window property under test). Keep the existing `except Exception: logger.exception(...)` wrapping the enqueue call, preserving the "one admin failing must not block others" behavior. Remove the now-unused `email_service` import if nothing else in the file uses it (`grep -n email_service backend/app/modules/verifactu/*.py` to confirm before removing).

- [ ] **Step 5: Run tests to verify they pass**

Run: `docker-compose exec backend python -m pytest backend/tests/modules/verifactu/test_rejected_alert_gateway.py -v`
Expected: PASS

- [ ] **Step 6: Run the full existing Verifactu test suite for regressions**

Run: `docker-compose exec backend python -m pytest backend/tests/modules/verifactu/ backend/tests/test_billing*.py -v`
Expected: PASS, zero regressions (the hash-chain/billing-hook tests are unrelated to this change per the investigation above, but must still pass).

- [ ] **Step 7: Commit — DO NOT RUN. Hold for explicit separate authorization per Global Constraints.**

```bash
git add backend/app/modules/verifactu/tasks.py backend/tests/modules/verifactu/test_rejected_alert_gateway.py
git commit -m "fix: route Verifactu rejected-record alerts through the notification outbox"
```

---

### Task 2: Add a single immediate retry to the password-reset direct-send path

**Files:**
- Modify: `backend/app/core/auth/router.py:784-796`
- Test: `backend/tests/test_forgot_password.py` (existing file — add to it)

**Interfaces:**
- Consumes: `app.core.email.service.email_service.send_templated(...)` (unchanged signature).
- Produces: nothing consumed elsewhere in this plan.

- [ ] **Step 1: Write the failing test**

```python
# backend/tests/test_forgot_password.py (add to existing file)
@pytest.mark.asyncio
async def test_forgot_password_retries_once_on_transient_send_failure(
    client, db_session, existing_user, monkeypatch,
):
    """A single transient SMTP failure must be retried once before giving
    up; the endpoint's 202 response is unaffected either way (enumeration
    safety already covered by existing tests in this file)."""
    from app.core.email import service as email_service_module

    attempts = []
    original = email_service_module.EmailService.send_templated

    async def flaky_send_templated(self, *args, **kwargs):
        attempts.append(1)
        if len(attempts) == 1:
            raise RuntimeError("simulated transient SMTP failure")
        return await original(self, *args, **kwargs)

    monkeypatch.setattr(
        email_service_module.EmailService, "send_templated", flaky_send_templated
    )

    response = await client.post(
        "/api/v1/auth/forgot-password", json={"email": existing_user.email}
    )
    assert response.status_code == 202
    assert len(attempts) == 2  # first failed, second (the retry) succeeded
```

- [ ] **Step 2: Run test to verify it fails**

Run: `docker-compose exec backend python -m pytest backend/tests/test_forgot_password.py::test_forgot_password_retries_once_on_transient_send_failure -v`
Expected: FAIL (`len(attempts) == 1`, no retry exists yet).

- [ ] **Step 3: Implement one retry with short backoff around the existing send call**

In `backend/app/core/auth/router.py`, wrap the existing `try: await email_service.send_templated(...)` block (lines 786-796) so that on the first `Exception`, it waits briefly (`asyncio.sleep(0.5)`) and attempts exactly once more before falling through to the existing `logger.warning(..., exc_info=True)` on a second failure. Keep the outer behavior identical on total failure (still logs and swallows, still returns the same 202). Do not introduce a loop or a third attempt — the Review Focus above and Global Constraints call for exactly one retry, not a general retry policy; a password-reset token's own 30-minute lifetime makes further retries low-value, consistent with the Task-0 investigation's recommendation not to build outbox-style durable retry for this path.

- [ ] **Step 4: Run test to verify it passes**

Run: `docker-compose exec backend python -m pytest backend/tests/test_forgot_password.py::test_forgot_password_retries_once_on_transient_send_failure -v`
Expected: PASS

- [ ] **Step 5: Run the full existing forgot-password/reset-password suite for regressions**

Run: `docker-compose exec backend python -m pytest backend/tests/test_forgot_password.py backend/tests/test_reset_password.py backend/tests/test_set_password_race.py -v`
Expected: PASS, zero regressions.

- [ ] **Step 6: Commit — DO NOT RUN. Hold for explicit separate authorization per Global Constraints.**

```bash
git add backend/app/core/auth/router.py backend/tests/test_forgot_password.py
git commit -m "fix: retry password-reset email once on transient send failure"
```

---

## Self-Review

1. **Spec coverage:** SUB-H's two asks from the Email Integration Plan — fold verifactu's direct-send into the gateway (Task 1), and investigate/decide on password-reset reuse of the outbox (Task 0 investigation + Task 2's small improvement in lieu of a full migration) — are both covered.
2. **Step scan:** Every step names an exact file, exact test behavior, or exact command. Task 1 Step 1 is deliberately a read-and-confirm step rather than a guessed signature, because the audit's own citations did not include the full `enqueue()` parameter list — this is an honest gap in available information, not a decision deferred that should have been made.
3. **Type consistency:** `dedup_key` semantics (per-throttle-window, not per-record) is stated once in Task 1 Step 4 and is the only place it's defined — no later task depends on a different dedup_key shape.
4. **Review Focus:** all five items above have an owning task and test (items 1-4 → Task 1's two tests; item 5 → Task 1 Step 4's instruction not to touch bus-adapter wiring, verified by Task 1 Step 6's full-suite regression run).
5. **Proportion:** two tasks, each with one or two tests; no task body duplicates logic the signature/test already determines. Proportionate to a two-file, low-risk consolidation — this is intentionally the smallest of the nine subsystem plans.
