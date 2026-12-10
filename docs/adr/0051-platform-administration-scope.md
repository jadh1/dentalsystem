# 0051 — Platform administration scope (platform administration foundation)

- Status: Accepted and implemented (2026-12-10)
- Date: 2026-12-10
- Deciders: product owner (direct authorization, master ledger §Q.59)
- Tags: rbac, platform, multi-tenancy, whatsapp-quota

Numbering note: the originating design document
(`docs/superpowers/specs/2026-12-08-platform-admin-whatsapp-quota-design.md`)
called this "ADR 0049" and its migration "0018" — both numbers were correct
when drafted but were taken by other work that landed on `main` first
(`0049-entitlement-licensing-foundation.md`; core migration `0018`
organization-timezone-authority). This ADR and migration `0019` use the
actual next-free numbers; nothing else about the design changed.

## Context

Dentisflow has two authorization scopes today: **clinic** (the original
scope) and **organization** (ADR 0048, a sibling scope added for org-level
reporting access without a `ClinicMembership`). Two new capabilities need a
genuine cross-tenant operator identity that neither scope can express:

1. **Per-clinic webhook secret isolation** (Stage 1 of this authorization,
   already shipped) needs an operator who can rotate a clinic's Kapso
   webhook secret — not a clinic or organization concern, since the
   centralized Kapso account spans every tenant.
2. **Organization-level WhatsApp quota administration** (Stage 3/4 of this
   authorization) needs an operator who can set/override an organization's
   monthly allowance and see platform-wide usage — genuinely cross-tenant,
   not expressible as "a clinic admin" or "an org admin" of any one tenant.

Neither a clinic `admin` nor an organization `org_admin` — even their own
wildcard roles — should ever satisfy either of these. The explicit
constraint, same as ADR 0048's own: **do not create a parallel
authorization engine, and do not let a tenant role imply a platform
capability (or vice versa).**

## Decision

Add **platform** as a third role scope, orthogonal to **clinic** and
**organization**, inside the same `roles`/`permissions`/`role_permissions`
tables ADR 0048 already extended once. Applying that same precedent a
second time, not inventing a new one.

### 1. Schema (migration `0019`)

`roles.scope`'s existing `CHECK` widens to accept `'platform'`:

```sql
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

No new column — `scope` already exists from ADR 0048. Unlike the
organization scope, there is no non-system platform row, ever: there is
exactly one platform, so only the two seeded rows (`platform_owner`,
`platform_admin`) will ever carry `scope='platform'`.

**New table `platform_memberships`** — structurally a sibling of
`organization_memberships`, deliberately *not* multiplicity-matched to it:

```python
class PlatformMembership(Base, TimestampMixin):
    __tablename__ = "platform_memberships"
    id: Mapped[UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid4)
    user_id: Mapped[UUID] = mapped_column(ForeignKey("users.id"), unique=True, index=True)
    role_id: Mapped[UUID] = mapped_column(ForeignKey("roles.id"), index=True)
```

No tenant FK at all — there is exactly one platform. `user_id` is unique: a
user either administers the platform or doesn't, never two platform roles
at once (unlike an organization membership, where a user can belong to
several organizations).

**New table `platform_audit_logs`** — append-only, mirrors
`AgentAuditLog`/`gdpr.ErasureAuditLog`'s shape (actor, action, optional
target organization, JSONB before/after details, no update path). Every
platform-administrative mutation writes one row in the same transaction as
the action it records.

**New table `platform_settings`** — generic platform-wide key/value
configuration (`key` primary key, JSONB `value`, `updated_by_user_id`),
read fresh on every check, no caching. Built now (used first by the
WhatsApp quota default) because the shape is reusable for any future
global default at zero extra cost — not scope creep, since it's a single
generic table, not a bespoke one per feature.

### 2. Seed data (`permissions.py`, mirroring `ORG_ROLE_PERMISSIONS` exactly)

```python
PLATFORM_ROLE_PERMISSIONS: Final[dict[str, list[str]]] = {
    "platform_owner": ["*"],
    "platform_admin": [
        "platform.whatsapp_quota.read",
        "platform.whatsapp_quota.write",
        "platform.whatsapp_usage.read",
        # NOT platform.admins.manage.
    ],
}
```

`platform.admins.manage` (grant/revoke a `PlatformMembership`, change
platform roles) is granted **only** via `platform_owner`'s `"*"`
wildcard — absent from `platform_admin`'s own list. This is the concrete
mechanism behind "a delegated admin cannot provision or revoke other
platform admins, or touch platform RBAC itself": the permission that would
let them do so simply isn't in their grant set, checked by the same
`permission_matches` wildcard logic every other role already uses.

### 3. Resolver + context (`rbac.py`, `dependencies.py`) — siblings, not a fork

Exact mirrors of the organization functions, scoped to `scope='platform'`
with no tenant id at all (there is exactly one platform, so the lookup
predicate is just `Role.name == role_name AND Role.scope == 'platform'`):
`_load_platform_role`, `resolve_granted_permissions_for_platform`,
`has_permission_in_platform`, `granted_permissions_for_platform`,
`has_permission_for_platform`. Same `Permission`/`RolePermission` tables,
same wildcard-matching code, unconditionally DB-backed (no legacy static
map to fall back to, same reasoning as the organization resolver).

`PlatformContext`/`get_platform_context`/`require_platform_permission`
mirror `OrganizationContext`/`get_organization_context`/
`require_org_permission` exactly, with one simplification: no
`organization_id`-style disambiguation parameter, since there is nothing
to pick between.

**Explicit non-goal (the privilege-escalation guarantee), stated the same
way ADR 0048 stated its own):** a `ClinicMembership` or
`OrganizationMembership` — including a clinic `admin` or `org_admin`
wildcard role — never satisfies `require_platform_permission`. A
`PlatformMembership` — including `platform_owner`'s wildcard — never
satisfies `require_permission` or `require_org_permission`. Three disjoint
tables, three disjoint `Role` subsets (`scope='clinic'|'organization'|
'platform'`), zero code path where one substitutes for another. This is
also precisely how "platform administration must not automatically grant
access to patient records or clinical information" is enforced: there is
no permission string under `platform.*` that any clinic-data endpoint
checks, and no fallback path from a platform grant into a clinic/
organization one.

### 4. Admin-lockout guard

`_refuse_if_last_platform_owner` (in `router_platform.py`) mirrors
`router.py`'s `_refuse_if_last_admin` / `router_organizations.py`'s
`_refuse_if_last_org_admin` exactly: `FOR UPDATE` across the joined
`platform_memberships`/`roles`/`users` rows so two concurrent demotions
can't both observe "someone else is still owner" and leave the platform
with zero `platform_owner`s. Unlike the organization version, there is no
tenant id to scope the join by.

### 5. Bootstrap — the one sanctioned CLI use, break-glass only

The chicken-and-egg problem: the very first `platform_owner` can't be
granted through an API gated by `require_platform_permission
("platform.admins.manage")`, because no one holds that permission yet.
Resolved the same way comparable systems bootstrap their first superuser —
a narrow, ops-only CLI command, following the existing `app/cli/
modules.py`/`db.py` convention:

```
python -m app.cli platform grant-owner <email>
```

Requires direct access to run backend commands against the database (the
same trust tier self-hosted ops already requires for `db upgrade`/
`seed-demo`) — never exposed over HTTP. Idempotent: re-running it against
an email that already has a `PlatformMembership` promotes that membership
to `platform_owner` rather than erroring, so the same command doubles as
the break-glass recovery path if every `platform_owner` account is ever
locked out. Once at least one `platform_owner` exists, every subsequent
provisioning action goes through `POST /platform/admins` instead.

### 6. New admin surface (minimal, per the product owner's explicit scoping)

- `GET /platform/me` — ungated beyond authentication, mirrors `GET
  /organizations/me`: lets the frontend discover "is this user a platform
  admin at all."
- `GET /platform/admins`, `POST /platform/admins`, `PUT /platform/admins/
  {id}`, `DELETE /platform/admins/{id}` — `platform.admins.manage` only
  (i.e. `platform_owner` only). Every mutating call writes a
  `PlatformAuditLog` row in the same transaction.
- No broader admin UI ships this increment — no SaaS owner dashboard, no
  AI-budget governance (both explicitly out of scope for this
  authorization) — just enough surface to provision/rotate platform admins
  and to carry the WhatsApp-quota admin endpoints a later, separately
  authorized stage adds alongside these.

## Consequences

**Good:**
- One authorization engine, one permission catalog, one cache —
  applying `scope` a third time costs nothing new a reader of `rbac.py`
  hasn't already learned from ADR 0048.
- Zero behavior change for any existing clinic- or organization-scoped
  role or permission check.
- The migration is additive-only: three new tables, one widened `CHECK`,
  three new `CHECK`s, two seeded rows — no data rewrite.
- Delegated-admin privilege escalation is prevented by construction (the
  permission string isn't in the grant set), not by a runtime check that
  could be bypassed.

**Bad:**
- A third dependency function (`require_platform_permission`) and context
  type for callers to keep straight, alongside `require_permission`/
  `require_org_permission` — mitigated by the explicit non-goal above and
  adversarial tests, not by trusting convention.
- The CLI bootstrap command is a standing break-glass surface that bypasses
  the ordinary HTTP authorization path by design — accepted, since it
  requires the same database-access trust tier as any other disaster
  recovery on this self-hosted system, and there is no safer way to grant
  the very first platform-wide permission.

## Alternatives considered

**A fourth `is_superadmin` boolean on `User`** — rejected: boolean flags
don't compose (there is no way to later add a second platform role without
another column), and it would bypass the entire `Permission`/
`RolePermission` grant-set mechanism rather than reusing it, reproducing
exactly the "parallel authorization engine" ADR 0048 already rejected once.

**Reusing `OrganizationMembership` with a sentinel "platform" organization
row** — rejected: it would make a platform administrator's grant resolve
through the organization resolver, which has no concept of "this org's
`org_admin` wildcard should imply operations across every other
organization" and would require special-casing that sentinel row
everywhere an organization is looked up — strictly more special-casing
than one more scope on the existing `Role`/membership template.

## How to verify

- Scope-parity: `PLATFORM_ROLE_PERMISSIONS` → seeded `role_permissions`
  rows for `platform_owner`/`platform_admin` match exactly.
- Tenant isolation, both directions: a user with only a
  `ClinicMembership`/`OrganizationMembership` (including wildcard roles)
  gets 403 on every `require_platform_permission`-gated endpoint; a
  platform-only user (zero `ClinicMembership`/`OrganizationMembership`
  rows) gets 403 on every clinic/org-gated endpoint.
- Privilege escalation (adversarial): a `platform_admin` call to
  provision/revoke a `PlatformMembership` or alter platform RBAC itself is
  rejected by an actual API call, not just by reading the permission map.
- Admin-lockout: removing/demoting the sole `platform_owner` is refused;
  a concurrent-demotion race test mirrors
  `test_admin_lockout_concurrency.py`.
- Revocation immediacy: deleting a `PlatformMembership` denies access on
  the very next request.

## Open items (not resolved by this ADR, flagged explicitly)

1. The WhatsApp-quota admin endpoints (`GET/PUT /platform/whatsapp/quota/*`,
   `GET /platform/whatsapp/usage`) are a separately authorized later stage
   of the same overall authorization — this ADR only lands the RBAC
   foundation they will be gated by.
2. No organization-custom platform roles exist, nor are planned — there is
   exactly one platform, so "custom role" has no meaning here the way it
   does for clinic/organization scopes.
3. A self-service "forgot platform owner password" flow is explicitly out
   of scope — the CLI bootstrap command is the only recovery path, and a
   self-service equivalent would itself be a privilege-escalation surface
   worth its own threat model.

## References

- `docs/adr/0048-organization-scoped-rbac-extension.md` — the precedent
  this ADR follows a second time.
- `docs/superpowers/specs/2026-12-08-platform-admin-whatsapp-quota-design.md`
  §7 — the full original design this ADR formalizes.
- `backend/app/core/auth/rbac.py`, `dependencies.py`, `permissions.py`,
  `seed_rbac.py`, `router_platform.py`, `app/cli/platform.py` — the
  implementation.
- `DENTISFLOW_MASTER_SYSTEM_RECONCILIATION_REPORT.md` §Q.59 — the
  authorization record.
