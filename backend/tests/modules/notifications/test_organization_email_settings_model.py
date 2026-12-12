"""OrganizationEmailSettings model (SUB-J task 1).

Org-editable identity/SMTP-override policy. Structurally carries no
quota/allowance field — that guarantee is Review Focus #1's fix, enforced
independently of any permission check.
"""

from uuid import uuid4

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth.models import Organization
from app.modules.notifications.models import OrganizationEmailSettings


async def _org(db: AsyncSession, name: str = "SUB-J Settings Test Org") -> Organization:
    org = Organization(id=uuid4(), name=name)
    db.add(org)
    await db.flush()
    return org


@pytest.mark.asyncio
async def test_no_row_for_organization_is_the_default_state_settings(db_session):
    org = await _org(db_session)

    from sqlalchemy import select

    result = (
        await db_session.execute(
            select(OrganizationEmailSettings).where(
                OrganizationEmailSettings.organization_id == org.id
            )
        )
    ).scalar_one_or_none()
    assert result is None


@pytest.mark.asyncio
async def test_allow_clinic_smtp_override_defaults_true(db_session):
    org = await _org(db_session)
    row = OrganizationEmailSettings(organization_id=org.id)
    db_session.add(row)
    await db_session.flush()
    await db_session.refresh(row)

    assert row.allow_clinic_smtp_override is True


def test_organization_email_settings_schema_has_no_quota_or_allowance_field():
    forbidden = {
        "is_unlimited",
        "monthly_allowance_override",
        "bonus_allowance_this_period",
        "emails_sent_this_period",
        "custom_domains_enabled",
        "max_domains",
    }
    columns = set(OrganizationEmailSettings.__table__.columns.keys())
    assert not (columns & forbidden), (
        f"OrganizationEmailSettings must never carry a platform-controlled "
        f"quota/entitlement field; found: {columns & forbidden}"
    )
