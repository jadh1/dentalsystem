# Platform administration scope + organization-level WhatsApp quota — design

- Status: **approved by product owner 2026-12-08**, with the builder-check's three open questions
  resolved against verified Kapso API/docs evidence (§8.1, §8.2) and organization-integrity
  fail-closed behavior confirmed (§9.3) — see conversation record. Ready for
  `superpowers:writing-plans`.
- Date: 2026-12-08
- Depends on: ADR 0048 (organization-scoped RBAC extension) — this is its sibling extension, not a rework
- Related standing note: `backend/app/modules/whatsapp_kapso/CLAUDE.md` §"Standing architecture note (2026-12-07)"

## 0. Status as of 2026-12-08 (kept current — update this section, don't let it go stale)

**Already shipped, independently of this design** (found during reconciliation, not built by this
document — see §8):
- Centralized Kapso onboarding backend: `credential_mode`, `resolve_credentials()`,
  `onboard_clinic()`/`POST /onboard`, `POST /platform-webhook`, durable staging, 29 passing tests
  (`main` commit `1818d790`, ledger `Q.52`).

**Done this session** (design + bookkeeping only — no product code written):
- This design document, fully reconciled against the real shipped code (§8 corrected from a build
  plan to a status record; §9 corrected to use the real `credential_mode` values).
- `CLAUDE.md` and the master ledger (`Q.59`) updated to record exactly what's authorized vs. still
  deferred — **staged, not committed**.
- Moved to this dedicated worktree, branched off `main`'s real current tip, after discovering the
  above was being built concurrently in a different session.

**Not yet built — the actual remaining work**:
1. **Webhook-secret fix** (§8.2) — `_on_phone_number_created` must generate a secret per clinic
   instead of reusing the shared `KAPSO_WEBHOOK_SECRET` for message traffic. Small, scoped,
   additive to already-shipped code.
2. **Platform RBAC foundation** (§7) — `platform` role scope, `platform_owner`/`platform_admin`,
   lockout guard, bootstrap CLI command, admin endpoints. Nothing exists yet.
3. **Organization-level WhatsApp quota** (§9) — default/override/unlimited allowance, the
   concurrency-safe guard, usage endpoints. Nothing exists yet; depends on (2).
4. Regression tests and documentation for (1)–(3), per §13/§14 — not yet written.
5. **Independent of this document, not blocked by it**: multilingual (EN/FR/AR) clinic-branded
   WhatsApp templates, and completing Meta Business Verification (the latter requires the product
   owner personally, in Meta's Security Center — not something any session can do).

Next step once (1)–(4) are approved to proceed: `superpowers:writing-plans`. No implementation has
started.

## 1. Intent and why

Three findings forced this design to be bigger than "add a quota column":

1. Dentisflow wants to stop requiring every clinic to run its own Kapso account to send WhatsApp
   messages — a central, Dentisflow-funded Kapso account should let a clinic connect its own
   WhatsApp number via a hosted link instead. This was already scoped technically in the
   `whatsapp_kapso` module's own CLAUDE.md note and proven live (`Lion Tech`, `+1 202-908-7551`).
2. Once a shared platform credential funds multiple organizations' messaging, Dentisflow needs to
   cap its own cost exposure per organization — a configurable, enforced monthly quota.
3. "Organization" (not clinic) is the right unit for that quota (an org can have several clinic
   locations), and adjusting it is an action only Dentisflow itself should be able to take — but
   **no cross-tenant administrative capability exists anywhere in this codebase today.** RBAC has
   exactly two scopes, both tenant-bound (`clinic`, `organization` — ADR 0048); nothing can act
   across organizations. Building the quota feature honestly requires building that capability
   first, as its own properly-isolated foundation — not a side effect bolted onto the WhatsApp
   module.

This document covers all three, in dependency order: platform RBAC foundation → centralized Kapso
onboarding → organization WhatsApp quota. The first is the biggest single piece and the one with
the most blast radius (core auth, new DB constraints) — it is designed to ADR 0048's own standard:
one authorization engine, explicit non-goals, adversarial tests, not an independent system.

## 2. Goals

- A `platform` role scope, structurally a sibling of `clinic`/`organization` (ADR 0048), not a
  fork of the RBAC engine.
- Two platform-system roles: `platform_owner` (full control, including provisioning other platform
  admins) and `platform_admin` (delegated — can administer quotas/settings, cannot provision or
  revoke platform roles, cannot change platform RBAC itself).
- Strict, adversarially-tested non-mixing between clinic, organization, and platform scopes in
  both directions — holding one never satisfies a check gated on another, including wildcard
  `admin`/`org_admin`/`platform_owner` roles.
- Platform scope grants **zero** implicit access to any clinic's patient/clinical data. It is a
  billing/configuration/operations plane only.
- A clinic connects its own WhatsApp number through Dentisflow's central Kapso account without
  creating a Kapso account, generating an API key, or configuring a webhook itself — while a
  clinic that already self-manages its own Kapso account keeps working exactly as today, unchanged.
- A default monthly WhatsApp-message allowance (200, configurable) per organization, enforced only
  for organizations funded by the central/platform Kapso key.
- Global default and per-organization overrides, adjustable by a platform admin at runtime — no
  restart, no env var edit, no loss of already-accumulated usage.
- Accurate usage tracking for **both** connection models (self-managed and platform-funded), with
  enforcement only on the platform-funded one.
- Concurrency-safe, retry-safe, provider-billing-accurate counting (no double count, no bypass
  under concurrent sends, failed sends never consume quota).
- A full audit trail of every platform administrative action.
- Clinics can see their organization's own usage/remaining allowance; platform admins can see
  platform-wide usage including Kapso's own reported free-tier allowance and spend.

## 3. Non-goals (this increment)

- No full "SaaS owner dashboard." Only the platform-auth foundation + the WhatsApp quota admin
  surface needed to operate it.
- No dollar-denominated billing, subscriptions, invoicing, or automatic overage charges.
- No MFA/step-up re-authentication for platform sessions (flagged as a recommended future
  hardening, not blocking — see §12).
- No generalized multi-resource quota engine (AI budgets, storage, feature flags). The schema is
  shaped so one is a natural later extension (see §9), but nothing generic ships now — building
  that abstraction before a second consumer exists would be speculative.
- No organization-custom platform roles — exactly the two seeded system roles, mirroring ADR
  0048's own "system roles first, custom later" precedent for `org_admin`/`org_reporting_viewer`.
- No change to the existing clinic/organization RBAC behavior. Every new constraint defaults to
  today's shape; this is additive-only, like ADR 0048 before it.

## 4. Anti-goals (would make this a failure even if it technically works)

- A platform role that silently also satisfies a clinic or organization permission check
  anywhere (privilege escalation / scope confusion).
- A quota check that can be bypassed by two concurrent sends, or that double-counts a retried
  send.
- A platform admin's existence or actions being invisible — any override, default change, or
  provisioning action without an audit row.
- Breaking an already-working self-managed clinic's WhatsApp integration while building the
  platform-funded path.
- A "designated customer organization acts as platform owner" shape (explicitly rejected by the
  product owner) or CLI-as-primary-administration (also explicitly rejected) — the one CLI command
  in this design is a one-time bootstrap/break-glass tool, never the ongoing admin surface.

## 5. Current-state recon (what already exists, verified by reading the code — not assumed)

- **`Organization`** (`backend/app/core/auth/models.py:30-48`) sits above `Clinic`
  (`Clinic.organization_id`, `NOT NULL` at the real DB per migration `0011_organization_foundation.py`).
  This is the correct FK target for the quota — not `clinic_id`.
- **ADR 0048** (`docs/adr/0048-organization-scoped-rbac-extension.md`) already added a second role
  scope (`organization`) the *right* way: a `scope` discriminator column + CHECK constraints
  preventing the two scopes mixing on one row, sibling resolver functions in `rbac.py`
  (`resolve_granted_permissions_for_org`, `has_permission_for_org`, …) reusing the same
  `Permission`/`RolePermission` tables and the same wildcard matcher, a sibling request context
  (`OrganizationContext`/`get_organization_context`/`require_org_permission` in
  `dependencies.py`), and an explicit non-goal: an `OrganizationMembership` never satisfies
  `require_permission`, a `ClinicMembership` never satisfies `require_org_permission` — proven by
  adversarial tests, not just asserted. **This is the exact template for adding `platform` as a
  third scope.**
- **`roles` table** (`models.py:217-267`) already carries `scope` (`String(20)`, default
  `"clinic"`, `CHECK (scope IN ('clinic','organization'))`) and `organization_id`
  (`FK organizations.id ON DELETE RESTRICT`). Adding `platform` is widening one CHECK constraint
  and adding two more of the same shape ADR 0048 already used — no new column needed.
- **No platform-wide admin concept exists anywhere.** Confirmed by grep: no `is_superuser`,
  `platform_admin`, `SuperAdmin` flag on `User`; no `role.scope` value beyond `clinic`/
  `organization`; `app/cli/` has only read-mostly module-management commands
  (`app/cli/modules.py`), nothing resembling tenant administration.
- **Admin-lockout guards already exist and are the pattern to mirror**:
  `router.py::_refuse_if_last_admin` (clinic) and `router_organizations.py::_refuse_if_last_org_admin`
  (organization) — both take `SELECT ... FOR UPDATE` across the joined membership/role/user rows
  so two concurrent demotions can't both observe "someone else is still admin" (E5-dep.admin_lockout_race).
  A `_refuse_if_last_platform_owner` sibling is the direct precedent to copy.
- **`ClinicBudgetGuard`** (`backend/app/modules/copilot/service.py:589-648`) is the *exact* pattern
  to reuse for quota concurrency, not the AI-specific parts around it: `check()` takes
  `SELECT ... FOR UPDATE` on the settings row (never a plain read-then-increment — that was a
  real, fixed bug, A2-dep.copilot-budget), refreshes period counters from the DB, compares; the
  calling code holds that lock across the external provider call (the LLM round-trip in Copilot's
  case) so a failed call can decline to record usage inside the same transaction. This same shape
  — lock the organization's quota row, call Kapso, record only on confirmed success, otherwise
  commit with no increment — directly satisfies "reconcile failed and successful deliveries
  against provider billing semantics" using a mechanism already proven correct in this codebase.
- **`CopilotSettingsService._roll_period`** (`service.py:60-68`) is the existing "monthly reset
  without a cron, without an env var, without a restart" pattern: a lazy check-and-reset on every
  read/write (`if row.period_start != first_of_month: reset counters`). Reused unchanged in shape
  for the quota row.
- **Kapso's actual billing unit, verified live against the Kapso API** (not assumed): messages,
  split `free_messages`/`billable_messages`; **inbound (patient-initiated) messages are never
  billed**, only outbound. Kapso's own project (the one that would become the central/platform
  account) is currently on the Free plan with a 2000-messages/month *platform-wide* free
  allowance (`get_project_billing` → `allowances.messages.included_limit: 2000`) — separate from,
  and upstream of, the per-organization 200/month this design adds.
- **`whatsapp_kapso` module** (`backend/app/modules/whatsapp_kapso/`): `WhatsappKapsoSettings` is
  per-`clinic_id` (unique), holding `api_key_encrypted`/`phone_number_id`/`business_account_id`.
  `KapsoAdapter.send()` (`adapter.py:51-95`) is the single call site that resolves credentials
  (`decrypt_password(settings.api_key_encrypted)`) and calls `client.send_message(...)` — the exact
  point that needs (a) a platform-key fallback and (b) the quota guard wrapped around the call.
  The module's own CLAUDE.md already specifies the centralized-onboarding mechanics
  (`create_customer` + `create_whatsapp_number_setup_link`, confirmed live against Kapso's API in
  this session) and flags credential resolution as "clinic-key-wins-else-platform-key... preserves
  today's self-managed path as an option, not a competing second architecture."
- **Coordination check**: only two git worktrees exist right now (`main`, clean; this one, clean),
  and no other reachable agent sessions. Nothing else is concurrently touching
  `backend/app/core/auth/` or `backend/app/modules/whatsapp_kapso/` as of this design. Re-check
  immediately before implementation starts, since worktrees can appear at any time.

## 6. Approaches considered for "SaaS owner" access (resolved in conversation, recorded for traceability)

1. **CLI-only.** Rejected by the product owner — not the primary administration mechanism for a
   multi-tenant SaaS.
2. **Designated "platform org."** One `Organization` row named in config, whose `org_admin`
   members get a platform-ish permission, with zero new RBAC scope. Rejected by the product
   owner explicitly — conflates a real customer-shaped tenant with the platform operator, and
   doesn't give a true cross-organization capability (an `OrganizationContext` is still bound to
   one `organization_id`).
3. **New `platform` role scope** (chosen). Extends the exact mechanism ADR 0048 already used to
   add `organization` as a second scope — adding a third is not a new precedent, it's applying an
   established one again. Gives genuine cross-tenant capability with its own disjoint permission
   space, satisfying "strict separation" and "no competing authorization system" simultaneously.

## 7. Architecture — Part 1: Platform RBAC foundation

### 7.1 Schema (new migration on the core `auth`/main branch, next number `0018`)

```sql
-- roles: widen the existing CHECK, add two more of the same shape ADR 0048 used
ALTER TABLE roles DROP CONSTRAINT ck_roles_scope_valid;
ALTER TABLE roles ADD CONSTRAINT ck_roles_scope_valid
  CHECK (scope IN ('clinic', 'organization', 'platform'));
ALTER TABLE roles ADD CONSTRAINT ck_roles_platform_scope_excludes_clinic
  CHECK (scope != 'platform' OR clinic_id IS NULL);
ALTER TABLE roles ADD CONSTRAINT ck_roles_platform_scope_excludes_department
  CHECK (scope != 'platform' OR department_id IS NULL);
ALTER TABLE roles ADD CONSTRAINT ck_roles_platform_scope_excludes_organization
  CHECK (scope != 'platform' OR organization_id IS NULL);
```

No new column on `roles` — `scope` already exists; a platform-system role is just another row with
`scope='platform'`, `clinic_id`/`department_id`/`organization_id` all `NULL` (the same "system row"
shape `clinic_id IS NULL` already has for the 5 clinic roles, and `organization_id IS NULL` has for
`org_admin`/`org_reporting_viewer`).

```python
class PlatformMembership(Base, TimestampMixin):
    """One row per platform administrator. Deliberately has no tenant FK —
    there is exactly one platform. Mirrors OrganizationMembership's shape,
    not its multiplicity: a user either administers the platform or doesn't."""
    __tablename__ = "platform_memberships"
    id: Mapped[UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid4)
    user_id: Mapped[UUID] = mapped_column(ForeignKey("users.id"), unique=True, index=True)
    role_id: Mapped[UUID] = mapped_column(ForeignKey("roles.id"), index=True)
```

```python
class PlatformAuditLog(Base, TimestampMixin):
    """Immutable record of every platform-administrative action. Mirrors
    AgentAuditLog / gdpr.ErasureAuditLog's shape: append-only, actor +
    action + target + details, no update path."""
    __tablename__ = "platform_audit_logs"
    id: Mapped[UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid4)
    actor_user_id: Mapped[UUID] = mapped_column(ForeignKey("users.id"), index=True)
    action: Mapped[str] = mapped_column(String(100), index=True)  # e.g. "whatsapp_quota.override.set"
    target_organization_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("organizations.id"), index=True, default=None
    )
    details: Mapped[dict] = mapped_column(JSONB, default=dict)  # before/after values
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
```

Both tables live in `backend/app/core/auth/` (same home as `OrganizationMembership` — this is core
RBAC infrastructure, not a module concern), on the core/main Alembic chain (not a module branch;
`roles`/`organizations`/`users` already aren't).

### 7.2 Seed roles (`permissions.py`, mirroring `ORG_ROLE_PERMISSIONS` exactly)

```python
PLATFORM_ROLE_PERMISSIONS: Final[dict[str, list[str]]] = {
    "platform_owner": ["*"],
    "platform_admin": [
        "platform.whatsapp_quota.read",
        "platform.whatsapp_quota.write",
        "platform.whatsapp_usage.read",
        # NOT platform.admins.manage — a delegated admin cannot provision
        # or revoke other platform admins, or touch platform RBAC itself.
    ],
}
```

`platform.admins.manage` (grant/revoke `PlatformMembership`, change platform roles) is granted
**only** to `platform_owner`'s wildcard — never listed explicitly for `platform_admin`. This is the
concrete mechanism behind "delegated administrator cannot escalate to owner": the permission that
would let them do so simply isn't in their grant set, checked by the same `permission_matches`
wildcard logic every other role already uses — no new matching code.

### 7.3 Resolver + context (`rbac.py`, `dependencies.py` — exact siblings of the ADR 0048 ones)

```python
# rbac.py
async def _load_platform_role(db, role_name: str) -> Role | None:
    return (await db.execute(
        select(Role).where(Role.name == role_name, Role.scope == "platform")
    )).scalars().first()

async def has_permission_for_platform(db, role_name: str, permission: str) -> bool:
    role = await _load_platform_role(db, role_name)
    if role is None:
        return False
    granted = await _role_granted_permissions(db, role)
    if "*" in granted:
        return True
    return any(permission_matches(permission, g) for g in granted)
```

```python
# dependencies.py
class PlatformContext:
    def __init__(self, user: User, role: str):
        self.user = user
        self.role = role
        self.user_id = user.id

async def get_platform_context(
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> PlatformContext:
    """Resolved purely from the caller's PlatformMembership — never from
    ClinicContext or OrganizationContext. No header needed: there is
    exactly one platform, so there is nothing to disambiguate."""
    membership = (await db.execute(
        select(PlatformMembership).where(PlatformMembership.user_id == current_user.id)
    )).scalar_one_or_none()
    if membership is None:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "User is not a platform administrator")
    role_row = await db.get(Role, membership.role_id)
    return PlatformContext(user=current_user, role=role_row.name if role_row else "")

def require_platform_permission(permission: str) -> Callable:
    async def checker(
        ctx: Annotated[PlatformContext, Depends(get_platform_context)],
        db: Annotated[AsyncSession, Depends(get_db)],
    ) -> None:
        if not await has_permission_for_platform(db, ctx.role, permission):
            raise HTTPException(status.HTTP_403_FORBIDDEN, f"Permission denied: {permission}")
    return checker
```

**Explicit non-goal (the privilege-escalation guarantee), stated the same way ADR 0048 stated its
own):** a `ClinicMembership` or `OrganizationMembership` — including a clinic `admin` or
`org_admin` wildcard role — never satisfies `require_platform_permission`. A `PlatformMembership`
— including `platform_owner`'s wildcard — never satisfies `require_permission` or
`require_org_permission`. Three disjoint tables, three disjoint `Role` subsets
(`scope='clinic'|'organization'|'platform'`), zero code path where one substitutes for another.
This is also precisely how "platform administration must not automatically grant access to
patient records or clinical information" is enforced: there is no permission string under
`platform.*` that a clinic-data endpoint checks, and no fallback path from a platform grant into a
clinic/organization one. A platform admin who also happens to need to see a specific clinic's data
needs an *actual* `ClinicMembership` there, granted the ordinary way — platform scope grants
nothing clinical by construction, not by convention.

### 7.4 Admin-lockout guard

```python
async def _refuse_if_last_platform_owner(db: AsyncSession, user_id: UUID) -> None:
    """Mirrors _refuse_if_last_admin / _refuse_if_last_org_admin exactly:
    FOR UPDATE across the joined tables so two concurrent demotions can't
    both observe 'someone else is still owner' and leave zero."""
```

Called before demoting/removing a `platform_owner`'s `PlatformMembership`, same shape as the two
existing guards.

### 7.5 Bootstrap (the one sanctioned CLI use — break-glass only, never the ongoing admin surface)

The chicken-and-egg problem: the very first `platform_owner` can't be granted through an API gated
by `require_platform_permission("platform.admins.manage")`, because no one holds that permission
yet. Resolved the same way comparable systems bootstrap their first superuser: a narrow,
ops-only CLI command, following the exact convention already in `app/cli/modules.py`:

```
python -m app.cli platform grant-owner <email>
```

Requires direct access to run backend commands against the production DB (the same trust tier
self-hosted ops already requires for `db upgrade`/`seed-demo`) — never exposed over HTTP. Once at
least one `platform_owner` exists, **every subsequent provisioning action goes through the HTTP
API** (`POST /platform/admins`, gated by `platform.admins.manage`) — this is not "CLI as the
primary mechanism," it is the unavoidable one-time bootstrap, structurally identical to how a
fresh Postgres database has no rows in `roles` until `seed_rbac()` runs once. The same command
doubles as the break-glass recovery path if every `platform_owner` account is ever locked out —
the deliberate trade-off being that recovery requires the same server-access tier as any other
disaster-recovery operation on this self-hosted system, not a self-service web flow (a self-service
"forgot platform owner password" flow would itself be a privilege-escalation surface worth its own
threat model, out of scope for this increment).

### 7.6 New admin surface (minimal, per the product owner's explicit scoping)

- `GET /platform/me` — ungated beyond authentication, mirrors `GET /organizations/me`: lets the
  frontend discover "is this user a platform admin at all," the same way a login discovers clinic
  membership.
- `POST /platform/admins`, `PUT /platform/admins/{id}`, `DELETE /platform/admins/{id}` —
  `platform.admins.manage` only (i.e. `platform_owner` only). Every call writes a
  `PlatformAuditLog` row in the same transaction.
- No broader admin UI ships this increment — just enough surface to provision/rotate platform
  admins and to carry §8/§9's WhatsApp endpoints.

## 8. Architecture — Part 2: centralized Kapso onboarding — ALREADY BUILT, one real fix remains

**Superseded by direct code verification, 2026-12-08.** Everything this section originally
proposed (central credential, onboarding endpoint, project-level lifecycle webhook, durable
staging) was already implemented and merged to `main` *while this design was being written* —
commit `1818d790`, master ledger `Q.52`, `whatsapp_kapso/CLAUDE.md`'s own "Central-platform
multi-org onboarding" section. This was discovered mid-session (a second, concurrent session was
actively building it on `main` the whole time this document was drafted in an unrelated worktree)
and is the reason this whole design moved to a fresh worktree branched off `main`'s current tip —
see the conversation record. §8 is kept here only to record what's real and the one thing in it
that still needs fixing; it is not a build plan.

### 8.1 What's real (verified by reading the actual code, not the ledger's prose)

- `WhatsappKapsoSettings.credential_mode` (derived property): `self_managed` | `centrally_managed`
  | `unconfigured`, backed by a DB `CheckConstraint` that makes mixing `api_key_encrypted` and
  `kapso_customer_id` on one row impossible. This is the real name for what this document was
  calling "funding_source" — **§9 below is corrected to use `credential_mode`'s actual two
  non-`unconfigured` values** (`self_managed`/`centrally_managed`) rather than the invented
  `own_key`/`platform` pair.
- `KapsoService.resolve_credentials(settings) -> (api_key, webhook_secret)` — the one authoritative
  resolution function; self-managed wins when present, otherwise the central `KAPSO_API_KEY`/
  `KAPSO_WEBHOOK_SECRET` when `kapso_customer_id` is also set. Every prior direct
  `decrypt_password(...)` call site was migrated to it.
- `connection_status` (`unconfigured → pending → connected`, plus `error`/`disconnected`) — the
  explicit onboarding lifecycle, independent of credential mode. `adapter._active_settings()` was
  already fixed during that work to also require `phone_number_id IS NOT NULL` (a centrally-managed
  row is `is_active=True` the instant its Kapso customer exists, before a number does).
- `KapsoService.onboard_clinic()` / `POST /onboard` — idempotent (searches by a deterministic
  `external_customer_id = f"{ENVIRONMENT}:{clinic_id}"` before creating a Kapso customer, recovering
  from partial failure), row-locked for the duration, server-derived id only (never from a request
  body). `POST /onboard/disconnect` clears the local number without deleting the Kapso-side customer.
- `POST /platform-webhook` — project-level, handles `whatsapp.phone_number.{created,disconnected,
  reconnected}` and `whatsapp.account.*` only (confirmed against Kapso's docs: no message/
  conversation events ever reach it), staged durably in its own `whatsapp_kapso_platform_events`
  table (nullable `clinic_id`, resolved during processing from `customer.id`), processed by a
  dedicated scheduler job every 10s — the same staged-then-processed shape this document's original
  §8.2 proposed, already built. `whatsapp.phone_number.created`'s handler
  (`_on_phone_number_created`) automatically registers the clinic's number-scoped message webhook
  (`kind: kapso`, pointing at the existing `/webhook`) — no human ever touches Kapso's dashboard.
- A real pre-existing defect was found and closed in the same migration: `phone_number_id` had no
  uniqueness constraint at all before this work; now a partial unique index prevents two clinics
  ever sharing one Kapso number at the DB level.
- 29 passing regression tests (`test_central_credentials.py`, `test_onboarding_and_platform_webhook.py`)
  cover both credential modes, precedence, idempotent/concurrent onboarding, crash recovery,
  disconnect/reconnect, and duplicate/out-of-order webhook delivery.

### 8.2 The one thing verified to be wrong — the per-clinic message-webhook secret

`_on_phone_number_created` (`service.py:1026`) registers each centrally-managed clinic's
number-scoped **message** webhook with `secret_key=settings.KAPSO_WEBHOOK_SECRET` — the same
shared, central secret for every centrally-managed clinic's real message traffic (patient replies,
delivery/read receipts), not a fresh one per clinic. This is exactly the shared-secret architecture
flagged as needing explicit presentation-and-approval before adoption; that review did not happen
before it shipped. Confirmed and the product owner has now decided: **fix it, per-clinic secrets**
(verified supported — `create_whatsapp_webhook`/`update_whatsapp_webhook` both take
`phone_number_id` + an independent `secret_key` together; two such registrations already coexist
live with different secrets).

**The fix** (small, scoped, additive to already-shipped code, no new architecture):
- In `_on_phone_number_created`, generate a fresh random secret (`secrets.token_urlsafe(32)`)
  instead of reading `settings.KAPSO_WEBHOOK_SECRET` for the `create_whatsapp_webhook` call's
  `secret_key`.
- Store the same value, `encrypt_password`-encrypted, into that clinic's own
  `webhook_secret_encrypted` — the identical column a self-managed clinic's own `/settings` write
  already populates, and the one `resolve_by_phone_number_id`/`verify_signature` already reads
  per-row for every inbound message webhook, self-managed or central alike.
- **Zero change to `verify_signature`, `resolve_by_phone_number_id`, `resolve_credentials`, or the
  `/webhook` route** — they already resolve the secret per-clinic-row correctly; the only defect
  is what value was written into that row at registration time.
- `KAPSO_WEBHOOK_SECRET` remains exactly as-is for `/platform-webhook` only — that payload carries
  no PHI (onboarding-lifecycle metadata, correlated by a clinic id Dentisflow itself generated), so
  one shared project-level secret for that stream specifically is the normal, low-risk shape and is
  not touched by this fix.
- Rotation: `update_whatsapp_webhook(id=..., secret_key=<new>)` plus re-encrypting the same
  clinic's `webhook_secret_encrypted` — reuses the existing write path.

This part has no platform-RBAC dependency; it is listed here because §9's quota guard needs
`credential_mode` to exist, which it already does.

## 9. Architecture — Part 3: organization-level WhatsApp quota

### 9.1 Global defaults (reusable beyond WhatsApp, without over-building it now)

```python
class PlatformSetting(Base, TimestampMixin):
    """Generic platform-wide key/value configuration, runtime-editable.
    Deliberately a plain key/value table, not a per-feature column on
    some settings row — this is the one piece of §9 built slightly ahead
    of its single current consumer, because the shape (key, value,
    updated_by, audit) is identical for any future global default
    (AI budget allowance, trial length, storage cap) and a key/value row
    costs nothing extra to make reusable, unlike a bespoke table would."""
    __tablename__ = "platform_settings"
    key: Mapped[str] = mapped_column(String(100), primary_key=True)
    value: Mapped[dict] = mapped_column(JSONB)  # {"amount": 200} — typed by convention per key
    updated_by_user_id: Mapped[UUID | None] = mapped_column(ForeignKey("users.id"), default=None)
```

Seeded row: `key="whatsapp_kapso.default_monthly_quota"`, `value={"amount": 200}`. Read fresh on
every quota check — no caching, no env var, so a platform admin's edit is live on the very next
request, with no restart (same "unconditionally DB-backed" posture `rbac.py` already committed to
for the exact same reason, post Q.25.4/Q.27).

### 9.2 Per-organization quota row (`whatsapp_kapso` module's own branch, `wak_0004`)

```python
class WhatsappOrganizationQuota(Base, TimestampMixin):
    __tablename__ = "whatsapp_kapso_organization_quotas"
    organization_id: Mapped[UUID] = mapped_column(
        ForeignKey("organizations.id"), primary_key=True
    )
    # NULL = use the current platform default. Non-NULL permanently
    # overrides it for this org until changed again.
    monthly_allowance_override: Mapped[int | None] = mapped_column(Integer, default=None)
    is_unlimited: Mapped[bool] = mapped_column(Boolean, default=False)
    # One-off top-up on top of whichever allowance applies THIS period
    # only — reset to 0 on rollover, distinct from a permanent override.
    bonus_allowance_this_period: Mapped[int] = mapped_column(Integer, default=0)

    period_start: Mapped[date] = mapped_column(Date)
    # Enforced counter — only sends where the clinic's WhatsappKapsoSettings
    # .credential_mode == "centrally_managed" (resolve_credentials fell
    # back to the central KAPSO_API_KEY).
    centrally_managed_messages_used: Mapped[int] = mapped_column(Integer, default=0)
    # Tracked, never enforced — credential_mode == "self_managed".
    self_managed_messages_used: Mapped[int] = mapped_column(Integer, default=0)
```

`is_unlimited` takes precedence over any numeric value. Effective limit when not unlimited:
`(monthly_allowance_override if not None else platform_default) + bonus_allowance_this_period`.

### 9.3 Guard (`OrganizationWhatsappQuotaGuard`, mirrors `ClinicBudgetGuard` exactly)

```python
class OrganizationWhatsappQuotaGuard:
    """SELECT ... FOR UPDATE on the org's quota row — same reasoning as
    ClinicBudgetGuard: a plain read-then-increment lets two concurrent
    sends for the same org both pass the check before either commits.
    The lock is held across the Kapso send call (same accepted trade-off
    Copilot already made for its own provider round-trip) so a failed
    send can be reconciled — not counted — inside the same transaction
    that would have recorded a success."""

    async def check_and_reserve(self, db, organization_id: UUID, credential_mode: str) -> bool:
        """Locks the row, rolls the period over if the month changed
        (mirrors CopilotSettingsService._roll_period, same lazy-on-read
        shape — no cron needed, no env var, takes effect immediately).
        credential_mode='self_managed' always returns True (tracked, not
        enforced) but still increments self_managed_messages_used under
        the same lock for an accurate, race-free count.
        credential_mode='centrally_managed' checks the effective limit;
        if under limit, increments centrally_managed_messages_used and
        returns True; at or over limit, returns False WITHOUT
        incrementing (reserve-on-success only — see record_failure
        below). 'unconfigured' never reaches this guard at all — the
        adapter already refuses to send with no settings row, same as
        today."""

    async def record_failure(self, db, organization_id: UUID, credential_mode: str) -> None:
        """Called when check_and_reserve returned True but the Kapso API
        call itself then failed — decrements the counter it just
        incremented, same lock semantics, so a failed send never
        permanently consumes quota it didn't actually use. This is the
        'reconcile against provider billing semantics' requirement: Kapso
        doesn't bill a rejected/failed send, so neither does this guard."""
```

Call-site shape in `adapter.py::KapsoAdapter.send()`, using the credential mode
`resolve_credentials` already had to determine which key to use:

```python
credential_mode = settings.credential_mode  # already resolved above to pick api_key/webhook_secret
reserved = await guard.check_and_reserve(db, organization_id, credential_mode)
if not reserved:
    return AdapterResult(status=SendStatus.FAILED, error_message="organization WhatsApp quota exhausted")
try:
    data = await client.send_message(api_key, phone_number_id, payload)
except client.KapsoError:
    await guard.record_failure(db, organization_id, credential_mode)
    raise  # existing error handling unchanged below this
```

`organization_id` is resolved server-side from `clinic.organization_id` (the same already-trusted
FK every other organization-scoped feature in this codebase reads from) — never client-supplied,
closing the cross-tenant-attribution requirement by construction, not by a new check.

**Organization-integrity fail-closed behavior (approved):** `clinic.organization_id` is `NOT NULL`
in the real production schema (migration `0011_organization_foundation.py`); it is nullable only
in the ORM/test-fixture surface (`models.py:102`, deliberately, for minimal test doubles). If the
adapter ever resolves a clinic with no `organization_id`, that is a genuine data-integrity
violation, not a normal "no quota row yet" case — `check_and_reserve` is never called at all in
that case; the adapter refuses the send outright (`AdapterResult(status=SendStatus.FAILED,
error_message="clinic has no organization_id — refusing to send (data integrity violation)")`)
and logs it at `logger.error` with the `clinic_id`, reusing the existing failure-surfacing and log
monitoring paths rather than inventing a new alerting mechanism — this is "reuse existing
mechanisms," not a gap: the notification outbox already surfaces failed sends with their error
message, and ops log monitoring already watches `logger.error` output. No message is ever sent —
and so no quota, platform-funded or self-managed, is ever consumed or bypassed — for a clinic in
this state. A regression test asserts exactly this (§13).

**Why this prevents every failure mode named in scope:**
- *Duplicate/retry counting*: increment happens exactly once per Kapso API call that returns
  success; a call either succeeds (counts once) or fails (counts zero, via `record_failure`). The
  existing outbox's own retry/backoff is unaffected and un-duplicated by this — it was already the
  single source of "should this be attempted again."
- *Concurrent bypass*: the row lock serializes concurrent sends for the *same organization* (not
  globally) — identical trade-off Copilot already accepted for the same reason.
- *Cross-tenant attribution*: `organization_id` is a server-resolved FK, never client input.

### 9.4 HTTP surface

- `GET /whatsapp_kapso/quota` — clinic-scoped (`whatsapp_kapso.settings.read`, via
  `get_clinic_context`): resolves the caller's own `organization_id` and returns allowance,
  used, remaining, period end. This is the "clinics can view their consumption" requirement —
  no platform permission needed to see your own org's own numbers.
- `GET /platform/whatsapp/quota/default`, `PUT /platform/whatsapp/quota/default` —
  `platform.whatsapp_quota.read`/`.write`: read/write the `platform_settings` default. The `PUT`
  writes a `PlatformAuditLog` row (`action="whatsapp_quota.default.set"`, `details={"old": ..., "new": ...}`).
- `GET /platform/whatsapp/quota/organizations`, `PUT /platform/whatsapp/quota/organizations/{org_id}`
  — same permissions: list every org's override/usage; set/clear one org's override, unlimited
  flag, or bonus top-up. Every `PUT` audited the same way, `target_organization_id` populated.
- `GET /platform/whatsapp/usage` — `platform.whatsapp_usage.read`: platform-wide totals
  (sum of `centrally_managed_messages_used` this period across all orgs) plus Kapso's own reported
  numbers for the central account (`get_whatsapp_usage`/`get_project_billing` equivalents, called
  server-side with the central `KAPSO_API_KEY`). **Verify during implementation** whether Kapso's
  plain REST API (vs. the MCP control-plane tool used for this investigation) exposes the same
  billing/usage figures to an API-key holder — if not, this endpoint ships with per-organization
  totals only and the Kapso-reported figures are added once that's confirmed, rather than guessed
  at now.

Every one of these four platform endpoints is gated by `require_platform_permission`, never
`require_permission`/`require_org_permission` — by construction, no clinic or organization role,
however privileged, can reach them.

## 10. Migration strategy

| Migration | Branch | Contents |
|---|---|---|
| `0018_platform_rbac_scope.py` | core/main | widen `ck_roles_scope_valid`; add 2 platform CHECKs; create `platform_memberships`, `platform_audit_logs`, `platform_settings`; seed `platform_owner`/`platform_admin` roles (idempotent, same reconcile-loop shape `seed_rbac.py` already uses for org roles) |
| `wak_0003_central_credentials.py` | `whatsapp_kapso` | add nullable `kapso_customer_id` to `whatsapp_kapso_settings` |
| `wak_0004_organization_quota.py` | `whatsapp_kapso` | create `whatsapp_kapso_organization_quotas` |

All three are purely additive (new tables/columns/constraints with safe defaults) — no data
rewrite, no behavior change for any row that doesn't opt in, matching ADR 0048's own migration
posture exactly.

## 11. Affected components (file-by-file)

**Core auth (platform foundation):**
`backend/app/core/auth/models.py` (CHECK constraints, `PlatformMembership`, `PlatformAuditLog`,
`PlatformSetting`), `rbac.py` (platform resolver siblings), `dependencies.py`
(`PlatformContext`/`get_platform_context`/`require_platform_permission`), `permissions.py`
(`PLATFORM_ROLE_PERMISSIONS`, new `platform.*` permission strings), `seed_rbac.py` (seed the two
platform roles), a new `router_platform.py` (admin provisioning + quota admin endpoints), a new
`backend/app/cli/platform.py` (bootstrap command only), new core migration.

**`whatsapp_kapso` module:** `config.py` (`KAPSO_API_KEY`, `KAPSO_PROJECT_WEBHOOK_SECRET`),
`models.py` (`kapso_customer_id`, `onboarding_error`, `WhatsappOrganizationQuota`,
`WhatsappKapsoOnboardingEvent`), `service.py` (`OrganizationWhatsappQuotaGuard`, onboarding
completion processor, setup-link reconciliation job), `adapter.py` (credential fallback + guard
call site + organization-integrity fail-closed check), `router.py` (`/onboard`,
`/platform_webhook`, `/quota` endpoints), `tasks.py` (reconciliation scheduled job alongside the
existing `process_staged_events`), `client.py` (`create_whatsapp_webhook`-equivalent helper;
possibly one new function for platform usage reporting, pending the §9.4 verification note),
three new module migrations (`kapso_customer_id`/`onboarding_error`, `WhatsappKapsoOnboardingEvent`,
`WhatsappOrganizationQuota`).

**Docs (per project checklist, `docs/checklists/updating-docs.md`):** new `docs/adr/0049-*.md`
(platform RBAC scope — same template as ADR 0048), `backend/app/core/auth/CLAUDE.md` if one exists
or the relevant architecture doc otherwise, `whatsapp_kapso/CLAUDE.md` (resolve the "Standing
architecture note" into "implemented" + document the quota guard and the new endpoints under
"Permissions"/"Public API"), `whatsapp_kapso/CHANGELOG.md`, `docs/technical/whatsapp_kapso/{overview,events,permissions}.md`,
new permission strings added to `frontend/app/config/permissions.ts`, `docs/modules-catalog.md`
regenerated (`generate_catalogs.py`).

## 12. Security model summary

| Threat | Mitigation |
|---|---|
| Delegated `platform_admin` provisions themselves to `platform_owner` | `platform.admins.manage` is absent from `PLATFORM_ROLE_PERMISSIONS["platform_admin"]`; only `platform_owner`'s `*` carries it |
| Clinic `admin` (wildcard) or org `org_admin` (wildcard) reaches a platform endpoint | Three disjoint membership tables + three disjoint `Role.scope` subsets; `require_platform_permission` only ever queries `PlatformMembership`, never `ClinicMembership`/`OrganizationMembership` — proven by adversarial tests (§13), not convention |
| Platform admin reads/writes patient or clinical data via platform scope | No `platform.*` permission string is checked by any clinic-data endpoint; platform scope has no fallback into clinic/org grants by construction |
| Last platform owner locked out via the API | `_refuse_if_last_platform_owner`, same `FOR UPDATE` shape as the two existing admin-lockout guards |
| Every platform owner account genuinely lost | Break-glass CLI bootstrap command (ops-DB-access tier, same as any other disaster recovery on this self-hosted system) |
| Concurrent sends bypass an organization's quota | Row-level `FOR UPDATE` lock on the org's quota row, held across the Kapso call |
| A failed/rejected send still consumes quota | `record_failure` decrements under the same lock; counted only on confirmed Kapso success |
| A clinic attributes usage to another organization | `organization_id` resolved server-side from the clinic's own FK, never client input |
| Silent platform administrative action | Every platform mutation writes a `PlatformAuditLog` row in the same transaction |

## 13. Verification plan

Mirrors ADR 0048's own "How to verify," extended for the third scope and for quota correctness:

- **Scope-parity test**: `PLATFORM_ROLE_PERMISSIONS` → seeded `role_permissions` rows match
  exactly (same shape as the existing org-role parity test).
- **Tenant isolation**: a platform admin of this (only) platform cannot be confused with any
  organization's own `org_admin`; a user with only a `ClinicMembership`/`OrganizationMembership`
  (including wildcard roles) gets 403 on every `require_platform_permission`-gated endpoint, in
  both directions (and the reverse: a platform-only user gets 403 on clinic/org-gated endpoints).
- **Privilege escalation (adversarial)**: a `platform_admin` call to provision/revoke a
  `PlatformMembership` or alter platform RBAC itself is rejected; verified by an actual API call
  attempting it, not by reading the permission map.
- **Admin-lockout**: removing/demoting the sole `platform_owner` is refused; concurrent-demotion
  race test mirroring `test_admin_lockout_concurrency.py`.
- **Revocation immediacy**: deleting a `PlatformMembership` denies access on the very next
  request (mirrors `test_revoked_membership_loses_access_on_the_very_next_request`).
- **Quota concurrency**: N concurrent sends for one organization sitting exactly at its remaining
  allowance — exactly the allowed count succeed, the rest fail cleanly, final counter is exact
  (no lost updates, no over-count).
- **Quota reconciliation**: a Kapso send that returns a transport/4xx/429 error does not change
  `centrally_managed_messages_used`; a send that succeeds does, exactly once.
- **Monthly rollover**: a quota row from a previous calendar month resets `centrally_managed_messages_used`,
  `self_managed_messages_used`, and `bonus_allowance_this_period` to 0 on the first read/write that
  crosses the boundary — no cron dependency in the test.
- **Runtime reconfiguration**: changing the global default or an org override takes effect on the
  very next quota check, in the same process, with no restart — asserted directly, not inferred.
- **Credential-mode correctness**: a `self_managed` clinic's sends are tracked but never
  blocked regardless of volume; a platform-funded clinic's sends are blocked once its effective
  limit is reached.
- **Existing-behavior regression**: every existing `whatsapp_kapso` test (webhook, batch handling,
  identity resolution, retention, uninstall round-trip) and every existing clinic/organization RBAC
  test continues to pass unchanged — this whole design is additive.
- **Per-clinic webhook secret, end to end**: onboarding a clinic via the central path generates a
  distinct secret, registers it with Kapso scoped to that `phone_number_id`, and a second clinic's
  onboarding never reuses or collides with it; rotating one clinic's secret never affects another's
  `verify_signature` outcome.
- **Onboarding event dedup and ordering**: a `setup_attempt.finished` delivered twice (same event
  `id`) is processed once; a `finished` event arriving before its own `created` event still applies
  correctly (Kapso's documented possibility); every terminal `status` value
  (`completed`/`completed_with_recovery`/`failed`/`cancelled`/`expired`) drives the clinic row to
  the right resulting state.
- **Onboarding reconciliation fallback**: a clinic whose onboarding has no webhook delivery at all
  within the threshold is correctly resolved by the setup-link-read job, reaching the same end
  state a webhook would have produced.
- **Project-webhook authenticity**: `/platform_webhook` rejects a request signed with anything
  other than `KAPSO_PROJECT_WEBHOOK_SECRET`; a payload whose `customer.external_id` does not match
  any existing clinic is rejected/ignored without raising, logged for operator visibility.
- **Organization-integrity fail-closed**: a clinic with `organization_id=NULL` (test-fixture-only
  path) never reaches `check_and_reserve`, never sends, and produces the documented error +
  log line — asserted directly, not inferred from the guard's own behavior.

## 14. Documentation to update

Per the project's own checklist table: new ADR (`0049-platform-administration-scope.md`, same
template as 0048), `whatsapp_kapso/CLAUDE.md` + `CHANGELOG.md`, `docs/technical/whatsapp_kapso/{overview,permissions}.md`,
new `platform.*` permission rows wherever permissions are documented, `frontend/app/config/permissions.ts`,
`docs/modules-catalog.md` via `generate_catalogs.py`. No new user-manual pages are needed yet since
no SaaS-owner-facing screen ships this increment beyond what the quota endpoints need for the
clinic-visible usage view (covered under the existing `whatsapp_kapso` user-manual pages, bumping
`last_verified_commit`).

### 14.1 Authorization and tracking-document updates (approved, scoped narrowly)

The product owner has explicitly authorized this specific slice of work directly in this
conversation. The project's `CLAUDE.md` and `DENTISFLOW_MASTER_SYSTEM_RECONCILIATION_REPORT.md`
§Q.45 currently describe two *adjacent* items as "not yet authorized"/"explicitly deferred," and
both must be edited precisely enough that a future session cannot mistake today's authorization
for authorizing either of them too. Five buckets, kept visibly distinct everywhere they're
mentioned:

1. **Authorized — centralized WhatsApp onboarding** (§8 of this document).
2. **Authorized — organization-level WhatsApp quota** (§9).
3. **Authorized — platform administration foundation**, scoped *only* to what (1)/(2) need
   (§7) — not a general-purpose admin capability beyond that.
4. **Still deferred — AI-budget governance program** (`copilot/CLAUDE.md`'s "Standing deferral,"
   `CLAUDE.md` Stage C, master report §Q.45/§Q.38). Structurally similar (shared-key funding,
   organization-level allowance, platform cap) but a different provider, different numbers, and
   explicitly **not** authorized by this conversation. The platform RBAC foundation built here is
   generic enough that this program could reuse it later (e.g. a `platform.ai_budget.*`
   permission alongside `platform.whatsapp_quota.*`) — but reusability is not authorization; that
   program still needs its own explicit go-ahead before any of its own code is written.
5. **Still deferred — the full SaaS-owner dashboard** (`CLAUDE.md` Stage E, master report).
   Nothing beyond the minimal admin surface in §7.6 ships here.

Edits to make, precisely:
- `CLAUDE.md`'s Stage C/E paragraph gains one sentence naming (1)–(3) as authorized and built
  under this specific design, without altering the Stage C/E language that keeps (4) and (5)
  gated.
- Master report §Q.45 (and any other entry that currently lists "organization-level quota
  enforcement" or "platform administration" as a single undifferentiated not-yet-authorized line)
  is split so the WhatsApp-specific slice is marked done/authorized while the AI-budget and
  dashboard lines are left exactly as they read today — a copy-edit for precision, not a status
  change for anything not actually touched.
- `copilot/CLAUDE.md`'s own "Standing deferral" section is left as-is except, optionally, a
  one-line cross-reference to this design's ADR for future context — it does not become
  authorized by proximity.

## 15. Suggested build order

1. Platform RBAC foundation (§7) — the highest-blast-radius piece, and everything else is gated
   on it existing.
2. Centralized Kapso onboarding (§8) — no platform-RBAC dependency, could in principle run in
   parallel with (1), but the quota piece needs both.
3. Organization WhatsApp quota (§9) — depends on both (1) and (2).
4. Docs + regression tests throughout, not as a final pass — each piece's own tests land with it,
   per `superpowers:test-driven-development`.

Multilingual WhatsApp templates and the Meta Business Verification follow-up (both already
discussed earlier in this conversation) are independent of all three parts above and are not
blocked by this document; they are not included here because they touch Meta/Kapso content, not
this architecture.

## 16. Open items, explicitly deferred (not assumed safe by omission)

1. MFA/step-up re-authentication for platform sessions — recommended, not built this increment.
2. Whether Kapso's plain REST API exposes project-level billing/usage to an API-key holder (§9.4)
   — verify during implementation, don't guess.
3. A generalized multi-resource quota/entitlement table (AI budgets, storage, trials, feature
   flags) — `platform_settings`' key/value shape and the per-organization quota row's column shape
   are both deliberately reusable, but no generalization ships until a second real consumer exists.
4. A frontend organization/platform switcher UI beyond the minimum needed to exercise the new
   endpoints — out of scope per the product owner's explicit "do not build the entire dashboard
   now."
