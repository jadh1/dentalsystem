"""Clinic-side "why isn't my SMTP being used" explanation (SUB-J task 8).

``GET /smtp-settings`` gains ``override_disabled_by_organization`` and,
when ``True``, a fixed ``override_disabled_reason`` string — populated
by checking the clinic's organization's own
``OrganizationEmailSettings.allow_clinic_smtp_override`` even when the
clinic's own row is otherwise valid and would normally resolve to
``AVAILABLE``. Without this, a clinic admin sees a form that looks
fully functional whose values the organization has silently stopped
using.
"""

from __future__ import annotations

from uuid import uuid4

import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth.models import Clinic, Organization
from app.modules.notifications.models import ClinicSmtpSettings, OrganizationEmailSettings

SMTP_URL = "/api/v1/notifications/smtp-settings"


async def _org(db: AsyncSession, name: str = "SUB-J Explanation Test Org") -> Organization:
    org = Organization(id=uuid4(), name=name)
    db.add(org)
    await db.flush()
    return org


@pytest.mark.asyncio
async def test_get_smtp_settings_flags_override_disabled_when_org_policy_blocks_it(
    client: AsyncClient, db_session: AsyncSession, auth_headers: dict[str, str], test_clinic: Clinic
) -> None:
    org = await _org(db_session)
    test_clinic.organization_id = org.id
    db_session.add(
        ClinicSmtpSettings(
            clinic_id=test_clinic.id, provider="smtp", host="clinic-smtp.example.com"
        )
    )
    db_session.add(
        OrganizationEmailSettings(organization_id=org.id, allow_clinic_smtp_override=False)
    )
    await db_session.commit()

    r = await client.get(SMTP_URL, headers=auth_headers)
    assert r.status_code == 200, r.text
    data = r.json()["data"]
    assert data["override_disabled_by_organization"] is True
    assert data["override_disabled_reason"]


@pytest.mark.asyncio
async def test_get_smtp_settings_does_not_flag_when_no_org_policy_exists(
    client: AsyncClient, db_session: AsyncSession, auth_headers: dict[str, str], test_clinic: Clinic
) -> None:
    org = await _org(db_session)
    test_clinic.organization_id = org.id
    db_session.add(
        ClinicSmtpSettings(
            clinic_id=test_clinic.id, provider="smtp", host="clinic-smtp.example.com"
        )
    )
    await db_session.commit()

    r = await client.get(SMTP_URL, headers=auth_headers)
    assert r.status_code == 200, r.text
    data = r.json()["data"]
    assert data["override_disabled_by_organization"] is False
    assert data["override_disabled_reason"] is None
