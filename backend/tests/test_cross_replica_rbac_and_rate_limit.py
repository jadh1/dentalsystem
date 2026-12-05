"""Cross-replica correctness fixes (Q.25.4/Q.27).

Two independent gaps closed together, per
`docs/technical/cross-replica-architecture-investigation.md`:

1. `_RoleSetCache` / `_role_perms_cache` removed (Option C) — permission
   resolution is unconditionally DB-backed, so a revoke on one replica
   is visible on the very next request on any other replica.
2. The rate limiter's storage is Postgres-backed outside tests, so N
   replicas share one authoritative counter per key instead of each
   counting independently.
"""

from __future__ import annotations

from uuid import uuid4

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth.models import Clinic, ClinicRoleOverride, Permission, Role, RolePermission
from app.core.auth.rbac import resolve_granted_permissions


async def _clinic(db: AsyncSession) -> Clinic:
    clinic = Clinic(
        id=uuid4(),
        name="Cross-replica probe clinic",
        tax_id=f"B{uuid4().int % 10**8:08d}",
        address={},
        settings={},
    )
    db.add(clinic)
    await db.flush()
    return clinic


async def _permission(db: AsyncSession, code: str) -> Permission:
    existing = (
        await db.execute(select(Permission).where(Permission.code == code))
    ).scalar_one_or_none()
    if existing is not None:
        return existing
    perm = Permission(module="test", code=code, description="test permission")
    db.add(perm)
    await db.flush()
    return perm


async def _custom_role(db: AsyncSession, clinic_id, name: str) -> Role:
    role = Role(name=name, clinic_id=clinic_id)
    db.add(role)
    await db.flush()
    return role


@pytest.mark.asyncio
async def test_resolve_granted_permissions_has_no_cache_module_level(
    db_session: AsyncSession,
) -> None:
    """Regression guard: the module must not re-introduce a process-local
    cache object. If this starts failing, someone added one back."""
    import app.core.auth.rbac as rbac_module

    assert not hasattr(rbac_module, "_role_set_cache")
    assert not hasattr(rbac_module, "_RoleSetCache")

    import app.core.auth.permissions as permissions_module

    assert not hasattr(permissions_module, "_role_perms_cache")


@pytest.mark.asyncio
async def test_permission_grant_is_visible_without_any_invalidation_call(
    db_session: AsyncSession,
) -> None:
    """The real cross-replica bug: a mutation visible to resolution
    immediately, with *no* `invalidate_rbac_cache()` call in between —
    exactly the case where a different replica (which never ran the
    mutation's own invalidate call) would have kept serving stale data
    under the old per-process cache."""
    clinic_id = (await _clinic(db_session)).id
    role = await _custom_role(db_session, clinic_id, f"probe_{uuid4().hex[:8]}")
    perm = await _permission(db_session, f"probe.read.{uuid4().hex[:8]}")
    await db_session.commit()

    before = await resolve_granted_permissions(db_session, clinic_id, role.name)
    assert perm.code not in before

    db_session.add(RolePermission(role_id=role.id, permission_id=perm.id))
    await db_session.commit()

    after = await resolve_granted_permissions(db_session, clinic_id, role.name)
    assert perm.code in after


@pytest.mark.asyncio
async def test_clinic_override_revocation_is_visible_without_invalidation(
    db_session: AsyncSession,
) -> None:
    """Same proof, for the clinic-override revoke path (the exact scenario
    the investigation doc names: 'revoke it through instance B; confirm
    instance A denies it on the very next request')."""
    clinic_id = (await _clinic(db_session)).id
    role = await _custom_role(db_session, clinic_id, f"probe2_{uuid4().hex[:8]}")
    perm = await _permission(db_session, f"probe2.read.{uuid4().hex[:8]}")
    db_session.add(RolePermission(role_id=role.id, permission_id=perm.id))
    await db_session.commit()

    granted = await resolve_granted_permissions(db_session, clinic_id, role.name)
    assert perm.code in granted

    db_session.add(
        ClinicRoleOverride(
            clinic_id=clinic_id, role_id=role.id, permission_id=perm.id, granted=False
        )
    )
    await db_session.commit()

    revoked = await resolve_granted_permissions(db_session, clinic_id, role.name)
    assert perm.code not in revoked


def test_postgres_rate_limit_storage_is_shared_across_instances() -> None:
    """The actual cross-replica proof for the rate limiter: two
    independently-constructed storage instances (standing in for two
    separate replica processes, each with its own connection pool) must
    see the same counter, because the authority is the Postgres row —
    not anything held in either instance's own memory."""
    from app.core.auth.rate_limit_storage import PostgresRateLimitStorage

    key = f"xreplica-test:{uuid4().hex}"
    replica_a = PostgresRateLimitStorage("dentisflow-pg-ratelimit://a")
    replica_b = PostgresRateLimitStorage("dentisflow-pg-ratelimit://b")
    try:
        assert replica_a.incr(key, 30, 1) == 1
        # Hit via the *other* instance — a process-local counter would
        # start this back at 1; the shared Postgres row must continue it.
        assert replica_b.incr(key, 30, 1) == 2
        assert replica_a.get(key) == 2
        assert replica_b.get(key) == 2
    finally:
        replica_a.clear(key)


def test_postgres_rate_limit_storage_resets_after_expiry() -> None:
    import time

    from app.core.auth.rate_limit_storage import PostgresRateLimitStorage

    key = f"xreplica-expiry:{uuid4().hex}"
    storage = PostgresRateLimitStorage("dentisflow-pg-ratelimit://a")
    try:
        assert storage.incr(key, 1, 1) == 1
        assert storage.incr(key, 1, 1) == 2
        time.sleep(1.2)
        # Previous window expired — this must start a fresh window, not
        # keep accumulating.
        assert storage.incr(key, 1, 1) == 1
    finally:
        storage.clear(key)


def test_postgres_rate_limit_storage_registered_with_limits_scheme_registry() -> None:
    """The scheme-based dispatch `router.py` relies on (`storage_uri=
    "dentisflow-pg-ratelimit://..."` resolving to this class via slowapi's
    own `storage_from_string`) actually works end to end."""
    from limits.storage import storage_from_string

    from app.core.auth.rate_limit_storage import STORAGE_SCHEME, PostgresRateLimitStorage

    storage = storage_from_string(f"{STORAGE_SCHEME}://local")
    assert isinstance(storage, PostgresRateLimitStorage)
    assert storage.check() is True


def test_router_limiter_keeps_memory_storage_under_testing() -> None:
    """`settings.TESTING` is true for the whole pytest session (conftest),
    so the real module-level `limiter` built at import time must still be
    on `MemoryStorage` — confirming the TESTING-gated selection in
    `router.py` actually took the memory branch, not just that the branch
    exists."""
    from limits.storage import MemoryStorage

    from app.core.auth.router import _rate_limit_storage_uri, limiter

    assert _rate_limit_storage_uri is None
    assert isinstance(limiter._limiter.storage, MemoryStorage)
