"""GitHub #100 (DF-99): concurrent domain registrations racing the same
(or a different) organization's last available slot, and the shared
platform-wide cap. ``reserve_and_create_domain`` is the single
chokepoint ``create_email_domain`` (router_organizations.py) now
delegates to — testable directly with genuinely independent connections
(``async_session_maker``), the same real-concurrency shape already used
elsewhere in this suite (test_resend_webhook.py's
``_insert_webhook_event_or_detect_replay``, test_treatment_reversal.py's
``test_reverse_is_exactly_once_under_concurrency``) rather than through
the shared-session HTTP ``client`` fixture, which cannot itself drive a
genuine two-connection race (documented #188 limitation).

Also covers GitHub #98 (DF-97)'s other half: a "failed" row (a
confirmed, nothing-was-ever-created rejection) must not permanently
consume a capacity slot.
"""

from __future__ import annotations

import asyncio
import datetime as dt
from uuid import uuid4

import httpx
import pytest
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth.models import Organization
from app.core.email.resend_domains import RESEND_DOMAINS_API_URL
from app.database import async_session_maker
from app.modules.notifications.domain_reconciliation import (
    DomainCapacityError,
    reserve_and_create_domain,
)
from app.modules.notifications.models import OrganizationEmailDomain, OrganizationEmailQuota


async def _entitled_org(db: AsyncSession, max_domains: int = 5) -> Organization:
    org = Organization(id=uuid4(), name="Quota Concurrency Test Org")
    db.add(org)
    await db.flush()
    db.add(
        OrganizationEmailQuota(
            organization_id=org.id,
            custom_domains_enabled=True,
            max_domains=max_domains,
            period_start=dt.date.today().replace(day=1),
        )
    )
    await db.flush()
    return org


async def _reserve_or_lose(organization_id, hostname: str) -> str:
    async with async_session_maker() as db:
        try:
            await reserve_and_create_domain(db, organization_id, hostname)
            await db.commit()
            return "reserved"
        except DomainCapacityError:
            await db.rollback()
            return "capacity_exceeded"


@pytest.mark.asyncio
async def test_two_distinct_hostnames_racing_the_same_organizations_last_slot(
    db_session: AsyncSession, respx_mock
):
    """Two concurrent registrations for DIFFERENT hostnames, same
    organization, max_domains=1, zero existing domains — only one may
    land."""
    respx_mock.post(RESEND_DOMAINS_API_URL).mock(
        return_value=httpx.Response(
            200, json={"id": "domain_x", "name": "x", "status": "not_started", "records": []}
        )
    )
    org = await _entitled_org(db_session, max_domains=1)
    await db_session.commit()

    results = await asyncio.gather(
        _reserve_or_lose(org.id, "racer-a.example.com"),
        _reserve_or_lose(org.id, "racer-b.example.com"),
    )
    assert sorted(results) == ["capacity_exceeded", "reserved"], results

    rows = (
        (
            await db_session.execute(
                select(OrganizationEmailDomain).where(
                    OrganizationEmailDomain.organization_id == org.id
                )
            )
        )
        .scalars()
        .all()
    )
    assert len(rows) == 1


@pytest.mark.asyncio
async def test_two_different_organizations_racing_the_platform_wide_cap(
    db_session: AsyncSession, respx_mock, monkeypatch
):
    """Two concurrent registrations for two DIFFERENT, each individually
    entitled, organizations — racing the shared platform-wide cap, not
    either organization's own limit."""
    from app.modules.notifications import domain_reconciliation

    monkeypatch.setattr(domain_reconciliation, "DEFAULT_PLATFORM_MAX_TOTAL_DOMAINS", 1)
    respx_mock.post(RESEND_DOMAINS_API_URL).mock(
        return_value=httpx.Response(
            200, json={"id": "domain_y", "name": "y", "status": "not_started", "records": []}
        )
    )
    org_a = await _entitled_org(db_session, max_domains=5)
    org_b = await _entitled_org(db_session, max_domains=5)
    await db_session.commit()

    results = await asyncio.gather(
        _reserve_or_lose(org_a.id, "platform-racer-a.example.com"),
        _reserve_or_lose(org_b.id, "platform-racer-b.example.com"),
    )
    assert sorted(results) == ["capacity_exceeded", "reserved"], results

    total = await db_session.scalar(select(func.count()).select_from(OrganizationEmailDomain))
    assert total == 1


@pytest.mark.asyncio
async def test_a_failed_domain_does_not_permanently_consume_a_quota_slot(
    db_session: AsyncSession, respx_mock
):
    """GitHub #98 (DF-97): a confirmed-rejected ('failed') row must not
    count against either the organization's own cap or the platform-
    wide cap — nothing was ever actually created, locally or at Resend."""
    org = await _entitled_org(db_session, max_domains=1)
    db_session.add(
        OrganizationEmailDomain(
            organization_id=org.id,
            hostname="already-failed.example.com",
            region="us-east-1",
            status="failed",
            dns_records={},
        )
    )
    await db_session.commit()

    respx_mock.post(RESEND_DOMAINS_API_URL).mock(
        return_value=httpx.Response(
            200, json={"id": "domain_z", "name": "z", "status": "not_started", "records": []}
        )
    )

    row = await reserve_and_create_domain(db_session, org.id, "fresh-attempt.example.com")
    await db_session.commit()

    assert row.status == "not_started"
    assert row.resend_domain_id == "domain_z"
