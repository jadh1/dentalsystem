"""Idempotent, concurrency-safe organization email quota reservation
(SUB-J task 6).

``OrganizationEmailQuotaReservation``'s primary key is the outbox
message's own id — a second reservation attempt for the same message
(an outbox retry) is a plain ``IntegrityError`` on insert, caught and
treated as "already reserved, proceed without incrementing again," not
a second counter increment.
"""

from __future__ import annotations

import datetime
from uuid import uuid4

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth.models import Clinic, Organization
from app.database import async_session_maker
from app.modules.notifications.models import CommunicationMessage, OrganizationEmailQuota
from app.modules.notifications.org_email_quota import OrganizationEmailQuotaGuard


async def _org(db: AsyncSession, name: str = "SUB-J Reservation Test Org") -> Organization:
    org = Organization(id=uuid4(), name=name)
    db.add(org)
    await db.flush()
    return org


async def _clinic_in_org(db: AsyncSession, organization_id) -> Clinic:
    clinic = Clinic(
        id=uuid4(),
        name="Reservation Test Clinic",
        tax_id=f"RSV-{uuid4().hex[:8]}",
        organization_id=organization_id,
        address={"street": "Test St", "city": "Madrid"},
        settings={},
    )
    db.add(clinic)
    await db.flush()
    return clinic


async def _message(db: AsyncSession, clinic_id) -> CommunicationMessage:
    msg = CommunicationMessage(
        clinic_id=clinic_id,
        to_address="patient@example.com",
        template_key="welcome",
    )
    db.add(msg)
    await db.flush()
    return msg


@pytest.mark.asyncio
async def test_unlimited_org_never_blocked(db_session):
    org = await _org(db_session)
    clinic = await _clinic_in_org(db_session, org.id)
    db_session.add(
        OrganizationEmailQuota(
            organization_id=org.id,
            is_unlimited=True,
            period_start=datetime.date.today().replace(day=1),
        )
    )
    await db_session.flush()

    for _ in range(3):
        allowed = await OrganizationEmailQuotaGuard.check_and_reserve(
            db_session, org.id, (await _message(db_session, clinic.id)).id
        )
        assert allowed is True
    assert allowed is True


@pytest.mark.asyncio
async def test_org_at_limit_blocks_further_sends(db_session):
    org = await _org(db_session)
    clinic = await _clinic_in_org(db_session, org.id)
    db_session.add(
        OrganizationEmailQuota(
            organization_id=org.id,
            monthly_allowance_override=2,
            period_start=datetime.date.today().replace(day=1),
        )
    )
    await db_session.flush()

    msg1 = await _message(db_session, clinic.id)
    msg2 = await _message(db_session, clinic.id)
    msg3 = await _message(db_session, clinic.id)

    assert await OrganizationEmailQuotaGuard.check_and_reserve(db_session, org.id, msg1.id) is True
    assert await OrganizationEmailQuotaGuard.check_and_reserve(db_session, org.id, msg2.id) is True
    assert await OrganizationEmailQuotaGuard.check_and_reserve(db_session, org.id, msg3.id) is False


@pytest.mark.asyncio
async def test_retrying_the_same_outbox_message_does_not_double_count(db_session):
    org = await _org(db_session)
    clinic = await _clinic_in_org(db_session, org.id)
    db_session.add(
        OrganizationEmailQuota(
            organization_id=org.id,
            monthly_allowance_override=5,
            period_start=datetime.date.today().replace(day=1),
        )
    )
    await db_session.flush()
    msg = await _message(db_session, clinic.id)

    assert await OrganizationEmailQuotaGuard.check_and_reserve(db_session, org.id, msg.id) is True
    assert await OrganizationEmailQuotaGuard.check_and_reserve(db_session, org.id, msg.id) is True
    assert await OrganizationEmailQuotaGuard.check_and_reserve(db_session, org.id, msg.id) is True

    await db_session.commit()
    row = await db_session.get(OrganizationEmailQuota, org.id)
    assert row.emails_sent_this_period == 1


@pytest.mark.asyncio
async def test_period_rolls_over_and_resets_bonus(db_session):
    org = await _org(db_session)
    clinic = await _clinic_in_org(db_session, org.id)
    stale_period = datetime.date.today().replace(day=1) - datetime.timedelta(days=45)
    stale_period = stale_period.replace(day=1)
    db_session.add(
        OrganizationEmailQuota(
            organization_id=org.id,
            monthly_allowance_override=5,
            bonus_allowance_this_period=100,
            emails_sent_this_period=5,
            period_start=stale_period,
        )
    )
    await db_session.flush()
    msg = await _message(db_session, clinic.id)

    allowed = await OrganizationEmailQuotaGuard.check_and_reserve(db_session, org.id, msg.id)
    assert allowed is True

    await db_session.commit()
    row = await db_session.get(OrganizationEmailQuota, org.id)
    assert row.period_start == datetime.date.today().replace(day=1)
    assert row.bonus_allowance_this_period == 0
    assert row.emails_sent_this_period == 1


@pytest.mark.asyncio
async def test_concurrent_sends_near_limit_do_not_overcount():
    """Two genuinely independent DB connections, same shape as
    test_notifications_gateway.py's own two-session concurrency tests —
    never the shared, single-session ``db_session`` fixture, which
    cannot exercise a real row lock."""
    org_id = uuid4()
    clinic_id = uuid4()

    async with async_session_maker() as setup_db:
        from app.core.auth.models import Clinic

        setup_db.add(Organization(id=org_id, name="Concurrency Test Org"))
        await setup_db.flush()
        setup_db.add(
            Clinic(
                id=clinic_id,
                name="Concurrency Test Clinic",
                tax_id=f"CONC-{uuid4().hex[:8]}",
                organization_id=org_id,
                address={"street": "Test St", "city": "Madrid"},
                settings={},
            )
        )
        setup_db.add(
            OrganizationEmailQuota(
                organization_id=org_id,
                monthly_allowance_override=1,
                period_start=datetime.date.today().replace(day=1),
            )
        )
        await setup_db.commit()

        msg_a = CommunicationMessage(
            clinic_id=clinic_id, to_address="a@example.com", template_key="x"
        )
        msg_b = CommunicationMessage(
            clinic_id=clinic_id, to_address="b@example.com", template_key="x"
        )
        setup_db.add_all([msg_a, msg_b])
        await setup_db.commit()
        msg_a_id, msg_b_id = msg_a.id, msg_b.id

    import asyncio

    async def _attempt(message_id):
        async with async_session_maker() as db:
            result = await OrganizationEmailQuotaGuard.check_and_reserve(db, org_id, message_id)
            await db.commit()
            return result

    results = await asyncio.gather(_attempt(msg_a_id), _attempt(msg_b_id))
    assert sorted(results) == [False, True]

    async with async_session_maker() as verify_db:
        row = await verify_db.get(OrganizationEmailQuota, org_id)
        assert row.emails_sent_this_period == 1


@pytest.mark.asyncio
async def test_email_service_send_blocks_when_org_quota_exceeded(db_session):
    """Wired into EmailService.send (SUB-J task 6 step 4): a blocked
    reservation returns SKIPPED/org_quota_exceeded, not a real send."""
    from app.core.email.providers.base import EmailMessage, EmailStatus
    from app.core.email.service import email_service

    org = await _org(db_session)
    clinic = await _clinic_in_org(db_session, org.id)
    db_session.add(
        OrganizationEmailQuota(
            organization_id=org.id,
            monthly_allowance_override=0,
            period_start=datetime.date.today().replace(day=1),
        )
    )
    await db_session.flush()
    msg = await _message(db_session, clinic.id)

    result = await email_service.send(
        EmailMessage(to_email="patient@example.com", subject="x", body_html="<p>x</p>"),
        db=db_session,
        clinic_id=clinic.id,
        idempotency_key=str(msg.id),
    )
    assert result.status == EmailStatus.SKIPPED
    assert result.provider == "org_quota_exceeded"
