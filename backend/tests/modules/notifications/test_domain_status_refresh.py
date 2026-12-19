"""Continuous domain monitoring — periodic reconciliation of ALL
domains (SUB-K task 5).

The mandatory correction over the original design: non-``verified``
domains are checked every cycle; ``verified`` domains are now ALSO
re-checked, on a longer interval, closing the gap where a domain that
silently un-verified at Resend between polls could go undetected.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from uuid import uuid4

import httpx
import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth.models import Organization
from app.core.email.resend_domains import RESEND_DOMAINS_API_URL
from app.modules.notifications.domain_refresh import is_domain_stuck, refresh_domains
from app.modules.notifications.models import OrganizationEmailDomain


async def _org(db: AsyncSession, name: str = "SUB-K Refresh Test Org") -> Organization:
    org = Organization(id=uuid4(), name=name)
    db.add(org)
    await db.flush()
    return org


@pytest.mark.asyncio
async def test_refresh_updates_status_from_resend(db_session, respx_mock):
    org = await _org(db_session)
    row = OrganizationEmailDomain(
        organization_id=org.id,
        resend_domain_id="domain_pending",
        hostname="pending.example.com",
        region="us-east-1",
        status="pending",
        dns_records={},
    )
    db_session.add(row)
    await db_session.commit()

    respx_mock.get(f"{RESEND_DOMAINS_API_URL}/domain_pending").mock(
        return_value=httpx.Response(
            200, json={"id": "domain_pending", "status": "verified", "records": []}
        )
    )

    counts = await refresh_domains(db_session)

    assert counts["checked"] >= 1
    await db_session.refresh(row)
    assert row.status == "verified"
    assert row.last_checked_at is not None
    assert row.last_verified_at is not None


@pytest.mark.asyncio
async def test_verified_domains_are_rechecked_after_staleness_window(db_session, respx_mock):
    org = await _org(db_session)
    row = OrganizationEmailDomain(
        organization_id=org.id,
        resend_domain_id="domain_verified_stale",
        hostname="verified-stale.example.com",
        region="us-east-1",
        status="verified",
        dns_records={},
    )
    db_session.add(row)
    await db_session.commit()
    stale = datetime.now(UTC) - timedelta(hours=25)
    await db_session.execute(
        OrganizationEmailDomain.__table__.update()
        .where(OrganizationEmailDomain.id == row.id)
        .values(last_checked_at=stale, last_verified_at=stale)
    )
    await db_session.commit()

    route = respx_mock.get(f"{RESEND_DOMAINS_API_URL}/domain_verified_stale").mock(
        return_value=httpx.Response(
            200, json={"id": "domain_verified_stale", "status": "failed", "records": []}
        )
    )

    counts = await refresh_domains(db_session)

    assert route.called
    assert counts["updated"] >= 1
    await db_session.refresh(row)
    assert row.status == "failed"


@pytest.mark.asyncio
async def test_verified_domains_within_staleness_window_are_not_rechecked(db_session, respx_mock):
    org = await _org(db_session)
    row = OrganizationEmailDomain(
        organization_id=org.id,
        resend_domain_id="domain_verified_fresh",
        hostname="verified-fresh.example.com",
        region="us-east-1",
        status="verified",
        dns_records={},
        last_checked_at=datetime.now(UTC) - timedelta(hours=1),
        last_verified_at=datetime.now(UTC) - timedelta(hours=1),
    )
    db_session.add(row)
    await db_session.commit()

    route = respx_mock.get(f"{RESEND_DOMAINS_API_URL}/domain_verified_fresh")

    await refresh_domains(db_session)

    assert not route.called


@pytest.mark.asyncio
async def test_long_pending_domain_is_marked_stuck(db_session):
    org = await _org(db_session)
    old = OrganizationEmailDomain(
        organization_id=org.id,
        resend_domain_id="domain_old",
        hostname="old-pending.example.com",
        region="us-east-1",
        status="pending",
        dns_records={},
    )
    db_session.add(old)
    await db_session.commit()
    stale = datetime.now(UTC) - timedelta(days=10)
    await db_session.execute(
        OrganizationEmailDomain.__table__.update()
        .where(OrganizationEmailDomain.id == old.id)
        .values(created_at=stale)
    )
    await db_session.commit()
    await db_session.refresh(old)

    assert is_domain_stuck(old) is True


def test_verified_domain_is_never_stuck():
    from unittest.mock import Mock

    row = Mock(status="verified", created_at=datetime.now(UTC) - timedelta(days=30))
    assert is_domain_stuck(row) is False


def test_recently_created_pending_domain_is_not_stuck():
    from unittest.mock import Mock

    row = Mock(status="pending", created_at=datetime.now(UTC) - timedelta(hours=1))
    assert is_domain_stuck(row) is False


@pytest.mark.asyncio
async def test_a_deleting_domain_is_never_polled_by_the_refresh_sweep(db_session, respx_mock):
    """GitHub #97 (DF-96): a row mid-deletion is a committed local
    intent -- polling it and writing back whatever Resend still
    reports (stale, if the delete hasn't landed there yet) would
    resurrect a domain the organization already asked to remove."""
    org = await _org(db_session)
    row = OrganizationEmailDomain(
        organization_id=org.id,
        resend_domain_id="domain_deleting",
        hostname="deleting.example.com",
        region="us-east-1",
        status="deleting",
        dns_records={},
    )
    db_session.add(row)
    await db_session.commit()

    route = respx_mock.get(f"{RESEND_DOMAINS_API_URL}/domain_deleting").mock(
        return_value=httpx.Response(
            200, json={"id": "domain_deleting", "status": "verified", "records": []}
        )
    )

    await refresh_domains(db_session)

    assert not route.called, "a deleting row must never be looked up by the refresh sweep"
    await db_session.refresh(row)
    assert row.status == "deleting"


@pytest.mark.asyncio
async def test_a_status_free_refresh_response_does_not_renew_verification_evidence(
    db_session, respx_mock
):
    """GitHub #101 (DF-100): a Resend response with no "status" field
    must not be treated as fresh re-confirmation of whatever status is
    already stored -- last_checked_at (mere contact) may still
    advance, but last_verified_at (genuine evidence) must not."""
    org = await _org(db_session)
    stale = datetime.now(UTC) - timedelta(hours=25)
    row = OrganizationEmailDomain(
        organization_id=org.id,
        resend_domain_id="domain_status_free",
        hostname="status-free.example.com",
        region="us-east-1",
        status="verified",
        dns_records={},
        last_checked_at=stale,
        last_verified_at=stale,
    )
    db_session.add(row)
    await db_session.commit()

    respx_mock.get(f"{RESEND_DOMAINS_API_URL}/domain_status_free").mock(
        return_value=httpx.Response(200, json={"id": "domain_status_free", "records": []})
    )

    await refresh_domains(db_session)

    await db_session.refresh(row)
    assert row.status == "verified", "status itself must stay untouched with no new evidence"
    assert row.last_checked_at is not None and row.last_checked_at > stale, (
        "contact did happen and should be recorded"
    )
    assert row.last_verified_at == stale, (
        "no genuine verification evidence arrived -- last_verified_at must not advance"
    )
