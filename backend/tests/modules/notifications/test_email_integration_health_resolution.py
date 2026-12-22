"""GitHub #108 (DF-107): email integration health must follow the same
organization/global resolution tiers the real send path uses, and must
never report a clinic's own `is_verified` flag as evidence when that
clinic's row isn't actually the one governing delivery.

Before this fix, `email_integration_health` classified "configured"/
"verified" straight off the clinic's own `ClinicSmtpSettings` row,
completely bypassing `email_service.resolve_email_availability` (the one
authoritative resolution `send()`/`supports()` already use). Two
consequences: an organization with its own working SMTP and no clinic
override reported `not_configured` (a real send would go through fine via
the org tier), and a verified-looking clinic row sitting behind an
organization policy that disallows the override
(`allow_clinic_smtp_override=False`) reported "ok"/verified even though a
real send never touches that row at all.
"""

from __future__ import annotations

from uuid import uuid4

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth.models import Clinic, Organization
from app.modules.notifications.integration_health import email_integration_health
from app.modules.notifications.models import ClinicSmtpSettings, OrganizationEmailSettings


async def _org(db: AsyncSession, name: str = "DF-107 Test Org") -> Organization:
    org = Organization(id=uuid4(), name=name)
    db.add(org)
    await db.flush()
    return org


async def _clinic_in_org(db: AsyncSession, organization_id, name: str = "Org Clinic") -> Clinic:
    clinic = Clinic(
        id=uuid4(),
        name=name,
        tax_id=f"ORG-{uuid4().hex[:8]}",
        organization_id=organization_id,
        address={"street": "Test St", "city": "Madrid"},
        settings={},
    )
    db.add(clinic)
    await db.flush()
    return clinic


async def _clinic_smtp(db: AsyncSession, clinic_id, **overrides) -> ClinicSmtpSettings:
    row = ClinicSmtpSettings(clinic_id=clinic_id, **overrides)
    db.add(row)
    await db.flush()
    return row


async def _org_settings(
    db: AsyncSession, organization_id, **overrides
) -> OrganizationEmailSettings:
    row = OrganizationEmailSettings(organization_id=organization_id, **overrides)
    db.add(row)
    await db.flush()
    return row


@pytest.mark.asyncio
async def test_org_smtp_with_no_clinic_override_reports_ok_not_unconfigured(db_session):
    """The ticket's own motivating example: an organization with working
    SMTP and no clinic override must not read as `not_configured`."""
    org = await _org(db_session)
    await _org_settings(db_session, org.id, smtp_host="smtp.org.example.com")
    clinic = await _clinic_in_org(db_session, org.id)
    await db_session.commit()

    status = await email_integration_health(db_session, clinic.id)
    assert status.state == "ok"
    assert status.configured is True
    assert status.verified is None  # no clinic row of its own to be "verified"


@pytest.mark.asyncio
async def test_verified_clinic_override_blocked_by_org_policy_is_not_reported_verified(db_session):
    """The ticket's second example: a verified-looking clinic row must
    not be surfaced as evidence once organization policy routes delivery
    away from it entirely."""
    org = await _org(db_session)
    await _org_settings(db_session, org.id, allow_clinic_smtp_override=False)
    clinic = await _clinic_in_org(db_session, org.id)
    await _clinic_smtp(
        db_session,
        clinic.id,
        provider="smtp",
        host="smtp.clinic.example.com",
        is_active=True,
        is_verified=True,
    )
    await db_session.commit()

    status = await email_integration_health(db_session, clinic.id)
    # Policy routes delivery to the org/global tier, not the clinic's own
    # (unused) row — its is_verified=True must never leak through.
    assert status.verified is None
    assert status.configured is True  # still sendable, just via a different tier
    assert status.state == "ok"


@pytest.mark.asyncio
async def test_verified_clinic_override_allowed_by_org_policy_is_reported_verified(db_session):
    """Control case: the same clinic row, with the org policy NOT
    blocking it, must still surface verified=True — the fix narrows when
    the flag is trusted, it doesn't blank it out unconditionally."""
    org = await _org(db_session)
    await _org_settings(db_session, org.id, allow_clinic_smtp_override=True)
    clinic = await _clinic_in_org(db_session, org.id)
    await _clinic_smtp(
        db_session,
        clinic.id,
        provider="smtp",
        host="smtp.clinic.example.com",
        is_active=True,
        is_verified=True,
    )
    await db_session.commit()

    status = await email_integration_health(db_session, clinic.id)
    assert status.verified is True
    assert status.state == "ok"


@pytest.mark.asyncio
async def test_explicit_clinic_disable_is_not_configured_even_with_working_org_smtp(db_session):
    """An explicit clinic opt-out (provider="disabled") must never be
    masked by a working organization tier underneath it."""
    org = await _org(db_session)
    await _org_settings(db_session, org.id, smtp_host="smtp.org.example.com")
    clinic = await _clinic_in_org(db_session, org.id)
    await _clinic_smtp(db_session, clinic.id, provider="disabled", is_active=True)
    await db_session.commit()

    status = await email_integration_health(db_session, clinic.id)
    assert status.state == "not_configured"
    assert status.configured is False
    assert status.reason_code == "email.disabled"


@pytest.mark.asyncio
async def test_incomplete_clinic_smtp_reports_error_not_ok(db_session):
    """A clinic that selected smtp but never finished configuring it
    (no host) must never read as "ok" — nothing will actually send."""
    clinic = await _clinic_in_org(db_session, None, name="No-Org Clinic")
    await _clinic_smtp(db_session, clinic.id, provider="smtp", is_active=True, is_verified=True)
    await db_session.commit()

    status = await email_integration_health(db_session, clinic.id)
    assert status.state == "error"
    assert status.reason_code == "email.invalid_config"
    assert status.verified is None
