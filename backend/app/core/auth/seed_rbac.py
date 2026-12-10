"""Idempotent seeder that persists RBAC into the ``roles``/``permissions``
tables (issue #46).

It reproduces exactly the grant set the legacy static :data:`ROLE_PERMISSIONS`
+ ``manifest.role_permissions`` merge produced (via
:func:`app.core.auth.permissions.get_role_permissions`), so the DB becomes a
faithful drop-in source of truth. Safe to run on every boot and after any
module install/uninstall:

- ``permissions`` gains a row per core permission and per active module's
  :meth:`~app.core.plugins.base.BaseModule.get_permissions` (fully
  namespaced, wildcards stored literally).
- System roles (``clinic_id IS NULL``) get their ``role_permissions`` rows
  reconciled to the computed grant set (add missing, drop stale).
- Each binding is also recorded in ``module_default_role_permissions`` as its
  declared origin, so a reconcile can tell core grants from module grants.

The runtime only reads ``role_permissions`` (plus per-clinic
:class:`~app.core.auth.models.ClinicRoleOverride`); the other tables are the
seeder's bookkeeping.
"""

from __future__ import annotations

import logging
from uuid import uuid4

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.plugins.manifest import ManifestError
from app.core.plugins.registry import module_registry

from .models import (
    ModuleDefaultRolePermission,
    Permission,
    Role,
    RolePermission,
)
from .permissions import (
    CORE_PERMISSIONS,
    ORG_ROLE_PERMISSIONS,
    PLATFORM_ROLE_PERMISSIONS,
    ROLE_PERMISSIONS,
)

logger = logging.getLogger(__name__)


async def _ensure_system_roles(db: AsyncSession) -> dict[str, Role]:
    """The 5 clinic-system roles. Scoped to ``scope='clinic'`` explicitly
    (not just ``clinic_id IS NULL``) — the 2 organization-system roles
    (ADR 0048) also have ``clinic_id IS NULL``, and would otherwise be
    swept into this dict and have their grants wiped by
    ``_reconcile_role`` computing an empty clinic grant set for a name
    :data:`ROLE_PERMISSIONS` doesn't know."""
    existing = (
        (await db.execute(select(Role).where(Role.clinic_id.is_(None), Role.scope == "clinic")))
        .scalars()
        .all()
    )
    by_name = {r.name: r for r in existing}
    for name in ROLE_PERMISSIONS:
        if name not in by_name:
            role = Role(id=uuid4(), clinic_id=None, name=name, is_system=True, scope="clinic")
            db.add(role)
            by_name[name] = role
    await db.flush()
    return by_name


async def _ensure_org_system_roles(db: AsyncSession) -> dict[str, Role]:
    """The 2 organization-system roles (Phase 4 Batch 10, ADR 0048) —
    sibling of :func:`_ensure_system_roles`, scoped to
    ``scope='organization'`` instead of clinic. Normally these already
    exist (migration 0014 seeds the rows directly, since a migration
    can't import application code); this only creates them when missing
    — e.g. a test schema built via ``Base.metadata.create_all()``, which
    never runs migrations at all."""
    existing = (
        (
            await db.execute(
                select(Role).where(Role.organization_id.is_(None), Role.scope == "organization")
            )
        )
        .scalars()
        .all()
    )
    by_name = {r.name: r for r in existing}
    for name in ORG_ROLE_PERMISSIONS:
        if name not in by_name:
            role = Role(
                id=uuid4(),
                clinic_id=None,
                organization_id=None,
                name=name,
                is_system=True,
                scope="organization",
            )
            db.add(role)
            by_name[name] = role
    await db.flush()
    return by_name


async def _ensure_platform_system_roles(db: AsyncSession) -> dict[str, Role]:
    """The 2 platform-system roles (platform administration foundation,
    2026-12-10) — sibling of :func:`_ensure_org_system_roles`, scoped to
    ``scope='platform'`` instead of organization. Normally these already
    exist (migration ``0019`` seeds the rows directly, since a migration
    can't import application code); this only creates them when missing
    — e.g. a test schema built via ``Base.metadata.create_all()``, which
    never runs migrations at all."""
    existing = (await db.execute(select(Role).where(Role.scope == "platform"))).scalars().all()
    by_name = {r.name: r for r in existing}
    for name in PLATFORM_ROLE_PERMISSIONS:
        if name not in by_name:
            role = Role(
                id=uuid4(),
                clinic_id=None,
                organization_id=None,
                name=name,
                is_system=True,
                scope="platform",
            )
            db.add(role)
            by_name[name] = role
    await db.flush()
    return by_name


async def _catalogue(db: AsyncSession, roles: dict[str, Role]) -> dict[str, tuple[str, Permission]]:
    """Insert/refresh permission rows. Returns ``{code: (module, Permission)}``."""
    found: dict[str, tuple[str, Permission]] = {}

    def add(module: str, code: str) -> None:
        if code in found:
            return
        found[code] = (module, code)  # placeholder; resolved in second pass

    # Core permissions + the admin wildcard.
    for code in [*CORE_PERMISSIONS, "*"]:
        add("core", code)
    # Every active module's exposed permissions AND every code a manifest can
    # grant (a manifest may grant a ``<module>.*`` wildcard even when the
    # module's ``get_permissions()`` exposes only concrete codes). Both must be
    # catalogued so ``_computed_grant_set`` never references a missing row.
    for module in module_registry.list_active():
        name = module.name
        try:
            manifest = module.get_manifest()
        except ManifestError:
            manifest = None
            # Fall back to get_permissions() only.
        for raw in module.get_permissions():
            add(name, f"{name}.*" if raw == "*" else f"{name}.{raw}")
        if manifest is not None:
            for role_grants in manifest.role_permissions.values():
                for grant in role_grants:
                    add(name, f"{name}.*" if grant == "*" else f"{name}.{grant}")

    # Persist each unique code in two round trips rather than one per code —
    # this runs on every app boot *and* (via the test `db_session` fixture,
    # which re-seeds against a fresh empty schema per test) every single
    # test, so an O(n) SELECT+INSERT per permission here is a real cost at
    # suite scale, not just a style nit.
    existing = (
        (await db.execute(select(Permission).where(Permission.code.in_(found.keys()))))
        .scalars()
        .all()
    )
    by_code = {p.code: p for p in existing}
    for code, (module, _placeholder) in found.items():
        if code not in by_code:
            by_code[code] = Permission(id=uuid4(), module=module, code=code)
            db.add(by_code[code])
    await db.flush()

    for code in found:
        found[code] = (found[code][0], by_code[code])
    return found


def _computed_grant_set(role: str) -> list[str]:
    """Legacy grant set for a system role: core grants + every active module's
    manifest grants, fully qualified."""
    granted: list[str] = []
    seen: set[str] = set()
    for perm in ROLE_PERMISSIONS.get(role, ()):
        if perm not in seen:
            seen.add(perm)
            granted.append(perm)
    for module in module_registry.list_active():
        try:
            manifest = module.get_manifest()
        except ManifestError:
            continue
        for perm in manifest.role_permissions.get(role, ()):
            qualified = f"{module.name}.*" if perm == "*" else f"{module.name}.{perm}"
            if qualified not in seen:
                seen.add(qualified)
                granted.append(qualified)
    return granted


def _computed_org_grant_set(role: str) -> list[str]:
    """Grant set for an organization-system role (ADR 0048): just
    :data:`ORG_ROLE_PERMISSIONS` — no manifest merging. No module today
    declares an organization-scoped grant (manifests only ever declare
    clinic-role grants), so there is nothing to merge in; keeping this
    separate from :func:`_computed_grant_set` rather than parameterizing
    it means a future module manifest growing org-scoped grants is a
    deliberate, visible addition here, not a silent side effect of reusing
    the clinic function."""
    return list(ORG_ROLE_PERMISSIONS.get(role, ()))


def _computed_platform_grant_set(role: str) -> list[str]:
    """Grant set for a platform-system role (platform administration
    foundation, 2026-12-10): just :data:`PLATFORM_ROLE_PERMISSIONS` — no
    manifest merging, same reasoning as :func:`_computed_org_grant_set`.
    No module declares a platform-scoped grant either."""
    return list(PLATFORM_ROLE_PERMISSIONS.get(role, ()))


async def _reconcile_role(
    db: AsyncSession,
    role: Role,
    found: dict[str, tuple[str, Permission]],
    grant_codes: list[str],
) -> None:
    target_ids = {str(found[c][1].id) for c in grant_codes}

    existing = (
        (await db.execute(select(RolePermission).where(RolePermission.role_id == role.id)))
        .scalars()
        .all()
    )
    existing_by_perm = {str(rp.permission_id): rp for rp in existing}

    # Batched the same way _catalogue batches its own existence check
    # (one SELECT here, not one per newly-granted permission) — this runs
    # on every boot *and* every single test via the db_session fixture, so
    # an O(n) SELECT per grant here is a real cost at suite scale.
    existing_defaults = (
        (
            await db.execute(
                select(ModuleDefaultRolePermission).where(
                    ModuleDefaultRolePermission.role == role.name
                )
            )
        )
        .scalars()
        .all()
    )
    existing_default_keys = {(d.module, str(d.permission_id)) for d in existing_defaults}

    for code, (module, perm) in found.items():
        pid = str(perm.id)
        in_target = pid in target_ids
        row = existing_by_perm.get(pid)
        if in_target and row is None:
            db.add(RolePermission(id=uuid4(), role_id=role.id, permission_id=perm.id))
            key = (module, pid)
            if key not in existing_default_keys:
                existing_default_keys.add(key)
                db.add(
                    ModuleDefaultRolePermission(
                        id=uuid4(), module=module, role=role.name, permission_id=perm.id
                    )
                )
        elif not in_target and row is not None:
            await db.delete(row)

    await db.flush()


async def seed_rbac(db: AsyncSession) -> None:
    """Reconcile the persisted RBAC with the live module set. Call on boot and
    after module install/uninstall. Idempotent."""
    from .rbac import invalidate_rbac_cache

    roles = await _ensure_system_roles(db)
    org_roles = await _ensure_org_system_roles(db)
    platform_roles = await _ensure_platform_system_roles(db)
    found = await _catalogue(db, roles)

    for role in roles.values():
        await _reconcile_role(db, role, found, _computed_grant_set(role.name))
    for role in org_roles.values():
        await _reconcile_role(db, role, found, _computed_org_grant_set(role.name))
    for role in platform_roles.values():
        await _reconcile_role(db, role, found, _computed_platform_grant_set(role.name))

    await db.commit()
    invalidate_rbac_cache()

    logger.info(
        "RBAC seeded: %d permission rows, %d system roles, %d organization-system roles, "
        "%d platform-system roles",
        len(found),
        len(roles),
        len(org_roles),
        len(platform_roles),
    )
