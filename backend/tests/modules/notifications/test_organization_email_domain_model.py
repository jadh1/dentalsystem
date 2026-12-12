"""OrganizationEmailDomain model (SUB-K task 1).

Globally unique on ``hostname`` (not scoped to ``organization_id``) —
the mandatory correction: a second organization cannot even create a
local row for a hostname another organization already holds, regardless
of that first row's verification status.
"""

from uuid import uuid4

import pytest
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth.models import Organization
from app.modules.notifications.models import OrganizationEmailDomain


async def _org(db: AsyncSession, name: str = "SUB-K Domain Test Org") -> Organization:
    org = Organization(id=uuid4(), name=name)
    db.add(org)
    await db.flush()
    return org


@pytest.mark.asyncio
async def test_hostname_is_globally_unique_across_organizations(db_session):
    organization = await _org(db_session, "Org A")
    other_organization = await _org(db_session, "Org B")

    first = OrganizationEmailDomain(
        organization_id=organization.id,
        hostname="clinic.example.com",
        region="us-east-1",
        status="not_started",
        dns_records={},
    )
    db_session.add(first)
    await db_session.commit()

    dup = OrganizationEmailDomain(
        organization_id=other_organization.id,
        hostname="clinic.example.com",
        region="us-east-1",
        status="not_started",
        dns_records={},
    )
    db_session.add(dup)
    with pytest.raises(IntegrityError):
        await db_session.commit()


@pytest.mark.asyncio
async def test_same_organization_can_have_multiple_domains(db_session):
    organization = await _org(db_session)

    db_session.add(
        OrganizationEmailDomain(
            organization_id=organization.id,
            hostname="first.example.com",
            region="us-east-1",
            status="not_started",
            dns_records={},
        )
    )
    db_session.add(
        OrganizationEmailDomain(
            organization_id=organization.id,
            hostname="second.example.com",
            region="us-east-1",
            status="not_started",
            dns_records={},
        )
    )
    await db_session.commit()


@pytest.mark.asyncio
async def test_defaults(db_session):
    organization = await _org(db_session)
    row = OrganizationEmailDomain(
        organization_id=organization.id,
        hostname="defaults.example.com",
        region="us-east-1",
        status="not_started",
        dns_records={},
    )
    db_session.add(row)
    await db_session.flush()
    await db_session.refresh(row)

    assert row.resend_domain_id is None
    assert row.last_checked_at is None
