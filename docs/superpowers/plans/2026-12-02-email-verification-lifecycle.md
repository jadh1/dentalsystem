# Email Verification Lifecycle Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add account-level email verification (does the user actually control the email address on file) as a new, purpose-bound lifecycle — distinct from two things it must never be confused with: Resend's provider-side *domain* verification (SPF/DKIM/DNS, owned by the SUB-A Resend plan) and the existing SMTP *connectivity* test (`POST /notifications/test`, already shipped). This plan covers only "does this specific human control this specific mailbox."

**Architecture:** A new, dedicated, persistent single-use token table (`email_verification_tokens`) — deliberately **not** a reuse of the existing JWT + `User.token_version` mechanism that password-reset and account-invite tokens use. Investigation below shows why: `token_version` is one shared epoch counter that also gates every live access token, so bumping it (as reset/invite tokens both do on redemption) force-logs-out every session and invalidates every other outstanding reset/invite token for that user. Verification is a soft confirmation, not a security incident — it must not have that blast radius. Email changes route through the same token table, bound to the *specific new address*, and only flip `users.email` on successful redemption (never on request), so a typo'd new address can never lock a user out of their own account.

**Tech Stack:** FastAPI, SQLAlchemy 2.0 async, Alembic, slowapi (`limiter`, already used by `/forgot-password` etc.), Jinja2 email templates via the existing `email_service.send_templated()`.

**Spec:** Email Integration Plan (coordinator artifact, Dec 2 2026), section on SUB-B, and the user's explicit authorization message's "Email verification lifecycle" corrections (same date).

## Global Constraints

- No push, deploy, release tag, or production activation.
- No real patient test emails — this subsystem only ever emails staff/admin accounts (`User`, not `Patient`), but still: no commit without separate explicit authorization beyond this plan's approval.
- No credential exposure; no new secret logged.
- Do not build MFA, suspicious-login detection, or patient-portal functionality even if this design brushes against them — out of scope, defer.
- Every new email ships in at minimum `ar`/`en`/`fr`, matching this project's templates policy.
- Ruff/type-hints required; follow existing `backend/tests/` pytest-asyncio conventions and fixtures from `conftest.py`.
- Verification status must never become a login-time or action-time gate in this plan (see Task 1's investigation finding) — advisory/UI-visible only.

## Investigation evidence (read before any task below)

- `token_version` (`backend/app/core/auth/models.py:151`, comment "For token revocation") is checked on **every** authenticated request (`dependencies.py:126`, `get_current_user`) and is the single-use gate for **both** invite tokens (`router.py:725`, bump at `:733`) and reset tokens (`router.py:836`, bump at `:845`). It is one shared epoch, not purpose-isolated: bumping it for any reason invalidates every live access token *and* every other outstanding invite/reset token for that user in one shot.
- Consequence if verification reused it: confirming your email would silently log you out of every device (the same side effect reset deliberately wants, that verification must not have), **and** redeeming a verification token while a password-reset token is also outstanding would silently invalidate that reset token (and vice versa) — a real, confirmed cross-invalidation hazard. This is why verification gets its own table instead.
- `set_password_from_invite` (`router.py:692-737`) proves control of the invited address the moment it succeeds — completing it is at least as strong a proof of mailbox ownership as clicking a verification link. Decision: mark the user verified as a side effect of this existing handler, not as a separate step.
- `forgot_password` (`router.py:754-798`) is the exact pattern to mirror for enumeration-safety and rate limiting: `@limiter.limit("5/hour")`, always `202` with the identical `_FORGOT_PASSWORD_ACCEPTED_MESSAGE`-style body regardless of whether the address exists/is eligible, eligibility only ever logged server-side (`logger.info("... eligible=%s", eligible)`), network/send failures swallowed (`except Exception: logger.warning(...)`) so a provider outage never leaks through the response.
- `_refuse_if_last_admin` (`router.py:853-907`, row-locked, closes the E5-dep.admin_lockout_race TOCTOU bug) only fires on **explicit mutating actions** — demote, deactivate, remove. It is never consulted at login. **Decision: this plan does not gate login or any existing action on `email_verified`.** Verification stays advisory/UI-visible only. This makes "prevent administrator lockout" trivially true by construction — there is no new lockout vector to build recovery for, because unverified status never blocks anything. If a future plan wants to gate a *specific* sensitive action on verified status, that is new, separately-authorized scope, not this plan's.
- `User` columns today (`models.py:144-151`): `email` (unique, indexed, `String(255)`), `password_hash`, `first_name`/`last_name`, `professional_id`, `is_active`, `token_version`. No `email_verified` column exists.
- No `backend/app/core/auth/migrations/` branch-label file was found by this investigation distinct from the main chain — per `CLAUDE.md`'s own note that core/auth is not a plugin module, the new migration should follow whatever the most recent migration actually touching `User`/`auth` tables does (Task 2 confirms the exact revision chain to extend before writing the file, rather than this plan guessing a branch label).

## Review Focus

1. **Email already changed, token for the old address still outstanding** — redeeming a stale verification token after the address has since changed again must fail cleanly (token's bound `email` no longer matches anything meaningful), not silently re-verify a now-wrong address. Test in Task 4.
2. **Two verification requests in a row** — the first token must stop working once a second is issued for the same user+email, mirroring the existing reset-token "superseded" test precedent (`test_reset_password.py`'s superseded-token case). Test in Task 3.
3. **Resend spam/abuse** — resend-verification must be rate-limited identically to `forgot-password`, not a looser or separate limit. Test in Task 3.
4. **Account enumeration via timing or response-shape difference** between "address exists and is unverified" vs. "address doesn't exist" vs. "already verified" — all three must produce the identical response. Test in Task 3.
5. **Concurrent redemption of the same token** (two requests racing the same link, e.g. an email client prefetching it) — must behave like `set_password_from_invite`'s existing row-locked re-read, not double-apply or race. Test in Task 4.

---

### Task 1: Migration — verification columns and token table

**Files:**
- Create: `backend/app/core/auth/migrations/versions/<next_revision>_email_verification.py` (exact filename/revision id to match the existing chain's own naming convention — inspect the most recent file in that directory first)
- Test: `backend/tests/test_email_verification_migration.py`

**Interfaces:**
- Produces: `users.email_verified BOOLEAN NOT NULL DEFAULT false`, `users.email_verified_at TIMESTAMPTZ NULL`; new table `email_verification_tokens` (`id UUID PK`, `user_id UUID FK -> users.id NOT NULL`, `email VARCHAR(255) NOT NULL`, `token_hash VARCHAR(64) NOT NULL UNIQUE` — SHA-256 hex digest, raw token never stored, `expires_at TIMESTAMPTZ NOT NULL`, `consumed_at TIMESTAMPTZ NULL`, `created_at TIMESTAMPTZ NOT NULL DEFAULT now()`); index on `(user_id, email, consumed_at)` for the "supersede prior outstanding tokens" lookup in Task 3.

- [ ] **Step 1: Inspect the most recent migration touching `users`/`auth`** to confirm the exact `down_revision` to extend and whether this project's auth migrations use a `branch_labels` tuple at all. Record the finding as a one-line comment at the top of the new migration file.
- [ ] **Step 2: Write the migration** adding the two `users` columns and the new table, per the Interfaces block above. Additive only — nullable/defaulted, no data loss on downgrade.
- [ ] **Step 3: Write the backfill decision explicitly into the migration's `upgrade()`** — see the flagged decision below. Default implementation for this task: `UPDATE users SET email_verified = true, email_verified_at = now()` for every existing row, as a one-time grandfather clause. **This is the single biggest open decision in this plan — confirm with the coordinator/product owner before running this migration against anything beyond a disposable dev DB.** Rationale for the default: every existing account already has working, previously-accepted credentials in production use; retroactively marking the entire existing user base "unverified" for an address they've been using successfully produces no security benefit and real support-burden cost. The alternative (leave existing users `email_verified = false`, require verification on next login) has real UX cost and is not implemented here without explicit confirmation.
- [ ] **Step 4: Run `alembic upgrade head` (or this project's `app.cli db upgrade`) against the disposable dev DB** and confirm it applies cleanly.
- [ ] **Step 5: Run the existing `test_alembic_model_parity.py` / `alembic_roundtrip` check** (the one this project already uses to catch model/migration drift) and confirm it passes with the new columns/table.
- [ ] **Step 6: Commit** — held per Global Constraints until separate explicit authorization; stage the diff and stop here if authorization hasn't been given yet.

---

### Task 2: Models — `EmailVerificationToken`, `User.email_verified`

**Files:**
- Modify: `backend/app/core/auth/models.py`
- Test: covered by Task 1's migration-parity check; no separate model-only test needed.

**Interfaces:**
- Consumes: Task 1's table/columns.
- Produces: `User.email_verified: Mapped[bool]`, `User.email_verified_at: Mapped[datetime | None]`; new `EmailVerificationToken` model (`user_id`, `email`, `token_hash`, `expires_at`, `consumed_at`, `created_at`) consumed by Task 3/4.

- [ ] **Step 1: Add the two new columns to `User`** next to the existing `token_version` field, matching its `Mapped[...]` style exactly.
- [ ] **Step 2: Add the `EmailVerificationToken` model class**, matching this file's existing style (see `RefreshToken` for a sibling single-purpose token model to copy the shape of).
- [ ] **Step 3: Run `ruff check`/`format`** on the file.
- [ ] **Step 4: Commit** — held per Global Constraints.

---

### Task 3: Request / resend verification — enumeration-safe, rate-limited

**Files:**
- Create: `backend/app/core/auth/schemas.py` additions: `RequestEmailVerification` (no body needed — operates on the current authenticated user; confirm via investigation whether this should be an authenticated endpoint using the current session, not a public email-lookup endpoint like forgot-password — recommend authenticated, since there is no legitimate "verify someone else's email" use case the way "reset someone else's password" has)
- Modify: `backend/app/core/auth/router.py` — add `POST /verify-email/request`, `POST /verify-email/resend`
- Test: `backend/tests/test_email_verification.py`

**Interfaces:**
- Consumes: `EmailVerificationToken` (Task 2), `email_service.send_templated()` (existing), `limiter` (existing slowapi instance already imported in `router.py`).
- Produces: a verification email sent to `current_user.email` with a link `{base}/verify-email?token={raw_token}`; superseding behavior other tasks don't need to know about internally.

- [ ] **Step 1: Write failing test** `test_request_verification_sends_email_and_is_rate_limited` — authenticated unverified user calls `/verify-email/request`, asserts `202`, asserts exactly one row in `EmailVerificationToken` for that user+email, asserts a 6th call within the hour (mirroring `forgot_password`'s `5/hour`) is rate-limited.
- [ ] **Step 2: Write failing test** `test_request_verification_already_verified_is_a_noop_202` — already-verified user gets the identical `202` response shape, no new token row, no email sent (enumeration/behavior-safety: a verified user's client can't distinguish "already verified" from "sent" by response shape).
- [ ] **Step 3: Run both, confirm they fail** (endpoint doesn't exist yet).
- [ ] **Step 4: Implement `request_verification`** in `router.py`: generate `secrets.token_urlsafe(32)`, hash with SHA-256, store a new `EmailVerificationToken` row bound to `current_user.id` and `current_user.email`, mark any prior unconsumed token for that exact `(user_id, email)` pair as superseded (set `consumed_at = now()` on them — same effect as consuming, prevents the old link from working once a new one is issued), send via `email_service.send_templated(template_key="email_verification", ...)`, swallow send exceptions exactly like `forgot_password` does, always return the same `202`.
- [ ] **Step 5: Implement `resend_verification`** as a thin alias calling the same internal helper (do not duplicate the enumeration/rate-limit logic in two places).
- [ ] **Step 6: Run the tests, confirm they pass.**
- [ ] **Step 7: Commit** — held per Global Constraints.

---

### Task 4: Verify endpoint — single-use, email-change-aware, concurrency-safe

**Files:**
- Modify: `backend/app/core/auth/router.py` — add `POST /verify-email`
- Test: `backend/tests/test_email_verification.py` (same file as Task 3)

**Interfaces:**
- Consumes: `EmailVerificationToken` row-locked read (same `.with_for_update()` pattern as `set_password_from_invite`, `router.py:716-725`).
- Produces: `User.email_verified = true`, `User.email_verified_at = now()` — but **only when `EmailVerificationToken.email == User.email` at redemption time** (handles the stale-token-after-another-change case from Review Focus #1).

- [ ] **Step 1: Write failing test** `test_verify_email_success` — valid unexpired unconsumed token, asserts `email_verified` becomes true and `email_verified_at` is set.
- [ ] **Step 2: Write failing test** `test_verify_email_rejects_expired_invalid_and_reused_token` — three sub-cases in one test, each a distinct cause, each the same clean 400-style error (mirror `set_password_from_invite`'s "Invalid or used link" wording/shape, don't invent a new error contract).
- [ ] **Step 3: Write failing test** `test_verify_email_stale_token_after_subsequent_email_change_is_rejected` — issue a token for address A, change the user's email to B through some other means (simulate directly in the test, since Task 5 is what actually wires a real email-change flow), attempt to redeem the token for A, assert it's rejected and `email_verified` is not set — because the token's bound email no longer matches current `User.email`.
- [ ] **Step 4: Write failing test** `test_verify_email_concurrent_redemption_is_single_use` — two concurrent requests with the same raw token (same shape as the existing `test_set_password_race.py` pattern — reuse that test's two-connection approach), assert exactly one succeeds and the other sees "already used."
- [ ] **Step 5: Run all four, confirm they fail.**
- [ ] **Step 6: Implement `verify_email`**: hash the incoming raw token, `SELECT ... FOR UPDATE` the `EmailVerificationToken` row by `token_hash`, check `consumed_at IS NULL` and `expires_at > now()`, re-fetch the `User` row in the same transaction and check `token.email == user.email` (case-sensitive-vs-insensitive: match this project's existing email case-handling convention, confirmed via `test_auth_email_case.py`'s lowercase-storage behavior — compare lowercased), then set `consumed_at = now()`, `user.email_verified = True`, `user.email_verified_at = now()`, commit. **Do not touch `token_version`.**
- [ ] **Step 7: Run all four tests, confirm they pass.**
- [ ] **Step 8: Commit** — held per Global Constraints.

---

### Task 5: Email-change flow — new address only takes effect on verification

**Files:**
- Modify: `backend/app/core/auth/router.py` — add `POST /change-email/request` (authenticated, body: `new_email`)
- Modify: reuse `POST /verify-email` from Task 4 — a change-email token is just an `EmailVerificationToken` row whose `email` differs from the user's *current* `email` at issuance time; redeeming it updates `User.email` to the token's `email` **in the same transaction** as setting `email_verified`/`email_verified_at`, rather than updating it eagerly at request time.
- Test: `backend/tests/test_email_verification.py`

**Interfaces:**
- Consumes: Task 4's `verify_email` handler — extend it, don't fork a second verify endpoint.
- Produces: on successful redemption of a change-email token, `User.email` becomes the new address atomically with marking it verified.

- [ ] **Step 1: Write failing test** `test_change_email_request_does_not_touch_current_email` — request a change, assert `User.email` is unchanged immediately after, assert a token row exists bound to the new address.
- [ ] **Step 2: Write failing test** `test_change_email_verification_updates_email_atomically` — redeem that token via `/verify-email`, assert `User.email` is now the new address, `email_verified` is true, and the user can still log in with the new address (old address no longer works for login — confirm via the existing login flow, not a new assertion mechanism).
- [ ] **Step 3: Write failing test** `test_change_email_request_rejects_address_already_in_use` — `User.email` is globally unique (`models.py:145`); requesting a change to an address already owned by another user must fail cleanly at request time (not discovered only at verification time as a confusing IntegrityError).
- [ ] **Step 4: Run all three, confirm they fail.**
- [ ] **Step 5: Implement `request_email_change`**: validate the new address isn't already taken (case-insensitive, matching `test_auth_email_case.py`'s existing lowercase-comparison convention), create an `EmailVerificationToken` row bound to the new address, send the verification email **to the new address** (not the old one — this is the actual proof-of-control step), return the same enumeration-safe shape as Task 3 (though note: since this is authenticated and the "already in use" case must be a real error per Step 3, this endpoint is not enumeration-sensitive the way public forgot-password is — don't force the pattern where it doesn't fit; a clear 409 for "already in use" is correct and intentional here).
- [ ] **Step 6: Extend `verify_email` (Task 4) to update `User.email`** when `token.email != user.email`, inside the same locked transaction that sets `consumed_at`/`email_verified`/`email_verified_at`.
- [ ] **Step 7: Run all three tests, confirm they pass.**
- [ ] **Step 8: Commit** — held per Global Constraints.

---

### Task 6: Invite redemption implies verification

**Files:**
- Modify: `backend/app/core/auth/router.py` — `set_password_from_invite` (~line 692-737)
- Test: `backend/tests/test_email_verification.py`

**Interfaces:**
- Consumes: Task 2's `User.email_verified`/`email_verified_at` columns.
- Produces: no new endpoint; a side effect of an existing one.

- [ ] **Step 1: Write failing test** `test_invite_redemption_marks_email_verified` — complete `set_password_from_invite` for a fresh invited user, assert `email_verified` is true and `email_verified_at` is set, with no separate verification email ever sent for this user.
- [ ] **Step 2: Run it, confirm it fails.**
- [ ] **Step 3: Implement**: in `set_password_from_invite`, alongside the existing `user.token_version += 1`, add `user.email_verified = True; user.email_verified_at = datetime.now(UTC)` — rationale (one-line comment): completing a real invite link sent to this address is proof of control, equivalent to clicking a verification link.
- [ ] **Step 4: Run the test, confirm it passes.**
- [ ] **Step 5: Run the full existing invite-link test suite** (`test_invite_link` E2E spec and any backend invite tests) to confirm no regression.
- [ ] **Step 6: Commit** — held per Global Constraints.

---

### Task 7: Template — `email_verification`

**Files:**
- Create: `backend/templates/email/ar/email_verification.html`, `backend/templates/email/en/email_verification.html`, `backend/templates/email/fr/email_verification.html`
- Test: extend `test_email_template_parity.py`'s existing coverage to include the new key.

**Interfaces:**
- Consumes: `{% extends "base.html" %}` and the existing `locale`/branding context, same as every other template.
- Produces: context keys `user_name`, `verify_url` (consumed by Task 3's send call).

- [ ] **Step 1: Write the three locale templates**, following the exact structure of `password_reset.html` (closest sibling — single CTA link, short expiry message) in each locale, translated, not machine-stubbed.
- [ ] **Step 2: Add the key to `test_email_template_parity.py`'s expected-key set** (or confirm it's picked up automatically if that test enumerates the filesystem — check before assuming either).
- [ ] **Step 3: Run the template-parity test, confirm it passes.**
- [ ] **Step 4: Commit** — held per Global Constraints.

---

### Task 8: Frontend — verification status and resend action

**Files:**
- Modify: whichever frontend composable/page currently renders account/profile settings for the logged-in user (identify the exact file during implementation — this plan does not assume one, since SUB-G's separate plan owns the *clinic-wide* Communications screen, and this is a *personal* account-status indicator, likely nearer the user's own profile/account page, not the clinic settings screen).
- Test: component test matching this project's existing frontend test conventions for the identified page.

**Interfaces:**
- Consumes: `POST /verify-email/request`, `POST /verify-email/resend`, `GET /me`-equivalent response extended with `email_verified` (confirm the current `/me` response shape and add the field rather than inventing a parallel endpoint).

- [ ] **Step 1: Confirm the current `/me` (or equivalent "who am I") response shape** and add `email_verified` to it on the backend side (small addition, bundle into this task rather than a ninth task).
- [ ] **Step 2: Write a failing component test** asserting an unverified user sees a status indicator + a "resend verification" action, and a verified user does not.
- [ ] **Step 3: Implement the indicator + action**, consuming the endpoints above.
- [ ] **Step 4: Run the test, confirm it passes.**
- [ ] **Step 5: Commit** — held per Global Constraints.

---

## Self-review notes

- **Spec coverage**: every bullet in the user's authorization message's "Email verification lifecycle" section maps to a task above (status: Task 2/8; tokens: Task 1/4; delivery: Task 3/7; endpoint: Task 3/4; expiration/single-use: Task 4; resend: Task 3; rate limit: Task 3; email-change verification: Task 5; invalid/expired/reused: Task 4; frontend: Task 8; existing-account safety: Task 1 Step 3 (flagged, not silently decided); migration/backfill: Task 1 Step 3; enumeration: Task 3; admin lockout: resolved by design decision in Investigation evidence, not a task — no lockout vector is introduced.
- **Step scan**: no step says "handle edge cases" without naming the edge case; Task 1 Step 1 is the one step closest to "TBD" (branch label) — deliberately left as "inspect and record," not guessed, since guessing wrong here breaks the whole migration chain.
- **Type consistency**: `EmailVerificationToken`/`email_verified`/`email_verified_at` names used identically across Tasks 1, 2, 4, 5, 6, 8.
- **Proportion**: 8 tasks for what is, in LOC terms, a fairly small feature — proportionate given it's genuinely new scope (no existing code to lean on, unlike the other subsystems), and the user asked for every sub-item investigated explicitly, not assumed.
