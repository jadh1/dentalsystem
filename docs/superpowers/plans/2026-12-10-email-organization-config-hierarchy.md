# Organization-Level Email Configuration Hierarchy (SUB-J) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Insert one new, optional "organization" tier between the existing global platform default and the existing per-clinic override in email configuration resolution, so an organization gets its own sender identity, usage limits, and (optionally) custom SMTP or an `allow_clinic_smtp_override` policy — with zero behavioral change for any organization that never touches the feature, and with platform-controlled entitlements kept structurally separate from what an organization can edit about itself.

**Architecture:** Two new tables, not one — `OrganizationEmailSettings` (organization-editable: identity, optional custom SMTP, override policy) and `OrganizationEmailQuota` (platform-controlled: allowance, bonus, unlimited flag, usage counters), mirroring the already-shipped split between `WhatsappKapsoSettings` (clinic-editable) and `WhatsappOrganizationQuota` (platform-only, `router_platform.py`-gated). `EmailService.resolve_email_availability` (`backend/app/core/email/service.py:169-248`) gains one new resolution step, governed by an explicit resolution matrix (below), between its existing clinic-row check and its `GLOBAL_FALLBACK` return.

**Tech Stack:** FastAPI, SQLAlchemy 2.0 (async), Alembic (notifications branch), Pydantic v2, the project's existing Fernet-based credential encryption, Vue 3 / Nuxt UI.

**Spec:** Product owner's "Complete Production Email Architecture" mandate (2026-12-10), §3, as corrected by the 2026-12-11 security/architecture review (incorporated throughout).

> **Reconciliation note, 2026-12-11 (mandatory corrections):** the original single-table design let an organization's own `PUT /organizations/email-settings` endpoint write platform-controlled quota fields (`is_unlimited`, allowance overrides) directly — a genuine privilege-escalation bug, found and fixed by splitting the table (Task 1) exactly the way `WhatsappOrganizationQuota` already proved out. Quota reservation is now idempotent per outbox message, not a bare increment (Task 6). Credential encryption is now an extensible, retirable keyring, not a hardcoded two-version scheme (Task 3). A complete configuration-resolution matrix replaces prose (Task 4). The org sender-identity feature is now explicitly domain-gated — an org cannot claim an arbitrary `from_email` domain before SUB-K's verified-domain authorization exists for it (Task 4/5) — closing a real spoofing/reputation window that existed in the sequencing between this plan shipping and SUB-K shipping. The clinic-side "why isn't my SMTP being used" explanation now actually touches the existing clinic SMTP settings endpoint, not only new org-side screens (Task 8). This plan's own migration is renumbered `notif_0017` (SUB-A now claims `notif_0015`/`notif_0016`).

## Global Constraints

- Every existing `ClinicSmtpSettings` row and every existing organization's behavior must be byte-identical after this ships, until an org admin or platform admin explicitly configures something.
- No organization-supplied Resend credential, ever — enforced structurally: `OrganizationEmailSettings`'s schema has no field shaped like an API key or secret token (Task 1's own schema is the proof; Task 7 adds a test asserting this).
- Platform-controlled entitlements (quota, allowance, unlimited flag, custom-domain permission) live in a table an organization's own RBAC role can never write to — `OrganizationEmailQuota` is reachable only via `require_permission`-style platform-scoped endpoints (mirroring `router_platform.py`'s existing WhatsApp-quota endpoints), never via `require_org_permission`.
- `OrganizationEmailSettings`'s custom-SMTP fields reuse the one authoritative encryption keyring this plan extends (Task 3) — no second encryption scheme.
- Strict tenant isolation: every query filters by `organization_id`; org-scoped endpoints use `require_org_permission`, platform-scoped endpoints use the platform permission convention — never crossed.
- `ruff check` / `ruff format --check` clean on every touched file. Type hints required throughout.
- Every new DB column/table is additive — no destructive migration, no backfill.
- No commit without separate explicit authorization beyond this plan's approval.

## Review Focus

1. **Org admin attempts to set their own quota/unlimited flag via the org-scoped settings endpoint** — must be structurally impossible (the field doesn't exist on that table/schema), not merely permission-checked.
2. **Org sets `allow_clinic_smtp_override=False` while a clinic already has an active `ClinicSmtpSettings` row** — the next send must stop using the clinic's own provider immediately, and the clinic's own settings page must say why.
3. **The same outbox message is retried after a transient failure** — quota must not be double-counted for one logical send attempt.
4. **An organization with no verified custom domain sets `from_email` to `billing@some-domain-they-do-not-own.com`** — rejected at the configuration-write boundary; the platform's own sending domain is the only allowed domain until SUB-K grants a verified one.
5. **An organization that never touches this feature** — resolves exactly as if neither new table existed.

---

### Task 1: `OrganizationEmailSettings` (org-editable) and `OrganizationEmailQuota` (platform-controlled) — two tables, migration `notif_0017`

**Files:**
- Modify: `backend/app/modules/notifications/models.py` (two new models)
- Create: `backend/app/modules/notifications/migrations/versions/notif_0017_organization_email_settings.py`
- Test: `backend/tests/modules/notifications/test_organization_email_settings_model.py`
- Test: `backend/tests/modules/notifications/test_organization_email_quota_model.py`

**Interfaces:**
- Produces: `OrganizationEmailSettings(organization_id: UUID [PK, FK organizations.id], from_name: str | None, from_email: str | None, reply_to: str | None, smtp_provider: str | None, smtp_host: str | None, smtp_port: int, smtp_username: str | None, smtp_password_encrypted: str | None, smtp_use_tls: bool, smtp_use_ssl: bool, allow_clinic_smtp_override: bool [default True], active_domain_id: UUID | None [FK, added by SUB-K's migration])`. **No quota, allowance, or usage field on this table** — that is the structural fix for Review Focus #1.
- Produces: `OrganizationEmailQuota(organization_id: UUID [PK, FK organizations.id], monthly_allowance_override: int | None, is_unlimited: bool [default False], bonus_allowance_this_period: int [default 0], custom_domains_enabled: bool [default False — platform entitlement, see SUB-K], max_domains: int [default 1], period_start: date, emails_sent_this_period: int [default 0])` — same shape as `WhatsappOrganizationQuota`, same lazy-create-on-first-write convention, editable **only** through a platform-scoped router (Task 5).

- [ ] **Step 1: Write the failing tests**

```python
async def test_no_row_for_organization_is_the_default_state_settings(db_session, organization): ...
async def test_no_row_for_organization_is_the_default_state_quota(db_session, organization): ...
async def test_allow_clinic_smtp_override_defaults_true(db_session, organization): ...
def test_organization_email_settings_schema_has_no_quota_or_allowance_field():
    # introspects OrganizationEmailSettings's own columns and asserts none
    # of them match {"is_unlimited", "monthly_allowance_override",
    # "bonus_allowance_this_period", "emails_sent_this_period"} — the
    # structural guarantee behind Review Focus #1
    ...
```

- [ ] **Step 2: Run to verify failure**

- [ ] **Step 3: Add both models and write migration `notif_0017`**, chaining `down_revision` from SUB-A's `notif_0016` (confirm that's still the real head at implementation time — SUB-A executes first per the program's own ordering, so this should already be true, but re-check rather than assume). `active_domain_id` has no FK constraint yet (SUB-K adds it).

- [ ] **Step 4: Run to verify pass, Alembic round-trip check**

- [ ] **Step 5: Commit** (prepared, not executed without separate authorization)

```bash
git add backend/app/modules/notifications/models.py \
  backend/app/modules/notifications/migrations/versions/notif_0017_organization_email_settings.py \
  backend/tests/modules/notifications/test_organization_email_settings_model.py \
  backend/tests/modules/notifications/test_organization_email_quota_model.py
git commit -m "feat(notifications): add OrganizationEmailSettings and OrganizationEmailQuota, structurally separated (SUB-J task 1)"
```

---

### Task 2: Mandatory-email quota bypass, made explicit and tested

**Files:**
- Test: `backend/tests/test_mandatory_email_quota_bypass.py` (no production code change expected — see below)

**Interfaces:**
- Consumes: `EmailService.send`'s existing `clinic_id: UUID | None = None` parameter and its already-documented behavior ("Calls with no db/clinic_id ... always use the global provider").

Correction context: because Task 6's quota guard (below) only ever activates when `clinic_id` is supplied, and every mandatory identity/security email in this codebase (password reset, email verification) already calls `EmailService.send`/`send_templated` without `clinic_id` (confirmed by reading `core/auth/service.py`'s call sites before writing this task's test — re-confirm at implementation time rather than trust this note), the bypass is already true by construction. This task's entire job is to make that guarantee **explicit and regression-tested**, not implicit and accidental — a future change to the auth module that started passing `clinic_id` to a password-reset send would silently reintroduce the exact failure mode the product owner's correction named.

- [ ] **Step 1: Write the failing test**

```python
async def test_password_reset_email_bypasses_org_quota_even_when_org_at_limit(db_session, organization_at_quota_limit):
    # organization has an OrganizationEmailQuota row already at its limit;
    # the password-reset send path (core/auth/service.py's actual call,
    # not a hand-rolled approximation of it) must still succeed.
    ...
async def test_email_verification_send_bypasses_org_quota_even_when_org_at_limit(db_session, organization_at_quota_limit): ...
```

- [ ] **Step 2: Run to verify failure** (this test should FAIL only if some future change broke the guarantee — if it fails right now, that is itself a finding to report, not silently work around)

Run: `cd backend && python -m pytest tests/test_mandatory_email_quota_bypass.py -v`
Expected: PASS today, by construction — if it fails, stop and report rather than add a workaround

- [ ] **Step 3: No production code change if Step 2 passed as expected.** If it did not, the fix belongs to whichever call site regressed, not to this test file — name the exact call site in this task's completion note.

- [ ] **Step 4: Commit** (prepared, not executed without separate authorization)

```bash
git add backend/tests/test_mandatory_email_quota_bypass.py
git commit -m "test(email): lock in that mandatory identity/security emails bypass organization quota (SUB-J task 2)"
```

---

### Task 3: Extensible, retirable versioned credential keyring

**Files:**
- Modify: `backend/app/core/email/encryption.py`
- Modify: `backend/app/config.py`
- Test: `backend/tests/test_email_encryption_versioning.py`

**Interfaces:**
- Produces: `settings.EMAIL_ENCRYPTION_KEYRING: dict[int, SecretStr]` — parsed once from a single JSON-object env var (`EMAIL_ENCRYPTION_KEYRING='{"1": "...", "2": "..."}'`), not a hardcoded `CURRENT_VERSION`/`KEY_V2` pair — this is the "extensible" correction: adding a version 3 is an env var edit, never a code change. `settings.EMAIL_ENCRYPTION_KEY_CURRENT_VERSION: int` selects which keyring entry new writes use. `settings.EMAIL_ENCRYPTION_RETIRED_VERSIONS: list[int] = []` — the "retirement" correction: `decrypt_password` raises a new `RetiredKeyError` (not `InvalidToken`) when a ciphertext's version is in this list, instead of silently succeeding — forcing an explicit, auditable re-encryption pass (a new one-off script, `backend/app/cli/reencrypt_email_credentials.py`, reading every `ClinicSmtpSettings`/`OrganizationEmailSettings` row with the old-version prefix, decrypting with the not-yet-retired key, and re-writing with the current version) **before** a version is added to the retired list — retirement is a cutover an operator deliberately flips only after confirming that script has run, not a passive side-effect of adding a new key.
- `encrypt_password(password: str) -> str` (unchanged signature) prefixes output with `"v{N}:"` where `N = settings.EMAIL_ENCRYPTION_KEY_CURRENT_VERSION`. `decrypt_password(encrypted: str) -> str` (unchanged signature) reads the prefix; absent a prefix, treats it as version `0`/`1` (today's sole scheme, same key material) for backward compatibility with every row already in the database.

- [ ] **Step 1: Write the failing tests**

```python
def test_legacy_unprefixed_ciphertext_still_decrypts(): ...
def test_new_ciphertext_uses_current_version_from_keyring():
    encrypted = encrypt_password("hunter2")
    assert encrypted.startswith(f"v{settings.EMAIL_ENCRYPTION_KEY_CURRENT_VERSION}:")
def test_adding_a_third_keyring_version_requires_no_code_change(monkeypatch):
    # monkeypatch EMAIL_ENCRYPTION_KEYRING to include version 3 and bump
    # CURRENT_VERSION to 3 purely via settings — new encrypt_password
    # calls immediately use it, no source change needed
    ...
def test_retired_version_raises_on_decrypt_instead_of_succeeding(monkeypatch):
    # mark version 1 retired; a v1-prefixed ciphertext now raises
    # RetiredKeyError, not a silent successful decrypt
    with pytest.raises(RetiredKeyError):
        decrypt_password(v1_ciphertext)
def test_reencryption_script_migrates_before_retirement_is_safe():
    # runs the new cli script against a v1-encrypted row, confirms it is
    # rewritten with the current version and still decrypts to the same plaintext
    ...
```

- [ ] **Step 2: Run to verify failure**

- [ ] **Step 3: Implement the keyring, `RetiredKeyError`, and the re-encryption CLI script**

- [ ] **Step 4: Run to verify pass, then run the full existing SMTP settings test suite for regressions**

- [ ] **Step 5: Commit** (prepared, not executed without separate authorization)

```bash
git add backend/app/core/email/encryption.py backend/app/config.py backend/app/cli/reencrypt_email_credentials.py \
  backend/tests/test_email_encryption_versioning.py
git commit -m "feat(email): extensible, retirable versioned credential keyring (SUB-J task 3)"
```

---

### Task 4: Complete resolution matrix and domain-gated sender identity in `EmailService`

**Files:**
- Modify: `backend/app/core/email/service.py:169-248` (`resolve_email_availability`, `send`)
- Test: `backend/tests/test_email_organization_resolution.py`

**Interfaces:**
- Consumes: `OrganizationEmailSettings`/`OrganizationEmailQuota` (Task 1), `Clinic.organization_id`.
- Produces: `resolve_email_availability` keeps its exact signature. The full resolution matrix this task implements and tests every row of:

| Clinic row | `allow_clinic_smtp_override` | Org row | Result |
|---|---|---|---|
| absent | — | absent | `GLOBAL_FALLBACK`, no identity override (today's exact behavior) |
| absent | — | present, SMTP configured | `AVAILABLE`, org's SMTP provider |
| absent | — | present, identity-only (no SMTP) | `GLOBAL_FALLBACK`, but `send()` applies org's `from_name`/`from_email`/`reply_to` — gated by the domain rule below |
| active, valid | `True` (default) or absent org row | — | `AVAILABLE`, clinic's own SMTP (today's exact behavior) |
| active, valid | `False` | present | clinic row is ignored entirely; resolves as if the clinic row were absent (falls to the org/global rows above) |
| active, valid | `False` | absent | treated as `allow_clinic_smtp_override` defaulting `True` (no org row means no policy exists yet) — clinic row still honored, **not** silently disabled by a policy that was never actually set |
| `smtp` selected, no host (incomplete) | — | — | `INVALID_CONFIG` (today's exact behavior, org tier never consulted for an explicitly-broken clinic config — a clinic that started configuring something gets its own loud failure, not a silent fallback to a tier it never asked for) |
| `disabled` | — | — | `DISABLED` (today's exact behavior, never falls through to org/global) |
| any | — | — | **mandatory security/identity emails** (no `clinic_id` passed at all) always bypass every row of this table — see Task 2 |

**Domain-gated sender identity (mandatory correction):** when applying an org's `from_name`/`from_email` in the identity-only row above, validate `from_email`'s domain. If SUB-K's `OrganizationEmailDomain` table doesn't exist yet (this plan may execute before SUB-K), or the org has no `active_domain_id` referencing a row with `status == "verified"`, the domain **must** equal `settings.RESEND_SENDING_DOMAIN` (the platform's own default) — the org may still customize the local part and display name (`billing@{platform-domain}`, from_name `"Acme Dental"`), but not the domain itself. Enforce this at the configuration-write boundary (Task 5's endpoint validates on `PUT`) **and** defensively again here at send time (defense-in-depth — a row written before this validation existed, or written by a future code path that forgets to call the validator, must still not result in sending from an unauthorized domain).

- [ ] **Step 1: Write the failing tests** — one test per row of the matrix above, plus:

```python
async def test_org_identity_from_email_must_match_platform_domain_without_verified_custom_domain(db_session, organization, clinic): ...
async def test_org_identity_from_email_allowed_on_platform_domain_local_part_customization(db_session, organization, clinic): ...
async def test_no_org_row_behaves_exactly_as_today(db_session, organization, clinic): ...
```

- [ ] **Step 2: Run to verify failure**

- [ ] **Step 3: Implement the resolution matrix and the domain-gate validation**

- [ ] **Step 4: Run to verify pass, then run the full existing email test suite for regressions**

Run: `cd backend && python -m pytest tests/test_email_organization_resolution.py tests/test_email_provider_production.py tests/test_email_branding.py tests/test_email_verification.py tests/test_email_header_injection.py tests/modules/notifications/test_email_rate_limit.py tests/test_email_suppression_enforcement.py -v`

- [ ] **Step 5: Commit** (prepared, not executed without separate authorization)

```bash
git add backend/app/core/email/service.py backend/tests/test_email_organization_resolution.py
git commit -m "feat(email): complete organization resolution matrix with domain-gated sender identity (SUB-J task 4)"
```

---

### Task 5: Platform-scoped quota/entitlement endpoints and org-scoped settings endpoint (RBAC-separated)

**Files:**
- Create: `backend/app/modules/notifications/router_organizations.py` (org-scoped: settings only)
- Create or modify: `backend/app/modules/whatsapp_kapso/router_platform.py`-sibling — confirm whether a shared, generic `core/auth/router_platform.py` already exists before creating a second platform router module; if a shared one exists, add this plan's two quota endpoints there instead of creating a new file (avoids a duplicate "platform router" mechanism)
- Modify: `backend/app/modules/notifications/module.py` (`get_permissions()` — add `org_email_settings.read`, `org_email_settings.write`; and, if the platform router lives outside this module, whatever cross-module permission convention `platform.whatsapp_quota.*` already established for its sibling)
- Test: `backend/tests/modules/notifications/test_organization_email_settings_router.py`
- Test: `backend/tests/modules/notifications/test_platform_email_quota_router.py`

**Interfaces:**
- Produces: `GET/PUT /api/v1/organizations/email-settings` (org-scoped, `require_org_permission`, touches only `OrganizationEmailSettings` — the request/response schema has no quota field, enforced by the same structural guarantee as Task 1). `GET/PUT /api/v1/platform/email-quota/{organization_id}` (platform-scoped, mirroring `platform.whatsapp_quota.read`/`.write`'s existing convention exactly, touches only `OrganizationEmailQuota`). Never serializes `smtp_password_encrypted`.

- [ ] **Step 1: Write the failing tests**

```python
async def test_org_admin_can_read_and_write_own_org_settings(client, org_admin_auth_headers): ...
async def test_org_admin_cannot_write_quota_fields_via_org_endpoint(client, org_admin_auth_headers):
    # PUT /organizations/email-settings with an extra, unexpected
    # "is_unlimited": true field in the request body -> either 422
    # (unknown field rejected) or silently ignored, but OrganizationEmailQuota
    # must be provably unchanged either way
    ...
async def test_only_platform_admin_can_write_quota(client, org_admin_auth_headers, platform_admin_auth_headers): ...
async def test_cannot_read_another_organizations_settings(client, org_admin_auth_headers, other_organization): ...
```

- [ ] **Step 2: Run to verify failure**

- [ ] **Step 3: Implement both routers, schemas, and permission registration**

- [ ] **Step 4: Run to verify pass**

- [ ] **Step 5: Commit** (prepared, not executed without separate authorization)

```bash
git add backend/app/modules/notifications/router_organizations.py backend/app/modules/notifications/module.py \
  backend/tests/modules/notifications/test_organization_email_settings_router.py \
  backend/tests/modules/notifications/test_platform_email_quota_router.py
git commit -m "feat(notifications): RBAC-separated organization settings and platform quota endpoints (SUB-J task 5)"
```

---

### Task 6: Idempotent, concurrency-safe organization quota reservation

**Files:**
- Create: `backend/app/modules/notifications/org_email_quota.py`
- Create: `backend/app/modules/notifications/migrations/versions/notif_0018_org_email_quota_reservation.py`
- Modify: `backend/app/core/email/service.py` (`send` — call the guard when `clinic_id` is supplied)
- Test: `backend/tests/modules/notifications/test_org_email_quota.py`

**Interfaces:**
- Produces: `OrganizationEmailQuotaReservation(communication_message_id: UUID [PK, FK communication_messages.id], organization_id: UUID, period_start: date, created_at: datetime)` — the idempotency correction: the **primary key is the outbox message's own id**, so a second reservation attempt for the same message (a retry of the same logical send) is a plain `IntegrityError` on insert, caught and treated as "already reserved, proceed without incrementing again" — not a second counter increment. `OrganizationEmailQuotaGuard.check_and_reserve(db: AsyncSession, organization_id: UUID, communication_message_id: UUID) -> bool` — same `SELECT ... FOR UPDATE` + roll-period shape as `OrganizationWhatsappQuotaGuard`, but keyed by message id for the idempotency guarantee above.

- [ ] **Step 1: Write the failing tests**

```python
async def test_unlimited_org_never_blocked(db_session, organization): ...
async def test_org_at_limit_blocks_further_sends(db_session, organization): ...
async def test_concurrent_sends_near_limit_do_not_overcount(db_session, organization): ...
async def test_retrying_the_same_outbox_message_does_not_double_count(db_session, organization, communication_message):
    # check_and_reserve called twice with the SAME communication_message_id
    # (simulating an outbox retry) -> emails_sent_this_period increments
    # exactly once, not twice
    ...
async def test_period_rolls_over_and_resets_bonus(db_session, organization): ...
```

- [ ] **Step 2: Run to verify failure**

- [ ] **Step 3: Implement the reservation table, migration `notif_0018`, and the guard**

- [ ] **Step 4: Wire into `EmailService.send`** — reserve just before `provider.send()`; a block returns `EmailResult(status=SKIPPED, provider="org_quota_exceeded", ...)`.

- [ ] **Step 5: Run full email + quota suite for regressions**

- [ ] **Step 6: Commit** (prepared, not executed without separate authorization)

```bash
git add backend/app/modules/notifications/org_email_quota.py \
  backend/app/modules/notifications/migrations/versions/notif_0018_org_email_quota_reservation.py \
  backend/app/core/email/service.py backend/tests/modules/notifications/test_org_email_quota.py
git commit -m "feat(notifications): idempotent, message-keyed organization email quota reservation (SUB-J task 6)"
```

---

### Task 7: Structural no-credential guarantee (regression test only)

**Files:**
- Test: `backend/tests/test_organization_never_supplies_resend_credential.py`

**Interfaces:**
- Consumes: `OrganizationEmailSettings` schema (Task 1).

- [ ] **Step 1: Write the failing test**

```python
def test_organization_email_settings_schema_has_no_credential_field():
    # introspects both the SQLAlchemy model and the Pydantic
    # Update/Response schemas (Task 5) for any field name/type suggestive
    # of an API key/token/credential beyond the already-reviewed SMTP
    # password field — fails loudly if one is ever added without this
    # test being deliberately updated alongside it
    ...
```

- [ ] **Step 2: Run to verify failure, then pass once Tasks 1/5 exist**

- [ ] **Step 3: Commit** (prepared, not executed without separate authorization)

```bash
git add backend/tests/test_organization_never_supplies_resend_credential.py
git commit -m "test(email): lock in that organizations never supply their own Resend credential (SUB-J task 7)"
```

---

### Task 8: Clinic-side "why isn't my SMTP being used" explanation

**Files:**
- Modify: `backend/app/modules/notifications/router.py:720-751` (`get_smtp_settings` response)
- Modify: `frontend/app/components/settings/pages/` — the existing clinic SMTP settings page (confirm exact filename before editing)
- Test: `backend/tests/modules/notifications/test_clinic_smtp_override_explanation.py`

**Interfaces:**
- Produces: `SmtpSettingsResponse` gains `override_disabled_by_organization: bool` and, when `True`, `override_disabled_reason: str` (a fixed, translatable message, not free text) — populated by checking the clinic's `OrganizationEmailSettings.allow_clinic_smtp_override` (Task 1) even when the clinic's own row is otherwise valid and would normally resolve to `AVAILABLE`. The frontend's existing clinic SMTP page renders a visible banner using this field rather than silently showing a form that looks functional but whose values are no longer actually used.

- [ ] **Step 1: Write the failing tests**

```python
async def test_get_smtp_settings_flags_override_disabled_when_org_policy_blocks_it(client, clinic_admin_auth_headers): ...
async def test_get_smtp_settings_does_not_flag_when_no_org_policy_exists(client, clinic_admin_auth_headers): ...
```

- [ ] **Step 2: Run to verify failure**

- [ ] **Step 3: Implement the response field and the frontend banner**

- [ ] **Step 4: Run to verify pass; typecheck frontend**

- [ ] **Step 5: Commit** (prepared, not executed without separate authorization)

```bash
git add backend/app/modules/notifications/router.py \
  backend/tests/modules/notifications/test_clinic_smtp_override_explanation.py
git commit -m "feat(notifications): explain to a clinic admin when org policy has disabled their SMTP override (SUB-J task 8)"
```

## Self-Review Notes (completed by the plan author, 2026-12-11 revision)

1. **Spec coverage:** org/platform separation (Task 1, 5), mandatory-email bypass made explicit (Task 2), versioned+retirable keyring (Task 3), complete resolution matrix (Task 4), managed delivery with no org credential, structurally guaranteed (Task 1, 7), domain-gated sender identity (Task 4), idempotent concurrency-safe quota (Task 6), clinic-side explanation (Task 8).
2. **Step scan:** every "implementer's choice" (e.g., whether a shared platform router module already exists) is flagged explicitly rather than guessed.
3. **Type consistency:** `OrganizationEmailQuotaGuard.check_and_reserve`'s signature (now message-keyed) is fixed in Task 6 and not referenced with a different shape elsewhere; `resolve_email_availability`'s signature stays unchanged throughout.
4. **Review Focus:** #1 → Task 1's schema test + Task 5's write-boundary test; #2 → Task 4's matrix row + Task 8; #3 → Task 6's retry test; #4 → Task 4's domain-gate tests; #5 → Task 4's `test_no_org_row_behaves_exactly_as_today`.
5. **Proportion:** eight tasks for a corrected, now-structurally-safer subsystem — two of the eight (2, 7) are intentionally test-only tasks locking in guarantees the rest of the design already provides, not padding.

**Open items flagged for the coordinator:** whether a shared `core`-level platform router module already exists for Task 5 to extend (confirm before creating a new file); the 90-day/60-minute-style numeric defaults this plan introduces nowhere directly — this plan introduces none itself, but inherits SUB-A's.
