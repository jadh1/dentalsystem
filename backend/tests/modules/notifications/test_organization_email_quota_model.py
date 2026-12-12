"""OrganizationEmailQuota model (SUB-J task 1).

Platform-controlled entitlement — allowance, bonus, unlimited flag, usage
counters. Lives on its own table, never writable through the org-scoped
settings schema (Review Focus #1).
"""

from uuid import uuid4

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth.models import Organization
from app.modules.notifications.models import OrganizationEmailQuota


async def _org(db: AsyncSession, name: str = "SUB-J Quota Test Org") -> Organization:
    org = Organization(id=uuid4(), name=name)
    db.add(org)
    await db.flush()
    return org


@pytest.mark.asyncio
async def test_no_row_for_organization_is_the_default_state_quota(db_session):
    org = await _org(db_session)

    from sqlalchemy import select

    result = (
        await db_session.execute(
            select(OrganizationEmailQuota).where(OrganizationEmailQuota.organization_id == org.id)
        )
    ).scalar_one_or_none()
    assert result is None


@pytest.mark.asyncio
async def test_quota_row_defaults(db_session):
    import datetime

    org = await _org(db_session)
    row = OrganizationEmailQuota(
        organization_id=org.id,
        period_start=datetime.date.today().replace(day=1),
    )
    db_session.add(row)
    await db_session.flush()
    await db_session.refresh(row)

    assert row.is_unlimited is False
    assert row.monthly_allowance_override is None
    assert row.bonus_allowance_this_period == 0
    assert row.custom_domains_enabled is False
    assert row.max_domains == 1
    assert row.emails_sent_this_period == 0
