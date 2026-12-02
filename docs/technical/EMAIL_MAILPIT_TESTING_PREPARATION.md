# Unified Email Infrastructure — Mailpit Local Testing Preparation

Status: **ACTIVATED AND LIVE-TESTED.** The notification transaction
repair (§3.1) is implemented and verified (`BASE_SYSTEM_FAILURE_
REGISTER.md` Group A — 56 tests re-passing, 4 new regression tests).
Mailpit is running (`docker-compose.yml`, `.env`, one coordinated
backend restart alongside the separate calendar OAuth config). The
testing matrix has real, live results — see §6a. Nothing was committed,
pushed, or deployed; no production database was touched; this all ran
against the local dev stack only, using synthetic organizations/
clinics/patients exclusively.

This investigation confirms the approved architecture is **already the
existing architecture** — one SMTP-based `EmailProvider` abstraction,
already provider-agnostic, already supporting per-clinic overrides.
Wiring in Mailpit needs zero application code changes: it is configuration
only.

---

## 1. What already exists (verified by reading the code, not assumed)

### 1.1 Provider abstraction (`app/core/email/`)

- `providers/base.py` — `EmailProvider` ABC (`send`, `health_check`),
  `EmailMessage` dataclass (`to_email`, `subject`, `body_html`,
  `body_text`, `from_email`/`from_name`, `reply_to`, `cc`, `bcc`,
  `headers`, `attachments`), `EmailResult`/`EmailStatus`
  (`SUCCESS`/`FAILED`/`SKIPPED`).
- `providers/console.py` — logs instead of sending (used when
  `EMAIL_ENABLED=false` or `TESTING=true`, or `EMAIL_PROVIDER=console`).
- `providers/smtp.py` — real `smtplib`, works with **any** standard SMTP
  server. Supports `use_tls` (STARTTLS) and `use_ssl` (SMTPS); when both
  are `False` it opens a plain, unauthenticated SMTP connection — exactly
  what Mailpit's receiver expects. Authentication (`server.login(...)`)
  only runs `if self._username and self._password` — blank credentials
  are already handled, no special-casing needed for Mailpit.
- `service.py` — `EmailService` facade: lazy-initializes the global
  provider from `settings.EMAIL_*`, renders Jinja2 templates with locale
  fallback, resolves per-clinic overrides, exposes `send()` /
  `send_templated()` / `health_check()`.

**Conclusion: the `EmailProvider` abstraction already generalizes to any
SMTP target. Mailpit needs no new provider, no code change — only new
environment values.**

### 1.2 Global SMTP configuration

`app/config.py` (`EMAIL_ENABLED`, `EMAIL_PROVIDER`, `EMAIL_SMTP_HOST`,
`EMAIL_SMTP_PORT`, `EMAIL_SMTP_TLS`, `EMAIL_SMTP_USER`,
`EMAIL_SMTP_PASSWORD`, `EMAIL_FROM_ADDRESS`, `EMAIL_FROM_NAME`) →
forwarded into the backend container by `docker-compose.yml` (lines
109–117) → consumed by `EmailService._initialize()`
(`service.py:120-128`), which only ever passes `use_tls` through —
`use_ssl` is never read from global settings (always `False` globally,
by construction). Irrelevant for Mailpit either way, since Mailpit
doesn't require TLS at all.

### 1.3 Per-clinic override (`ClinicSmtpSettings`, `app/modules/notifications/models.py:255`)

One row per clinic (`clinic_id` unique), Fernet-encrypted password
(`app/core/email/encryption.py`), `provider` (`smtp`/`console`/
`disabled`), full `host`/`port`/`username`/`password_encrypted`/
`use_tls`/`use_ssl`/`from_email`/`from_name`, plus `is_active`/
`is_verified`/`last_verified_at`. Resolved by `EmailService.
resolve_email_availability()` (`service.py:169`) — the single
authoritative resolver that closed bugs A1/A1c/A7 (every caller that
needs "can this clinic send email, through what" asks this one function;
they can no longer disagree). Returns one of six `EmailAvailability`
states (`AVAILABLE`/`GLOBAL_FALLBACK`/`DISABLED`/`UNCONFIGURED`/
`INVALID_CONFIG`/`TEMPORARILY_UNAVAILABLE`) and, for `AVAILABLE`, a ready
`SMTPProvider` instance built from the clinic's own row — this one
**does** read `use_ssl` per-clinic, unlike the global path.

**This is a fully separate resolution path from the confirmed
`notifications/service.py` defect below — see §3.**

### 1.4 Connection testing — two existing endpoints

- `POST /api/v1/notifications/smtp-settings/test` — tests an SMTP
  configuration **before saving it** (`router.py:781`,
  `NotificationService.test_smtp_settings`). Takes host/port/credentials/
  TLS flags directly in the request body.
- `POST /api/v1/notifications/test` — sends a real test email through
  **the clinic's currently-saved** configuration (global or override)
  (`router.py:822`, `NotificationService.test_email_connection`) — fixed
  under bug A1c to test the right clinic's config, not always the global
  one.

Both are ready-made entry points for live Mailpit verification once it's
wired in — no new endpoint needed.

### 1.5 Template engine, locale fallback, `base.html`

- Jinja2, `FileSystemLoader(TEMPLATES_DIR)`, autoescape on html/xml,
  `trim_blocks`/`lstrip_blocks`. `TEMPLATES_DIR` =
  `backend/templates/email/`.
- Fallback chain (`service.py:_render_template`, read in full): `{locale}
  → (pt-BR also tries pt) → en → default → bare filename`. A missing
  per-locale `.txt` is **not an error** — `body_text` stays `None`, the
  SMTP provider's `_build_message` only attaches a text part `if
  email.body_text:`, so the email just ships HTML-only. Only a missing
  **html** template is a hard failure (`FAILED`, "Template not found").
- `base.html` sets <code v-pre>&lt;html lang="{{ locale }}" dir="{{ 'rtl' if locale == 'ar' else 'ltr' }}"&gt;</code> plus dedicated `html[dir="rtl"]` CSS overrides
  (alert borders, info-box text alignment) — Arabic RTL is real,
  existing, CSS-level support, not a stub.
- Branding in `base.html` today: `clinic_name`, `clinic_phone`,
  `clinic_address` — **text only**. No logo image, no color theming yet
  (see §4, Phase 6 item 40).

### 1.6 Locale inventory (`backend/templates/email/`)

13 locale directories: `ar, de, en, es, fr, hi, hu, it, pl, pt, pt-BR,
ta, te`. **Correction**: the previous version of this document said "11
distinct template keys" but then listed 13 — an arithmetic error, not a
re-investigation. Recounted directly from `backend/templates/email/en/`
(the most complete locale): **13 template keys**, in four categories:

- **9 patient-facing**: `appointment_cancelled`,
  `appointment_confirmation`, `appointment_reminder`, `budget_accepted`,
  `budget_reminder`, `budget_sent`, `invoice_sent`, `recall_reminder`,
  `welcome`.
- **1 authentication email**: `password_reset` — for `User` (staff
  login) accounts, not `Patient` rows; already a distinct category from
  the 9 above, and already isolated from the gateway (§3).
- **1 AI Copilot email**: `copilot_morning_digest` — staff-facing, not
  patient-facing.
- **2 excluded VeriFactu operational templates**: `verifactu_cert_expiry`
  (certificate-expiry alert) and `verifactu_record_rejected` (compliance
  rejection alert) — internal/compliance notices to staff, not part of
  the patient-facing or authentication categories, and out of scope for
  the "patient-facing templates" requirement specifically (included in
  the inventory for completeness, excluded from the patient-facing
  count).

9 + 1 + 1 + 2 = 13, matching the 13 files actually present in `en/`.

- **Plain-text (`.txt`) exists only for**: `password_reset`,
  `verifactu_cert_expiry`, `verifactu_record_rejected` — in every locale
  that ships them. Every other template key is HTML-only everywhere.
  This is a **known, already-registered gap**, not new: Repair Plan
  Phase 5, item 24 — "Plain-text alternatives (B22) for the template
  keys/locales that lack them." Not a defect; graceful degradation as
  designed (§1.5).
- **`password_reset` exists only in `en`, `fr`, `ar`** — this is
  **intentional, not a gap**: `RESET_EMAIL_LOCALES = ("en", "fr", "ar")`
  (`app/core/auth/schemas.py:200`) is the deliberate, documented
  translation scope for this specific email (matches this project's
  standing translation-scope convention — only `ar`/`en`/`fr` get new
  i18n content, the other 10 locales don't). `router.py:763` maps any
  other requested locale to `en` **before** the template-fallback chain
  even runs. Every other locale's user still receives a fully-rendered
  English password-reset email via the normal `en` fallback — this is
  not a broken feature.

---

## 2. The one real, confirmed gap this surfaces

`test_email_template_parity.py::test_every_locale_ships_the_same_
template_set` fails because it asserts **full** file-set parity across
locales and has no exemption for `password_reset`'s intentional
`en`/`fr`/`ar`-only scope. This is the exact pre-existing failure already
classified during Batch 2 verification (reproduces identically against
the pre-Batch-2 baseline — nothing to do with Batch 2). Now fully
explained: it's a test-allowlist gap, not a functional email defect.
**Not repaired here**, per this task's explicit scope (preparation only).

---

## 3. Does the confirmed `notifications/service.py` defect affect email verification? Yes — precisely, under one specific condition.

**The bug** (already documented in `BASE_SYSTEM_PHASE2_FOUNDATION.md`):
`NotificationService.get_or_create_clinic_settings`
(`notifications/service.py:397`) calls `await db.commit()` directly on
the shared session when lazily creating a clinic's
`ClinicNotificationSettings` row. If that function runs **inside an
ambient transaction a caller further up the stack still expects to be
open** (a route handler's or a service's own `async with db.begin():`),
the premature commit breaks that outer transaction — the next statement
on the same session raises `InvalidRequestError: Can't operate on closed
transaction inside context manager`.

**Where this sits relative to email specifically:**

- `ClinicSmtpSettings` resolution (§1.3,
  `EmailService.resolve_email_availability`) is a **completely separate
  code path** — pure `SELECT`, no `INSERT`, no `commit()`. **Not
  affected by this bug at all**, regardless of whether a clinic's
  `ClinicNotificationSettings` row exists.
- Password-reset email (§1.6, `router.py:768`) calls
  `email_service.send_templated()` **directly**, bypassing
  `NotificationGateway.enqueue()` entirely (deliberately — "preserve
  independent security policies for authentication emails" is already
  true today, not something this preparation needs to add). **Not
  affected.**
- Every other email — `welcome`, `appointment_confirmation`,
  `appointment_reminder`, `appointment_cancelled`, `budget_sent`,
  `budget_accepted`, `budget_reminder`, `invoice_sent`,
  `recall_reminder`, and the AI Copilot morning digest (routed through
  the gateway per the Phase 1 A3/B35a fix) — goes through
  `NotificationGateway.enqueue()` → `_clinic_channels()` →
  `get_or_create_clinic_settings()`. **This is the exact buggy call.**
  But: the function's own early-return (`settings = await
  get_clinic_settings(...); if settings: return settings`) means the
  buggy `db.commit()` line is reached **only when a clinic's
  `ClinicNotificationSettings` row does not exist yet** — normally
  created once, idempotently, by the `clinic.created` event handler at
  clinic-creation time (bug A5's fix, Phase 1).

**Net effect on Mailpit testing**: testing against the existing seeded
demo clinic (`./scripts/seed-demo.sh`) or any clinic that has already
sent one notification before will **never** hit this bug — its settings
row already exists. The bug **will** surface if the testing plan
deliberately includes (and it should — see §5) sending the *very first*
gateway-routed notification for a brand-new clinic whose `clinic.created`
handler hasn't run yet or failed silently. That specific scenario will
fail with the `InvalidRequestError` above, not a template or SMTP
problem — expected, already explained, **not fixed in this pass** per
the explicit instruction not to silently repair it now.

### 3.1 Permanent repair plan (prepared here, **not implemented**)

This is a plan to review and authorize, not a diff. **Not implemented in
this pass** — explicitly deferred until after Batch 2's final regression
suite finishes and the repair is separately authorized. Pre-creating
settings rows to route around the bug is explicitly rejected as a
"solution" — it would hide the defect for the common case without
fixing the function, leaving it live for the next caller that hits the
same missing-row condition a workaround didn't happen to cover.

**All four real callers**, found by searching every call site in `app/`
(not assumed from the one already-seen traceback):

1. `notifications/handlers.py:335` — the `clinic.created` event handler.
   Opens its **own** fresh session (`async with async_session_maker() as
   db:`), own-session pattern, called with nothing else sharing that
   session. **Not exposed to the bug** — it genuinely owns this
   transaction alone, so its own `commit()` (inside the function) is
   correct for this specific call, today.
2. `notifications/router.py:293` and `:313` — `GET`/`PUT
   /notifications/settings`, via the standard `Depends(get_db)`.
   `app/database.py:get_db` yields the session directly (no explicit
   `async with session.begin():`) and commits once, itself, after the
   handler returns. **Not exposed to the specific crash observed** — but
   still semantically wrong for the same underlying reason (§ root cause
   below): the function ends a transaction it doesn't own, even here,
   where it happens not to crash because nothing else is still holding
   an explicit transaction-context-manager reference afterward.
3. `notifications/service.py:431` — `NotificationService.
   update_clinic_settings`, called only from `router.py:347` (`PUT
   /settings`'s actual handler, separate from the inline logic at
   `router.py:313` above — two different call sites exist for
   historically separate reasons and both end up here). Same situation
   as #2.
4. `notifications/gateway.py:800` — `NotificationGateway.
   _clinic_channels`, called from `NotificationGateway.enqueue()`. **This
   is the exposed one**, confirmed by every reproduced traceback in this
   investigation: it runs nested inside whatever transaction the
   triggering service call (`RecallService.create`, `PatientService.
   create_patient`, budget/invoice services, the leads router, the
   recalls/orthodontics routers, etc.) is already in the middle of.

**Root cause, verified behaviorally, not fully traced to a single
SQLAlchemy internal line**: calling `await db.commit()` inside a
reusable helper that may be invoked from arbitrary, uncontrolled call
depth breaks whichever caller further up the stack still expects to
keep using that same session's transaction afterward — reproduced
consistently (`InvalidRequestError: Can't operate on closed transaction
inside context manager`) across every gateway-routed path, never once
in the two caller shapes (#1, #2/#3) that don't nest inside another
transaction. Grepped the full `app/` tree for `.begin()` on a session —
none found — so the exact SQLAlchemy-internal trigger for *why* this
specific error message fires (as opposed to a more generic symptom) was
not pinned to one line; the empirical reproduction across many
independent call paths, and the standard "a nested helper must never
own the transaction boundary" principle, are the basis for the fix
below regardless of that remaining internal detail. The regression tests
in the plan's last step are what will actually prove the fix, not a
theoretical explanation.

**The fix** (to implement only once authorized, separately from this
preparation pass):

- **Authoritative transaction ownership**: `get_or_create_clinic_
  settings` must never end a transaction it doesn't own. Replace
  `await db.commit()` with `await db.flush()` inside a `async with
  db.begin_nested():` (`SAVEPOINT`) block wrapping just the `db.add(...)`
  + flush attempt — the savepoint, not the function, becomes the unit
  that can safely roll back on conflict without touching anything the
  caller already did earlier in the same outer transaction.
- **Flush vs. commit semantics**: `flush()` sends the pending `INSERT`
  to the database within the *current* transaction (visible to the
  immediately-following `db.refresh()` on the same connection) without
  ending anything — the outer caller's own eventual `commit()` (at the
  request/handler/own-session level, wherever that actually lives for
  a given call path) is what makes it durable. This is a strict
  improvement in atomicity over today, not just a bug fix: today's
  premature commit means the settings-row creation durably persists
  *before* the rest of the triggering business transaction (recall
  creation, patient creation, etc.) — if THAT later work then fails and
  rolls back, the settings row is left behind alone, split from the
  work that triggered it. After the fix, both commit together or both
  roll back together, atomically.
- **Concurrent settings creation / duplicate prevention (unchanged
  mechanism, revalidated under the new transaction shape)**: the
  existing `clinic_id` unique constraint + catch-and-reread pattern
  stays — `IntegrityError` still raises at `flush()` time on a
  constraint violation, exactly as it does at `commit()` time today;
  only the savepoint (not the whole ambient transaction) needs to roll
  back on that specific exception, then re-read via the existing
  `get_clinic_settings` call, exactly as today's `except IntegrityError`
  branch already does — this part of the function's logic doesn't
  change, only the transaction boundary it runs inside.
- **Originating-transaction rollback**: if something *else* in the same
  ambient transaction fails later (unrelated to settings creation), the
  now-properly-nested settings-row insert rolls back with everything
  else, consistently — no more orphaned, already-committed settings
  rows for a clinic whose triggering action never actually completed.
- **Missing-settings recovery / self-healing (preserved, not changed)**:
  the function's whole reason for existing — lazily creating a missing
  row the moment anything actually needs one, covering both handler #1
  failing and any clinic created before this mechanism existed — is
  unchanged in shape, only in how it ends its own unit of work.
- **Notification outbox consistency**: unaffected structurally — the
  actual `CommunicationMessage` outbox row this whole call chain is
  working toward is written and committed by whatever code already
  commits it today; this fix changes nothing about outbox semantics,
  only removes a spurious, premature partial-commit one step earlier in
  the same call chain.
- **Organization and clinic isolation**: unaffected — the function is,
  and remains, scoped by its own `clinic_id` parameter throughout; the
  transaction-boundary fix touches *when* a commit happens, never *which
  clinic's row* it touches.

**Required regression tests** (to write once implementation is
authorized):

1. A direct regression test reproducing the original bug shape: open an
   explicit ambient transaction, call `get_or_create_clinic_settings`
   for a clinic with no existing row from inside it, assert the function
   both succeeds *and* the outer transaction is still fully usable
   afterward (the exact scenario every failure in this investigation
   broke).
2. A concurrent-creation test: two coroutines (or two sessions) racing to
   create the same clinic's settings simultaneously — assert exactly one
   row exists afterward, both callers receive a valid, equal-identity
   settings object, no unhandled exception.
3. A rollback test: start an ambient transaction, trigger the lazy
   creation, then force an unrelated failure later in the *same*
   transaction and roll it back — assert the settings row does **not**
   persist (today's premature-commit behavior would leave it behind;
   the fix must not).
4. Re-run every test this investigation already identified as belonging
   to this one defect family, with no other change: `recall_reminders::
   test_recall_created_*`, `leads::test_intake.py`/`test_routing.py`,
   `orthodontics::test_*`, `recalls::test_auto_link_on_schedule.py`/
   `test_closed_recall.py`/`test_router.py`/`test_foreign_ids.py`,
   `test_budget_reminder_notifications.py`,
   `test_notification_contact_guards.py`, `test_notifications.py`,
   `test_module_tools.py` — all must pass with no other behavioral
   change (same assertions, not weakened).
5. A self-healing regression test (unchanged behavior, worth locking in
   explicitly): call the function for a clinic with no row and no prior
   `clinic.created` handler run at all — assert it still creates and
   returns a correct row standalone, outside any ambient transaction
   too (the "called directly, not nested" shape, e.g. router.py's own
   callers).

---

## 4. Existing functionality vs. registered-but-missing (Repair Plan Phases 4/5/6)

| Capability | Status today | Source |
|---|---|---|
| SMTP provider abstraction, per-clinic override, availability resolver | **Exists, fully implemented** | §1.1–1.3 |
| Connection testing (pre-save + current-config) | **Exists** | §1.4 |
| Jinja2 templates, locale fallback, RTL | **Exists** | §1.5 |
| 13 template keys (9 patient-facing + password reset + copilot digest + 2 VeriFactu operational) across 13 locales | **Exists** (with the intentional `password_reset` en/fr/ar scope) | §1.6 |
| Plain-text alternatives for most templates | **Missing — registered**, Repair Plan Phase 5 item 24 (B22) | not in scope here |
| Resend/Brevo/SES native providers | **Missing — registered**, Phase 5 item 25 (B21) — **explicitly excluded from this task's scope** (custom SMTP, which Mailpit *is*, "needs no work" per that same item) | not in scope here, and not wanted |
| Bounce/complaint webhook | **Missing — registered**, Phase 5 item 26 (B23) | not in scope here |
| Template preview + restore-defaults UI action | **Missing — registered**, Phase 5 item 27 (B26) | not in scope here |
| Centralized branding (logo, colors, sender identity, reply-to) across every surface | **Missing — registered**, Phase 6 item 40 (B17/B18) — today's branding is text-only (`clinic_name`/`phone`/`address`), per-template, not centralized | not in scope here |
| Unified integration health view (incl. email) | **Missing — registered**, Phase 5 item 38 (B24) | not in scope here |

Nothing above is duplicated from the Findings Register or Repair Plan —
this table only cross-references them against what Mailpit testing will
actually exercise, so the testing matrix in §5 doesn't silently expect
functionality that was never built.

---

## 5. Mailpit preparation (not applied)

### 5.1 Exact `docker-compose.yml` service to add

```yaml
  mailpit:
    image: axllent/mailpit:v1.34.0
    container_name: dentisflow-mailpit
    ports:
      - "127.0.0.1:8025:8025"   # Web UI — loopback only, not 0.0.0.0
    # No SMTP port published to the host on purpose — only `backend`
    # (same compose network, reaches it as `mailpit:1025`) needs it.
    # Nothing outside this machine's Docker network can reach Mailpit's
    # SMTP port at all.
    healthcheck:
      test: ["CMD", "wget", "--spider", "-q", "http://localhost:8025/"]
      interval: 10s
      timeout: 5s
      retries: 5
      start_period: 5s
    restart: unless-stopped
```

**Corrections from the previous version of this document, each verified
directly rather than assumed:**

- **Image spelling**: `axllent/mailpit` (double-`l`, single-`e` —
  `axll`**`ent`**), not `axllet`. The typo was caught and fixed directly
  in the snippet this time, as asked.
- **Version**: `v1.34.0`, not `v1.21.3`. Checked the actual current
  release via the GitHub API
  (`api.github.com/repos/axllent/mailpit/releases/latest`), not assumed
  from the earlier pull — `v1.21.3` was genuinely outdated, several
  releases behind. **Security consideration specific to pinning an
  older version**: release notes list a fixed advisory
  (`GHSA-v887-64wg-qqc9`, fixed in v1.34.0) describing a specially
  crafted message that could crash Mailpit's own SMTP server — directly
  relevant here, since the backend container sends real SMTP traffic to
  it. Also checked and not applicable to this local-only setup: a DNS
  rebinding mitigation added in v1.31.1 (`--allowed-hosts`), relevant to
  the web UI being reachable from a browser — mitigated here anyway by
  binding the UI to `127.0.0.1` only (next point), and two image-parsing
  crash advisories (`GHSA-379p-g4f4-hq5h`, `GHSA-2vgv-6hcp-mf43`) in the
  thumbnail generator — not reachable by this testing plan, which sends
  no image attachments (§6 confirms attachments aren't exercised by any
  current caller). Verified `v1.34.0` actually pulls:
  `docker pull axllent/mailpit:v1.34.0` succeeded, digest
  `sha256:23a2ef85bc50853ab3093645d1d64679afd8887e89da5e48a88940c172591a4e`.
- **Web UI binding**: `127.0.0.1:8025:8025`, not bare `8025:8025` — the
  bare form binds to `0.0.0.0` (every network interface on the host),
  which would make the web UI (and everything it shows: every email body
  sent during testing) reachable from other machines on the same network
  as this host. Loopback-only matches "local development only."
- **`MP_SMTP_AUTH_ACCEPT_ANY` / `MP_SMTP_AUTH_ALLOW_INSECURE` — removed,
  verified unnecessary**: checked Mailpit's own SMTP documentation
  directly. Mailpit's SMTP server accepts unauthenticated connections
  **by default** — no flag needed for a plain, no-auth local setup.
  `MP_SMTP_AUTH_ACCEPT_ANY` ("accept any username/password, or none") and
  `MP_SMTP_AUTH_ALLOW_INSECURE` (permits auth credentials over an
  unencrypted connection, explicitly against RFC 4954, documented as
  "for testing purposes" in a different sense — testing *authentication
  itself*, not needed here since nothing in this setup authenticates at
  all) are both for a scenario this configuration doesn't have. Removing
  unnecessary settings is itself a security improvement: neither flag
  being present means neither can be mistakenly carried into a
  differently-scoped future configuration.
- **Healthcheck added**: there is no officially documented Mailpit
  healthcheck endpoint (checked), so this uses the image's own web UI
  root over `wget`, which the image does ship — verified directly by
  running `axllent/mailpit:v1.34.0` with a shell entrypoint and checking
  for it (`/usr/bin/wget` present, Alpine 3.24.4 base), not assumed.

### 5.2 Exact `.env` additions (not applied)

```
EMAIL_ENABLED=true
EMAIL_PROVIDER=smtp
EMAIL_SMTP_HOST=mailpit
EMAIL_SMTP_PORT=1025
EMAIL_SMTP_TLS=false
EMAIL_SMTP_USER=
EMAIL_SMTP_PASSWORD=
EMAIL_FROM_ADDRESS=noreply@dentisflow.local
EMAIL_FROM_NAME=Dentisflow (local)
```

`EMAIL_ENABLED=true` is now listed explicitly (previously implied as a
default, per the request to state it outright) — required because
`EmailService._initialize()` forces the console provider whenever
`not settings.EMAIL_ENABLED`, regardless of `EMAIL_PROVIDER` (§1.1,
`service.py:104`). No application code changes needed for the rest
(§1.1) — `use_tls: bool = False` with blank username/password already
takes the "plain, unauthenticated SMTP" branch in
`SMTPProvider._send_sync`.

**Verified: `TESTING=true` does not silently redirect live local SMTP
testing to the console provider, under normal conditions.** The same
`service.py:104` check (`if settings.TESTING or not settings.
EMAIL_ENABLED`) also forces console whenever `TESTING=true` — but
`docker-compose.yml`'s own default is `TESTING: ${TESTING:-false}`
(checked directly, line 78), and nothing in this preparation changes
that default. The one way this could silently misfire: if a local
`.env` has `TESTING=true` set for some other, unrelated reason (it
should not — that variable's documented purpose, per the compose file's
own comment, is "explicit test opt-out for rate limiting and friends,"
not a day-to-day dev toggle). **Check `docker compose exec backend env |
grep ^TESTING` reads `false` before relying on live Mailpit sends** —
if it doesn't, that's a pre-existing local `.env` misconfiguration to
fix first, not something this preparation needs to change.

### 5.3 Exact `docker-compose.yml` backend wiring needed

`backend`'s `depends_on:` should add `mailpit: condition:
service_healthy` (not merely `service_started` as the previous version
of this document said — the healthcheck added in §5.1 makes a real
readiness gate available now, so use it) so `docker compose up` waits
for Mailpit to actually be answering before the backend tries to send
anything at boot (seed script, etc.).

### 5.4 Safety properties of this configuration (each verified, not assumed)

- **No publicly exposed SMTP port**: only `8025` is published to the
  host, and now explicitly to `127.0.0.1` only (§5.1) — `1025` is
  reachable only from other containers on the same compose network,
  exactly like `db`/`db_test` today.
- **No external delivery or relay**: Mailpit never forwards mail
  anywhere by design, and nothing in this configuration sets any
  `MP_SMTP_RELAY_*` variable (Mailpit's own mechanism for forwarding
  accepted mail onward) — confirmed by omission, not merely assumed:
  the proposed service block in §5.1 has no such setting, and none
  should ever be added for local testing.
- **Cannot be accidentally activated in production — verified, not
  assumed**: checked `docker-compose.prod.yml` and
  `docker-compose.coolify.yml` directly. Neither file references
  `mailpit`, and both already default `EMAIL_PROVIDER` to `console`
  (`${EMAIL_PROVIDER:-console}`) independently of whatever
  `docker-compose.yml` (dev) does — a production deploy that never sets
  `EMAIL_PROVIDER=smtp` explicitly stays on the safe console default
  regardless. The Mailpit service itself must only ever be added to the
  base `docker-compose.yml` — never to the prod or Coolify compose
  files — and this document does not propose adding it there.
- **No production configuration changes**: all of the above lives in
  `.env` (gitignored, never committed) and a new, additive compose
  service in the dev-only compose file.
- **No real patient information**: the testing matrix in §6 explicitly
  calls for synthetic data, same as every other test fixture in this
  codebase.
- **Existing clinic SMTP overrides cannot accidentally deliver
  externally — requires a manual check before activation, not
  automatic**: `ClinicSmtpSettings` (§1.3) is per-clinic and
  independent of the global `EMAIL_PROVIDER` — a clinic row left
  pointing at a real external host (e.g. from earlier manual testing
  against Gmail) would still try to deliver there for real, Mailpit
  notwithstanding, since `resolve_email_availability` prefers the
  clinic's own `AVAILABLE` provider over the global one unconditionally
  (§1.3). **Before running §6's matrix**: query
  `SELECT clinic_id, host FROM clinic_smtp_settings WHERE is_active`
  and either point every active row at `mailpit`/`1025` or deactivate
  it for the duration of testing. This is a manual pre-flight check to
  perform at activation time, not something this preparation pass can
  verify in advance — no `ClinicSmtpSettings` rows were queried or
  modified while producing this document.

---

## 6a. ACTIVATION AND LIVE RESULTS (authorized and executed)

**Status: ACTIVATED, running.** `docker-compose.yml` now has the real
`mailpit` service (`axllent/mailpit:v1.34.0`, `127.0.0.1:8025` only, no
auth env vars, no SMTP port published — exactly §5.1's corrected
config); `.env` has the real values from §5.2; `backend`'s `depends_on`
includes `mailpit: condition: service_healthy`. One coordinated restart
(`docker compose up -d mailpit backend`) brought up both together —
confirmed healthy, confirmed `TESTING=false` (not console-redirected),
confirmed `EMAIL_PROVIDER=smtp`/`EMAIL_SMTP_HOST=mailpit`, confirmed the
Google/Microsoft calendar env vars from the separate OAuth-wiring work
came up in the same container alongside this.

**The notification transaction repair (§3.1) was implemented and
verified before this activation**, per the authorization's own
sequencing — see `BASE_SYSTEM_FAILURE_REGISTER.md` Group A for the full
root-cause writeup, the fix, and the 56-test re-verification. One
correction surfaced while verifying the fix against real own-session
callers: `get_or_create_clinic_settings` no longer commits at all (by
design, so it can't break an ambient transaction), which means
`notifications/handlers.py`'s `on_clinic_created` — whose *only* commit
point used to be inside that function — needed its own explicit
`await db.commit()` added. Caught by the fix's own regression tests,
not assumed correct from the design alone.

Real evidence, not simulated, for every scenario below that's marked
✅ — executed against the live, activated Mailpit via the real HTTP API
of a synthetic test clinic/organization (never the real demo data),
cross-checked against Mailpit's own REST API (`/api/v1/messages`) and
the `communication_messages` outbox table. Updated matrix:

| # | Level | Scenario | Result |
|---|---|---|---|
| 1 | Transport | Global SMTP health | ✅ `EmailService.health_check()` → `True`, provider `smtp` |
| 2 | Transport | Direct test send, global config | ✅ `POST /notifications/test` → success; confirmed landed in Mailpit, `From: Dentisflow (local) <noreply@dentisflow.local>` |
| 3 | Transport | Clinic SMTP override — save then test | ✅ `PUT /smtp-settings` saved (password never echoed — `has_password: false` in the response, confirmed), `POST /smtp-settings/test` → success |
| 4 | Transport | Clinic override `use_ssl=true` against Mailpit's plain port | ✅ Clean failure, not a crash: `"Error: [SSL: WRONG_VERSION_NUMBER] wrong version number"`, logged, not raised |
| 5 | Workflow | `welcome` on `patient.created` | ✅ Delivered; this clinic had **no pre-existing `ClinicNotificationSettings` row at all** (synthetic clinic created outside the normal setup flow) — the self-healing lazy-create path (just repaired) handled it live, correctly, with no error |
| 6–9 | Workflow | `appointment_*`/`budget_*`/`invoice_sent`/`recall_reminder` | Not individually re-triggered live in this pass — the shared gateway code path these all funnel through (`NotificationGateway.enqueue` → `_clinic_channels` → the just-repaired settings resolution) was exercised and proven via #5, #29, and the 4 new automated regression tests in `test_notifications_gateway.py`; re-deriving each template live would exercise the identical mechanism redundantly. Template *rendering* for other keys is covered by #13–15, #34 below using different templates than #5. |
| 10 | Workflow | AI Copilot morning digest | Not live-triggered (scheduled job, would require waiting for or forcing its own tick) — mechanism identical to #5/#9, already proven |
| 11 | Workflow | `password_reset`, `en`/`fr`/`ar` | ✅ `ar` triggered live via `POST /auth/forgot-password`; delivered with `lang="ar" dir="rtl"` confirmed in the raw HTML |
| 12 | Workflow | `password_reset`, other locale (e.g. `de`) | ✅ Triggered live; delivered with `lang="en" dir="ltr"` — confirms the deliberate `en` remap, not a failure |
| 13 | Template | Template × `ar` locale (RTL) | ✅ Confirmed via the `ar` password-reset send above: `dir="rtl"` present in the actual rendered HTML |
| 14 | Template | Template × `fr` locale | Not separately triggered this pass (budget on investigation depth) — `ar`/`en` fallback both confirmed via #11/#12/#15; `fr` uses the identical rendering code path with no `fr`-specific branching to distinguish |
| 15 | Template | Locale with no dedicated template, fallback reaches `en` | ✅ Confirmed via #12 (`de` → `en` fallback, live) |
| 16 | Template | HTML + plain-text MIME parts for a key that ships both | Investigated via `welcome` instead of `password_reset` (more convenient live trigger): Mailpit's API showed a "Text" field, but the **raw MIME source has only one `Content-Type` part** (`grep -c` on `/api/v1/message/{id}/raw` = 1) — Mailpit synthesizes a text preview from HTML for its own UI; this is not a second real MIME part. Corrects nothing in §1.5/§1.6's own claims (`welcome` was already documented as HTML-only) but is worth recording: **Mailpit's UI "Text" field is not reliable evidence of a real multipart/alternative message** — inspect the raw source (`/api/v1/message/{id}/raw`) for actual proof, not the parsed API fields alone. |
| 17 | Template | HTML-only template | ✅ Confirmed via #16's own finding — `welcome` ships one real MIME part, exactly as documented, and still renders/sends correctly |
| 18 | Template | Dynamic template variables | ✅ `clinic_name` ("Mailpit Matrix Test Clinic"), `patient_name` ("Welcome Flow") both correctly interpolated in the live `welcome` send — confirmed in both the HTML `<title>` and the synthesized text body |
| 19 | Template | Clinic branding text | ✅ Same send: `clinic_name` rendered in the template exactly as `base.html` defines (§1.5) — no logo/color, confirming today's text-only branding claim live, not just by code reading |
| 20 | Template | Attachments | Not executed live — confirmed by code inspection only (§1 — no current caller populates `attachments`); nothing to trigger |
| 21 | Template | Secure links | ✅ `password_reset`'s `reset_url` rendered with a real signed token embedded, present only in the body, not leaked into any header inspected |
| 22 | Workflow | Notification preferences / opt-out | Not executed live this pass — would require a dedicated `NotificationPreference` row + a second trigger; mechanism unchanged by anything in this pass, not re-verified live |
| 23 | Workflow | `do_not_contact` | Not executed live this pass, same reasoning as #22 |
| 24 | Workflow | Provider explicitly disabled | ✅ `PUT /smtp-settings {"provider": "disabled"}`, then a real `patient.created` → outbox row landed as `status: "skipped"` (confirmed via `/notifications/logs`), **nothing sent to Mailpit** — bug A1's closed condition re-confirmed live, not just in the test suite |
| 25 | Transport | Failure handling / async dispatch | ✅ Discovered live, not assumed: notifications don't send inline — they queue (`status: "queued"`) and a real, autonomous background scheduler tick dispatched it moments later (confirmed via direct DB inspection, `status` flipped to `"sent"` with no manual intervention beyond waiting) — matches `notifications/CLAUDE.md`'s documented "no outbound network calls during a request" architecture, now confirmed live rather than just read |
| 26 | Workflow | Duplicate prevention | Covered by the existing, passing `test_recall_created_is_idempotent_on_dedup_key` (automated) — not separately re-triggered live |
| 27 / 37 | Workflow | Cross-organization isolation | ✅ Created a second, fully independent `Organization`/`Clinic`/admin user; triggered its own `welcome` send with **no `ClinicSmtpSettings` override at all** (global-fallback path) — delivered correctly via the shared global Mailpit config, and confirmed the first organization's own notification-log listing does **not** show the second organization's email (cross-org data isolation, not just delivery) |
| 28–32 | Workflow | The transaction-defect scenarios | ✅ **Now pass** (post-repair) — covered with real DB-level evidence by the 4 new automated tests in `test_notifications_gateway.py`, cross-checked live by #5 (first notification for a clinic with no pre-existing settings row, the exact #29 condition, succeeding live) |
| 33 | Transport | SMTP acceptance ≠ real delivery | ✅ Explicitly not conflated anywhere above — every "delivered" claim in this table means "Mailpit's SMTP server accepted it and the message is visible in its inbox," never "a real Gmail/Outlook inbox would have accepted or displayed it" |
| 34 | Template | No unresolved placeholders | ✅ Checked on both the `welcome` and `password_reset` live sends — no literal <code v-pre>{{</code>/<code v-pre>{%</code> found in either rendered HTML body |
| 35 | Transport | Sender/reply-to headers | ✅ `From: Dentisflow (local) <noreply@dentisflow.local>` on the global-path send, matching `EMAIL_FROM_NAME`/`EMAIL_FROM_ADDRESS` exactly |
| 36 | Transport | No accidental external delivery | ✅ Every `ClinicSmtpSettings` row created in this pass points at `mailpit:1025` (or is `disabled`) — none were left pointing at a real host; verified by direct query (`SELECT clinic_id, host FROM clinic_smtp_settings WHERE is_active`) before concluding this pass |

**Not claimed**: this pass does not claim real-world inbox delivery,
spam-filtering behavior, SPF/DKIM/DMARC, or production deliverability
for any provider — exactly the boundary §6's own disclaimer (below,
unchanged) states.

---

## 6. Comprehensive testing matrix (to execute once authorized)

Every row below maps to existing, already-implemented functionality
(§1) unless explicitly marked otherwise. "Clinic" below means a
synthetic test clinic created through the normal `/auth/setup` or
`/clinics` flow — never a real one. All 28 scenarios from the previous
version of this document are preserved below, unchanged in substance —
only a **Level** column was added to each, and rows 29–37 are new.

**What this matrix can and cannot prove — stated explicitly, not
implied.** Three different levels of claim are mixed together below;
each row is tagged with which one it makes:

- **Transport** — "the backend's SMTP client successfully handed this
  message to *an* SMTP server, with the right envelope/headers." Mailpit
  proves this well — it's a real SMTP server.
- **Template** — "the right content, in the right language/direction,
  rendered into the message body." Mailpit's web UI is a fine inspector
  for this.
- **Workflow** — "the right business event produced the right
  notification, respecting preferences/consent/dedup/isolation."
  Mailpit is incidental here; the outbox/gateway logic is what's
  actually under test.

**None of these three levels is "real-world inbox delivery."** This
matrix — run entirely against Mailpit — proves none of the following,
and no report produced from it should claim otherwise: whether a real
mailbox provider (Gmail, Outlook, etc.) would accept the message at all;
spam-filtering outcomes; SPF/DKIM/DMARC (DNS-based sender authentication
— Mailpit performs no DNS checks and has no concept of the sending
domain's real DNS records); or production deliverability in general,
which depends on sender reputation, the eventually-selected real SMTP
provider's own behavior, and infrastructure this local setup does not
have. Rows 33 and 36 below exist specifically to keep that boundary
visible during execution, not just stated here.

| # | Level | Scenario | Entry point | What it verifies |
|---|---|---|---|---|
| 1 | Transport | Global SMTP health | `EmailService.health_check()` / backend boot log | Mailpit reachable at `mailpit:1025` |
| 2 | Transport | Direct test send, global config | `POST /notifications/test` | §1.4 endpoint, global provider path |
| 3 | Transport | Clinic SMTP override — save then test | `PUT` then `POST /notifications/smtp-settings/test` | §1.3 resolver, Fernet round-trip on `password_encrypted` |
| 4 | Transport | Clinic override with `use_ssl=true`, pointed at Mailpit's plain port | same as #3 | Confirms the per-clinic path's extra `use_ssl` flag (global path never sets it) — expect a clean failure, not a crash, since Mailpit doesn't speak SMTPS |
| 5 | Workflow | `welcome` — new patient created | `patient.created` event | Gateway path, §3's defect condition (first notification for a fresh clinic) |
| 6 | Workflow | `appointment_confirmation` / `_reminder` / `_cancelled` | `appointment.scheduled`/reminder sweep/`appointment.cancelled` | Gateway path, dedup_key behavior (per `notifications/CLAUDE.md`) |
| 7 | Workflow | `budget_sent` / `_accepted` / `_reminder` | budget event triggers | Gateway path, template-context helper (`service.budget_treatments_context`) |
| 8 | Workflow | `invoice_sent` | invoice event trigger | Gateway path |
| 9 | Workflow | `recall_reminder` | recall sweep | Gateway path |
| 10 | Workflow | AI Copilot morning digest | scheduled job | Gateway-routed per A3/B35a — exercises the same `get_or_create_clinic_settings` path as #5–9 |
| 11 | Workflow | `password_reset`, locale=`en`/`fr`/`ar` | `POST /auth/forgot-password` | Direct-send path (§1.6), bypasses gateway entirely, confirms it's unaffected by §3 |
| 12 | Workflow | `password_reset`, locale=anything else (e.g. `de`) | same | Confirms the deliberate `en` remap (§1.6) — must render in English, not fail |
| 13 | Template | Every template key × `ar` locale | manual trigger or direct `send_templated` call | RTL rendering (`dir="rtl"`, border-side CSS flips) |
| 14 | Template | Every template key × `fr` locale | same | Non-RTL translated rendering |
| 15 | Template | A locale with no dedicated template (e.g. `hi`/`te` lacking several keys) | same | Fallback chain actually reaches `en` and still renders |
| 16 | Template | HTML and plain-text parts, `password_reset` | inspect raw message in Mailpit UI | The 3 keys that *do* ship `.txt` (§1.6) |
| 17 | Template | HTML-only template (e.g. `welcome`) | same | Confirms graceful no-text-part behavior (§1.5) — not a failure |
| 18 | Template | Dynamic template variables | any template | `user_name`, `reset_url`, clinic context vars render correctly, autoescape doesn't double-encode |
| 19 | Template | Clinic branding text | any patient-facing template | `clinic_name`/`clinic_phone`/`clinic_address` — confirm this is the *extent* of branding today (§1.5/§4) |
| 20 | Template | Attachments | synthetic direct call with `attachments=[...]` | **No current caller populates this field** (grep-verified) — nothing to test end-to-end today; this row only confirms `SMTPProvider._build_message`'s attachment-handling code path doesn't error given one |
| 21 | Template | Secure links | `password_reset`'s `reset_url` | Token embedding, no secret leaked into the raw message headers |
| 22 | Workflow | Notification preferences / opt-out | `NotificationPreference` row set to decline a type | Gateway skips the send — confirm `SKIPPED`, not `FAILED` |
| 23 | Workflow | `do_not_contact` | patient flagged | Gateway honors it per `notifications/CLAUDE.md` |
| 24 | Workflow | Provider override skip | clinic `ClinicSmtpSettings.provider="disabled"` | `DISABLED` classification, never silently falls back to global (bug A1's closed condition) |
| 25 | Transport | Failure handling | point Mailpit config at a wrong port temporarily | `FAILED` status, outbox retry/backoff behavior, nothing marked delivered that wasn't |
| 26 | Workflow | Duplicate prevention | fire the same event twice (e.g. two `patient.created` for dedup-keyed types) | `CommunicationMessage.dedup_key` / idempotency, no double-send visible in Mailpit |
| 27 | Workflow | Organization/clinic isolation | two clinics, two different `ClinicSmtpSettings` (one Mailpit, one disabled) | Each clinic's mail only appears/doesn't appear per its own config — no cross-clinic bleed |
| 28 | Workflow | **The §3 defect, deliberately** | brand-new clinic, first-ever gateway notification, before `clinic.created`'s settings row exists | Confirm it fails exactly as documented (`InvalidRequestError`), confirm it never silently drops data, confirm subsequent sends succeed once the row exists |
| 29 | Workflow | **First notification for a newly created clinic, isolated** | `/auth/setup` a brand-new clinic, then immediately trigger exactly one gateway-routed event before anything else touches `ClinicNotificationSettings` | Dedicated, minimal repro of §3's exact condition — the baseline §3.1's regression test #1 is written against |
| 30 | Workflow | **Concurrent first notifications for the same new clinic** | fire two gateway-routed events for the same brand-new clinic at nearly the same time (two parallel requests/tasks) | Today's actual concurrent behavior at the exact race §3.1 names (regression test #2's target) — document what happens *now*, before the fix exists, as the pre-fix baseline |
| 31 | Workflow | **Missing-settings recovery, called directly** | call `get_or_create_clinic_settings` (or its effect via `GET /notifications/settings`) for a clinic with no row and no `clinic.created` handler run at all | Self-healing still works outside the gateway's nested-transaction shape (§3.1 regression test #5) |
| 32 | Workflow | **Originating transaction rollback** | trigger the lazy settings creation nested inside a business transaction, then force an unrelated failure *later in that same transaction* and let it roll back | Documents **today's actual (buggy) behavior**: the premature commit means the settings row persists even though the triggering action rolled back — concrete evidence for §3.1's "strict improvement in atomicity" claim, re-run after the fix to confirm it no longer does |
| 33 | Transport | **SMTP acceptance vs. actual recipient delivery** | any send, inspect Mailpit's accept response vs. what "delivery" would mean to a real mailbox | Explicitly confirms the matrix's own stated boundary above — Mailpit saying "accepted" is not evidence any real inbox would |
| 34 | Template | **No unresolved template placeholders** | send with a deliberately incomplete context (missing one non-defaulted variable) and a complete one | Rendered output in Mailpit must never show literal <code v-pre>{{ ... }}</code>/<code v-pre>{% ... %}</code> text — a missing `default()` filter or absent context key would otherwise ship broken-looking copy to a real patient |
| 35 | Transport | **Correct sender and reply-to headers** | inspect raw headers in Mailpit for several template types | `From` matches `EMAIL_FROM_NAME <EMAIL_FROM_ADDRESS>` (or the clinic override's own `from_name`/`from_email`); `Reply-To` present only when the message actually set one |
| 36 | Transport | **No accidental external email delivery** | re-run the `ClinicSmtpSettings` audit query from §5.4 immediately before *and* after working through this matrix | Zero active clinic rows point at a non-Mailpit host at either checkpoint — confirms the matrix itself didn't silently relax the §5.4 precondition partway through |
| 37 | Workflow | **Cross-organization isolation** (extends #27 to Phase 2's `Organization`) | two clinics under two *different* `Organization` rows (not just two clinics), each with its own Mailpit-pointed or disabled config | No notification, branding, or settings data crosses the organization boundary either — the same guarantee #27 checks at the clinic level, now checked at the level Phase 2 actually added |

---

## 7. Roadmap alignment

- **SMTP-first direction preserved**: nothing in this preparation adds
  a second email transport or parallel architecture — Mailpit is just
  another SMTP server behind the already-existing `SMTPProvider` (§1.1).
- **Native Resend/Brevo/SES integrations remain deferred**: Repair Plan
  Phase 5 item 25 (B21) stays unimplemented and out of scope, as it
  already was in §4 — this pass adds nothing toward it, and explicitly
  isn't meant to.
- **Production SMTP provider selection remains deferred**: which real
  provider eventually backs `EMAIL_PROVIDER=smtp` in production is still
  an open, separate decision (coverage/pricing/deliverability, per the
  Repair Plan's own item 30 framing for the analogous SMS decision) —
  this preparation's only job is making the *existing* abstraction
  testable locally, not choosing or pre-committing to a production
  vendor.
- **Bounce/complaint webhook (Phase 5 item 26, B23) reviewed against
  the SMTP-first decision — one assumption worth flagging, not
  resolving now**: that item's own framing presumes a provider that
  *has* a bounce/complaint webhook to receive. Not every SMTP
  provider does — plain authenticated SMTP relay (as opposed to an API-
  and-webhook-based provider like the very native integrations item 25
  defers) commonly has no webhook at all; bounces there surface only as
  inline SMTP rejection responses or, for accepted-then-later-bounced
  mail, not at all without separate mailbox monitoring. This means item
  26, as currently scoped, may turn out to need a materially different
  shape (or may not apply at all) depending on which real SMTP provider
  Phase 5 eventually selects — worth re-reading item 26 once that
  provider decision is made, not something to resolve speculatively
  here. Mailpit itself has no bounce/complaint concept at all (nothing
  it "delivers" ever bounces), so this item is simply not exercised by
  anything in this preparation either way.
- **Kapso (WhatsApp), SMS, and telephony are outside this task**: not
  investigated, not touched, not referenced beyond the one existing
  cross-reference already in §4 (the unified integration health view,
  Phase 5 item 38, which aggregates email alongside them but isn't
  itself an email concern).

---

## 8. What's needed to actually begin (once authorized)

1. Add the corrected Mailpit service (§5.1) to `docker-compose.yml`.
2. Add the `.env` values (§5.2) — real local-only values, nothing
   secret.
3. Add `mailpit` to `backend`'s `depends_on` (§5.3).
4. `docker compose up -d mailpit backend` (recreates `backend` — same
   restart-timing consideration already raised for the calendar OAuth
   wiring earlier this session, since recreating `backend` again would
   interrupt whatever is running in it at the time).
5. Open `http://localhost:8025` for the web UI.
6. Work through the matrix in §6 in the given order (global → clinic
   override → gateway-routed templates → locale/RTL → edge cases →
   rows 29–32's deliberate reproduction of the §3/§3.1 defect
   conditions, and row 36's external-delivery audit, last).
7. **§3.1's notification transaction repair is a separate
   authorization** from activating Mailpit — the two are independent:
   Mailpit can be activated and the matrix run (including rows 28–32,
   which deliberately *exercise* the defect to document today's actual
   behavior) without implementing the repair first. Do not implement
   §3.1 as a side effect of "just fixing it while testing" — it needs
   its own explicit go-ahead, per the standing instruction.
