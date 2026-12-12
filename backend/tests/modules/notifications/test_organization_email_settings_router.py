"""Org-scoped email settings endpoint (SUB-J task 5).

GET/PUT /api/v1/notifications/organizations/email-settings — touches
only OrganizationEmailSettings. The structural guarantee behind Review
Focus #1 is that the request/response schema has no quota field at
all, not merely that a permission check blocks writing one.
"""

from __future__ import annotations

from uuid import uuid4

import pytest
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth.models import Organization, OrganizationMembership, Role, User
from app.core.auth.service import create_access_token, hash_password
from app.modules.notifications.models import OrganizationEmailQuota, OrganizationEmailSettings

SETTINGS_URL = "/api/v1/notifications/organizations/email-settings"


async def _org(db: AsyncSession, name: str = "SUB-J Router Test Org") -> Organization:
    org = Organization(id=uuid4(), name=name)
    db.add(org)
    await db.flush()
    return org


async def _user(db: AsyncSession, email: str) -> User:
    user = User(
        id=uuid4(),
        email=email,
        password_hash=hash_password("Str0ngPassw0rd!!"),
        first_name="Org",
        last_name="Admin",
        is_active=True,
    )
    db.add(user)
    await db.flush()
    return user


async def _org_member(db: AsyncSession, user_id, organization_id, role_name: str) -> None:
    role = (
        await db.execute(select(Role).where(Role.name == role_name, Role.scope == "organization"))
    ).scalar_one()
    db.add(
        OrganizationMembership(
            id=uuid4(), user_id=user_id, organization_id=organization_id, role_id=role.id
        )
    )
    await db.flush()


def _headers(user: User) -> dict[str, str]:
    token = create_access_token(user.id, token_version=user.token_version)
    return {"Authorization": f"Bearer {token}"}


@pytest.mark.asyncio
async def test_org_admin_can_read_and_write_own_org_settings(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    org = await _org(db_session)
    user = await _user(db_session, "org-admin-rw@example.com")
    await _org_member(db_session, user.id, org.id, "org_admin")
    await db_session.commit()

    r = await client.put(
        SETTINGS_URL,
        json={"from_name": "Acme Dental", "allow_clinic_smtp_override": False},
        headers=_headers(user),
    )
    assert r.status_code == 200, r.text
    assert r.json()["data"]["from_name"] == "Acme Dental"
    assert r.json()["data"]["allow_clinic_smtp_override"] is False

    r = await client.get(SETTINGS_URL, headers=_headers(user))
    assert r.status_code == 200
    assert r.json()["data"]["from_name"] == "Acme Dental"


@pytest.mark.asyncio
async def test_org_admin_cannot_write_quota_fields_via_org_endpoint(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    org = await _org(db_session)
    user = await _user(db_session, "org-admin-quota-escalation@example.com")
    await _org_member(db_session, user.id, org.id, "org_admin")
    await db_session.commit()

    r = await client.put(
        SETTINGS_URL,
        json={
            "from_name": "Acme Dental",
            "is_unlimited": True,
            "monthly_allowance_override": 999999,
        },
        headers=_headers(user),
    )
    assert r.status_code == 200, r.text
    # The unexpected fields are silently ignored by the Update schema
    # (it has no such field at all) — the real proof is that
    # OrganizationEmailQuota is provably unchanged, not merely that the
    # response doesn't echo them back.
    quota = (
        await db_session.execute(
            select(OrganizationEmailQuota).where(OrganizationEmailQuota.organization_id == org.id)
        )
    ).scalar_one_or_none()
    assert quota is None


@pytest.mark.asyncio
async def test_only_platform_admin_can_write_quota(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    org = await _org(db_session)
    user = await _user(db_session, "org-admin-no-platform-access@example.com")
    await _org_member(db_session, user.id, org.id, "org_admin")
    await db_session.commit()

    r = await client.put(
        f"/api/v1/notifications/platform/email-quota/organizations/{org.id}",
        json={"is_unlimited": True},
        headers=_headers(user),
    )
    assert r.status_code == 403


@pytest.mark.asyncio
async def test_cannot_read_another_organizations_settings(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    org_a = await _org(db_session, "Org A")
    org_b = await _org(db_session, "Org B")
    db_session.add(OrganizationEmailSettings(organization_id=org_a.id, from_name="Org A Identity"))
    db_session.add(OrganizationEmailSettings(organization_id=org_b.id, from_name="Org B Identity"))
    user_a = await _user(db_session, "org-a-admin@example.com")
    await _org_member(db_session, user_a.id, org_a.id, "org_admin")
    await db_session.commit()

    r = await client.get(SETTINGS_URL, headers=_headers(user_a))
    assert r.status_code == 200
    assert r.json()["data"]["from_name"] == "Org A Identity"
