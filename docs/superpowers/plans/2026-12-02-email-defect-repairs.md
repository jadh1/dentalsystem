# Email Defect Repairs (SUB-C) Implementation Plan

> **STATUS (2026-12-02): COMPLETE AND MERGED.** All 6 tasks implemented and
> committed on `worktree-email-sub-c` (8 commits, through `c7324427`), then
> merged into `main` as `e3cfc3a7`. A migration-ID collision with Phase 3's
> independently-authored `notif_0010` was found and resolved at merge time —
> SUB-C's `notif_0010`/`notif_0011` renumbered to `notif_0011`/`notif_0012`.
> 276 tests passing post-merge, single clean Alembic head. See
> `RECONCILIATION_PROGRESS_LEDGER.md` §6.50 for the full merge record.

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Repair the six code-level defects confirmed by source inspection during the Dec 2 2026 email audit, each fixed at a single chokepoint that covers its whole defect family, not just the one instance the audit traced.

**Architecture:** Every fix extends an existing mechanism already in the codebase — the shared `EmailMessage` dataclass, the existing event bus, the existing SMS rate-limit pattern, the existing locale-gated reset flow, the existing budget-expiry check. No new abstractions, no parallel systems.

**Tech Stack:** FastAPI, SQLAlchemy 2.0 (async), Pydantic v2, Alembic, pytest + pytest-asyncio.

**Spec:** This plan implements subsystem SUB-C of the Dec 2 2026 "Email Integration Plan" (conversational artifact, not checked into this repo — see `docs/technical/BASE_SYSTEM_FAILURE_REGISTER.md`'s Dec 2 2026 addendum for the nine source findings this plan repairs items 1,3,4,5,6,9 of, and `docs/technical/RECONCILIATION_PROGRESS_LEDGER.md` §6.48 for the decision record).

## Global Constraints

- No push, deploy, release tag, or production-email activation as part of this plan's execution.
- No real patient email addresses in any test — use `ConsoleProvider`/fakes/Mailpit only.
- No credentials in logs, test fixtures, or committed files.
- No commit without separate explicit authorization beyond this plan's approval (per the authorizing message's §9).
- No scope beyond the six items below — defect #7 (automated Mailpit test) belongs to SUB-D; defect #8 (documentation) is already complete, done directly by the coordinator, not re-planned here.
- Every touched module (`notifications`, `core/auth` — note: `core` is not a pluggable module and has no `CHANGELOG.md` convention; skip that step for auth-only changes — and `budget`) gets its `CHANGELOG.md` updated under `## Unreleased` per `CLAUDE.md`'s "touched any module" checklist row, for `notifications` and `budget` only.
- `ruff check` / `ruff format --check` clean on every file touched.

## Review Focus

1. **A context value containing `\r\n` must not alter the rendered MIME headers.** This is the actual exploit shape — a patient's `first_name` or any template-context string reaching `subject`/`from_name`/`to_name`/`reply_to`/`headers` must never let an attacker inject a second header (e.g. a smuggled `Bcc:`). Task 1's tests must construct exactly this and assert the final `EmailMessage`/MIME output contains no injected header, not merely that *an* exception is raised somewhere.
2. **A malformed `to_email` must be rejected before it reaches `SMTPProvider`, not after.** The failure mode to avoid: a 500 from deep inside `smtplib`, or worse, a request that silently no-ops. Task 2's test asserts a 422 at the API boundary.
3. **A burst of failures for one clinic must produce exactly one alert, not one per message.** The failure mode to avoid: paging an admin 50 times for one systemic SMTP outage. Task 3's test fires `NOTIFICATION_FAILED` twice within the debounce window and asserts exactly one alert email was queued.
4. **An expired budget must be rejected by `accept`, not just by the read-only detail view.** The failure mode to avoid: a patient who loaded the page just before expiry still being able to legally bind a lapsed quote. Task 5's test accepts a budget whose `valid_until` is yesterday and asserts 410, not 200.
5. **A clinic that disabled email entirely must not have mandatory security mail (password reset) blocked by the new per-clinic rate limit.** The failure mode to avoid: the new email cap (Task 6) accidentally gating the one send path (`core/auth`'s password reset) that is deliberately clinic-context-free and must always work. Task 6's test confirms the rate limit only applies to clinic-scoped, gateway-routed sends, never to the global-provider identity path.

---

## Task 1: Centralize email-header injection protection in `EmailMessage`

**Files:**
- Modify: `backend/app/core/email/providers/base.py`
- Test: `backend/tests/test_email_header_injection.py` (new)

**Interfaces:**
- Consumes: nothing new — `EmailMessage` is already constructed by `service.py:send_templated` (after Jinja rendering, including the `from_string(subject)` path at `service.py:433`) and by every direct `EmailMessage(...)` call site.
- Produces: `EmailMessage.__post_init__` now validates `subject`, `to_name`, `from_name`, `reply_to`, and every key/value in `headers`. A value containing `\r` or `\n` raises `app.core.email.providers.base.EmailHeaderInjectionError` (new, `ValueError` subclass) with the offending field name in the message. This is transparent to every existing caller (`SMTPProvider`, the future `ResendProvider`, `ConsoleProvider`) — none of them need to change.

- [ ] **Step 1: Write the failing tests**

```python
# backend/tests/test_email_header_injection.py
import pytest
from app.core.email.providers.base import EmailMessage, EmailHeaderInjectionError

def test_subject_with_crlf_is_rejected():
    with pytest.raises(EmailHeaderInjectionError):
        EmailMessage(
            to_email="patient@example.com",
            subject="Reminder\r\nBcc: attacker@evil.com",
            body_html="<p>hi</p>",
        )

def test_to_name_with_crlf_is_rejected():
    with pytest.raises(EmailHeaderInjectionError):
        EmailMessage(
            to_email="patient@example.com",
            to_name="Jane\nX-Injected: 1",
            subject="ok",
            body_html="<p>hi</p>",
        )

def test_custom_header_value_with_crlf_is_rejected():
    with pytest.raises(EmailHeaderInjectionError):
        EmailMessage(
            to_email="patient@example.com",
            subject="ok",
            body_html="<p>hi</p>",
            headers={"X-Custom": "value\r\nBcc: attacker@evil.com"},
        )

def test_clean_values_construct_normally():
    msg = EmailMessage(
        to_email="patient@example.com",
        subject="Appointment reminder",
        body_html="<p>hi</p>",
        to_name="Jane Doe",
        reply_to="clinic@example.com",
    )
    assert msg.subject == "Appointment reminder"
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `cd backend && python -m pytest tests/test_email_header_injection.py -v`
Expected: FAIL with `ImportError` (`EmailHeaderInjectionError` doesn't exist yet) or no exception raised.

- [ ] **Step 3: Implement `EmailHeaderInjectionError` and `EmailMessage.__post_init__` in `backend/app/core/email/providers/base.py`**

Add `class EmailHeaderInjectionError(ValueError): pass` near the top of the file. Add a module-level `def _reject_crlf(value: str | None, field: str) -> None` that raises `EmailHeaderInjectionError(f"{field} contains a header-breaking newline")` when `value` is not `None` and contains `"\r"` or `"\n"`. Add `__post_init__(self) -> None` to `EmailMessage` that calls `_reject_crlf` on `self.subject`, `self.to_name`, `self.from_name`, `self.reply_to`, and on both the key and value of every item in `self.headers`. Do not validate `body_html`/`body_text` (multi-line is expected and safe there — they're never assigned to a MIME header) or `to_email`/`from_email`/`cc`/`bcc` (address-shaped fields, handled by Task 2's `EmailStr` validation instead, not this chokepoint).

- [ ] **Step 4: Run tests to verify they pass**

Run: `cd backend && python -m pytest tests/test_email_header_injection.py -v`
Expected: PASS, 4/4.

- [ ] **Step 5: Run the full email/notifications regression to confirm no existing caller was relying on an unsanitized value**

Run: `cd backend && python -m pytest tests/test_email_provider_production.py tests/test_notifications.py tests/test_notifications_gateway.py tests/test_email_template_parity.py tests/modules/notifications/ -v`
Expected: PASS, zero regressions. If any existing fixture happens to construct an `EmailMessage` with a newline in one of the five validated fields (unlikely — grep first with `grep -rn "EmailMessage(" backend/` to check every call site before running), fix the fixture, not the validator.

- [ ] **Step 6: Commit (local only, per Global Constraints — do not push)**

```bash
git add backend/app/core/email/providers/base.py backend/tests/test_email_header_injection.py
git commit -m "fix: reject CRLF in email header fields at EmailMessage construction"
```

---

## Task 2: Validate recipient/sender addresses as `EmailStr`

**Files:**
- Modify: `backend/app/modules/notifications/schemas.py:319` (`TestEmailRequest.to_email`), `:395-396` (`SmtpTestRequest.from_email`, `.to_email`)
- Test: `backend/tests/test_notifications.py` (add cases) or a new `backend/tests/test_email_address_validation.py` — implementer's choice, prefer adding to the existing SMTP-settings test class if one already covers `/notifications/test` and `/notifications/smtp-settings/test`.

**Interfaces:**
- Consumes: `pydantic.EmailStr` (already a transitive dependency via `email-validator`, confirmed installed at `backend/.venv/lib/.../email_validator` per the audit).
- Produces: nothing new consumed by other tasks — this is a leaf fix.

- [ ] **Step 1: Write the failing test**

```python
async def test_test_email_endpoint_rejects_malformed_address(client, auth_headers):
    response = await client.post(
        "/api/v1/notifications/test",
        json={"to_email": "not-an-email"},
        headers=auth_headers,
    )
    assert response.status_code == 422

async def test_smtp_test_endpoint_rejects_malformed_addresses(client, auth_headers):
    response = await client.post(
        "/api/v1/notifications/smtp-settings/test",
        json={
            "host": "smtp.example.com",
            "from_email": "not-an-email",
            "to_email": "also-not-an-email",
        },
        headers=auth_headers,
    )
    assert response.status_code == 422
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `cd backend && python -m pytest tests/test_notifications.py -k "malformed_address" -v`
Expected: FAIL (currently 200/whatever the endpoint returns, not 422).

- [ ] **Step 3: Change the three fields' type in `backend/app/modules/notifications/schemas.py`**

`TestEmailRequest.to_email: EmailStr` (was `str`); `SmtpTestRequest.from_email: EmailStr`, `SmtpTestRequest.to_email: EmailStr` (both were `str`). Add `from pydantic import EmailStr` to the existing `pydantic` import line. Do not change `SmtpSettingsUpdate.from_email`/`from_name` in this task — `from_name` is a display name, not an address, and `from_email` there is already covered by whatever validation the production SMTP-settings save path has; if it is also a bare `str`, note it but leave it for a follow-up, since the audit named only the two `Test*` schemas as the confirmed gap.

- [ ] **Step 4: Run tests to verify they pass**

Run: `cd backend && python -m pytest tests/test_notifications.py -k "malformed_address" -v`
Expected: PASS.

- [ ] **Step 5: Run the full notifications regression**

Run: `cd backend && python -m pytest tests/test_notifications.py tests/test_notifications_gateway.py -v`
Expected: PASS, zero regressions (a legitimate test fixture passing a real-looking address like `"test@example.com"` must still pass `EmailStr`).

- [ ] **Step 6: Commit**

```bash
git add backend/app/modules/notifications/schemas.py backend/tests/test_notifications.py
git commit -m "fix: validate to_email/from_email as EmailStr in test-send schemas"
```

---

## Task 3: Debounced admin alert on repeated email delivery failure

**Files:**
- Modify: `backend/app/modules/notifications/models.py` (new migration, see Task 3b), `backend/app/modules/notifications/handlers.py` (new handler), `backend/app/modules/notifications/__init__.py` (register the new event subscription if handlers are wired there — confirm the exact registration mechanism by reading how `on_appointment_scheduled` etc. are subscribed before adding a sibling)
- Create: migration `backend/app/modules/notifications/migrations/versions/notif_0010_failure_alert_throttle.py`
- Test: `backend/tests/modules/notifications/test_delivery_failure_alert.py` (new)

**Interfaces:**
- Consumes: `EventType.NOTIFICATION_FAILED` (existing, published by `NotificationGateway._mark_failed` at `gateway.py:567` with the payload shape documented at `gateway.py:968-978`: `clinic_id`, `patient_id`, `message_id`, `channel`, `template_key`, `subject`, `status`, `error_message`, `occurred_at`). Filter to `payload["channel"] == "email"` inside the handler — do not create a channel-specific event type, the existing generic one already carries `channel`.
- Produces: no new public interface; this is a terminal handler, like `verifactu._notify_rejected`'s role for its own event.

- [ ] **Step 1: Write the failing test**

```python
# backend/tests/modules/notifications/test_delivery_failure_alert.py
async def test_two_failures_within_throttle_window_send_one_alert(db_session, clinic, admin_user, monkeypatch):
    sent = []
    async def fake_send_templated(**kwargs):
        sent.append(kwargs)
        return EmailResult(status=EmailStatus.SUCCESS, provider="console")
    monkeypatch.setattr("app.core.email.service.email_service.send_templated", fake_send_templated)

    payload = {"clinic_id": str(clinic.id), "channel": "email", "message_id": str(uuid4()),
               "template_key": "welcome", "subject": "x", "status": "failed",
               "error_message": "SMTP timeout", "occurred_at": None, "patient_id": None}
    await NotificationHandlers.on_notification_failed(payload, db=db_session)
    await NotificationHandlers.on_notification_failed(payload, db=db_session)

    assert len(sent) == 1

async def test_non_email_failure_is_ignored(db_session, clinic):
    sent = []
    async def fake_send_templated(**kwargs):
        sent.append(kwargs)
    monkeypatch.setattr("app.core.email.service.email_service.send_templated", fake_send_templated)
    payload = {"clinic_id": str(clinic.id), "channel": "sms", "message_id": str(uuid4()),
               "template_key": "x", "subject": None, "status": "failed",
               "error_message": "e", "occurred_at": None, "patient_id": None}
    await NotificationHandlers.on_notification_failed(payload, db=db_session)
    assert sent == []
```

(Implementer: adjust fixture names — `clinic`, `admin_user`, `db_session` — to match whatever `conftest.py` actually provides; read it first.)

- [ ] **Step 2: Run tests to verify they fail**

Run: `cd backend && python -m pytest tests/modules/notifications/test_delivery_failure_alert.py -v`
Expected: FAIL with `AttributeError: on_notification_failed does not exist`.

- [ ] **Step 3: Add the migration**

New additive, nullable column on `ClinicNotificationSettings`: `last_failure_alert_at: Mapped[datetime | None]`, mirroring the exact pattern `VerifactuSettings.last_rejected_alert_at` already establishes (`backend/app/modules/verifactu/models.py` — read it for the exact column type/timezone handling before writing this one). `notif_0010_failure_alert_throttle.py`, revision chained onto `notif_0009`'s head, `branch_labels` untouched (this module already owns its branch).

- [ ] **Step 4: Implement `NotificationHandlers.on_notification_failed` in `handlers.py`**

Signature: `async def on_notification_failed(data: dict[str, Any], *, db: AsyncSession) -> None`. Early-return if `data.get("channel") != "email"`. Load `ClinicNotificationSettings` for `data["clinic_id"]` with `with_for_update()` (same row-lock pattern as `verifactu._notify_rejected`, to make the throttle check race-safe under concurrent failures). If `last_failure_alert_at` is set and within a module-level `FAILURE_ALERT_THROTTLE = timedelta(minutes=30)` (match verifactu's own 30-minute constant unless there's a reason to differ — there isn't), return without sending. Otherwise, resolve the clinic's admin recipients (reuse whatever helper `verifactu/tasks.py`'s `_admins_for` already is — check whether it's private to that module or sits somewhere shared; if private, duplicate the three-line query rather than reaching across a module boundary that isn't in `notifications.manifest.depends`), send one `email_service.send_templated(...)` per admin with a new template key `email_delivery_failure_alert` (ar/en/fr only, per the project's standing i18n scope — this is Task 3's template; do not scope-creep into SUB-F's broader template work), and update `last_failure_alert_at = now()`.

- [ ] **Step 5: Register the handler's subscription**

Find the exact mechanism `on_appointment_scheduled` etc. use to subscribe to their events (grep `event_bus.subscribe` or the module's `get_event_handlers()` — `CLAUDE.md`'s module skeleton names this) and add `EventType.NOTIFICATION_FAILED: NotificationHandlers.on_notification_failed` the same way.

- [ ] **Step 6: Add the three template files** (`backend/templates/email/{ar,en,fr}/email_delivery_failure_alert.html`), following the existing `base.html`-extending structure any other template uses — copy `lab_order_status_changed.html`'s structure most closely since it's also a staff-facing alert, not a patient-facing one.

- [ ] **Step 7: Run tests to verify they pass**

Run: `cd backend && python -m pytest tests/modules/notifications/test_delivery_failure_alert.py -v`
Expected: PASS, 2/2.

- [ ] **Step 8: Run template-parity and full notifications regression**

Run: `cd backend && python -m pytest tests/test_email_template_parity.py tests/test_notifications_gateway.py tests/modules/notifications/ -v`
Expected: PASS. `test_email_template_parity.py` will need the new template key added to its locale-scope exemption list (ar/en/fr-only, same mechanism as `password_reset`'s `RESET_EMAIL_LOCALES` exemption) — find that exemption list and add `email_delivery_failure_alert` to it, do not let the test fail and then loosen the test's own assertion instead.

- [ ] **Step 9: Apply the migration to the dev DB and confirm round-trip**

Run: `docker-compose exec backend python -m app.cli db upgrade` then `docker-compose exec backend alembic downgrade -1 && docker-compose exec backend python -m app.cli db upgrade` (upgrade/downgrade/re-upgrade round trip, matching this project's own established verification habit per the ledger's §6.46 precedent).

- [ ] **Step 10: Commit**

```bash
git add backend/app/modules/notifications/models.py backend/app/modules/notifications/handlers.py backend/app/modules/notifications/migrations/versions/notif_0010_failure_alert_throttle.py backend/templates/email/ar/email_delivery_failure_alert.html backend/templates/email/en/email_delivery_failure_alert.html backend/templates/email/fr/email_delivery_failure_alert.html backend/tests/modules/notifications/test_delivery_failure_alert.py backend/tests/test_email_template_parity.py backend/app/modules/notifications/CHANGELOG.md
git commit -m "feat: debounced admin alert on repeated email delivery failure"
```

---

## Task 4: Localize the password-reset email subject

**Files:**
- Modify: `backend/app/core/auth/router.py:787`, `backend/app/core/auth/schemas.py` (next to `RESET_EMAIL_LOCALES`)
- Test: `backend/tests/test_forgot_password.py` (add cases)

**Interfaces:**
- Consumes: `RESET_EMAIL_LOCALES = ("en", "fr", "ar")` (existing, `schemas.py:200`).
- Produces: nothing consumed elsewhere.

- [ ] **Step 1: Write the failing test**

```python
async def test_reset_email_subject_matches_requested_locale(client, db_session, monkeypatch):
    captured = {}
    async def fake_send_templated(**kwargs):
        captured.update(kwargs)
        return EmailResult(status=EmailStatus.SUCCESS, provider="console")
    monkeypatch.setattr("app.core.email.service.email_service.send_templated", fake_send_templated)

    await client.post("/api/v1/auth/forgot-password", json={"email": "admin@demo.clinic", "locale": "fr"})
    assert "Réinitialis" in captured["subject"] or "mot de passe" in captured["subject"].lower()
```

(Implementer: pick the exact French wording once decided in Step 3; adjust the assertion to match exactly rather than substring-guessing in the final version.)

- [ ] **Step 2: Run test to verify it fails**

Run: `cd backend && python -m pytest tests/test_forgot_password.py -k locale -v`
Expected: FAIL (subject is the hardcoded English string regardless of `locale`).

- [ ] **Step 3: Add a locale-subject map next to `RESET_EMAIL_LOCALES` in `schemas.py`**

```python
RESET_SUBJECT_BY_LOCALE: dict[str, str] = {
    "en": "Reset your {product} password",
    "fr": "Réinitialisez votre mot de passe {product}",
    "ar": "إعادة تعيين كلمة مرور {product}",
}
```
(Implementer: verify the Arabic wording with a native-script-aware review before this ships for real; a placeholder that round-trips correctly through the existing RTL template is the minimum bar for this task's acceptance, not a verified professional translation — flag this explicitly in the PR description per the task's own honesty, matching how the rest of this codebase's history handles translation uncertainty.)

- [ ] **Step 4: Use the map in `router.py`**

Replace `subject=f"Reset your {settings.DENTISFLOW_PRODUCT_NAME} password"` with `subject=RESET_SUBJECT_BY_LOCALE[locale].format(product=settings.DENTISFLOW_PRODUCT_NAME)` — `locale` at that point is already resolved to one of `RESET_EMAIL_LOCALES` by the existing line just above it (`router.py:782`), so the dict lookup cannot `KeyError`.

- [ ] **Step 5: Run tests to verify they pass**

Run: `cd backend && python -m pytest tests/test_forgot_password.py -v`
Expected: PASS, including every pre-existing test in that file (zero regressions on the non-locale-specific ones).

- [ ] **Step 6: Commit**

```bash
git add backend/app/core/auth/router.py backend/app/core/auth/schemas.py backend/tests/test_forgot_password.py
git commit -m "fix: localize the password-reset email subject"
```

---

## Task 5: Re-check budget expiry on accept, not just on detail view

**Files:**
- Modify: `backend/app/modules/budget/public_router.py:347-356` (`accept_public_budget`)
- Test: `backend/tests/test_public_route_scoping.py` (add a case — this is where the existing budget-public-link 404/401/409/410/423 tests already live per the audit)

**Interfaces:**
- Consumes: `clinic_today_for` (existing, already imported in this file for `get_public_budget`).
- Produces: nothing new.

- [ ] **Step 1: Write the failing test**

```python
async def test_accept_expired_budget_returns_410(client, db_session, expired_budget_with_valid_cookie):
    # fixture: a budget whose valid_until is yesterday, with a verified session cookie already set
    response = await client.post(
        f"/api/v1/budget/public/budgets/{expired_budget_with_valid_cookie.token}/accept",
        json={"signer_name": "Jane Doe"},
        cookies=expired_budget_with_valid_cookie.cookies,
    )
    assert response.status_code == 410
```

(Implementer: build `expired_budget_with_valid_cookie` from whatever fixture `test_public_route_scoping.py` already uses for a verified session — read the file first, it already has the verification-cookie machinery for its existing 410 test on the detail endpoint; reuse it, don't duplicate it.)

- [ ] **Step 2: Run test to verify it fails**

Run: `cd backend && python -m pytest tests/test_public_route_scoping.py -k expired_budget_accept -v`
Expected: FAIL (currently proceeds to 400/200 instead of 410).

- [ ] **Step 3: Add the expiry check to `accept_public_budget`**

Immediately after `budget = await _require_session(token, db, cookie_value)` and before the `if budget.status in {"accepted", "rejected"}` check, insert:
```python
today = await clinic_today_for(db, budget.clinic_id)
if budget.valid_until is not None and budget.valid_until < today:
    raise HTTPException(status_code=410, detail="expired")
```
Exact mirror of `get_public_budget`'s existing check at `public_router.py:329-331`.

- [ ] **Step 4: Run tests to verify they pass**

Run: `cd backend && python -m pytest tests/test_public_route_scoping.py -v`
Expected: PASS, zero regressions on the existing 404/401/409/410/423 cases.

- [ ] **Step 5: Apply the same check to `reject_public_budget` (`public_router.py:491`) if and only if it is also missing it**

Read the function first — the audit only named `accept`, but reject is the same shape of action and deserves the same guard if it's also missing. If `reject_public_budget` already has the check, note that in the commit message and skip this step.

- [ ] **Step 6: Commit**

```bash
git add backend/app/modules/budget/public_router.py backend/tests/test_public_route_scoping.py backend/app/modules/budget/CHANGELOG.md
git commit -m "fix: reject accept/reject on an expired public budget link"
```

---

## Task 6: Per-clinic email rate limit, generalizing the existing SMS cap

**Files:**
- Modify: `backend/app/modules/notifications/models.py` (new migration), `backend/app/modules/notifications/gateway.py`
- Create: migration `backend/app/modules/notifications/migrations/versions/notif_0011_email_daily_limit.py` (chains onto `notif_0010` from Task 3 — if Task 3 hasn't landed yet when this task starts, chain onto `notif_0009` instead and flag the ordering conflict for whoever merges both)
- Test: `backend/tests/modules/notifications/test_email_rate_limit.py` (new, mirror `test_sms_channel.py`'s existing rate-limit test structure)

**Interfaces:**
- Consumes: `clinic_day_bounds_for` (existing, already used by `_sms_within_limit`), `Channel.EMAIL` (existing enum member).
- Produces: `ClinicNotificationSettings.email_daily_limit: int` (default `0`, meaning unlimited — **not** the SMS default of `100`, since email has been uncapped by design until now and a silent new default cap would be a behavior change nobody asked for; `0` disables the check, matching `_sms_within_limit`'s own existing `if limit <= 0: return False`... **note the inversion**: for SMS, `limit <= 0` means "blocked", because SMS's default is a positive 100 and 0 is an explicit admin lockout. For email, which has never been capped, the semantics must be the opposite — `email_daily_limit <= 0` means "no cap", not "blocked". Do not copy the SMS sign convention verbatim; get this right, since the Review Focus item below depends on it.

- [ ] **Step 1: Write the failing tests**

```python
async def test_email_within_default_limit_is_not_blocked(db_session, clinic):
    # default email_daily_limit (0 = unlimited) never blocks
    assert await NotificationGateway._email_within_limit(db_session, clinic.id) is True

async def test_email_blocked_once_daily_cap_reached(db_session, clinic):
    await set_clinic_email_daily_limit(db_session, clinic.id, 2)
    # seed 2 already-sent email messages for today for this clinic
    ...
    assert await NotificationGateway._email_within_limit(db_session, clinic.id) is False

async def test_password_reset_is_never_subject_to_the_email_rate_limit(client, db_session, clinic):
    await set_clinic_email_daily_limit(db_session, clinic.id, 0)  # fully exhausted, blocked
    # password reset has no clinic_id in its send path — must still succeed
    response = await client.post("/api/v1/auth/forgot-password", json={"email": "admin@demo.clinic"})
    assert response.status_code == 202
```

(Implementer: `set_clinic_email_daily_limit` is a test helper you write, not existing code — model it on however `test_sms_channel.py` sets `sms_daily_limit` in its own fixtures.)

- [ ] **Step 2: Run tests to verify they fail**

Run: `cd backend && python -m pytest tests/modules/notifications/test_email_rate_limit.py -v`
Expected: FAIL with `AttributeError: _email_within_limit does not exist`.

- [ ] **Step 3: Add the migration** — additive, nullable-with-default column `email_daily_limit: Mapped[int] = mapped_column(Integer, default=0, server_default="0")` on `ClinicNotificationSettings`, same shape as `sms_daily_limit` but defaulting to disabled.

- [ ] **Step 4: Implement `NotificationGateway._email_within_limit`**, copying `_sms_within_limit`'s structure (`gateway.py` around line 420-453) with the inverted disabled-sentinel: `if limit <= 0: return True` (not `False` — see the Interfaces note above).

- [ ] **Step 5: Wire it into `_resolve_channel`**, mirroring the existing `if channel == Channel.SMS and not await ... _sms_within_limit(...)` block (`gateway.py:193-223`) with a sibling `elif channel == Channel.EMAIL and not await ...` branch, falling back through the remaining requested channels exactly like SMS does, landing on a `"email_rate_limited"` skip reason (new string literal, parallel to the existing `"sms_rate_limited"`) if nothing else is viable.

- [ ] **Step 6: Confirm password reset is unaffected** — re-read `service.py:send()` (the `db`/`clinic_id`-less branch at `service.py:309-314`) to confirm this new limit, which lives inside `NotificationGateway._resolve_channel` (the gateway/outbox path), is never on the password-reset call path at all (`core/auth/router.py` calls `email_service.send_templated` directly, bypassing the gateway entirely, exactly like it bypasses the clinic-SMTP resolution today). This should require no code change — the test in Step 1 is the proof, not an assumption.

- [ ] **Step 7: Run tests to verify they pass**

Run: `cd backend && python -m pytest tests/modules/notifications/test_email_rate_limit.py tests/test_forgot_password.py -v`
Expected: PASS, 3/3 new + zero regressions.

- [ ] **Step 8: Run full notifications + SMS regression to confirm the SMS path is untouched**

Run: `cd backend && python -m pytest tests/modules/notifications/test_sms_channel.py tests/test_notifications_gateway.py -v`
Expected: PASS, zero regressions.

- [ ] **Step 9: Apply migration round-trip** (same upgrade/downgrade/re-upgrade discipline as Task 3 Step 9).

- [ ] **Step 10: Commit**

```bash
git add backend/app/modules/notifications/models.py backend/app/modules/notifications/gateway.py backend/app/modules/notifications/migrations/versions/notif_0011_email_daily_limit.py backend/tests/modules/notifications/test_email_rate_limit.py backend/app/modules/notifications/CHANGELOG.md
git commit -m "feat: per-clinic email daily rate limit, generalizing the existing SMS cap"
```

---

## Coordination notes (read before starting Task 3 or Task 6)

- **SUB-A overlap on `config.py`**: SUB-A's plan upgrades `EMAIL_SMTP_USER`/`EMAIL_SMTP_PASSWORD` to `SecretStr` alongside its own new `RESEND_API_KEY`/`RESEND_WEBHOOK_SECRET` fields, in the same file. If SUB-A's config.py change lands first, this plan does nothing further for that defect (already closed). If this plan's own execution reaches a point needing that fix and SUB-A hasn't landed yet, do it here instead of waiting — don't block on subsystem ordering for a two-line type change. Whichever lands second must `git pull`/rebase against the other's `config.py` diff, not silently overwrite it.
- **SUB-A overlap on migration numbering**: Tasks 3 and 6 both add `notifications`-branch migrations (`notif_0010`, `notif_0011`). SUB-A's own plan (email_suppressions table, provider_message_id column) also adds `notifications`-branch migrations. Whoever implements second must re-chain onto whatever actually landed first, not onto this plan's assumed numbers — check `alembic heads` for the `notifications` branch before writing the `down_revision`.
- **SUB-E depends on Task 1's sanitizer being transparent**: confirmed in this plan — no SUB-E handler needs to call anything new, since every handler already goes through `email_service.send_templated` → `EmailMessage(...)`, which now validates automatically.
