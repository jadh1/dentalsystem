# 0046 — Department-scoped custom roles (Phase 4 Batch 6)

- **Status:** accepted
- **Date:** 2026-12-01
- **Deciders:** Dentisflow core maintainer
- **Tags:** rbac, security, multi-tenancy, departments

## Context

ADR 0024 made RBAC clinic-aware: a custom role (and a system role's
per-clinic overrides) resolve to different effective grants per clinic,
but a role's scope stops there — a clinic-custom role's permissions apply
clinic-wide, the same as a system role's. `Department` (Phase 2, Batch 2)
exists as an optional, location-scoped grouping of staff within one
clinic, with an explicit constraint already stated in its own docstring:
"never an authorization boundary on its own ... never one that widens
access beyond what the membership's own `clinic_id` already grants."

The roadmap's Batch 6 asks for "location/department-scoped custom
permissions" layered on top of the existing clinic-wide custom-role
system. Re-reading the acceptance criteria closely: every named property
(no privilege escalation, no unauthorized delegation, admin-lockout
prevention, correct effective-permission resolution, concurrent-change
safety, revocation, "one authoritative authorization mechanism") is
about the **grant/delegation/resolution mechanism**, not about row-level
data filtering. No criterion asks for patient/appointment/billing records
to be filtered by department. "Location" in the roadmap's own language is
`Clinic` — a location-scoped custom role not resolving to clinic-wide
access is already true today, by construction (a clinic-custom role's
`clinic_id` already confines `_role_or_404`/`resolve_granted_permissions`
to that one clinic; there's no cross-clinic leak to fix). The genuinely
new dimension this batch adds is **department**.

Building cross-module row-level department filtering (patients,
appointments, billing, etc. each learning to filter by the caller's
department) is a different, much larger undertaking — no such filtering
exists anywhere in this codebase today, department is purely a grouping/
metadata concept, and bolting ad-hoc filters onto dozens of modules'
query paths for an authorization dimension the roadmap doesn't actually
name as a data-scoping requirement would be exactly the "unnecessary
architectural complexity" the standing engineering posture warns against.
That is explicitly out of scope here; a department-scoped role grants
the **same permission codes** a clinic-wide role of the same base would
— what changes is **who can be granted and assigned one**.

## Decision

A custom role (never a system role) may optionally be scoped to one
department within its own clinic. `roles.department_id` — a nullable FK
to `departments.id` — is the scope marker, living on `Role` exactly
where its existing scope dimension (`clinic_id`) already lives, not on
`role_permissions`/`clinic_role_overrides` (rejected explicitly — see
Alternatives). `NULL` means clinic-wide (every existing role, system or
custom, today). Non-null means department-scoped; enforced only for
custom roles (`clinic_id IS NOT NULL`) via a DB `CHECK` constraint, and
the department must belong to the *same* clinic as the role (app-level
check at creation/update — Postgres `CHECK` can't reference another
table).

**The permission resolver (`rbac.py`) is unchanged — zero lines touched.**
`resolve_granted_permissions`/`granted_permissions_for`/
`has_permission_for` still resolve a role's permission-code set exactly
as before; department scope does not change *which* codes a role grants,
so there is nothing for the resolver itself to do differently. This is
the "existing authoritative permission resolver" the roadmap's own
caution ("do not introduce competing authorization mechanisms") points
at — there is exactly one.

What's new is **confinement at the two existing delegation points**,
extending the same `E5-dep.role_grant_confinement` mechanism (Q.10) that
already guards "cannot grant beyond what you yourself hold":

1. **Role creation/update** (`router_roles.py`): a department-scoped
   role's `department_id` must name a department in the caller's own
   clinic.
2. **Role assignment** (`router.py`'s `update_user`): assigning a
   department-scoped role to a membership requires that membership's own
   `department_id` to already equal (or be set in the same call to) the
   role's department — a department-scoped role can never be assigned to
   someone outside that department. This reuses the exact
   `_refuse_role_assignment_beyond_caller`/`granted_permissions_for`
   call site Q.10 already instrumented; no second, parallel confinement
   check is added.

**Revocation / deletion safety:** `roles.department_id` is
`ON DELETE RESTRICT` (matching `clinics.organization_id`'s own
precedent, not `departments`→`clinic_memberships.department_id`'s
`SET NULL`) — a department can't be deleted while a role still scopes to
it, because `SET NULL` here would silently **widen** a department-scoped
role to clinic-wide, which the roadmap's own "narrows, never widens"
constraint forbids. Deleting the role first (or reassigning its
department) is the explicit, visible path; nothing is silently promoted.

## Consequences

### Good

- Zero changes to `rbac.py` — no new resolution path, no new cache, no
  parity risk against ADR 0024's own parity test.
- The scope marker lives on the one table (`Role`) that already carries
  a scope dimension (`clinic_id`) — a department-scoped role is simply a
  *narrower* clinic-custom role, not a new kind of thing.
- Confinement reuses the exact mechanism and call sites Q.10 already
  proved against real concurrency/escalation tests — one authoritative
  delegation gate, not two.
- `ON DELETE RESTRICT` makes "narrows, never widens" a DB-enforced
  invariant, not a convention that depends on every future caller
  remembering it.

### Bad / accepted trade-offs

- A department-scoped role's *permissions* still apply clinic-wide at
  the data layer (no patient/appointment/billing row is actually
  filtered by department) — this batch ships the authorization-grant
  foundation, not cross-module data scoping. Recorded explicitly as
  future, separable work, not silently dropped (see References).
- `UserCreate` (initial account creation) still has no `department_id`
  field — assigning a department-scoped role at creation time isn't
  possible in one call; the existing two-step path (`create_user` then
  `update_user`) covers it. Pre-existing gap, not introduced or widened
  by this ADR.

## Alternatives considered

- **A new `scope` column on `role_permissions`/`clinic_role_overrides`.**
  Rejected — this is the exact design the roadmap's own earlier draft
  guessed at and the mandate explicitly cautioned against adopting
  blindly. It would mean a single role's *individual permissions* could
  each carry a different scope, which nothing in the acceptance criteria
  asks for and which would require `rbac.py`'s resolver to change its
  return shape (permission → scope pairs instead of a flat set),
  rippling into every caller of `granted_permissions_for`. Scoping the
  *role*, not each grant row, keeps the resolver untouched.
- **A new, parallel `department_permissions` table alongside
  `role_permissions`.** Rejected — a second authorization table the
  firewall would need to additionally consult is exactly the "competing
  authorization mechanism" the roadmap says not to build; `roles.name`
  already resolves through one table per role, department-scoped or not.
- **Row-level data filtering by department, built now.** Rejected (this
  pass) — no existing filtering infrastructure exists for this
  dimension anywhere in the codebase; building it across every
  `clinic_id`-scoped module is a separate, much larger effort the
  roadmap's own acceptance criteria don't name. See Consequences.
- **`SET NULL` on `roles.department_id` at department deletion**
  (mirroring `clinic_memberships.department_id`). Rejected — silently
  promotes a department-scoped role to clinic-wide, violating "narrows,
  never widens." `RESTRICT` forces an explicit choice instead.

## How to verify the rule still holds

- `backend/tests/test_department_scoped_roles.py` — creation/update
  validation (department must belong to the role's own clinic, system
  roles can't be department-scoped), assignment confinement (can't
  assign a department-scoped role to a membership in a different
  department), deletion safety (`RESTRICT` surfaces as a clean 409, not
  an unhandled 500), and a concurrency test (concurrent role-department
  reassignment vs. department deletion doesn't produce an orphaned
  reference).
- `backend/tests/test_rbac_database_parity.py` — unaffected by this ADR
  (still proves DB == legacy static for every *system* role; department
  scoping only applies to custom roles, which that test doesn't cover
  and never claimed to).

## References

- `backend/app/core/auth/models.py` — `Role.department_id`,
  `Department`'s own docstring (the "narrows, never widens" constraint
  this ADR enforces structurally)
- `backend/app/core/auth/rbac.py` — the unchanged resolver
- `backend/app/core/auth/router_roles.py` — role CRUD + confinement
- `backend/app/core/auth/router.py` — `update_user`'s assignment branch,
  `_refuse_role_assignment_beyond_caller`
- ADR 0024 — DB-backed, clinic-aware RBAC (the resolver this ADR builds
  on without modifying)
- `docs/technical/DENTISFLOW_MASTER_SYSTEM_RECONCILIATION_REPORT.md`
  Section E.1, Batch 6 — the roadmap scope this ADR resolves
- Future, separable work (not this batch): department-level row
  filtering for clinical/financial modules, if a later requirement
  names it explicitly.
