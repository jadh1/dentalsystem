"""Phase 4 Batch 10, Model B (ADR 0048): organization-scoped RBAC.

Covers the ADR's own "How to verify" list: a parity test (seeded
``org_admin``/``org_reporting_viewer`` grants match
``ORG_ROLE_PERMISSIONS`` exactly), tenant isolation across organizations,
privilege escalation in both directions (an org-only member against a
clinic-gated endpoint, and a clinic-only admin against an org-gated
endpoint — even with a wildcard clinic role), revocation immediacy, and
the organization admin-lockout guard (sequential + a real two-connection
concurrency test, mirroring ``test_admin_lockout_concurrency.py``).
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
    Role,
    RolePermission,
    User,
)
from app.core.auth.permissions import ORG_ROLE_PERMISSIONS
from app.core.auth.router_organizations import _refuse_if_last_org_admin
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


async def _org_role_id(db: AsyncSession, name: str) -> object:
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
async def test_org_role_parity_matches_declared_grants(db_session: AsyncSession) -> None:
    """Seeded ``role_permissions`` for both organization-system roles match
    ``ORG_ROLE_PERMISSIONS`` exactly — the org-scoped analog of
    ``test_rbac_database_parity.py``."""
    for role_name, declared in ORG_ROLE_PERMISSIONS.items():
        role = (
            await db_session.execute(
                select(Role).where(Role.name == role_name, Role.scope == "organization")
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
async def test_tenant_isolation_across_organizations(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    """A member of organization A cannot reach organization B at all —
    mirrors ``test_cross_organization_access_is_denied`` (Batch 2),
    extended to the new org-scoped resolver.

    Exercised through ``get_organization_context`` (the real
    authorization boundary), not by calling ``has_permission_for_org``
    directly with an unverified ``organization_id``: like the clinic
    resolver it mirrors, the organization-system role lookup falls back
    to the shared, organization_id-NULL template by design (the same
    shape ``_load_role``'s clinic fallback already has) — that's a
    *role-definition* lookup, not itself the isolation boundary. The
    boundary is ``get_organization_context``'s membership-existence
    check for the *specific* ``organization_id`` requested, which is
    what this test actually exercises."""
    org_a = await _org(db_session, "Org A")
    org_b = await _org(db_session, "Org B")
    user = await _user(db_session, "org-a-admin@test.clinic")
    await _org_member(db_session, user.id, org_a.id, "org_admin")
    await db_session.commit()

    allowed = await client.get(
        "/api/v1/organizations/members",
        params={"organization_id": str(org_a.id)},
        headers=_headers(user),
    )
    assert allowed.status_code == 200, allowed.text

    denied = await client.get(
        "/api/v1/organizations/members",
        params={"organization_id": str(org_b.id)},
        headers=_headers(user),
    )
    assert denied.status_code == 403, denied.text


@pytest.mark.asyncio
async def test_org_only_member_denied_on_clinic_gated_endpoint(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    """Privilege escalation, direction 1: a user with only an
    ``OrganizationMembership`` (zero ``ClinicMembership`` rows anywhere)
    must be denied a clinic-gated endpoint — ``get_clinic_context`` 403s
    before any clinic role is even in play."""
    org = await _org(db_session)
    user = await _user(db_session, "org-only@test.clinic")
    await _org_member(db_session, user.id, org.id, "org_admin")
    await db_session.commit()

    response = await client.get("/api/v1/roles", headers=_headers(user))
    assert response.status_code == 403, response.text


@pytest.mark.asyncio
async def test_clinic_admin_denied_on_org_gated_endpoint(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    """Privilege escalation, direction 2: a clinic-only admin (zero
    ``OrganizationMembership`` rows) is denied an org-gated endpoint even
    though their clinic role is wildcard admin — ``get_organization_context``
    403s before any permission check runs, exactly ADR 0048 §4's explicit
    non-goal."""
    org = await _org(db_session)
    clinic = await _clinic(db_session, org.id, "Clinic Only", "B55555555")
    user = await _user(db_session, "clinic-only-admin@test.clinic")
    db_session.add(ClinicMembership(id=uuid4(), user_id=user.id, clinic_id=clinic.id, role="admin"))
    await db_session.commit()

    response = await client.get(
        "/api/v1/reports/organization/billing-summary",
        params={"date_from": "2026-01-01", "date_to": "2026-12-31"},
        headers=_headers(user),
    )
    assert response.status_code == 403, response.text


@pytest.mark.asyncio
async def test_org_only_member_reaches_billing_summary_for_every_clinic(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    """The concrete capability ADR 0048 exists to unlock: an org_admin
    with zero ``ClinicMembership`` rows anywhere still sees every clinic
    in the organization in the billing summary."""
    org = await _org(db_session)
    clinic_a = await _clinic(db_session, org.id, "Clinic A", "B66666666")
    clinic_b = await _clinic(db_session, org.id, "Clinic B", "B77777777")
    user = await _user(db_session, "org-only-admin@test.clinic")
    await _org_member(db_session, user.id, org.id, "org_admin")
    await db_session.commit()

    response = await client.get(
        "/api/v1/reports/organization/billing-summary",
        params={"date_from": "2026-01-01", "date_to": "2026-12-31"},
        headers=_headers(user),
    )
    assert response.status_code == 200, response.text
    clinic_ids = {c["clinic_id"] for c in response.json()["data"]["clinics"]}
    assert str(clinic_a.id) in clinic_ids
    assert str(clinic_b.id) in clinic_ids


@pytest.mark.asyncio
async def test_org_reporting_viewer_cannot_manage_members(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    """``org_reporting_viewer`` holds only ``reports.organization.read``
    — denied on the member-management endpoints, which require
    ``admin.organizations.*``."""
    org = await _org(db_session)
    user = await _user(db_session, "org-viewer@test.clinic")
    await _org_member(db_session, user.id, org.id, "org_reporting_viewer")
    await db_session.commit()

    response = await client.get(
        "/api/v1/organizations/members",
        params={"organization_id": str(org.id)},
        headers=_headers(user),
    )
    assert response.status_code == 403, response.text


@pytest.mark.asyncio
async def test_revoked_org_membership_loses_access_on_the_very_next_request(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    org = await _org(db_session)
    user = await _user(db_session, "revoke-me@test.clinic")
    membership = await _org_member(db_session, user.id, org.id, "org_reporting_viewer")
    await db_session.commit()

    ok = await client.get(
        "/api/v1/reports/organization/billing-summary",
        params={"date_from": "2026-01-01", "date_to": "2026-12-31"},
        headers=_headers(user),
    )
    assert ok.status_code == 200, ok.text

    await db_session.delete(await db_session.get(OrganizationMembership, membership.id))
    await db_session.commit()

    denied = await client.get(
        "/api/v1/reports/organization/billing-summary",
        params={"date_from": "2026-01-01", "date_to": "2026-12-31"},
        headers=_headers(user),
    )
    assert denied.status_code == 403, denied.text


@pytest.mark.asyncio
async def test_last_org_admin_cannot_be_removed(db_session: AsyncSession) -> None:
    org = await _org(db_session)
    sole_admin = await _user(db_session, "sole-org-admin@test.clinic")
    await _org_member(db_session, sole_admin.id, org.id, "org_admin")
    await db_session.commit()

    with pytest.raises(HTTPException) as exc_info:
        await _refuse_if_last_org_admin(db_session, org.id, sole_admin.id)
    assert exc_info.value.status_code == 400


@pytest.mark.asyncio
async def test_last_org_admin_guard_allows_when_another_admin_remains(
    db_session: AsyncSession,
) -> None:
    org = await _org(db_session)
    a = await _user(db_session, "org-admin-a@test.clinic")
    b = await _user(db_session, "org-admin-b@test.clinic")
    await _org_member(db_session, a.id, org.id, "org_admin")
    await _org_member(db_session, b.id, org.id, "org_admin")
    await db_session.commit()

    # Must not raise.
    await _refuse_if_last_org_admin(db_session, org.id, a.id)


# ---- Admin-lockout concurrency (mirrors test_admin_lockout_concurrency.py) --


async def _new_org_with_two_admins(*, name: str) -> tuple:
    async with async_session_maker() as db:
        org = await _org(db, name)
        a = await _user(db, f"orga-{uuid4().hex[:8]}@test.clinic")
        b = await _user(db, f"orgb-{uuid4().hex[:8]}@test.clinic")
        await db.flush()
        await _org_member(db, a.id, org.id, "org_admin")
        await _org_member(db, b.id, org.id, "org_admin")
        await db.commit()
        return org.id, a.id, b.id


async def _remove_org_admin(organization_id, target_id) -> str:
    try:
        async with async_session_maker() as db:
            await _refuse_if_last_org_admin(db, organization_id, target_id)
            membership = (
                await db.execute(
                    select(OrganizationMembership).where(
                        OrganizationMembership.organization_id == organization_id,
                        OrganizationMembership.user_id == target_id,
                    )
                )
            ).scalar_one()
            await db.delete(membership)
            await db.commit()
        return "removed"
    except HTTPException:
        return "refused"


@pytest.mark.asyncio
async def test_concurrent_org_admin_removal_never_leaves_zero_admins(
    db_session: AsyncSession,
) -> None:
    """Two concurrent removals of the organization's two admins, each
    targeting the *other* as "the one still remaining" — without the
    ``FOR UPDATE`` lock, both could pass the check before either commits.
    Verified with two real, independent connections."""
    org_id, a_id, b_id = await _new_org_with_two_admins(name=f"Concurrent Org {uuid4().hex[:6]}")

    results = await asyncio.gather(
        _remove_org_admin(org_id, a_id),
        _remove_org_admin(org_id, b_id),
    )

    assert sorted(results) == ["refused", "removed"], results

    async with async_session_maker() as db:
        remaining = (
            (
                await db.execute(
                    select(OrganizationMembership).where(
                        OrganizationMembership.organization_id == org_id
                    )
                )
            )
            .scalars()
            .all()
        )
    assert len(remaining) == 1
