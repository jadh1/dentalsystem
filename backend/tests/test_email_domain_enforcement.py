"""Positive, continuously-fresh sender authorization (SUB-K task 7).

When an organization's ``from_email`` domain matches one of its own
registered ``OrganizationEmailDomain`` rows, ``send()`` requires BOTH
``status == "verified"`` AND a recent enough ``last_checked_at``
before using that identity. A ``verified`` status with no recent
reconfirmation is treated the same as unverified at send time — the
absence of fresh, positive proof is itself sufficient reason to deny,
never a reason to assume "probably still fine."
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth.models import Clinic, Organization
from app.core.email.providers.base import EmailMessage
from app.core.email.service import email_service
from app.modules.notifications.models import OrganizationEmailDomain, OrganizationEmailSettings


async def _org_and_clinic(db: AsyncSession, name: str = "SUB-K Enforcement Test Org"):
    org = Organization(id=uuid4(), name=name)
    db.add(org)
    await db.flush()
    clinic = Clinic(
        id=uuid4(),
        name="Enforcement Test Clinic",
        tax_id=f"ENF-{uuid4().hex[:8]}",
        organization_id=org.id,
        address={"street": "Test St", "city": "Madrid"},
        settings={},
    )
    db.add(clinic)
    await db.flush()
    return org, clinic


@pytest.mark.asyncio
async def test_send_uses_verified_and_fresh_org_domain_identity(db_session, monkeypatch):
    from app.config import settings as app_settings

    monkeypatch.setattr(app_settings, "RESEND_SENDING_DOMAIN", "dentisflow.test")

    org, clinic = await _org_and_clinic(db_session)
    db_session.add(
        OrganizationEmailDomain(
            organization_id=org.id,
            resend_domain_id="domain_verified_fresh",
            hostname="custom-domain.example.com",
            region="us-east-1",
            status="verified",
            dns_records={},
            last_checked_at=datetime.now(UTC) - timedelta(hours=1),
            last_verified_at=datetime.now(UTC) - timedelta(hours=1),
        )
    )
    db_session.add(
        OrganizationEmailSettings(
            organization_id=org.id,
            from_name="Acme Dental",
            from_email="billing@custom-domain.example.com",
        )
    )
    await db_session.commit()

    message = EmailMessage(to_email="patient@example.com", subject="x", body_html="<p>x</p>")
    await email_service.send(message, db=db_session, clinic_id=clinic.id)

    assert message.from_email == "billing@custom-domain.example.com"
    assert message.from_name == "Acme Dental"


@pytest.mark.asyncio
async def test_send_falls_back_when_domain_unverified(db_session, caplog):
    org, clinic = await _org_and_clinic(db_session)
    db_session.add(
        OrganizationEmailDomain(
            organization_id=org.id,
            resend_domain_id="domain_pending",
            hostname="pending-domain.example.com",
            region="us-east-1",
            status="pending",
            dns_records={},
            last_checked_at=datetime.now(UTC),
        )
    )
    db_session.add(
        OrganizationEmailSettings(
            organization_id=org.id,
            from_name="Acme Dental",
            from_email="billing@pending-domain.example.com",
        )
    )
    await db_session.commit()

    message = EmailMessage(to_email="patient@example.com", subject="x", body_html="<p>x</p>")
    await email_service.send(message, db=db_session, clinic_id=clinic.id)

    assert message.from_email != "billing@pending-domain.example.com"


@pytest.mark.asyncio
async def test_send_falls_back_when_verified_but_stale(db_session, caplog):
    org, clinic = await _org_and_clinic(db_session)
    db_session.add(
        OrganizationEmailDomain(
            organization_id=org.id,
            resend_domain_id="domain_stale",
            hostname="stale-domain.example.com",
            region="us-east-1",
            status="verified",
            dns_records={},
            last_checked_at=datetime.now(UTC) - timedelta(hours=49),
            last_verified_at=datetime.now(UTC) - timedelta(hours=49),
        )
    )
    db_session.add(
        OrganizationEmailSettings(
            organization_id=org.id,
            from_name="Acme Dental",
            from_email="billing@stale-domain.example.com",
        )
    )
    await db_session.commit()

    import logging

    with caplog.at_level(logging.WARNING):
        message = EmailMessage(to_email="patient@example.com", subject="x", body_html="<p>x</p>")
        await email_service.send(message, db=db_session, clinic_id=clinic.id)

    assert message.from_email != "billing@stale-domain.example.com"
    assert any("stale" in record.getMessage().lower() for record in caplog.records)


@pytest.mark.asyncio
async def test_send_falls_back_when_domain_was_deleted_at_resend_but_still_referenced(db_session):
    org, clinic = await _org_and_clinic(db_session)
    # Simulates a domain removed (Task 3/5's delete flow drops the row
    # entirely) while OrganizationEmailSettings.from_email still names
    # it — no OrganizationEmailDomain row exists at all for this host.
    db_session.add(
        OrganizationEmailSettings(
            organization_id=org.id,
            from_name="Acme Dental",
            from_email="billing@gone-domain.example.com",
        )
    )
    await db_session.commit()

    message = EmailMessage(to_email="patient@example.com", subject="x", body_html="<p>x</p>")
    await email_service.send(message, db=db_session, clinic_id=clinic.id)

    assert message.from_email != "billing@gone-domain.example.com"


@pytest.mark.asyncio
async def test_send_falls_back_when_recently_contacted_but_not_recently_verified(
    db_session, caplog
):
    """GitHub #101 (DF-100): a fresh last_checked_at (mere contact --
    e.g. a status-free provider response or an unrelated metadata-only
    webhook event) must never substitute for a fresh last_verified_at
    (genuine evidence). A domain contacted a minute ago but last
    actually confirmed verified 49 hours ago must still be treated as
    stale/unverified at send time."""
    org, clinic = await _org_and_clinic(db_session)
    db_session.add(
        OrganizationEmailDomain(
            organization_id=org.id,
            resend_domain_id="domain_contacted_not_verified",
            hostname="contacted-not-verified.example.com",
            region="us-east-1",
            status="verified",
            dns_records={},
            last_checked_at=datetime.now(UTC) - timedelta(minutes=1),
            last_verified_at=datetime.now(UTC) - timedelta(hours=49),
        )
    )
    db_session.add(
        OrganizationEmailSettings(
            organization_id=org.id,
            from_name="Acme Dental",
            from_email="billing@contacted-not-verified.example.com",
        )
    )
    await db_session.commit()

    import logging

    with caplog.at_level(logging.WARNING):
        message = EmailMessage(to_email="patient@example.com", subject="x", body_html="<p>x</p>")
        await email_service.send(message, db=db_session, clinic_id=clinic.id)

    assert message.from_email != "billing@contacted-not-verified.example.com"
    assert any("stale" in record.getMessage().lower() for record in caplog.records)
