"""Phase 4 Batch 10: organization-level billing report.

Covers the minimal cut's core acceptance criterion from the master
reconciliation report: "must not expose a location the requesting user
has no membership in" — by construction, not by a filter bolted on
after the fact (``OrganizationReportService._member_clinics`` only ever
selects clinics joined through the caller's own ``ClinicMembership``
rows).
"""

from uuid import uuid4

import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth.models import Clinic, ClinicMembership, Organization, User
from app.core.auth.service import create_access_token


async def _make_org(db: AsyncSession, name: str = "Test Org") -> Organization:
    org = Organization(id=uuid4(), name=name)
    db.add(org)
    await db.flush()
    return org


async def _make_clinic(db: AsyncSession, organization_id, name: str, tax_id: str) -> Clinic:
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


async def _membership(db: AsyncSession, user_id, clinic_id, role: str = "admin") -> None:
    db.add(ClinicMembership(id=uuid4(), user_id=user_id, clinic_id=clinic_id, role=role))


async def _headers_for(db: AsyncSession, email: str) -> tuple[dict[str, str], User]:
    user = User(
        id=uuid4(),
        email=email,
        password_hash="not-a-real-hash",
        first_name="Test",
        last_name="User",
    )
    db.add(user)
    await db.flush()
    token = create_access_token(user.id, token_version=user.token_version)
    return {"Authorization": f"Bearer {token}"}, user


@pytest.mark.asyncio
async def test_aggregates_only_clinics_the_caller_is_a_member_of(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    """The core acceptance criterion: a clinic in the same organization
    the caller has NO ClinicMembership in must never appear in the
    aggregate — not merely filtered client-side, unreachable by the
    underlying query."""
    org = await _make_org(db_session)
    headers, user = await _headers_for(db_session, "org-report-member@test.clinic")

    member_clinic = await _make_clinic(db_session, org.id, "Member Clinic", "B11111111")
    other_clinic = await _make_clinic(
        db_session, org.id, "Other Clinic (no membership)", "B22222222"
    )
    await _membership(db_session, user.id, member_clinic.id, role="admin")
    await db_session.commit()

    response = await client.get(
        "/api/v1/reports/organization/billing-summary",
        params={"date_from": "2026-01-01", "date_to": "2026-12-31"},
        headers=headers,
    )
    assert response.status_code == 200, response.text
    data = response.json()["data"]
    clinic_ids = {c["clinic_id"] for c in data["clinics"]}
    assert str(member_clinic.id) in clinic_ids
    assert str(other_clinic.id) not in clinic_ids


@pytest.mark.asyncio
async def test_non_admin_role_is_denied(client: AsyncClient, db_session: AsyncSession) -> None:
    """``reports.organization.read`` is admin-wildcard only — a
    receptionist (no explicit grant) must be denied, not silently
    aggregated for."""
    org = await _make_org(db_session)
    headers, user = await _headers_for(db_session, "org-report-receptionist@test.clinic")
    clinic = await _make_clinic(db_session, org.id, "Receptionist Clinic", "B33333333")
    await _membership(db_session, user.id, clinic.id, role="receptionist")
    await db_session.commit()

    response = await client.get(
        "/api/v1/reports/organization/billing-summary",
        params={"date_from": "2026-01-01", "date_to": "2026-12-31"},
        headers=headers,
    )
    assert response.status_code == 403, response.text


@pytest.mark.asyncio
async def test_clinic_without_an_organization_returns_400(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    """A clinic with ``organization_id IS NULL`` (only reachable via the
    test schema's relaxed nullability, see ``Clinic.organization_id``'s
    own docstring) answers 400, not a crash or an empty-looking 200."""
    headers, user = await _headers_for(db_session, "org-report-no-org@test.clinic")
    clinic = Clinic(
        id=uuid4(),
        name="Orphan Clinic",
        tax_id="B44444444",
        organization_id=None,
        address={"street": "Test St", "city": "Madrid"},
        settings={},
    )
    db_session.add(clinic)
    await db_session.flush()
    await _membership(db_session, user.id, clinic.id, role="admin")
    await db_session.commit()

    response = await client.get(
        "/api/v1/reports/organization/billing-summary",
        params={"date_from": "2026-01-01", "date_to": "2026-12-31"},
        headers=headers,
    )
    assert response.status_code == 400, response.text
