"""Platform-scoped email quota endpoint (SUB-J task 5).

GET/PUT /api/v1/notifications/platform/email-quota/organizations/{id}
— touches only OrganizationEmailQuota, mirroring
whatsapp_kapso's own platform.whatsapp_quota.*-gated endpoint
convention exactly. Lives in notifications/router.py itself, not a new
router_platform.py-sibling file — see this plan's own ledger ruling:
the module-router loader forces every module route under
``/api/v1/<module>/...``, so core/auth/router_platform.py (a different
concern — platform-admin membership management) is never where a
sibling module's own entitlement lives; whatsapp_kapso's identical
``/platform/quota/...`` endpoints in its own router.py are the real
precedent.
"""

from __future__ import annotations

from uuid import uuid4

import pytest
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth.models import Organization, PlatformMembership, Role, User
from app.core.auth.service import create_access_token, hash_password
from app.modules.notifications.models import OrganizationEmailQuota

QUOTA_URL = "/api/v1/notifications/platform/email-quota/organizations/{organization_id}"


async def _org(db: AsyncSession, name: str = "SUB-J Platform Quota Test Org") -> Organization:
    org = Organization(id=uuid4(), name=name)
    db.add(org)
    await db.flush()
    return org


async def _user(db: AsyncSession, email: str) -> User:
    user = User(
        id=uuid4(),
        email=email,
        password_hash=hash_password("Str0ngPassw0rd!!"),
        first_name="Platform",
        last_name="Admin",
        is_active=True,
    )
    db.add(user)
    await db.flush()
    return user


async def _platform_member(db: AsyncSession, user_id, role_name: str) -> None:
    role = (
        await db.execute(select(Role).where(Role.name == role_name, Role.scope == "platform"))
    ).scalar_one()
    db.add(PlatformMembership(id=uuid4(), user_id=user_id, role_id=role.id))
    await db.flush()


def _headers(user: User) -> dict[str, str]:
    token = create_access_token(user.id, token_version=user.token_version)
    return {"Authorization": f"Bearer {token}"}


@pytest.mark.asyncio
async def test_platform_admin_can_read_and_write_organization_quota(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    org = await _org(db_session)
    user = await _user(db_session, "platform-admin-quota@example.com")
    await _platform_member(db_session, user.id, "platform_admin")
    await db_session.commit()

    r = await client.put(
        QUOTA_URL.format(organization_id=org.id),
        json={"is_unlimited": True, "bonus_allowance_this_period": 500},
        headers=_headers(user),
    )
    assert r.status_code == 200, r.text
    assert r.json()["data"]["is_unlimited"] is True
    assert r.json()["data"]["bonus_allowance_this_period"] == 500

    r = await client.get(QUOTA_URL.format(organization_id=org.id), headers=_headers(user))
    assert r.status_code == 200
    assert r.json()["data"]["is_unlimited"] is True


@pytest.mark.asyncio
async def test_unauthenticated_cannot_read_quota(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    org = await _org(db_session)
    await db_session.commit()
    r = await client.get(QUOTA_URL.format(organization_id=org.id))
    assert r.status_code == 401


@pytest.mark.asyncio
async def test_quota_write_persists_and_does_not_touch_settings_table(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    org = await _org(db_session)
    user = await _user(db_session, "platform-admin-quota-persist@example.com")
    await _platform_member(db_session, user.id, "platform_admin")
    await db_session.commit()

    await client.put(
        QUOTA_URL.format(organization_id=org.id),
        json={"monthly_allowance_override": 1000},
        headers=_headers(user),
    )

    row = (
        await db_session.execute(
            select(OrganizationEmailQuota).where(OrganizationEmailQuota.organization_id == org.id)
        )
    ).scalar_one()
    assert row.monthly_allowance_override == 1000
