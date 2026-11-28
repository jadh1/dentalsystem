"""Phase 2, Batch 2: Organization/Department foundation.

Covers the new Organization/Department schema layer added above the
existing Clinic/ClinicMembership tenancy: setup()'s auto-created
Organization, Department's optional/clinic-scoped nature, and
ClinicContext.organization_id resolution (including a negative
cross-organization isolation check).
"""

from uuid import uuid4

import pytest
from httpx import AsyncClient
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth.dependencies import get_clinic_context
from app.core.auth.models import Clinic, Department, Organization, User

_SETUP_PAYLOAD = {
    "admin_first_name": "Admin",
    "admin_last_name": "User",
    "admin_email": "admin@example.com",
    "admin_password": "SecurePass123",
    "clinic_name": "My Clinic",
    "clinic_tax_id": "B12345678",
}


@pytest.mark.asyncio
async def test_setup_creates_organization_linked_to_clinic(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    """setup() auto-creates one Organization, named after the clinic, and
    links the new Clinic to it — never a separate setup step."""
    response = await client.post("/api/v1/auth/setup", json=_SETUP_PAYLOAD)
    assert response.status_code == 201

    clinic = (await db_session.execute(Clinic.__table__.select())).first()
    assert clinic is not None
    assert clinic.organization_id is not None

    org = await db_session.get(Organization, clinic.organization_id)
    assert org is not None
    assert org.name == "My Clinic"


@pytest.mark.asyncio
async def test_department_optional_and_clinic_scoped(
    db_session: AsyncSession, test_clinic: Clinic
) -> None:
    """A Department is optional (no ClinicMembership requires one) and its
    uniqueness is scoped per-clinic, not global."""
    other_clinic = Clinic(
        id=uuid4(),
        name="Other Clinic",
        tax_id="B99999999",
        settings={},
    )
    db_session.add(other_clinic)
    await db_session.flush()

    # Same department name under two different clinics: allowed.
    db_session.add(Department(id=uuid4(), clinic_id=test_clinic.id, name="Ortodoncia"))
    db_session.add(Department(id=uuid4(), clinic_id=other_clinic.id, name="Ortodoncia"))
    await db_session.commit()

    # Duplicate name within the SAME clinic: rejected.
    db_session.add(Department(id=uuid4(), clinic_id=test_clinic.id, name="Ortodoncia"))
    with pytest.raises(IntegrityError):
        await db_session.commit()
    await db_session.rollback()


@pytest.mark.asyncio
async def test_clinic_context_resolves_organization_id(
    db_session: AsyncSession, test_clinic: Clinic, auth_headers: dict[str, str], client: AsyncClient
) -> None:
    """ClinicContext carries the clinic's own organization_id.

    test_clinic (like many pre-existing fixtures) doesn't set one — that's
    the deliberate ORM-nullable/migration-NOT-NULL split documented on
    Clinic.organization_id. Set one explicitly here to verify resolution,
    the thing actually under test.
    """
    org = Organization(id=uuid4(), name="Resolved Org")
    db_session.add(org)
    test_clinic.organization_id = org.id
    await db_session.commit()

    me = await client.get("/api/v1/auth/me", headers=auth_headers)
    user_id = me.json()["data"]["user"]["id"]
    user = await db_session.get(User, user_id)
    assert user is not None

    ctx = await get_clinic_context(current_user=user, db=db_session, clinic_id=test_clinic.id)
    assert ctx.organization_id == org.id


@pytest.mark.asyncio
async def test_cross_organization_access_is_denied(
    db_session: AsyncSession, test_clinic: Clinic, auth_headers: dict[str, str], client: AsyncClient
) -> None:
    """A user with no membership in a second organization's clinic cannot
    resolve ClinicContext for it, even though both clinics otherwise exist
    in the same database (no accidental org-wide default access)."""
    other_org = Organization(id=uuid4(), name="Other Org")
    db_session.add(other_org)
    await db_session.flush()

    other_clinic = Clinic(
        id=uuid4(),
        name="Other Org Clinic",
        tax_id="B88888888",
        organization_id=other_org.id,
        settings={},
    )
    db_session.add(other_clinic)
    await db_session.commit()

    me = await client.get("/api/v1/auth/me", headers=auth_headers)
    user_id = me.json()["data"]["user"]["id"]
    user = await db_session.get(User, user_id)
    assert user is not None

    with pytest.raises(Exception) as exc_info:
        await get_clinic_context(current_user=user, db=db_session, clinic_id=other_clinic.id)
    assert getattr(exc_info.value, "status_code", None) == 403
