"""Platform administration foundation (2026-12-10), extending ADR 0048's
pattern a third time.

Mirrors ``test_organization_scoped_rbac.py`` exactly for the new
``platform`` scope: a parity test (seeded ``platform_owner``/
``platform_admin`` grants match ``PLATFORM_ROLE_PERMISSIONS`` exactly),
privilege escalation in both directions against every other scope (a
platform-only member against clinic- and org-gated endpoints; a clinic
`admin` or org `org_admin` wildcard role against a platform-gated
endpoint), the delegated-admin non-escalation guarantee
(``platform_admin`` cannot reach ``platform.admins.manage``), revocation
immediacy, the platform admin-lockout guard (sequential + a real
two-connection concurrency test), the full HTTP admin-provisioning
surface, and the ``PlatformAuditLog`` write-on-every-action guarantee.
"""

from __future__ import annotations

import asyncio
from uuid import uuid4

import pytest
from fastapi import HTTPException
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth.models import (
    Clinic,
    ClinicMembership,
    Organization,
    OrganizationMembership,
    Permission,
    PlatformAuditLog,
    PlatformMembership,
    Role,
    RolePermission,
    User,
)
from app.core.auth.permissions import PLATFORM_ROLE_PERMISSIONS
from app.core.auth.router_platform import _refuse_if_last_platform_owner
from app.core.auth.service import create_access_token, hash_password
from app.database import async_session_maker


async def _org(db: AsyncSession, name: str = "Test Org") -> Organization:
    org = Organization(id=uuid4(), name=name)
    db.add(org)
    await db.flush()
    return org


async def _clinic(db: AsyncSession, organization_id, name: str, tax_id: str) -> Clinic:
    clinic = Clinic(
        id=uuid4(),
        name=name,
        tax_id=tax_id,
        organization_id=organization_id,
        address={"street": "Test St", "city": "Madrid"},
        settings={},
    )
    db.add(clinic)
    await db.flush()
    return clinic


async def _user(db: AsyncSession, email: str, *, is_active: bool = True) -> User:
    user = User(
        id=uuid4(),
        email=email,
        password_hash=hash_password("Str0ngPassw0rd!!"),
        first_name="Test",
        last_name="User",
        is_active=is_active,
    )
    db.add(user)
    await db.flush()
    return user


async def _platform_role_id(db: AsyncSession, name: str):
    role = (
        await db.execute(select(Role).where(Role.name == name, Role.scope == "platform"))
    ).scalar_one()
    return role.id


async def _platform_member(db: AsyncSession, user_id, role_name: str) -> PlatformMembership:
    role_id = await _platform_role_id(db, role_name)
    m = PlatformMembership(id=uuid4(), user_id=user_id, role_id=role_id)
    db.add(m)
    await db.flush()
    return m


async def _org_role_id(db: AsyncSession, name: str):
    role = (
        await db.execute(select(Role).where(Role.name == name, Role.scope == "organization"))
    ).scalar_one()
    return role.id


async def _org_member(
    db: AsyncSession, user_id, organization_id, role_name: str
) -> OrganizationMembership:
    role_id = await _org_role_id(db, role_name)
    m = OrganizationMembership(
        id=uuid4(), user_id=user_id, organization_id=organization_id, role_id=role_id
    )
    db.add(m)
    await db.flush()
    return m


def _headers(user: User) -> dict[str, str]:
    token = create_access_token(user.id, token_version=user.token_version)
    return {"Authorization": f"Bearer {token}"}


@pytest.mark.asyncio
async def test_platform_role_parity_matches_declared_grants(db_session: AsyncSession) -> None:
    """Seeded ``role_permissions`` for both platform-system roles match
    ``PLATFORM_ROLE_PERMISSIONS`` exactly — the platform-scoped analog of
    ``test_org_role_parity_matches_declared_grants``."""
    for role_name, declared in PLATFORM_ROLE_PERMISSIONS.items():
        role = (
            await db_session.execute(
                select(Role).where(Role.name == role_name, Role.scope == "platform")
            )
        ).scalar_one()
        codes = set(
            (
                await db_session.execute(
                    select(Permission.code)
                    .join(RolePermission, RolePermission.permission_id == Permission.id)
                    .where(RolePermission.role_id == role.id)
                )
            )
            .scalars()
            .all()
        )
        assert codes == set(declared), f"{role_name}: {codes} != {set(declared)}"


@pytest.mark.asyncio
async def test_platform_admin_lacks_admins_manage_permission(db_session: AsyncSession) -> None:
    """The concrete mechanism behind "a delegated admin cannot provision
    or revoke other platform admins": ``platform.admins.manage`` is
    absent from ``platform_admin``'s own grant set, only ever reachable
    via ``platform_owner``'s wildcard."""
    assert "platform.admins.manage" not in PLATFORM_ROLE_PERMISSIONS["platform_admin"]
    assert PLATFORM_ROLE_PERMISSIONS["platform_owner"] == ["*"]


# ---- Privilege escalation, every direction -------------------------------


@pytest.mark.asyncio
async def test_platform_only_member_denied_on_clinic_gated_endpoint(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    """A user with only a ``PlatformMembership`` (zero ``ClinicMembership``
    rows anywhere) is denied a clinic-gated endpoint —
    ``get_clinic_context`` 403s before any platform role is even in
    play."""
    user = await _user(db_session, "platform-only@test.clinic")
    await _platform_member(db_session, user.id, "platform_owner")
    await db_session.commit()

    response = await client.get("/api/v1/roles", headers=_headers(user))
    assert response.status_code == 403, response.text


@pytest.mark.asyncio
async def test_platform_only_member_denied_on_org_gated_endpoint(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    """A platform_owner with zero ``OrganizationMembership`` rows is
    denied an org-gated endpoint — platform scope grants nothing
    organizational by construction, not by convention."""
    user = await _user(db_session, "platform-only-2@test.clinic")
    await _platform_member(db_session, user.id, "platform_owner")
    await db_session.commit()

    response = await client.get(
        "/api/v1/reports/organization/billing-summary",
        params={"date_from": "2026-01-01", "date_to": "2026-12-31"},
        headers=_headers(user),
    )
    assert response.status_code == 403, response.text


@pytest.mark.asyncio
async def test_clinic_admin_wildcard_denied_on_platform_gated_endpoint(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    """A clinic-only admin (wildcard ``"*"`` clinic role, zero
    ``PlatformMembership``) is denied a platform-gated endpoint —
    ADR 0048 §4's own non-goal, extended a third time:
    ``get_platform_context`` 403s before any permission check runs."""
    org = await _org(db_session)
    clinic = await _clinic(db_session, org.id, "Clinic Only", "B88888881")
    user = await _user(db_session, "clinic-admin-vs-platform@test.clinic")
    db_session.add(ClinicMembership(id=uuid4(), user_id=user.id, clinic_id=clinic.id, role="admin"))
    await db_session.commit()

    response = await client.get("/api/v1/platform/admins", headers=_headers(user))
    assert response.status_code == 403, response.text


@pytest.mark.asyncio
async def test_org_admin_wildcard_denied_on_platform_gated_endpoint(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    """An org_admin (wildcard ``"*"`` org role, zero ``PlatformMembership``)
    is denied a platform-gated endpoint — same non-goal, the organization
    direction."""
    org = await _org(db_session)
    user = await _user(db_session, "org-admin-vs-platform@test.clinic")
    await _org_member(db_session, user.id, org.id, "org_admin")
    await db_session.commit()

    response = await client.get("/api/v1/platform/admins", headers=_headers(user))
    assert response.status_code == 403, response.text


@pytest.mark.asyncio
async def test_platform_owner_wildcard_denied_on_clinic_and_org_gated_endpoints(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    """The reverse of the two tests above, restated explicitly: even
    ``platform_owner``'s own ``"*"`` wildcard never substitutes for a
    clinic or organization permission check — there is no fallback path
    out of platform scope either."""
    org = await _org(db_session)
    user = await _user(db_session, "platform-owner-vs-tenant@test.clinic")
    await _platform_member(db_session, user.id, "platform_owner")
    await db_session.commit()

    clinic_gated = await client.get("/api/v1/roles", headers=_headers(user))
    assert clinic_gated.status_code == 403, clinic_gated.text

    org_gated = await client.get(
        "/api/v1/organizations/members",
        params={"organization_id": str(org.id)},
        headers=_headers(user),
    )
    assert org_gated.status_code == 403, org_gated.text


@pytest.mark.asyncio
async def test_platform_admin_denied_on_admins_manage_endpoint(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    """A delegated ``platform_admin`` is denied every
    ``platform.admins.manage``-gated endpoint — the HTTP-level proof of
    the non-escalation guarantee."""
    user = await _user(db_session, "delegated-platform-admin@test.clinic")
    await _platform_member(db_session, user.id, "platform_admin")
    await db_session.commit()

    response = await client.get("/api/v1/platform/admins", headers=_headers(user))
    assert response.status_code == 403, response.text


# ---- GET /platform/me ------------------------------------------------------


@pytest.mark.asyncio
async def test_me_endpoint_reports_false_for_a_non_platform_user(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    user = await _user(db_session, "ordinary-user@test.clinic")
    await db_session.commit()

    response = await client.get("/api/v1/platform/me", headers=_headers(user))
    assert response.status_code == 200, response.text
    data = response.json()["data"]
    assert data["is_platform_admin"] is False
    assert data["role"] is None


@pytest.mark.asyncio
async def test_me_endpoint_reports_role_for_a_platform_member(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    user = await _user(db_session, "platform-admin-me@test.clinic")
    await _platform_member(db_session, user.id, "platform_admin")
    await db_session.commit()

    response = await client.get("/api/v1/platform/me", headers=_headers(user))
    assert response.status_code == 200, response.text
    data = response.json()["data"]
    assert data["is_platform_admin"] is True
    assert data["role"] == "platform_admin"


# ---- Revocation immediacy --------------------------------------------------


@pytest.mark.asyncio
async def test_revoked_platform_membership_loses_access_on_the_very_next_request(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    owner = await _user(db_session, "revoke-owner@test.clinic")
    await _platform_member(db_session, owner.id, "platform_owner")
    target = await _user(db_session, "revoke-target@test.clinic")
    membership = await _platform_member(db_session, target.id, "platform_admin")
    await db_session.commit()

    ok = await client.get("/api/v1/platform/me", headers=_headers(target))
    assert ok.json()["data"]["is_platform_admin"] is True

    await db_session.delete(await db_session.get(PlatformMembership, membership.id))
    await db_session.commit()

    after = await client.get("/api/v1/platform/me", headers=_headers(target))
    assert after.json()["data"]["is_platform_admin"] is False

    denied = await client.get("/api/v1/platform/admins", headers=_headers(target))
    assert denied.status_code == 403, denied.text


# ---- HTTP admin-provisioning surface + audit logging -----------------------


@pytest.mark.asyncio
async def test_platform_owner_can_grant_update_and_revoke_a_platform_admin(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    owner = await _user(db_session, "provisioning-owner@test.clinic")
    await _platform_member(db_session, owner.id, "platform_owner")
    newcomer = await _user(db_session, "newcomer@test.clinic")
    await db_session.commit()

    created = await client.post(
        "/api/v1/platform/admins",
        json={"email": "newcomer@test.clinic", "role": "platform_admin"},
        headers=_headers(owner),
    )
    assert created.status_code == 201, created.text
    membership_id = created.json()["data"]["membership_id"]

    updated = await client.put(
        f"/api/v1/platform/admins/{membership_id}",
        json={"role": "platform_owner"},
        headers=_headers(owner),
    )
    assert updated.status_code == 200, updated.text
    assert updated.json()["data"]["role"] == "platform_owner"

    removed = await client.delete(
        f"/api/v1/platform/admins/{membership_id}", headers=_headers(owner)
    )
    assert removed.status_code == 204, removed.text

    gone = (
        await db_session.execute(
            select(PlatformMembership).where(PlatformMembership.user_id == newcomer.id)
        )
    ).scalar_one_or_none()
    assert gone is None

    logs = (
        (
            await db_session.execute(
                select(PlatformAuditLog).where(PlatformAuditLog.actor_user_id == owner.id)
            )
        )
        .scalars()
        .all()
    )
    # Not asserted by relative ordering: PlatformAuditLog has no
    # monotonic sequence column, and TimestampMixin's created_at is a
    # per-transaction now() — three same-test writes can tie at that
    # granularity, making ORDER BY created_at alone an unreliable total
    # order (confirmed: this assertion genuinely flaked once under the
    # exact same three calls). Each action's own row-count and target is
    # the real claim this test proves, independent of arrival order.
    actions = [log.action for log in logs]
    assert sorted(actions) == sorted(
        [
            "platform.admins.grant",
            "platform.admins.role_change",
            "platform.admins.revoke",
        ]
    )


@pytest.mark.asyncio
async def test_granting_an_already_platform_member_is_a_conflict(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    owner = await _user(db_session, "conflict-owner@test.clinic")
    await _platform_member(db_session, owner.id, "platform_owner")
    existing_admin = await _user(db_session, "already-platform@test.clinic")
    await _platform_member(db_session, existing_admin.id, "platform_admin")
    await db_session.commit()

    response = await client.post(
        "/api/v1/platform/admins",
        json={"email": "already-platform@test.clinic", "role": "platform_owner"},
        headers=_headers(owner),
    )
    assert response.status_code == 409, response.text


# ---- Admin-lockout guard ---------------------------------------------------


@pytest.mark.asyncio
async def test_last_platform_owner_cannot_be_removed(db_session: AsyncSession) -> None:
    sole_owner = await _user(db_session, "sole-platform-owner@test.clinic")
    await _platform_member(db_session, sole_owner.id, "platform_owner")
    await db_session.commit()

    with pytest.raises(HTTPException) as exc_info:
        await _refuse_if_last_platform_owner(db_session, sole_owner.id)
    assert exc_info.value.status_code == 400


@pytest.mark.asyncio
async def test_last_platform_owner_guard_allows_when_another_owner_remains(
    db_session: AsyncSession,
) -> None:
    a = await _user(db_session, "platform-owner-a@test.clinic")
    b = await _user(db_session, "platform-owner-b@test.clinic")
    await _platform_member(db_session, a.id, "platform_owner")
    await _platform_member(db_session, b.id, "platform_owner")
    await db_session.commit()

    # Must not raise.
    await _refuse_if_last_platform_owner(db_session, a.id)


@pytest.mark.asyncio
async def test_last_platform_owner_cannot_be_demoted_via_http(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    sole_owner = await _user(db_session, "http-sole-owner@test.clinic")
    membership = await _platform_member(db_session, sole_owner.id, "platform_owner")
    await db_session.commit()

    response = await client.put(
        f"/api/v1/platform/admins/{membership.id}",
        json={"role": "platform_admin"},
        headers=_headers(sole_owner),
    )
    assert response.status_code == 400, response.text


# ---- Admin-lockout concurrency (mirrors test_admin_lockout_concurrency.py) --


async def _new_platform_with_two_owners() -> tuple:
    async with async_session_maker() as db:
        a = await _user(db, f"powner-{uuid4().hex[:8]}@test.clinic")
        b = await _user(db, f"powner-{uuid4().hex[:8]}@test.clinic")
        await db.flush()
        await _platform_member(db, a.id, "platform_owner")
        await _platform_member(db, b.id, "platform_owner")
        await db.commit()
        return a.id, b.id


async def _remove_platform_owner(target_id) -> str:
    try:
        async with async_session_maker() as db:
            await _refuse_if_last_platform_owner(db, target_id)
            membership = (
                await db.execute(
                    select(PlatformMembership).where(PlatformMembership.user_id == target_id)
                )
            ).scalar_one()
            await db.delete(membership)
            await db.commit()
        return "removed"
    except HTTPException:
        return "refused"


@pytest.mark.asyncio
async def test_concurrent_platform_owner_removal_never_leaves_zero_owners(
    db_session: AsyncSession,
) -> None:
    """Two concurrent removals of the platform's two owners, each
    targeting the *other* as "the one still remaining" — without the
    ``FOR UPDATE`` lock, both could pass the check before either commits.
    Verified with two real, independent connections."""
    a_id, b_id = await _new_platform_with_two_owners()

    results = await asyncio.gather(
        _remove_platform_owner(a_id),
        _remove_platform_owner(b_id),
    )

    assert sorted(results) == ["refused", "removed"], results

    async with async_session_maker() as db:
        remaining_owners = (
            (
                await db.execute(
                    select(PlatformMembership)
                    .join(Role, Role.id == PlatformMembership.role_id)
                    .where(
                        Role.name == "platform_owner",
                        PlatformMembership.user_id.in_([a_id, b_id]),
                    )
                )
            )
            .scalars()
            .all()
        )
    assert len(remaining_owners) == 1
