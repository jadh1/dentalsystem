"""Organization regional-settings API (date/time architecture program,
Option 1) — GET/PUT /organizations/regional-settings, and the clinic
metadata endpoint's inheritance-aware fields.

Fixture helpers mirror ``test_organization_scoped_rbac.py`` exactly
(same Organization/Clinic/membership construction), since this is the
same ADR 0048 RBAC surface the new endpoints reuse.
"""

from __future__ import annotations

from uuid import uuid4

from httpx import AsyncClient
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth.models import (
    Clinic,
    ClinicMembership,
    Organization,
    OrganizationMembership,
    Role,
    User,
)
from app.core.auth.service import create_access_token, hash_password
from app.modules.activity_journal.models import ActivityJournalEntry


async def _org(db: AsyncSession, name: str = "Test Org") -> Organization:
    org = Organization(id=uuid4(), name=name)
    db.add(org)
    await db.flush()
    return org


async def _clinic(db: AsyncSession, organization_id, name: str = "Clinic") -> Clinic:
    clinic = Clinic(
        id=uuid4(),
        name=name,
        tax_id=f"B{uuid4().int % 10**8:08d}",
        organization_id=organization_id,
        address={},
        settings={},
    )
    db.add(clinic)
    await db.flush()
    return clinic


async def _user(db: AsyncSession, email: str) -> User:
    user = User(
        id=uuid4(),
        email=email,
        password_hash=hash_password("Str0ngPassw0rd!!"),
        first_name="Test",
        last_name="User",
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


async def test_get_regional_settings_returns_defaults_for_a_fresh_org(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    org = await _org(db_session)
    user = await _user(db_session, "org-admin-1@test.clinic")
    await _org_member(db_session, user.id, org.id, "org_admin")
    await db_session.commit()

    response = await client.get("/api/v1/organizations/regional-settings", headers=_headers(user))
    assert response.status_code == 200, response.text
    data = response.json()["data"]
    assert data["organization_id"] == str(org.id)
    assert data["timezone"] == "Asia/Beirut"
    assert data["date_format"] == "DD/MM/YYYY"
    assert data["time_format"] == "12h"


async def test_get_regional_settings_requires_organization_read_permission(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    """``org_reporting_viewer`` has ``reports.organization.read`` only —
    no side door into regional settings."""
    org = await _org(db_session)
    user = await _user(db_session, "org-viewer-1@test.clinic")
    await _org_member(db_session, user.id, org.id, "org_reporting_viewer")
    await db_session.commit()

    response = await client.get("/api/v1/organizations/regional-settings", headers=_headers(user))
    assert response.status_code == 403, response.text


async def test_regional_settings_tenant_isolation_across_organizations(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    """A member of organization A cannot read or write organization B's
    regional settings, and org A's own settings are never affected by an
    attempt against org B. Mirrors
    ``test_organization_scoped_rbac.py::test_tenant_isolation_across_organizations``,
    direct evidence for this specific endpoint rather than inferred from
    ``get_organization_context`` being reused elsewhere."""
    org_a = await _org(db_session, "Org A")
    org_b = await _org(db_session, "Org B")
    user = await _user(db_session, "org-a-admin-tz@test.clinic")
    await _org_member(db_session, user.id, org_a.id, "org_admin")
    await db_session.commit()
    headers = _headers(user)

    allowed = await client.get(
        "/api/v1/organizations/regional-settings",
        params={"organization_id": str(org_a.id)},
        headers=headers,
    )
    assert allowed.status_code == 200, allowed.text
    assert allowed.json()["data"]["organization_id"] == str(org_a.id)

    denied_get = await client.get(
        "/api/v1/organizations/regional-settings",
        params={"organization_id": str(org_b.id)},
        headers=headers,
    )
    assert denied_get.status_code == 403, denied_get.text

    denied_put = await client.put(
        "/api/v1/organizations/regional-settings",
        params={"organization_id": str(org_b.id)},
        json={"timezone": "America/New_York"},
        headers=headers,
    )
    assert denied_put.status_code == 403, denied_put.text

    # Org B's default timezone is untouched by the denied attempt above.
    unaffected = (
        await db_session.execute(select(Organization).where(Organization.id == org_b.id))
    ).scalar_one()
    assert unaffected.timezone == "Asia/Beirut"


async def test_put_regional_settings_requires_write_not_just_read(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    org = await _org(db_session)
    user = await _user(db_session, "org-viewer-2@test.clinic")
    await _org_member(db_session, user.id, org.id, "org_reporting_viewer")
    await db_session.commit()

    response = await client.put(
        "/api/v1/organizations/regional-settings",
        json={"timezone": "America/New_York"},
        headers=_headers(user),
    )
    assert response.status_code == 403, response.text


async def test_put_regional_settings_updates_and_audits_with_the_real_actor(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    org = await _org(db_session)
    user = await _user(db_session, "org-admin-2@test.clinic")
    await _org_member(db_session, user.id, org.id, "org_admin")
    await db_session.commit()

    response = await client.put(
        "/api/v1/organizations/regional-settings",
        json={"timezone": "America/New_York", "date_format": "MM/DD/YYYY", "time_format": "24h"},
        headers=_headers(user),
    )
    assert response.status_code == 200, response.text
    data = response.json()["data"]
    assert data["timezone"] == "America/New_York"
    assert data["date_format"] == "MM/DD/YYYY"
    assert data["time_format"] == "24h"

    entry = (
        await db_session.execute(
            select(ActivityJournalEntry).where(
                ActivityJournalEntry.event_type == "organization.settings_updated"
            )
        )
    ).scalar_one()
    assert entry.actor_id == user.id
    assert entry.payload["organization_id"] == str(org.id)
    assert entry.payload["changes"]["timezone"] == {"from": "Asia/Beirut", "to": "America/New_York"}


async def test_put_regional_settings_rejects_invalid_timezone(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    org = await _org(db_session)
    user = await _user(db_session, "org-admin-3@test.clinic")
    await _org_member(db_session, user.id, org.id, "org_admin")
    await db_session.commit()

    response = await client.put(
        "/api/v1/organizations/regional-settings",
        json={"timezone": "Not/AZone"},
        headers=_headers(user),
    )
    assert response.status_code == 422, response.text


async def test_put_regional_settings_no_op_when_values_unchanged_publishes_nothing(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    """Setting fields to their current values is not a change — no audit
    noise for a client that PUTs the full form unconditionally."""
    org = await _org(db_session)
    user = await _user(db_session, "org-admin-4@test.clinic")
    await _org_member(db_session, user.id, org.id, "org_admin")
    await db_session.commit()

    response = await client.put(
        "/api/v1/organizations/regional-settings",
        json={"timezone": "Asia/Beirut", "date_format": "DD/MM/YYYY", "time_format": "12h"},
        headers=_headers(user),
    )
    assert response.status_code == 200, response.text

    count = (
        (
            await db_session.execute(
                select(ActivityJournalEntry).where(
                    ActivityJournalEntry.event_type == "organization.settings_updated"
                )
            )
        )
        .scalars()
        .all()
    )
    assert count == []


async def test_clinic_metadata_shows_inherited_timezone_from_organization(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    org = await _org(db_session)
    await db_session.execute(
        update(Organization).where(Organization.id == org.id).values(timezone="America/Los_Angeles")
    )
    clinic = await _clinic(db_session, org.id)
    user = await _user(db_session, "clinic-admin-1@test.clinic")
    db_session.add(ClinicMembership(id=uuid4(), user_id=user.id, clinic_id=clinic.id, role="admin"))
    await db_session.commit()

    response = await client.get("/api/v1/auth/clinics", headers=_headers(user))
    assert response.status_code == 200, response.text
    data = response.json()["data"][0]
    assert data["timezone"] == "America/Los_Angeles"
    assert data["timezone_override"] is None
    assert data["timezone_inherited"] is True


async def test_clinic_metadata_update_sets_and_clears_an_override(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    org = await _org(db_session)
    clinic = await _clinic(db_session, org.id)
    user = await _user(db_session, "clinic-admin-2@test.clinic")
    db_session.add(ClinicMembership(id=uuid4(), user_id=user.id, clinic_id=clinic.id, role="admin"))
    await db_session.commit()
    headers = _headers(user)

    # Set an explicit override.
    response = await client.put(
        "/api/v1/auth/clinics", json={"timezone": "Europe/Madrid"}, headers=headers
    )
    assert response.status_code == 200, response.text
    data = response.json()["data"]
    assert data["timezone"] == "Europe/Madrid"
    assert data["timezone_override"] == "Europe/Madrid"
    assert data["timezone_inherited"] is False

    # Clear it back to inheriting (empty string).
    response = await client.put("/api/v1/auth/clinics", json={"timezone": ""}, headers=headers)
    assert response.status_code == 200, response.text
    data = response.json()["data"]
    assert data["timezone_override"] is None
    assert data["timezone_inherited"] is True
    assert data["timezone"] == "Asia/Beirut"  # the org's own default
