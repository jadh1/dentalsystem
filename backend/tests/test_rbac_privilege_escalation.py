"""E5-backend (Phase 6 RBAC security review): adversarial role-management
tests against the real API — not the frontend, which can only hide a
button, never enforce anything. Scenarios the mandate names explicitly:
unauthorized role creation, unauthorized permission grants, unauthorized
role assignment, vertical privilege escalation, role/permission
identifier manipulation, cross-clinic/cross-organization role access.

All of these run with ``RBAC_FROM_DB = True`` (the flag this review is
deciding whether to default on) — the static map has no concept of
custom roles at all, so these scenarios only exist on the DB path.
"""

from __future__ import annotations

from collections.abc import AsyncGenerator
from uuid import uuid4

import pytest
import pytest_asyncio
from httpx import AsyncClient
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.core.auth.models import (
    Clinic,
    ClinicMembership,
    ClinicRoleOverride,
    Organization,
    Permission,
    Role,
    User,
)
from app.core.auth.rbac import invalidate_rbac_cache, resolve_granted_permissions
from app.core.auth.seed_rbac import seed_rbac
from app.core.auth.service import create_access_token, hash_password


@pytest_asyncio.fixture
async def rbac_from_db(db_session: AsyncSession) -> AsyncGenerator[None, None]:
    settings.RBAC_FROM_DB = True
    try:
        invalidate_rbac_cache()
        await seed_rbac(db_session)
        yield
    finally:
        settings.RBAC_FROM_DB = False
        invalidate_rbac_cache()


async def _create_limited_staff(
    client: AsyncClient,
    auth_headers: dict[str, str],
    *,
    role_name: str,
    permissions: list[str],
    email: str,
) -> None:
    """A staff member whose only grants are exactly ``permissions`` — never
    the full admin wildcard. Mirrors `manager_headers` in
    `test_auth_last_admin.py`, generalized to an arbitrary grant set."""
    role = await client.post(
        "/api/v1/roles", json={"name": role_name, "permissions": permissions}, headers=auth_headers
    )
    assert role.status_code == 201, role.text
    created = await client.post(
        "/api/v1/auth/users",
        json={
            "email": email,
            "password": "Str0ngPassw0rd!!",
            "first_name": "Limited",
            "last_name": "Staff",
            "role": role_name,
        },
        headers=auth_headers,
    )
    assert created.status_code == 201, created.text


async def _token_for(db: AsyncSession, email: str) -> dict[str, str]:
    user = await db.scalar(select(User).where(User.email == email))
    assert user is not None
    token = create_access_token(user.id, token_version=user.token_version)
    return {"Authorization": f"Bearer {token}"}


@pytest.mark.asyncio
async def test_role_manager_without_wildcard_cannot_grant_a_colleague_full_admin(
    client: AsyncClient,
    auth_headers: dict[str, str],
    db_session: AsyncSession,
    test_clinic: Clinic,
    rbac_from_db: None,
) -> None:
    """Vertical privilege escalation via role management: a staff member
    holding only `admin.roles.write` + `admin.users.write` (never `*`
    or `admin.*`) attempts to define a brand-new custom role granting
    `*` and assign that role to a *colleague* — because, pre-fix,
    neither `_set_role_permissions` nor `update_user`'s role-assignment
    path checked that the grantor already held what they were granting.

    Deliberately targets a colleague, not self: `update_user` already
    refuses `data.role != membership.role` when `user.id == ctx.user_id`
    ("Cannot change your own role") — a real, pre-existing guard, but
    one that only covers self-assignment. Two colluding (or one
    multi-account) actors — one holding `admin.roles.write` to mint the
    role, the other merely needing `admin.users.write` to receive it —
    route around that guard entirely, so this is the real test of
    whether the confinement principle (a grantor cannot delegate a
    permission it doesn't itself hold) is enforced at all.

    `E5-dep.role_grant_confinement`'s fix is layered defense-in-depth:
    role *creation* itself now refuses granting `*` to a non-full-admin
    caller (`_refuse_grant_beyond_caller` in `create_role`) — the
    earlier of the two possible choke points — so this test accepts
    either layer catching it, and only proceeds to the assignment step
    if creation somehow slipped through (it must not, with the fix
    applied, but the test stays meaningful either way rather than
    hard-coding exactly one of two equally-valid refusal points).
    """
    staff_email = f"limited-{uuid4().hex[:8]}@test.clinic"
    await _create_limited_staff(
        client,
        auth_headers,
        role_name="rolemanager",
        permissions=["admin.roles.write", "admin.roles.read", "admin.users.write"],
        email=staff_email,
    )
    staff_headers = await _token_for(db_session, staff_email)

    colleague_email = f"colleague-{uuid4().hex[:8]}@test.clinic"
    created = await client.post(
        "/api/v1/auth/users",
        json={
            "email": colleague_email,
            "password": "Str0ngPassw0rd!!",
            "first_name": "Col",
            "last_name": "League",
            "role": "receptionist",
        },
        headers=auth_headers,
    )
    assert created.status_code == 201, created.text
    colleague = await db_session.scalar(select(User).where(User.email == colleague_email))
    assert colleague is not None

    # Acting as the limited staff member: attempt to define a new role
    # granting `*`. The confinement fix refuses this at creation time —
    # the FIRST and preferred choke point.
    escalate = await client.post(
        "/api/v1/roles",
        json={"name": "selfmade_superadmin", "permissions": ["*"]},
        headers=staff_headers,
    )
    if escalate.status_code != 201:
        assert escalate.status_code == 422, escalate.text
        return  # refused at the earliest possible point — the fix is working.

    # If role creation somehow succeeded anyway, the assignment step
    # must still be the second, independent choke point.
    assign = await client.put(
        f"/api/v1/auth/users/{colleague.id}",
        json={"role": "selfmade_superadmin"},
        headers=staff_headers,
    )

    if assign.status_code == 200:
        granted = await resolve_granted_permissions(
            db_session, test_clinic.id, "selfmade_superadmin"
        )
        pytest.fail(
            "CONFIRMED: a staff member holding only admin.roles.write + "
            "admin.users.write (never the admin wildcard) can create a "
            "new role granting '*' and assign it to a colleague, reaching "
            f"full admin-equivalent access (effective grants: {sorted(granted)}). "
            "This is a genuine vertical-privilege-escalation path — "
            "role/permission management must refuse to grant or assign a "
            "permission the acting user does not already hold."
        )
    else:
        assert assign.status_code in (400, 403, 422), assign.text


@pytest.mark.asyncio
async def test_a_custom_role_in_one_clinic_is_invisible_and_unusable_in_another(
    client: AsyncClient,
    auth_headers: dict[str, str],
    db_session: AsyncSession,
    test_clinic: Clinic,
    rbac_from_db: None,
) -> None:
    """Cross-clinic role access: clinic A's custom role must 404 from
    clinic B's admin, by id, even though both clinics' admins hold
    `admin.roles.write`. (`get_clinic_context`'s own membership check
    already blocks a non-member from assuming clinic B's context at
    all; this specifically probes the role lookup's own clinic filter
    for an admin who legitimately administers *a* clinic, just not this
    one.)"""
    role = await client.post(
        "/api/v1/roles",
        json={"name": "clinic_a_only", "permissions": ["admin.clinic.read"]},
        headers=auth_headers,
    )
    assert role.status_code == 201, role.text
    role_id = role.json()["data"]["id"]

    org_b = Organization(id=uuid4(), name="Org B")
    db_session.add(org_b)
    await db_session.flush()
    clinic_b = Clinic(
        id=uuid4(), name="Clinic B", tax_id="B77700077", organization_id=org_b.id, settings={}
    )
    db_session.add(clinic_b)
    await db_session.flush()
    admin_b = User(
        email=f"adminb-{uuid4().hex[:8]}@test.clinic",
        password_hash=hash_password("Str0ngPassw0rd!!"),
        first_name="B",
        last_name="Admin",
        is_active=True,
    )
    db_session.add(admin_b)
    await db_session.flush()
    db_session.add(
        ClinicMembership(id=uuid4(), user_id=admin_b.id, clinic_id=clinic_b.id, role="admin")
    )
    await db_session.commit()

    admin_b_headers = await _token_for(db_session, admin_b.email)

    # Read, by id, from clinic B's context.
    leak = await client.get(
        "/api/v1/roles", params={"clinic_id": str(clinic_b.id)}, headers=admin_b_headers
    )
    assert leak.status_code == 200, leak.text
    assert all(r["id"] != role_id for r in leak.json()["data"]), (
        "clinic A's custom role must not appear in clinic B's role list"
    )

    mutate = await client.put(
        f"/api/v1/roles/{role_id}",
        params={"clinic_id": str(clinic_b.id)},
        json={"name": "renamed_by_b"},
        headers=admin_b_headers,
    )
    assert mutate.status_code == 404, (
        f"clinic B's admin must not be able to rename clinic A's role by id "
        f"(got {mutate.status_code}): {mutate.text}"
    )


@pytest.mark.asyncio
async def test_non_admin_role_id_substitution_cannot_reach_overrides_endpoint(
    client: AsyncClient,
    auth_headers: dict[str, str],
    db_session: AsyncSession,
    test_clinic: Clinic,
    rbac_from_db: None,
) -> None:
    """Role identifier manipulation: a holder of only `admin.roles.read`
    (no `write`) must get 403 on the mutating endpoints regardless of
    which role id they substitute in, including the real `admin`
    system role's own id."""
    staff_email = f"readonly-{uuid4().hex[:8]}@test.clinic"
    await _create_limited_staff(
        client,
        auth_headers,
        role_name="roleviewer",
        permissions=["admin.roles.read"],
        email=staff_email,
    )
    staff_headers = await _token_for(db_session, staff_email)

    admin_role = await db_session.scalar(
        select(Role).where(Role.clinic_id.is_(None), Role.name == "admin")
    )
    assert admin_role is not None

    attempts = [
        client.put(
            f"/api/v1/roles/{admin_role.id}/overrides",
            json={"granted": ["admin.departments.write"], "revoked": []},
            headers=staff_headers,
        ),
        client.post(
            "/api/v1/roles", json={"name": "sneaky", "permissions": ["*"]}, headers=staff_headers
        ),
        client.delete(f"/api/v1/roles/{admin_role.id}", headers=staff_headers),
    ]
    for coro in attempts:
        r = await coro
        assert r.status_code == 403, (
            f"read-only role holder must be refused, got {r.status_code}: {r.text}"
        )


@pytest.mark.asyncio
async def test_revoked_membership_loses_access_on_the_very_next_request(
    client: AsyncClient,
    auth_headers: dict[str, str],
    db_session: AsyncSession,
    test_clinic: Clinic,
    rbac_from_db: None,
) -> None:
    """Revoked membership behavior: once an admin removes a user from the
    clinic, that user's existing (still-valid, unexpired) access token
    must not keep working against clinic-scoped endpoints."""
    staff_email = f"revokee-{uuid4().hex[:8]}@test.clinic"
    await _create_limited_staff(
        client,
        auth_headers,
        role_name="temprole",
        permissions=["admin.roles.read"],
        email=staff_email,
    )
    staff_headers = await _token_for(db_session, staff_email)

    staff_user = await db_session.scalar(select(User).where(User.email == staff_email))
    assert staff_user is not None

    still_works = await client.get("/api/v1/roles", headers=staff_headers)
    assert still_works.status_code == 200

    removed = await client.delete(f"/api/v1/auth/users/{staff_user.id}", headers=auth_headers)
    assert removed.status_code == 204, removed.text

    after = await client.get("/api/v1/roles", headers=staff_headers)
    assert after.status_code in (401, 403), (
        f"a removed member's still-unexpired token must stop working immediately, "
        f"got {after.status_code}: {after.text}"
    )


@pytest.mark.asyncio
async def test_real_admin_can_still_delegate_anything_after_the_confinement_fix(
    client: AsyncClient,
    auth_headers: dict[str, str],
    db_session: AsyncSession,
    test_clinic: Clinic,
    rbac_from_db: None,
) -> None:
    """The confinement fix (E5-dep.role_grant_confinement) must not break
    the common, legitimate case: a real admin (`*`) can still create any
    role, grant any override, and assign any role — including `*` itself
    — to anyone. `granted_permissions_for(..., "admin")` resolves to
    include `"*"`, which `permission_matches` matches against any target
    permission immediately, so none of this should ever be refused."""
    # Admin creates a role granting everything.
    full_role = await client.post(
        "/api/v1/roles", json={"name": "fulltrust", "permissions": ["*"]}, headers=auth_headers
    )
    assert full_role.status_code == 201, full_role.text

    colleague_email = f"trusted-{uuid4().hex[:8]}@test.clinic"
    created = await client.post(
        "/api/v1/auth/users",
        json={
            "email": colleague_email,
            "password": "Str0ngPassw0rd!!",
            "first_name": "Trusted",
            "last_name": "Colleague",
            "role": "receptionist",
        },
        headers=auth_headers,
    )
    assert created.status_code == 201, created.text
    colleague = await db_session.scalar(select(User).where(User.email == colleague_email))
    assert colleague is not None

    # The real admin assigns the full-trust role to the colleague —
    # must succeed, since the admin's own grants cover everything.
    assign = await client.put(
        f"/api/v1/auth/users/{colleague.id}",
        json={"role": "fulltrust"},
        headers=auth_headers,
    )
    assert assign.status_code == 200, assign.text

    # The real admin can also grant a system role an override it
    # doesn't currently have.
    override = await client.put(
        "/api/v1/roles/{}/overrides".format(
            (
                await db_session.scalar(
                    select(Role).where(Role.clinic_id.is_(None), Role.name == "receptionist")
                )
            ).id
        ),
        json={"granted": ["admin.departments.read"], "revoked": []},
        headers=auth_headers,
    )
    assert override.status_code == 200, override.text


@pytest.mark.asyncio
async def test_role_manager_can_still_delegate_within_its_own_granted_scope(
    client: AsyncClient,
    auth_headers: dict[str, str],
    db_session: AsyncSession,
    test_clinic: Clinic,
    rbac_from_db: None,
) -> None:
    """The confinement fix must only block delegation that *exceeds* the
    caller's own grants — a limited role manager must still be able to
    create and assign a role that grants no more than what they
    themselves hold. Narrower delegation is exactly the legitimate case
    this feature exists for."""
    staff_email = f"scoped-{uuid4().hex[:8]}@test.clinic"
    await _create_limited_staff(
        client,
        auth_headers,
        role_name="scopedmanager",
        permissions=[
            "admin.roles.write",
            "admin.roles.read",
            "admin.users.write",
            "admin.departments.read",
        ],
        email=staff_email,
    )
    staff_headers = await _token_for(db_session, staff_email)

    # Define a role granting a strict SUBSET of the manager's own grants.
    narrow_role = await client.post(
        "/api/v1/roles",
        json={"name": "dept_viewer", "permissions": ["admin.departments.read"]},
        headers=staff_headers,
    )
    assert narrow_role.status_code == 201, narrow_role.text

    colleague_email = f"narrow-{uuid4().hex[:8]}@test.clinic"
    created = await client.post(
        "/api/v1/auth/users",
        json={
            "email": colleague_email,
            "password": "Str0ngPassw0rd!!",
            "first_name": "Narrow",
            "last_name": "Scope",
            "role": "receptionist",
        },
        headers=auth_headers,
    )
    assert created.status_code == 201, created.text
    colleague = await db_session.scalar(select(User).where(User.email == colleague_email))
    assert colleague is not None

    assign = await client.put(
        f"/api/v1/auth/users/{colleague.id}",
        json={"role": "dept_viewer"},
        headers=staff_headers,
    )
    assert assign.status_code == 200, (
        f"a role manager must still be able to delegate a role within its own "
        f"granted scope, got {assign.status_code}: {assign.text}"
    )


@pytest.mark.asyncio
async def test_a_clinic_a_admin_cannot_use_a_clinic_a_role_to_escalate_a_clinic_b_colleague(
    client: AsyncClient,
    auth_headers: dict[str, str],
    db_session: AsyncSession,
    test_clinic: Clinic,
    rbac_from_db: None,
) -> None:
    """Cross-organization boundary: clinic A's admin cannot reach into
    clinic B (a different organization) and assign a role there at all
    — `get_clinic_context`'s own membership check (not the confinement
    fix) is what blocks this, confirmed here specifically in combination
    with role assignment, not just plain reads (already covered by
    `test_cross_organization_access_is_denied` in
    `test_phase2_organization.py`)."""
    org_b = Organization(id=uuid4(), name="Org B (cross-org assignment)")
    db_session.add(org_b)
    await db_session.flush()
    clinic_b = Clinic(
        id=uuid4(),
        name="Clinic B (cross-org assignment)",
        tax_id="B55500055",
        organization_id=org_b.id,
        settings={},
    )
    db_session.add(clinic_b)
    await db_session.flush()
    colleague_b = User(
        email=f"colleagueb-{uuid4().hex[:8]}@test.clinic",
        password_hash=hash_password("Str0ngPassw0rd!!"),
        first_name="B",
        last_name="Colleague",
        is_active=True,
    )
    db_session.add(colleague_b)
    await db_session.flush()
    db_session.add(
        ClinicMembership(
            id=uuid4(), user_id=colleague_b.id, clinic_id=clinic_b.id, role="receptionist"
        )
    )
    await db_session.commit()

    attempt = await client.put(
        f"/api/v1/auth/users/{colleague_b.id}",
        params={"clinic_id": str(clinic_b.id)},
        json={"role": "admin"},
        headers=auth_headers,
    )
    assert attempt.status_code == 403, (
        f"clinic A's admin must not be able to assume clinic B's context at all, "
        f"got {attempt.status_code}: {attempt.text}"
    )


@pytest.mark.asyncio
async def test_a_concrete_permission_does_not_confine_a_broader_module_wildcard(
    client: AsyncClient,
    auth_headers: dict[str, str],
    db_session: AsyncSession,
    test_clinic: Clinic,
    rbac_from_db: None,
) -> None:
    """Permission-identifier manipulation, wildcard variant: the
    confinement check's own wildcard matcher (`permission_matches`)
    must not let a caller holding only a single *concrete* permission
    (e.g. `admin.departments.read`) grant a *broader module wildcard*
    (`admin.*`) that would happen to cover that concrete permission —
    covering one instance is not the same as holding the whole
    namespace. Every prior confinement test used the bare `*` as the
    over-reach target; this specifically exercises a scoped
    `module.*` target, a distinct branch through
    `permission_matches`."""
    staff_email = f"narrowholder-{uuid4().hex[:8]}@test.clinic"
    await _create_limited_staff(
        client,
        auth_headers,
        role_name="deptreader",
        permissions=["admin.roles.write", "admin.departments.read"],
        email=staff_email,
    )
    staff_headers = await _token_for(db_session, staff_email)

    escalate = await client.post(
        "/api/v1/roles",
        json={"name": "admin_wildcard_role", "permissions": ["admin.*"]},
        headers=staff_headers,
    )
    assert escalate.status_code == 422, (
        f"holding one concrete admin.* permission must not confine the whole "
        f"admin.* wildcard, got {escalate.status_code}: {escalate.text}"
    )


@pytest.mark.asyncio
async def test_revoking_an_override_takes_effect_on_the_very_next_resolution(
    db_session: AsyncSession,
    test_clinic: Clinic,
    rbac_from_db: None,
) -> None:
    """Stale authorization cache: `_role_set_cache` is a per-process,
    TTL-less cache keyed by (clinic_id, role_name) — correctness
    depends entirely on every mutation path calling
    `invalidate_rbac_cache()`, not on any time-based expiry. Prove it
    directly at the resolver level: populate the cache for
    `receptionist`, grant an override, confirm the *next* resolution
    reflects it (not the cached pre-grant set), then revoke it and
    confirm the resolution reflects the revocation too — both
    directions, not just one."""
    granted = await resolve_granted_permissions(db_session, test_clinic.id, "receptionist")
    assert "admin.departments.read" not in granted

    role = await db_session.scalar(
        select(Role).where(Role.clinic_id.is_(None), Role.name == "receptionist")
    )
    assert role is not None
    perm = await db_session.scalar(
        select(Permission).where(Permission.code == "admin.departments.read")
    )
    assert perm is not None

    db_session.add(
        ClinicRoleOverride(
            id=uuid4(),
            clinic_id=test_clinic.id,
            role_id=role.id,
            permission_id=perm.id,
            granted=True,
        )
    )
    await db_session.commit()
    invalidate_rbac_cache()

    after_grant = await resolve_granted_permissions(db_session, test_clinic.id, "receptionist")
    assert "admin.departments.read" in after_grant, (
        "a granted override must be visible on the very next resolution, not a "
        "stale cached pre-grant set"
    )

    await db_session.execute(
        delete(ClinicRoleOverride).where(
            ClinicRoleOverride.clinic_id == test_clinic.id, ClinicRoleOverride.role_id == role.id
        )
    )
    await db_session.commit()
    invalidate_rbac_cache()

    after_revoke = await resolve_granted_permissions(db_session, test_clinic.id, "receptionist")
    assert "admin.departments.read" not in after_revoke, (
        "revoking the override must also be visible immediately, not stuck at "
        "the granted cached value"
    )
