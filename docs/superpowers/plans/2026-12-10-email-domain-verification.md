# Resend Domain Verification Lifecycle (SUB-K) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Let an organization register, verify, monitor, and remove its own custom sending domain through Resend's native Domains API, with DNS records surfaced in a professional frontend flow — structurally guaranteeing positive, continuously-verified sender authorization (default-deny, never default-allow), globally safe hostname ownership, platform-controlled custom-domain entitlements, and recoverable creation/deletion against a real external API that can fail between our two systems.

**Architecture:** `OrganizationEmailDomain` (many per organization, globally unique on hostname) wraps a thin Resend Domains API client (`backend/app/core/email/resend_domains.py`) using the domain-management-scoped credential SUB-A's Task 1 introduced (`RESEND_DOMAINS_API_KEY`, falling back to `RESEND_API_KEY` if unset). `OrganizationEmailSettings.active_domain_id` (SUB-J Task 1) is the only domain-shaped thing `EmailService` itself reads. Domain lifecycle events (`domain.created`/`updated`/`deleted`) route through SUB-A's one shared webhook endpoint via the injectable handler SUB-A's Task 3 reserved for this purpose — no second webhook endpoint.

**Tech Stack:** FastAPI, SQLAlchemy 2.0 (async), Alembic (notifications branch), `httpx`, APScheduler, Vue 3 / Nuxt UI.

**Spec:** Product owner's mandate (2026-12-10), §6, as corrected by the 2026-12-11 security/architecture review (incorporated throughout).

**Resend API shapes confirmed live, 2026-12-10 — re-confirm again at implementation time:**
- Create: `POST /domains` — `name`, `region` (default `us-east-1`), optional tracking/tls/capabilities fields.
- Domain object: `{object, id, name, status, created_at, region, ..., records: [...]}`. Each record: `{record, name, type, ttl, status, value, priority}`.
- Verify: `POST /domains/{id}/verify`. Status values seen: `not_started`, `pending`, `verified`, `failed` (`temporary_failure` unconfirmed — re-check).
- Webhook catalog also includes `domain.created`/`domain.updated`/`domain.deleted` (this plan's concern) and `email.suppressed`/`suppression.added`/`suppression.removed` (SUB-A's concern, not this plan's).

> **Reconciliation note, 2026-12-11 (mandatory corrections):** the original design let two different organizations each hold their own DB row claiming the same hostname (unique constraint was scoped per-organization, not global) — fixed to a global uniqueness constraint (Task 1). Monitoring only ever polled non-verified domains and never consumed Resend's own `domain.*` webhook events, meaning a domain that stopped being verified between polls (DNS records removed, domain lapsed) could go undetected for a full polling interval or longer — fixed with continuous monitoring of verified domains too, plus real webhook consumption (Task 5). Create/delete against Resend's live API had no recovery story for a crash between the external call and the local write — fixed with a pending-state + reconciliation design (Task 3). Custom-domain capability and the platform's total-domain ceiling (a real Resend plan limit) had no enforcement at all — fixed via `OrganizationEmailQuota`'s new `custom_domains_enabled`/`max_domains` fields (SUB-J Task 1) plus a new platform-wide cap (Task 6). This plan's domain table migration is renumbered to `notif_0020` (SUB-A now claims `0015`/`0016`/`0019`, SUB-J claims `0017`/`0018`) — confirm the real head at implementation time rather than trust this number if anything shifted.

## Global Constraints

- **Depends on SUB-A's Task 1 (credential scoping) and SUB-J's Task 1 (`active_domain_id`, `OrganizationEmailQuota.custom_domains_enabled`/`max_domains`) landing first.** Do not start Task 2 onward before both are merged.
- Never send from a domain whose current, freshly-read local `status` is not `"verified"` — enforced at `EmailService` (Task 7), never only at the UI layer. Default-deny: the absence of a positive, current verification record is itself a reason to refuse, not a reason to fall through to "probably fine."
- Never let an organization read, verify, or delete a domain row it does not own — every query filters by `organization_id`; a mismatched lookup returns 404, never 403.
- Hostname ownership is globally unique at the database level across every organization — a second organization cannot even create a local row for a hostname another organization already holds, regardless of that first row's verification status.
- Respect the platform's real Resend plan domain limit and each organization's own entitlement — enforced locally, before calling Resend's API, never discovered only when Resend itself rejects the call.
- Do not purchase, upgrade, or otherwise incur cost on the platform's Resend account — domain creation against the live API happens only in the guarded manual-only test (Task 9).
- Never print, log, or persist the raw `RESEND_DOMAINS_API_KEY` beyond what SUB-A's config already does.
- One webhook endpoint (SUB-A's), one domain table, one reconciliation job family — this plan extends SUB-A's webhook handler via its injectable hook, it does not add a second endpoint.
- `ruff check` / `ruff format --check` clean on every touched file. Type hints required throughout.
- Every new DB column/table is additive.
- No commit without separate explicit authorization; no live domain registered against Resend's real API outside Task 9's guarded test.

## Review Focus

1. **A verified, active domain stops being verified at Resend** (DNS records removed, domain lapses) **between polling cycles** — must be caught by the `domain.updated` webhook (not only the next poll), and the send-time check (Task 7) must independently distrust a `status` that hasn't been confirmed recently regardless of what triggered the staleness.
2. **Two organizations attempt to register the same hostname** — the second must be rejected by a database constraint before any Resend API call is made, with no information disclosure about the first organization.
3. **Our process crashes between a successful Resend API call and the corresponding local database write** (create or delete) — must be detectable and recoverable by a reconciliation job, not silently orphaned at the provider or left in an inconsistent local state forever.
4. **An organization without the `custom_domains_enabled` entitlement, or that has reached its platform-assigned `max_domains`, or whose creation would push the platform past its own total-domain ceiling** — rejected locally with a clear reason, never passed through to Resend's API to fail there instead.
5. **Organization A requests organization B's domain by ID** — GET/verify/DELETE must each independently filter by the caller's own `organization_id`.

---

### Task 1: `OrganizationEmailDomain` with globally unique hostname, and the `active_domain_id` FK

**Files:**
- Modify: `backend/app/modules/notifications/models.py`
- Create: `backend/app/modules/notifications/migrations/versions/notif_0020_organization_email_domains.py`
- Test: `backend/tests/modules/notifications/test_organization_email_domain_model.py`

**Interfaces:**
- Produces: `OrganizationEmailDomain(id: UUID [PK], organization_id: UUID [FK organizations.id, index], resend_domain_id: str | None, hostname: str [UNIQUE, globally — not scoped to organization_id], region: str, status: str ["creating" | "deleting" | "not_started" | "pending" | "verified" | "failed" — the first two are local-only transient states, never reported by Resend, used by Task 3's reconciliation design], dns_records: dict [JSONB], last_checked_at: datetime | None, created_at, updated_at)`. Table `organization_email_domains`. **Unique constraint on `hostname` alone** — the mandatory correction: a second organization's `POST /email-domains` for an already-claimed hostname fails at the database layer with a generic conflict message that does not reveal which organization holds it (Task 4's own responsibility to phrase the error that way).

- [ ] **Step 1: Write the failing test**

```python
async def test_hostname_is_globally_unique_across_organizations(db_session, organization, other_organization):
    first = OrganizationEmailDomain(organization_id=organization.id, hostname="clinic.example.com", region="us-east-1", status="not_started", dns_records={})
    db_session.add(first)
    await db_session.commit()
    dup = OrganizationEmailDomain(organization_id=other_organization.id, hostname="clinic.example.com", region="us-east-1", status="not_started", dns_records={})
    db_session.add(dup)
    with pytest.raises(IntegrityError):
        await db_session.commit()
```

- [ ] **Step 2: Run to verify failure**

- [ ] **Step 3: Add the model and write migration `notif_0020`** (chain from the real current head — confirm it at implementation time), including the deferred FK on `organization_email_settings.active_domain_id`.

- [ ] **Step 4: Run to verify pass, Alembic round-trip check**

- [ ] **Step 5: Commit** (prepared, not executed without separate authorization)

```bash
git add backend/app/modules/notifications/models.py \
  backend/app/modules/notifications/migrations/versions/notif_0020_organization_email_domains.py \
  backend/tests/modules/notifications/test_organization_email_domain_model.py
git commit -m "feat(notifications): add OrganizationEmailDomain with globally unique hostname (SUB-K task 1)"
```

---

### Task 2: Resend Domains API client (domain-management-scoped credential)

**Files:**
- Create: `backend/app/core/email/resend_domains.py`
- Test: `backend/tests/test_resend_domains_client.py`

**Interfaces:**
- Consumes: `settings.RESEND_DOMAINS_API_KEY` (falling back to `settings.RESEND_API_KEY` when unset — SUB-A Task 1's scoping correction).
- Produces: `class ResendDomainsClient` with `async def create(name: str, region: str = "us-east-1") -> dict`, `async def get(domain_id: str) -> dict`, `async def list() -> list[dict]`, `async def verify(domain_id: str) -> dict`, `async def delete(domain_id: str) -> bool`.

- [ ] **Step 1: Write the failing tests**

```python
async def test_create_posts_name_and_region(respx_mock): ...
async def test_uses_domains_key_not_sending_key_when_both_configured(respx_mock):
    # asserts the Authorization header carries RESEND_DOMAINS_API_KEY's
    # value, not RESEND_API_KEY's, when both are set to different values
    ...
async def test_falls_back_to_sending_key_when_domains_key_unset(respx_mock): ...
async def test_get_returns_parsed_domain_with_records(respx_mock): ...
async def test_verify_calls_the_verify_endpoint(respx_mock): ...
async def test_delete_returns_true_on_204(respx_mock): ...
async def test_401_raises_a_classified_auth_error(respx_mock): ...
```

- [ ] **Step 2: Run to verify failure**

- [ ] **Step 3: Implement the client**

- [ ] **Step 4: Run to verify pass**

- [ ] **Step 5: Commit** (prepared, not executed without separate authorization)

```bash
git add backend/app/core/email/resend_domains.py backend/tests/test_resend_domains_client.py
git commit -m "feat(email): Resend Domains API client using the domain-management-scoped credential (SUB-K task 2)"
```

---

### Task 3: Recoverable, idempotent domain creation and deletion (pending-state + reconciliation)

**Files:**
- Create: `backend/app/modules/notifications/domain_reconciliation.py`
- Modify: `backend/app/core/scheduler.py`
- Test: `backend/tests/modules/notifications/test_domain_create_delete_reconciliation.py`

**Interfaces:**
- Produces: the create/delete flow (used by Task 4's endpoints) is: **(1)** write a local row first, `status="creating"` (or `"deleting"`), no `resend_domain_id` yet for create; **(2)** call Resend; **(3)** on success, update the row with the real `resend_domain_id`/`status` (create) or delete the row entirely (delete); **(4)** on a Resend-side failure, mark the row `"failed"` (create) or leave it `status="deleting"` for the reconciliation job to retry (delete). `async def reconcile_stuck_domain_operations(db: AsyncSession, limit: int = 50, stuck_after_minutes: int = 30) -> dict[str, int]` — for rows stuck in `"creating"` longer than `stuck_after_minutes` with no `resend_domain_id` (our process likely crashed between steps 1–2, or Resend never responded): calls `ResendDomainsClient.list()` and cross-references by `name` to detect whether Resend actually has the domain despite our local row never learning its ID (an orphan-detection pass) — if found, adopts the `resend_domain_id` and real status; if genuinely not found at Resend, marks the local row `"failed"`. For rows stuck in `"deleting"`: retries `ResendDomainsClient.delete()`; on success, removes the row; on a repeated failure past the window, surfaces for manual review (same convention as SUB-A Task 5's give-up path) rather than retrying forever silently.

- [ ] **Step 1: Write the failing tests**

```python
async def test_create_writes_pending_row_before_calling_resend(db_session, respx_mock): ...
async def test_create_success_updates_row_with_resend_id(db_session, respx_mock): ...
async def test_create_failure_marks_row_failed(db_session, respx_mock): ...
async def test_reconciliation_adopts_orphaned_resend_domain_found_via_list(db_session, respx_mock):
    # a local row stuck in "creating" with no resend_domain_id, but
    # ResendDomainsClient.list() (mocked) shows a matching domain by name
    # -> the sweep adopts its id/status rather than leaving it stuck
    ...
async def test_reconciliation_marks_create_failed_when_resend_has_no_matching_domain(db_session, respx_mock): ...
async def test_delete_retries_until_success_via_reconciliation(db_session, respx_mock): ...
```

- [ ] **Step 2: Run to verify failure**

- [ ] **Step 3: Implement the pending-state create/delete flow and the reconciliation sweep, register it on the scheduler**

- [ ] **Step 4: Run to verify pass**

- [ ] **Step 5: Commit** (prepared, not executed without separate authorization)

```bash
git add backend/app/modules/notifications/domain_reconciliation.py backend/app/core/scheduler.py \
  backend/tests/modules/notifications/test_domain_create_delete_reconciliation.py
git commit -m "feat(notifications): recoverable, idempotent domain create/delete with orphan reconciliation (SUB-K task 3)"
```

---

### Task 4: Org-scoped domain management endpoints with entitlement enforcement

**Files:**
- Modify: `backend/app/modules/notifications/router_organizations.py`
- Modify: `backend/app/modules/notifications/module.py` (`get_permissions()` — add `org_email_domains.read`, `org_email_domains.write`)
- Test: `backend/tests/modules/notifications/test_organization_email_domains_router.py`

**Interfaces:**
- Produces: `POST /api/v1/organizations/email-domains` — checks, in order, before calling anything in Task 3's flow: (a) `OrganizationEmailQuota.custom_domains_enabled` for the caller's org (SUB-J Task 1) — `403` with a clear entitlement message if `False`; (b) the org's current domain count against `OrganizationEmailQuota.max_domains` — `409` if at or over; (c) the platform-wide total domain count against a new `PlatformSetting` key `"email.max_total_domains"` (reusing the existing key-value table, Task 6) — `409` if at or over, **before** any Resend call, never discovered as a Resend-side rejection. `GET /email-domains`, `GET /email-domains/{id}` (404 if not caller's), `POST /email-domains/{id}/verify`, `DELETE /email-domains/{id}` (clears `active_domain_id` on `OrganizationEmailSettings` in the same transaction if it was the active one). The hostname-conflict case (Review Focus #2) returns a generic `409 {"detail": "This domain is already registered."}` — never names the other organization, never distinguishes "taken by another org" from "taken by you already" in the response body (a client-side list of the caller's own domains already tells them that).

- [ ] **Step 1: Write the failing tests**

```python
async def test_create_domain_persists_resend_response(client, org_admin_auth_headers, respx_mock): ...
async def test_create_rejected_when_custom_domains_not_entitled(client, org_admin_auth_headers): ...
async def test_create_rejected_when_org_at_max_domains(client, org_admin_auth_headers): ...
async def test_create_rejected_when_platform_at_total_domain_cap(client, org_admin_auth_headers): ...
async def test_hostname_conflict_error_does_not_name_the_other_organization(client, org_admin_auth_headers, other_organization_domain): ...
async def test_cannot_get_another_organizations_domain(client, org_admin_auth_headers, other_organization_domain): ...
async def test_cannot_verify_another_organizations_domain(client, org_admin_auth_headers, other_organization_domain): ...
async def test_cannot_delete_another_organizations_domain(client, org_admin_auth_headers, other_organization_domain): ...
async def test_deleting_active_domain_clears_organization_settings_pointer(client, org_admin_auth_headers, db_session): ...
```

- [ ] **Step 2: Run to verify failure**

- [ ] **Step 3: Implement the endpoints, entitlement checks, and permission registration**

- [ ] **Step 4: Run to verify pass**

- [ ] **Step 5: Commit** (prepared, not executed without separate authorization)

```bash
git add backend/app/modules/notifications/router_organizations.py backend/app/modules/notifications/module.py \
  backend/tests/modules/notifications/test_organization_email_domains_router.py
git commit -m "feat(notifications): organization domain endpoints with entitlement and global-cap enforcement (SUB-K task 4)"
```

---

### Task 5: Continuous monitoring — periodic reconciliation of ALL domains plus `domain.*` webhook consumption

**Files:**
- Create: `backend/app/modules/notifications/domain_refresh.py`
- Modify: `backend/app/modules/notifications/public_router.py` (register this task's handler as SUB-A Task 3's `domain_event_handler` injection point)
- Modify: `backend/app/core/scheduler.py`
- Test: `backend/tests/modules/notifications/test_domain_status_refresh.py`
- Test: `backend/tests/modules/notifications/test_domain_webhook_events.py`

**Interfaces:**
- Produces: `async def refresh_domains(db: AsyncSession, limit: int = 50) -> dict[str, int]` — the mandatory correction over the original design: this now runs **two** passes, not one. Non-`verified` domains are checked every cycle (the original design's only pass). **Verified** domains are now also re-checked, on a longer interval (e.g. once per 24 hours — this plan's own choice, flagged for the coordinator) via `last_checked_at`, closing Review Focus #1's gap (a domain silently un-verifying between polls). A domain whose `last_checked_at` is older than a documented staleness threshold while still not `verified` is surfaced as `is_stuck: bool` (computed, not persisted). Also produces: `async def handle_domain_webhook_event(event_type: str, payload: dict, db: AsyncSession) -> None` — handles `domain.created`/`domain.updated`/`domain.deleted` by updating the matching `OrganizationEmailDomain` row's `status`/`dns_records`/`last_checked_at` immediately, independent of the next poll cycle; registered with SUB-A's webhook route as its `domain_event_handler`.

- [ ] **Step 1: Write the failing tests**

```python
async def test_refresh_updates_status_from_resend(db_session, respx_mock): ...
async def test_verified_domains_are_rechecked_after_staleness_window(db_session, respx_mock):
    # a verified domain whose last_checked_at is older than the
    # verified-recheck interval IS re-queried this cycle — the corrected
    # behavior, replacing the original "never rechecked" design
    ...
async def test_verified_domains_within_staleness_window_are_not_rechecked(db_session, respx_mock): ...
async def test_long_pending_domain_is_marked_stuck(db_session): ...
async def test_domain_updated_webhook_immediately_reflects_new_status(client, db_session): ...
async def test_domain_deleted_webhook_marks_row_or_clears_active_reference(client, db_session):
    # if the deleted domain was an org's active_domain_id, that pointer
    # must be cleared in the same handling, not left dangling until the
    # next send-time defensive check catches it
    ...
```

- [ ] **Step 2: Run to verify failure**

- [ ] **Step 3: Implement both the two-pass refresh job and the webhook handler, register both**

- [ ] **Step 4: Run to verify pass**

- [ ] **Step 5: Commit** (prepared, not executed without separate authorization)

```bash
git add backend/app/modules/notifications/domain_refresh.py backend/app/modules/notifications/public_router.py \
  backend/app/core/scheduler.py backend/tests/modules/notifications/test_domain_status_refresh.py \
  backend/tests/modules/notifications/test_domain_webhook_events.py
git commit -m "feat(notifications): continuous domain monitoring via polling and domain.* webhooks (SUB-K task 5)"
```

---

### Task 6: Platform-wide domain cap (`PlatformSetting`)

**Files:**
- Modify: `backend/app/modules/whatsapp_kapso/router_platform.py`-sibling or the shared platform router (confirm location per SUB-J Task 5's own note) — add a read/write endpoint for `"email.max_total_domains"`
- Test: `backend/tests/modules/notifications/test_platform_domain_cap.py`

**Interfaces:**
- Consumes/produces: reuses the existing `PlatformSetting(key: str, value: dict, updated_by_user_id)` table directly (`backend/app/core/auth/models.py:403-422`) — no new table. Key `"email.max_total_domains"`, value `{"limit": int}`, read fresh on every check (matching this table's own documented "no caching" convention), editable only by a platform-scoped permission.

- [ ] **Step 1: Write the failing tests**

```python
async def test_platform_admin_can_set_max_total_domains(client, platform_admin_auth_headers): ...
async def test_org_admin_cannot_set_max_total_domains(client, org_admin_auth_headers): ...
async def test_unset_key_defaults_to_a_documented_safe_default(db_session):
    # confirm the exact default value with the coordinator rather than
    # silently invent one — this plan proposes a conservative default
    # (e.g. matching Resend's own lowest-tier plan limit) and flags it
    # for explicit confirmation, not silent assumption
    ...
```

- [ ] **Step 2: Run to verify failure**

- [ ] **Step 3: Implement the endpoint**

- [ ] **Step 4: Run to verify pass**

- [ ] **Step 5: Commit** (prepared, not executed without separate authorization)

```bash
git add backend/tests/modules/notifications/test_platform_domain_cap.py
git commit -m "feat(platform): total-domain cap via the existing PlatformSetting table (SUB-K task 6)"
```

---

### Task 7: Positive, continuously-fresh sender authorization in `EmailService`

**Files:**
- Modify: `backend/app/core/email/service.py`
- Test: `backend/tests/test_email_domain_enforcement.py`

**Interfaces:**
- Produces: when an organization's `from_email` domain matches a registered `OrganizationEmailDomain`, `send()` requires **both** `status == "verified"` **and** `last_checked_at` within a documented maximum staleness (e.g. 48 hours — longer than Task 5's 24-hour verified-recheck interval, so a healthy system never trips this, but short enough that a broken refresh job is caught rather than trusted indefinitely) before using that identity — a `verified` status with no recent confirmation is treated the same as `not_started` for send-time purposes: fail safe to the platform default identity, log a clear warning. This is explicit **positive authorization**: the absence of fresh, positive proof is itself sufficient reason to deny, never a reason to assume "probably still fine."

- [ ] **Step 1: Write the failing tests**

```python
async def test_send_uses_verified_and_fresh_org_domain_identity(db_session, organization_with_verified_domain): ...
async def test_send_falls_back_when_domain_unverified(db_session, organization_with_pending_domain, caplog): ...
async def test_send_falls_back_when_verified_but_stale(db_session, organization_with_stale_verified_domain, caplog):
    # status="verified" but last_checked_at older than the staleness
    # ceiling -> falls back, does not trust the stale "verified" label
    ...
async def test_send_falls_back_when_domain_was_deleted_at_resend_but_still_referenced(db_session, organization): ...
```

- [ ] **Step 2: Run to verify failure**

- [ ] **Step 3: Implement the freshness-gated enforcement check**

- [ ] **Step 4: Run to verify pass, then run the full email suite for regressions**

- [ ] **Step 5: Commit** (prepared, not executed without separate authorization)

```bash
git add backend/app/core/email/service.py backend/tests/test_email_domain_enforcement.py
git commit -m "feat(email): positive, freshness-gated domain authorization — never trust a stale verified status (SUB-K task 7)"
```

---

### Task 8: Frontend — domain management page

**Files:**
- Create: `frontend/app/components/settings/pages/OrganizationDomainsPage.vue`
- Create: `frontend/app/composables/useOrganizationDomains.ts`
- Modify: `frontend/app/plugins/settings.registry.ts`
- Test: `frontend/tests/useOrganizationDomains.test.ts`

**Interfaces:**
- Produces: a page listing domains with status badges (verified/pending/failed/**stuck**/creating/deleting), per-domain DNS-records table with copy-to-clipboard, "Verify now", "Remove" with confirmation, set-active-domain action (disabled for anything not currently verified-and-fresh per Task 7's own rule, surfaced identically in the UI so a user never sees a control that would be rejected server-side), and a visible message when the organization lacks the `custom_domains_enabled` entitlement at all (not just a hidden/broken "Add domain" button).

- [ ] **Step 1: Write the failing composable test**

```typescript
it('lists domains with their DNS records', async () => { ... })
it('disables the "set active" action for a non-verified-or-stale domain', async () => { ... })
it('shows an entitlement message instead of the add-domain form when not entitled', async () => { ... })
```

- [ ] **Step 2: Run to verify failure**

- [ ] **Step 3: Implement the composable and page, register it**

- [ ] **Step 4: Run to verify pass; typecheck**

- [ ] **Step 5: Commit** (prepared, not executed without separate authorization)

```bash
git add frontend/app/components/settings/pages/OrganizationDomainsPage.vue \
  frontend/app/composables/useOrganizationDomains.ts frontend/app/plugins/settings.registry.ts \
  frontend/tests/useOrganizationDomains.test.ts
git commit -m "feat(frontend): organization domain management page (SUB-K task 8)"
```

---

### Task 9: Guarded live-sandbox domain verification — scope explicitly bounded to what automation can prove

**Files:**
- Create: `backend/tests/integration/test_resend_domains_live_sandbox.py`

**Interfaces:**
- Consumes: `ResendDomainsClient` (Task 2), a real, explicitly-authorized test hostname.

**Scope correction (mandatory):** this guarded test can only exercise Resend's *API* lifecycle (create/read/delete) — it cannot configure real DNS records at a real registrar, and therefore cannot prove a domain actually reaches `verified` end-to-end. State this limitation directly in the test file's own docstring. The full DNS lifecycle (a human adding real SPF/DKIM/MX records at their registrar and watching status flip to `verified`) is explicitly **out of this task's and this plan's automated scope** — it belongs to the product owner's Phase 11 gated live-verification plan (not yet written), which must name this step explicitly when it is written, rather than this plan silently implying Task 9 already covers it.

- [ ] **Step 1: Write the guarded test**, same `skipif`/`RESEND_LIVE_TEST_DOMAIN` convention as SUB-A's Task 10 — creates one real domain, reads back its DNS records, deletes it again at the end (cleanup).

- [ ] **Step 2: Do not run this automatically.**

- [ ] **Step 3: Commit** (prepared, not executed without separate authorization)

```bash
git add backend/tests/integration/test_resend_domains_live_sandbox.py
git commit -m "test(email): guarded live Resend domain API sandbox test, scope bounded to API lifecycle only (SUB-K task 9)"
```

## Self-Review Notes (completed by the plan author, 2026-12-11 revision)

1. **Spec coverage:** continuous monitoring + webhooks (Task 5), verification freshness (Task 7), global hostname safety (Task 1), positive authorization (Task 7), recoverable idempotent create/delete (Task 3), platform entitlements + shared-resource cap (Task 4, 6), DNS-lifecycle scope honesty (Task 9), no subscription auto-change (Global Constraints, Task 6 — rejects locally rather than ever upgrading).
2. **Step scan:** every numeric default this plan introduces (24h verified-recheck, 48h staleness ceiling, 30-minute stuck-operation window) is explicitly flagged as this plan's own proposed value, not sourced from an existing policy.
3. **Type consistency:** `ResendDomainsClient`'s five methods (Task 2) are the only names Tasks 3–5 reference; `OrganizationEmailDomain.status`'s now-six-value set (`creating`/`deleting` added) is fixed in Task 1 and used consistently in Tasks 3 and 5.
4. **Review Focus:** #1 → Task 5 + Task 7's staleness test; #2 → Task 1's constraint + Task 4's conflict-message test; #3 → Task 3's orphan-reconciliation tests; #4 → Task 4's entitlement/cap tests; #5 → Task 4's three isolation tests.
5. **Proportion:** nine tasks for a now-materially-more-robust subsystem (two new reconciliation mechanisms, a webhook consumer, an entitlement system) — proportionate to the correction list's own size.

**Open items flagged for the coordinator:** the exact domain `status` enum needs re-confirming against live docs; the platform-wide domain cap's default value (Task 6) should match Resend's actual current plan limit, not an invented number; the 24h/48h/30-minute timing constants throughout are this plan's proposals.
