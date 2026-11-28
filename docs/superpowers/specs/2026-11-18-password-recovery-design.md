# Self-service password recovery — design

## Intent and why

Dentisflow has no way for a user who forgets their password to get back in
without an administrator. Today the only path is `POST
/auth/users/{id}/invite-link`, which an admin must trigger and hand-deliver.
This adds a `/auth/forgot-password` + `/auth/reset-password` flow a user can
trigger themselves from the login page, without weakening anything the
invite flow relies on.

## Goals

- A user can request a reset email from `/forgot-password` using just their
  email address, and land on `/reset-password` to pick a new password.
- No account enumeration, no DB schema change, no new token-security design
  — reuse what `/auth/set-password` already does.
- Resetting a password revokes every other outstanding session (access +
  refresh), proven by a test, not asserted.

## Non-goals / anti-goals

- Not building a CAPTCHA or a new abuse-tracking store (no Redis in this
  deployment; the existing per-IP `slowapi` limiter is the precedent and the
  ceiling for this change).
- Not auto-logging the user in after reset (spec requirement — contrast with
  `/set-password`, which does auto-login because it's a brand-new-account /
  admin-reset flow with different trust assumptions).
- Not translating the reset email into all 13 locales, and not translating
  the new UI strings as reviewed prose into all 13 UI locales either (see
  Decisions).
- Not touching invitation token behavior, `token_version` semantics, or
  `/auth/set-password` at all.

## Constraints discovered in the repo

- `users.email` is globally unique (`User.email: unique=True`) — there is no
  multi-tenant email collision to resolve. One email → one account, always.
  Phase 8's "stop and propose an identity-resolution design" trigger in the
  brief does not apply; the model already guarantees it.
- `users.token_version` is already the system's one revocation mechanism:
  `get_current_user` rejects an access token whose `token_version` claim
  doesn't match the row (`dependencies.py:113`), and `rotate_refresh_token`
  does the same for refresh tokens (`service.py:188`). Bumping it is a
  verified kill-switch for every other device, not an assumption.
- `/auth/set-password` already proves the exact pattern needed: a stateless
  signed JWT (`type`, `sub`, `exp`, `token_version`), validated against the
  row with `SELECT … FOR UPDATE`, consumed by bumping `token_version` in the
  same transaction (`test_set_password_race.py` covers the concurrent-use
  case already). Reset tokens need nothing new here except a distinct
  `type: "reset"` claim and a short expiry.
- `_public_budget_url` (`notifications/handlers.py:42`) is the existing,
  reviewed pattern for building a trusted absolute frontend link from the
  backend: `settings.allowed_origins_list[0]`, never the request's Host
  header. Reset links reuse this, not a new setting.
- `backend/app/core/email` (core, not the optional `notifications` module)
  is what account-lifecycle mail already goes through conceptually — it has
  no dependency on the notifications module being installed, which is a
  hard requirement from the brief (recovery can't go dark because a clinic
  uninstalled an optional module).
- Migration-disabled accounts (`password_hash` starts with
  `!migration_disabled:`) are deliberately unable to log in until an admin
  sends an invite link (comment in `service.py:27`). Self-service reset must
  not become a backdoor around that — these accounts are treated as
  ineligible (silently, like every other ineligible case).

## Approach

There is one sensible approach: extend the existing invite-token machinery
rather than build a second one. A hash-stored, DB-persisted token table
(what the brief's Phase 12 sketches as the fallback) would be a second,
parallel token-security design living next to the one `/set-password`
already has — exactly what the brief's own Phase 11 says to avoid ("one
coherent token-security design"). It would also need a migration, which the
brief gates on explicit approval; this design needs none, which is itself
worth surfacing before anyone expects to review a migration.

**No database schema change.** Nothing new is persisted — not a token, not
a hash of one. The reset token is a signed, stateless JWT exactly like the
invite token; its "verifier" is `token_version` on the row that already
exists.

## Decisions

Two scope calls, made explicit so they can be corrected:

1. **Reset email locales: English, French, Arabic only** (your answer).
   Every other configured locale falls back to the English template via the
   email service's existing fallback chain (`service.py:364-375`) — nothing
   breaks, those languages just aren't translated yet.
2. **New UI strings (forgot/reset-password pages, "Forgot password?" link):
   fully translated into en/fr/ar; the other 10 host locale files get the
   new keys added to `PARTIAL_TRANSLATION_EXCEPTIONS` in
   `locale-parity.test.ts`**, the same mechanism the repo already uses for
   exactly this situation (see the dated 2026-11-17 entry in that file —
   "shipped in en/ar/fr only … translator review pending for the rest").
   This keeps the parity test (a hard CI gate) green without me fabricating
   Tamil/Telugu/Hungarian/etc. copy I can't vouch for. If you'd rather those
   10 keys simply not exist until a translator fills them in, say so —
   either way nothing user-facing breaks.

## Backend design

**`backend/app/core/auth/service.py`** — add, next to `create_invite_token`:

```python
RESET_TOKEN_EXPIRE_MINUTES = 30

def create_reset_token(user_id: UUID, token_version: int = 0) -> tuple[str, datetime]:
    """One-time password-reset token. Same shape as create_invite_token,
    distinct `type` so it can never be consumed by /set-password or vice
    versa, short-lived because it's self-service, not admin-delivered."""
```

**`backend/app/core/auth/schemas.py`** — add `ForgotPasswordRequest {email}`
and `ResetPasswordRequest {token, password}` (same `min_length=12` as
`SetPasswordRequest`).

**`backend/app/core/auth/router.py`** — add two endpoints:

- `POST /auth/forgot-password` — rate limited (`@limiter.limit("5/hour")`,
  same budget as `/auth/setup`). Looks up the user case-insensitively
  (same query shape as `/auth/login`). Eligible = exists, `is_active`, not a
  migration-disabled hash. For an eligible account: mint a reset token
  bound to the *current* `token_version`, build the link as
  `f"{settings.allowed_origins_list[0]}/reset-password?token={token}"`,
  send it through `email_service.send_templated(..., template_key=
  "password_reset")`, awaited but never allowed to raise past this
  endpoint — a delivery failure is logged, not surfaced. Every path
  (unknown email, inactive, migration-disabled, SMTP failure, success)
  returns the same `202` with the same generic body. No branch is allowed
  to return a different status code or body shape.
- `POST /auth/reset-password` — rate limited (`@limiter.limit("10/hour")`).
  Decodes the token, requires `type == "reset"` (rejects an invite token
  outright — purpose separation for free from the existing `type` claim
  check). Locks the user row `FOR UPDATE`, re-reads `token_version`,
  requires it still matches the token's claim and the account is still
  active (closes the admin-deactivated-in-the-meantime case). Validates the
  new password with the existing `validate_password_strength`. In the same
  transaction: `hash_password`, bump `token_version`, commit. That single
  bump is simultaneously: the single-use consumption (replay fails the
  version check), the cross-device revocation (every live access/refresh
  token fails its own version check on its next use), and the reason a
  second in-flight reset token for the same account also stops working
  (shares the same pre-bump `token_version`). Returns a generic success
  message — no tokens, no session, no auto-login.

No new rate-limit infra, no new settings, no new EventType. Both endpoints
log at `logger.info`/`logger.warning` (module-level `logger =
logging.getLogger(__name__)`, same convention as `cookies.py`) for: request
received (eligible/not, without saying which in the response), email send
failure, invalid/expired/wrong-purpose token, successful reset. Never logs
the token itself or the password.

## Email template

`backend/templates/email/{en,fr,ar}/password_reset.html` (+ matching
`.txt`, following the `verifactu_*` precedent of shipping both for
security-critical mail). Extends `base.html` like every other template;
`ar` gets the RTL treatment `base.html` already provides via the `locale`
context var. Content follows the brief's suggested copy: expires in 30
minutes, single use, ignore-if-not-you reassurance, no plaintext password
ever included.

## Frontend design

- `frontend/app/pages/forgot-password.vue` — guest layout, same shell as
  `login.vue`/`set-password.vue`. Email field → `POST /auth/forgot-password`
  → always shows the generic confirmation, never a per-outcome message.
  Link back to `/login`.
- `frontend/app/pages/reset-password.vue` — guest layout, mirrors
  `set-password.vue` almost exactly (same password/confirm/strength-hint
  fields, same show/hide affordance login.vue is mid-adding) but: posts to
  `/auth/reset-password`, does **not** call `auth.applyTokens` on success,
  shows a "your password was changed, you may need to sign in again"
  message with a button to `/login`. Missing/invalid/expired token (400)
  shown inline, same pattern as `set-password.vue`'s `invalidToken` case.
- `login.vue` — add a "Forgot password?" link under the password field,
  `NuxtLink` to `/forgot-password`, `aria-label` via i18n, doesn't touch the
  show/hide-password change already in progress in this file.
- i18n: new keys under `auth.*` (`forgotPasswordLink`,
  `forgotPasswordTitle/Subtitle/Submit`, `resetPassword*`,
  `genericRecoveryMessage`, etc.) — see Decisions for locale coverage.

## Tests

Backend (`backend/tests/test_forgot_password.py`,
`test_reset_password.py`, following the existing file-per-concern layout):
eligible request, unknown email, inactive account, migration-disabled
account, rate limiting, token purpose rejection (`type=invite` on
`/reset-password`), expired token, consumed token replay, concurrent
redemption of the same token (mirrors `test_set_password_race.py` exactly —
row-lock + `asyncio.gather`), a second outstanding token invalidated by the
first being consumed, old password rejected / new password accepted after
reset, a pre-reset access token rejected after reset (proves revocation,
not just refresh), no response-shape difference across eligible/ineligible
branches, log records contain no token/password. Frontend: form validation,
generic-confirmation rendering regardless of API outcome, invalid-token
state, successful-reset state and its copy, show/hide controls,
locale-parity test still green.

## What's left to the builder

- Exact i18n key names (follow existing `auth.*` naming style).
- Exact wording of the generic confirmation / success copy beyond what the
  brief already specifies verbatim.
- Whether `/auth/forgot-password` keys its rate limit by IP only (match
  `/auth/login`'s existing limitation) or also adds a lightweight in-memory
  per-email counter — recommend IP-only for consistency and because a
  second mechanism without Redis would be single-instance anyway, but this
  is a minor call either way.
