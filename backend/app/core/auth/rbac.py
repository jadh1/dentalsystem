"""DB-backed RBAC resolution (issue #46).

Provides clinic-aware permission lookup backed by the ``roles``,
``permissions``, ``role_permissions``, ``module_default_role_permissions``
and ``clinic_role_overrides`` tables, replacing the static ``ROLE_PERMISSIONS``
grant map as the source of truth.

Resolution rule (effective grant set for a membership):

1. **Base** — the system role's ``role_permissions`` rows (seeded from the
   module manifests at seeder time).
2. **Overrides** — any ``clinic_role_overrides`` rows for that role + clinic:
   ``granted=true`` adds a permission, ``granted=false`` removes it.
3. **Custom roles** (``clinic_id IS NOT NULL``) express their full intent via
   ``role_permissions`` directly; no system base + override crack open.

Wildcards (``*``, ``module.*``) are stored literally and resolved per-check
via :func:`permission_matches`, mirroring the legacy semantics so the
frontend ``/me`` contract and existing behavior are unchanged.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings

from .models import (
    ClinicRoleOverride,
    Permission,
    Role,
    RolePermission,
)
from .permissions import get_role_permissions, has_permission, permission_matches

#: 5 standard roles seeded as system roles (clinic_id IS NULL).
SYSTEM_ROLE_NAMES: tuple[str, ...] = (
    "admin",
    "dentist",
    "hygienist",
    "assistant",
    "receptionist",
)


@dataclass
class ResolvedRole:
    """A role's effective, wildcard-resolved, clinic-scoped permission set."""

    role: str
    role_id: str
    clinic_id: str | None
    granted: set[str] = field(default_factory=set)

    def permits(self, permission: str) -> bool:
        if "*" in self.granted:
            return True
        return any(permission_matches(permission, p) for p in self.granted)


def invalidate_rbac_cache() -> None:
    """No-op (cross-replica RBAC-cache remediation, Q.25.4/Q.27).

    Resolution is unconditionally DB-backed now (see
    :func:`resolve_granted_permissions`'s docstring) — there is no
    process-local cache left to clear. Kept as a callable so every
    existing call site (role/permission/override/membership mutations in
    ``router_roles.py``, ``router_organizations.py``, ``seed_rbac.py``)
    does not need to change; removing a no-op call from each of those
    would be pure churn for zero behavior change.
    """


async def _load_role(db: AsyncSession, clinic_id: UUID | None, role_name: str) -> Role | None:
    stmt = select(Role).where(Role.name == role_name)
    if clinic_id is None:
        stmt = stmt.where(Role.clinic_id.is_(None))
    else:
        # A custom role for this clinic takes precedence; fall back to the
        # system role so a membership can still resolve without an override.
        stmt = stmt.where((Role.clinic_id == clinic_id) | (Role.clinic_id.is_(None))).order_by(
            (Role.clinic_id.is_(None)).asc()
        )
    return (await db.execute(stmt)).scalars().first()


async def _role_granted_permissions(db: AsyncSession, role: Role) -> set[str]:
    stmt = (
        select(Permission.code)
        .join(RolePermission, RolePermission.permission_id == Permission.id)
        .where(RolePermission.role_id == role.id)
    )
    return set((await db.execute(stmt)).scalars())


async def _apply_clinic_overrides(
    db: AsyncSession, clinic_id: UUID, role_id: UUID, base: set[str]
) -> set[str]:
    stmt = (
        select(Permission.code, ClinicRoleOverride.granted)
        .join(ClinicRoleOverride, ClinicRoleOverride.permission_id == Permission.id)
        .where(
            ClinicRoleOverride.clinic_id == clinic_id,
            ClinicRoleOverride.role_id == role_id,
        )
    )
    rows = (await db.execute(stmt)).all()
    effective = set(base)
    for code, granted in rows:
        if granted:
            effective.add(code)
        else:
            effective.discard(code)
    return effective


async def resolve_granted_permissions(
    db: AsyncSession, clinic_id: UUID | None, role_name: str
) -> set[str]:
    """Return the effective granted permission set (wildcards excluded) for a
    role in a clinic. ``clinic_id`` may be ``None`` to resolve the pure system
    default (no clinic overrides).

    Cross-replica RBAC-cache remediation (Q.25.4/Q.27, Option C from
    ``docs/technical/cross-replica-architecture-investigation.md``):
    unconditionally DB-backed, no process-local cache. A revoked
    permission, a changed role, or a removed membership is correct on the
    very next request on *any* replica — there is no second source of
    truth left to go stale across replicas. The cost is 2-3 extra indexed
    queries per call versus the old warm-cache path; cheap on Postgres
    and the same cost every cold-cache miss already paid.
    """
    role = await _load_role(db, clinic_id, role_name)
    if role is None:
        return set()
    granted = await _role_granted_permissions(db, role)
    if clinic_id is not None:
        granted = await _apply_clinic_overrides(db, clinic_id, role.id, granted)
    return granted


async def has_permission_in_clinic(
    db: AsyncSession, clinic_id: UUID | None, role_name: str, permission: str
) -> bool:
    """True if a membership with ``role_name`` in ``clinic_id`` holds
    ``permission`` (wildcards honoured)."""
    granted = await resolve_granted_permissions(db, clinic_id, role_name)
    if "*" in granted:
        return True
    return any(permission_matches(permission, g) for g in granted)


async def resolve_role_id(db: AsyncSession, clinic_id: UUID | None, role_name: str) -> UUID | None:
    """PK of the ``roles`` row a membership with ``role_name`` should point
    at (clinic-custom role first, system role as fallback). ``None`` when no
    row exists — callers leave ``role_id`` null and the string ``role``
    column remains the read path."""
    role = await _load_role(db, clinic_id, role_name)
    return role.id if role is not None else None


async def granted_permissions_for(
    db: AsyncSession, clinic_id: UUID | None, role_name: str
) -> list[str]:
    """Effective permission codes for a role, honouring ``RBAC_FROM_DB``.

    Single flag-aware entry point for every non-``require_permission``
    caller (routers, services, agent contexts): DB resolution when the
    flag is on, the static merged map otherwise. Dropping the flag later
    is a one-line change here."""
    if settings.RBAC_FROM_DB:
        return sorted(await resolve_granted_permissions(db, clinic_id, role_name))
    return get_role_permissions(role_name)


async def has_permission_for(
    db: AsyncSession, clinic_id: UUID | None, role_name: str, permission: str
) -> bool:
    """Flag-aware single-permission check. Same contract as
    :func:`has_permission`, clinic-scoped when ``RBAC_FROM_DB`` is on."""
    if settings.RBAC_FROM_DB:
        return await has_permission_in_clinic(db, clinic_id, role_name, permission)
    return has_permission(role_name, permission)


# ============================================================================
# Organization-scoped resolution (Phase 4 Batch 10, ADR 0048)
#
# Siblings of the clinic functions above, not a fork: same Permission/
# RolePermission tables, same permission_matches wildcard logic, both
# unconditionally DB-backed with no process-local cache (Q.25.4/Q.27).
# Only the Role lookup predicate differs: scope='organization' instead
# of scope='clinic' (implicit via clinic_id in the sibling above).
#
# Unlike the clinic functions, there is no RBAC_FROM_DB branch and no
# legacy-static-map fallback: organization-level permissions did not
# exist before this ADR, so there is nothing to fall back to and no
# flag-flip risk analogous to Batch 8's. DB-backed unconditionally.
#
# No process-local cache here either (Q.25.4/Q.27 cross-replica fix) —
# same reasoning as resolve_granted_permissions above.
# ============================================================================


async def _load_org_role(db: AsyncSession, organization_id: UUID, role_name: str) -> Role | None:
    stmt = (
        select(Role)
        .where(Role.name == role_name, Role.scope == "organization")
        .where((Role.organization_id == organization_id) | (Role.organization_id.is_(None)))
        .order_by((Role.organization_id.is_(None)).asc())
    )
    return (await db.execute(stmt)).scalars().first()


async def resolve_granted_permissions_for_org(
    db: AsyncSession, organization_id: UUID, role_name: str
) -> set[str]:
    """Organization-scoped sibling of :func:`resolve_granted_permissions`.

    No clinic-override-equivalent layer exists for organizations this
    increment (only 2 seeded system roles, no organization-custom roles
    yet — ADR 0048's own deferred scope) — the role's own
    ``role_permissions`` rows are the final answer, no override pass."""
    role = await _load_org_role(db, organization_id, role_name)
    if role is None:
        return set()
    return await _role_granted_permissions(db, role)


async def has_permission_in_org(
    db: AsyncSession, organization_id: UUID, role_name: str, permission: str
) -> bool:
    """True if an organization membership with ``role_name`` in
    ``organization_id`` holds ``permission`` (wildcards honoured)."""
    granted = await resolve_granted_permissions_for_org(db, organization_id, role_name)
    if "*" in granted:
        return True
    return any(permission_matches(permission, g) for g in granted)


async def granted_permissions_for_org(
    db: AsyncSession, organization_id: UUID, role_name: str
) -> list[str]:
    """Effective permission codes for an organization-scoped role."""
    return sorted(await resolve_granted_permissions_for_org(db, organization_id, role_name))


async def has_permission_for_org(
    db: AsyncSession, organization_id: UUID, role_name: str, permission: str
) -> bool:
    """Single-permission check for ``require_org_permission``. Unlike
    :func:`has_permission_for`, unconditionally DB-backed — see module
    docstring above."""
    return await has_permission_in_org(db, organization_id, role_name, permission)


# ============================================================================
# Platform-scoped resolution (platform administration foundation,
# 2026-12-10, extending ADR 0048's pattern a third time)
#
# Siblings of the organization functions above, not a fork: same
# Permission/RolePermission tables, same permission_matches wildcard
# logic, unconditionally DB-backed with no process-local cache. The only
# difference from the organization resolver: there is no tenant id to
# scope by at all (``Role.scope == 'platform'`` alone identifies the
# row — there is exactly one platform), and no clinic-override-equivalent
# layer, same as the organization resolver has none.
#
# Explicit non-goal, load-bearing for the privilege-escalation guarantee:
# a ClinicMembership or OrganizationMembership — including a clinic
# `admin` or `org_admin` wildcard role — must never satisfy
# has_permission_for_platform, and a PlatformMembership — including
# `platform_owner`'s wildcard — must never satisfy has_permission_for or
# has_permission_for_org. There is no code path here that reads from
# ClinicMembership/OrganizationMembership, and none in the clinic/org
# resolvers above that reads from PlatformMembership — three disjoint
# Role subsets, three disjoint membership tables, zero fallback between
# them. Proven by adversarial tests, not just by this comment.
# ============================================================================


async def _load_platform_role(db: AsyncSession, role_name: str) -> Role | None:
    stmt = select(Role).where(Role.name == role_name, Role.scope == "platform")
    return (await db.execute(stmt)).scalars().first()


async def resolve_granted_permissions_for_platform(db: AsyncSession, role_name: str) -> set[str]:
    """Platform-scoped sibling of :func:`resolve_granted_permissions_for_org`.

    No tenant id to scope by (there is exactly one platform) and no
    override-equivalent layer (same as the organization resolver) — the
    role's own ``role_permissions`` rows are the final answer."""
    role = await _load_platform_role(db, role_name)
    if role is None:
        return set()
    return await _role_granted_permissions(db, role)


async def has_permission_in_platform(db: AsyncSession, role_name: str, permission: str) -> bool:
    """True if a platform membership with ``role_name`` holds
    ``permission`` (wildcards honoured)."""
    granted = await resolve_granted_permissions_for_platform(db, role_name)
    if "*" in granted:
        return True
    return any(permission_matches(permission, g) for g in granted)


async def granted_permissions_for_platform(db: AsyncSession, role_name: str) -> list[str]:
    """Effective permission codes for a platform-scoped role."""
    return sorted(await resolve_granted_permissions_for_platform(db, role_name))


async def has_permission_for_platform(db: AsyncSession, role_name: str, permission: str) -> bool:
    """Single-permission check for ``require_platform_permission``. Same
    contract as :func:`has_permission_for_org`, unconditionally DB-backed."""
    return await has_permission_in_platform(db, role_name, permission)
