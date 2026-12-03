# 0048 — Organization-scoped RBAC extension (Phase 4 Batch 10, Model B)

- Status: Accepted and implemented (2026-12-03)
- Date: 2026-12-03
- Deciders: (pending)
- Tags: rbac, organizations, multi-tenancy, reports

## Context

Phase 4 Batch 10 ("consolidated organization reporting") shipped a minimal
first cut: a `reports.organization.read` permission, an endpoint that
aggregates billing summaries across every clinic in the caller's
organization *where the caller already holds a `ClinicMembership`*, and a
matching frontend page. No new table, no new migration — it reused the
existing `ClinicMembership`/`Clinic.organization_id` data.

The approved target architecture goes further ("Model B" in the original
multi-clinic investigation spec,
`docs/superpowers/specs/2026-11-19-multi-clinic-organizations-investigation.md`
§D): a real organization-scoped membership and role system, so a person can
be an org-level administrator or reporting viewer **without holding a
`ClinicMembership` at any clinic in the organization** — the actual
motivating case the minimal design cannot satisfy (it can only aggregate
clinics the caller is already an individual member of).

The explicit constraint on this extension: **do not create a parallel
authorization engine.** `app/core/auth/rbac.py` (issue #46) is already the
authoritative, DB-backed permission resolver for clinic-scoped roles
(`roles` / `permissions` / `role_permissions` / `clinic_role_overrides`,
Phase 4 Batch 8). This ADR's job is to extend that same machinery with a
second scope dimension (organization) the way Batch 6 (ADR 0046) added
`department_id` as a second scope dimension on top of clinic — not to stand
up an independent system.

## Decision

Add **organization** as a second role scope, orthogonal to **clinic**,
inside the existing `roles`/`permissions`/`role_permissions` tables — never
a separate permission catalog or a separate resolver algorithm.

### 1. Schema

**`roles` gains two columns:**

- `organization_id: UUID | None` — FK `organizations.id`, `ON DELETE
  RESTRICT` (same rationale as `department_id`'s RESTRICT: narrows, never
  silently widens).
- `scope: str` — `"clinic"` or `"organization"`, `NOT NULL`, `CHECK (scope
  IN ('clinic', 'organization'))`, default `"clinic"` (every existing row
  backfills to `"clinic"` — zero behavior change for anything that exists
  today).

**Why an explicit discriminator column, not just "`clinic_id IS NULL`
means org-scoped":** `clinic_id IS NULL` already means *clinic-system*
role (the 5 standard roles) in the current schema. Overloading the same
NULL for "organization-scoped" would make the two kinds of role
distinguishable only by which code path happens to query them — exactly
the kind of ambiguity that produces a privilege-escalation bug (a
clinic-side lookup that doesn't filter by scope could resolve an
org-system role by name and treat it as assignable to a
`ClinicMembership`). `scope` makes every query's intent explicit and
checkable by a `CHECK` constraint, not by convention.

**New constraints on `roles`:**

```sql
CHECK (scope != 'organization' OR clinic_id IS NULL)
CHECK (scope != 'organization' OR department_id IS NULL)
CHECK (scope = 'organization' OR organization_id IS NULL)
```

(The existing `ck_roles_department_requires_custom` is untouched — it
already implies `department_id` requires `clinic_id IS NOT NULL`, which
combined with the first new constraint above already excludes
`department_id` + `organization_id` co-occurring; the second constraint is
belt-and-suspenders for readability.)

**Uniqueness:** replace `uq_roles_clinic_name` with a constraint that
includes `scope`, so a clinic-system "admin" and a hypothetical
organization-system "admin" never collide:
`UniqueConstraint(scope, clinic_id, organization_id, name)`.

**New table `organization_memberships`** (mirrors `clinic_memberships`
structurally, deliberately — same conventions, same mixin):

```python
class OrganizationMembership(Base, TimestampMixin):
    __tablename__ = "organization_memberships"
    __table_args__ = (
        UniqueConstraint("organization_id", "user_id", name="uq_org_memberships_org_user"),
    )
    id: Mapped[UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid4)
    user_id: Mapped[UUID] = mapped_column(ForeignKey("users.id"), index=True)
    organization_id: Mapped[UUID] = mapped_column(ForeignKey("organizations.id"), index=True)
    role_id: Mapped[UUID] = mapped_column(ForeignKey("roles.id"), index=True)
```

This is **purely additive** — `clinic_memberships` is not touched, its
`clinic_id` stays `NOT NULL`, every existing clinic-tenant-isolation
invariant and test is unaffected. A user can hold zero, one, or several
`OrganizationMembership` rows, entirely independent of their
`ClinicMembership` rows.

### 2. Seed data

Two organization-system roles, seeded the same way the 5 clinic-system
roles are (an `ORG_ROLE_PERMISSIONS` map alongside `ROLE_PERMISSIONS` in
`permissions.py`, reconciled by a `scope`-aware extension of
`seed_rbac.py`'s existing idempotent reconcile loop — not a second
seeder):

```python
ORG_ROLE_PERMISSIONS: Final[dict[str, list[str]]] = {
    "org_admin": ["*"],
    "org_reporting_viewer": ["reports.organization.read"],
}
```

`org_admin` is intentionally wildcard, mirroring clinic `admin` — the
organization's own top-level role. Future org-level permissions (member
management, cross-clinic settings) slot into this same map with zero
schema change, exactly like a new module permission slots into
`ROLE_PERMISSIONS` today.

### 3. Resolver functions (`rbac.py`) — siblings, not a fork

Add, next to the existing clinic functions, exact mirrors scoped to
`scope="organization"` instead of clinic:

- `resolve_granted_permissions_for_org(db, organization_id, role_name) -> set[str]`
- `has_permission_in_org(db, organization_id, role_name, permission) -> bool`
- `granted_permissions_for_org(db, organization_id, role_name) -> list[str]`
- `has_permission_for_org(db, organization_id, role_name, permission) -> bool`

These call the **same** `Permission`/`RolePermission` tables and the
**same** `permission_matches` wildcard logic — only the `Role` lookup
predicate differs (`scope = 'organization' AND organization_id = :org_id`
vs. the clinic predicate). No new permission-matching code.

Unlike the clinic resolver, these have **no legacy static-map fallback**
and no `RBAC_FROM_DB` branch — there is no pre-existing static org-grant
map to fall back to (organization-level permissions did not exist before
this ADR), so this is DB-backed unconditionally from day one. This also
means no flag-flip risk analogous to Batch 8's — there is nothing to
migrate away from.

`invalidate_rbac_cache()` (the existing `_RoleSetCache`) is reused
unchanged — the cache key is already `(clinic_id, role_name)`; organization
lookups key on `(organization_id, role_name)` in the same cache instance
cast through the same `UUID | None` first element, so a single cache clear
on any role/permission mutation invalidates both scopes correctly with no
new invalidation plumbing.

### 4. Request-context + dependency (`dependencies.py`)

A clinic-scoped request resolves `ClinicContext` from an `X-Clinic-Id`
header (or equivalent) plus a `ClinicMembership` row — this is exactly
what Model B's motivating case cannot use, since an org-level-only member
may have no `ClinicMembership` anywhere.

New, parallel context:

```python
class OrganizationContext:
    def __init__(self, user: User, organization: Organization, role: str):
        self.user = user
        self.organization = organization
        self.organization_id = organization.id
        self.role = role

async def get_organization_context(...) -> OrganizationContext:
    """Resolves from an X-Organization-Id header + the caller's
    OrganizationMembership — never from ClinicContext. A caller with
    an OrganizationMembership but zero ClinicMembership rows anywhere
    must still succeed here (the whole point of Model B)."""

def require_org_permission(permission: str):
    """Same shape as require_permission, checking has_permission_for_org
    against OrganizationContext instead of ClinicContext."""
```

**Explicit non-goal, stated to prevent privilege escalation:** an
`OrganizationMembership`/org role **never** satisfies a clinic-scoped
`require_permission` check, and a `ClinicMembership`/clinic role **never**
satisfies `require_org_permission`. The two dependencies read from two
disjoint tables (`organization_memberships` vs. `clinic_memberships`) and
two disjoint `Role` subsets (`scope='organization'` vs. `scope='clinic'`)
— there is no code path where one can be substituted for the other. This
is the adversarial property the test suite below exists to pin down, not
just assert as a design intent.

### 5. What changes in the already-built minimal implementation

Preserved as-is (no rework): the `reports.organization.read` permission
string, the `GET /organization/billing-summary` endpoint shape, the
`OrganizationBillingSummary`/`OrganizationClinicBillingSummary` schemas,
`BillingReportService.get_summary` reuse per clinic, the frontend page and
drilldown chip.

Changed:

- The endpoint's auth dependency becomes `require_org_permission` via
  `get_organization_context` (header-resolved), not
  `require_permission` via `get_clinic_context`.
- `OrganizationReportService._member_clinics` changes from "clinics the
  caller has a `ClinicMembership` in, within this org" to "every clinic in
  the organization" — correct now because the org-level permission check
  has already gated *who* may call this at all; scoping further to the
  caller's own clinic memberships was only ever a proxy for "are they
  allowed to see the org," which the real org-permission check now does
  directly.
- Frontend: the page needs an organization picker/header
  (`X-Organization-Id`) instead of implicitly riding the active clinic's
  organization — a caller with no active clinic (an org-only member) has
  no `ClinicContext` to derive it from.

### 6. New admin surface (genuinely new, not a Batch 10 byproduct)

"Organization-scoped memberships, permissions, administration" needs a UI
to manage `organization_memberships` — list members, assign/revoke
`org_admin`/`org_reporting_viewer`. This is new work, structurally
mirroring `UsersPage.vue`/`router_roles.py` at the organization level
rather than the clinic level. Scoping note: the first cut should ship
`org_admin` / `org_reporting_viewer` as the only two roles (no
organization-custom roles yet) — custom org roles are a legitimate future
extension of the same `scope='organization'` column, not a blocker to
shipping Batch 10's reporting goal.

## Consequences

**Good:**
- One authorization engine, one permission catalog, one cache — `scope`
  is the only new concept a reader of `rbac.py` needs to learn.
- Zero behavior change for any existing clinic-scoped role or permission
  check (every new constraint defaults to today's shape).
- The migration is additive-only: one new table, two new nullable/defaulted
  columns, no data rewrite beyond a backfill default.
- Model B's actual goal (org-level access without clinic membership) is
  achieved, not just approximated.

**Bad:**
- Two dependency functions (`require_permission` / `require_org_permission`)
  and two context types for callers to keep straight — mitigated by the
  explicit non-goal in §4 and adversarial tests, not by trusting
  convention.
- `organization_memberships` needs its own admin-lockout consideration
  (can an org be left with zero `org_admin`?) — same shape as the existing
  clinic admin-lockout guard, not yet designed here; flagged as an open
  item below, not silently assumed safe.

## Alternatives considered

**A second, independent authorization engine** (a wholly separate
`organization_memberships` + `organization_permissions` + its own resolver
and cache, unconnected to `rbac.py`) — rejected per the explicit
instruction against a parallel engine, and because it would duplicate the
wildcard-matching, caching, and seeding logic `rbac.py` already has
battle-tested via Batch 8's own fully-regressed activation.

**Reusing `ClinicMembership` with a nullable `clinic_id`** — rejected:
`clinic_id NOT NULL` on `clinic_memberships` is a load-bearing invariant
every existing clinic-tenant-isolation query and test relies on; weakening
it to add org semantics risks exactly the kind of tenant-isolation
regression this ADR is supposed to avoid, for a column that would be
`NULL` on every org-only membership anyway — no better than a dedicated
table, with strictly more blast radius.

## How to verify

- `test_rbac_database_parity.py`-style parity test: `ORG_ROLE_PERMISSIONS`
  → seeded `role_permissions` rows for `org_admin`/`org_reporting_viewer`
  match exactly.
- Tenant isolation: a member of organization A's `OrganizationMembership`
  cannot resolve any permission against organization B (mirrors the
  existing `test_cross_organization_access_is_denied` precedent, Batch 2).
- Privilege escalation (adversarial, both directions): a user with only an
  `OrganizationMembership` (zero `ClinicMembership` rows) gets 403 on every
  clinic-scoped `require_permission` endpoint; a user with only a
  `ClinicMembership` (zero `OrganizationMembership` rows) gets 403 on
  `require_org_permission`-gated endpoints, even when their clinic role is
  wildcard admin.
- Revocation immediacy: deleting an `OrganizationMembership` row denies
  access on the very next request (same shape as
  `test_revoked_membership_loses_access_on_the_very_next_request`).
- `GET /organization/billing-summary` returns every clinic in the
  organization for an `org_admin`/`org_reporting_viewer` caller who holds
  no `ClinicMembership` anywhere in it — the concrete capability this
  whole ADR exists to unlock.

## Open items (not resolved by this ADR, flagged explicitly)

1. Org-admin-lockout protection (parallel to the existing clinic one) —
   needs its own design pass before the member-management UI ships, not
   assumed safe by omission.
2. Whether organization-custom roles (beyond the two seeded system roles)
   are in Batch 10's scope or a later increment — recommend later
   increment, consistent with Batch 4/6's own backend-first, custom-role-
   later precedent.
3. How `X-Organization-Id` is supplied/validated on the frontend for a
   user with multiple organization memberships (a switcher, analogous to
   the clinic switcher Batch 5 built) — not designed here.

## References

- `docs/adr/0046-department-scoped-custom-roles.md` — the precedent this
  ADR follows (additive second scope dimension, zero change to existing
  resolution for anything that doesn't opt in).
- `docs/superpowers/specs/2026-11-19-multi-clinic-organizations-investigation.md`
  §D — Model B's original proposal.
- `backend/app/core/auth/rbac.py`, `seed_rbac.py`, `permissions.py` — the
  engine this extends.
- `RECONCILIATION_PROGRESS_LEDGER.md` — Phase 4 Batch 6 (§6.46), Batch 8
  closure record.
