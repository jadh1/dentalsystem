"""Platform-wide domain cap via the existing PlatformSetting table
(SUB-K task 6).

Reuses ``PlatformSetting(key, value, updated_by_user_id)`` directly —
no new table. Key ``"email.max_total_domains"``, read fresh on every
check (no caching, matching this table's own documented convention),
editable only by a platform-scoped permission.
"""

from __future__ import annotations

from uuid import uuid4

import pytest
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth.models import OrganizationMembership, PlatformMembership, Role, User
from app.core.auth.service import create_access_token, hash_password
from app.modules.notifications.domain_reconciliation import (
    DEFAULT_PLATFORM_MAX_TOTAL_DOMAINS,
    get_platform_max_total_domains,
)

CAP_URL = "/api/v1/notifications/platform/email-domain-cap"


async def _user(db: AsyncSession, email: str) -> User:
    user = User(
        id=uuid4(),
        email=email,
        password_hash=hash_password("Str0ngPassw0rd!!"),
        first_name="Test",
        last_name="User",
        is_active=True,
    )
    db.add(user)
    await db.flush()
    return user


async def _platform_admin(db: AsyncSession, email: str) -> User:
    user = await _user(db, email)
    role = (
        await db.execute(
            select(Role).where(Role.name == "platform_admin", Role.scope == "platform")
        )
    ).scalar_one()
    db.add(PlatformMembership(id=uuid4(), user_id=user.id, role_id=role.id))
    await db.flush()
    return user


async def _org_admin(db: AsyncSession, email: str) -> User:
    from app.core.auth.models import Organization

    org = Organization(id=uuid4(), name="Domain Cap Test Org")
    db.add(org)
    await db.flush()
    user = await _user(db, email)
    role = (
        await db.execute(select(Role).where(Role.name == "org_admin", Role.scope == "organization"))
    ).scalar_one()
    db.add(
        OrganizationMembership(id=uuid4(), user_id=user.id, organization_id=org.id, role_id=role.id)
    )
    await db.flush()
    return user


def _headers(user: User) -> dict[str, str]:
    token = create_access_token(user.id, token_version=user.token_version)
    return {"Authorization": f"Bearer {token}"}


@pytest.mark.asyncio
async def test_platform_admin_can_set_max_total_domains(
    client: AsyncClient, db_session: AsyncSession
):
    admin = await _platform_admin(db_session, "platform-admin-domain-cap@example.com")
    await db_session.commit()

    r = await client.put(CAP_URL, json={"limit": 250}, headers=_headers(admin))
    assert r.status_code == 200, r.text
    assert r.json()["data"]["limit"] == 250

    r = await client.get(CAP_URL, headers=_headers(admin))
    assert r.status_code == 200
    assert r.json()["data"]["limit"] == 250


@pytest.mark.asyncio
async def test_org_admin_cannot_set_max_total_domains(
    client: AsyncClient, db_session: AsyncSession
):
    admin = await _org_admin(db_session, "org-admin-domain-cap@example.com")
    await db_session.commit()

    r = await client.put(CAP_URL, json={"limit": 250}, headers=_headers(admin))
    assert r.status_code == 403


@pytest.mark.asyncio
async def test_unset_key_defaults_to_a_documented_safe_default(db_session: AsyncSession):
    limit = await get_platform_max_total_domains(db_session)
    assert limit == DEFAULT_PLATFORM_MAX_TOTAL_DOMAINS
    assert limit > 0
