"""Recoverable, idempotent domain create/delete (SUB-K task 3).

The flow: (1) write a local row first (status="creating"/"deleting"),
(2) call Resend, (3) on success update/delete the row, (4) on failure
mark "failed" (create) or leave "deleting" for the reconciliation
sweep to retry (delete). The sweep cross-references Resend's own
``list()`` by hostname to detect an orphan — our process crashed
between the Resend call succeeding and the local write landing.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from uuid import uuid4

import httpx
import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth.models import Organization
from app.core.email.resend_domains import RESEND_DOMAINS_API_URL
from app.modules.notifications.domain_reconciliation import (
    create_domain_with_recovery,
    delete_domain_with_recovery,
    reconcile_stuck_domain_operations,
)
from app.modules.notifications.models import OrganizationEmailDomain


async def _org(db: AsyncSession, name: str = "SUB-K Reconciliation Test Org") -> Organization:
    org = Organization(id=uuid4(), name=name)
    db.add(org)
    await db.flush()
    return org


@pytest.mark.asyncio
async def test_create_writes_pending_row_before_calling_resend(db_session, respx_mock):
    org = await _org(db_session)
    route = respx_mock.post(RESEND_DOMAINS_API_URL).mock(
        return_value=httpx.Response(
            200,
            json={
                "id": "domain_abc",
                "name": "clinic.example.com",
                "status": "not_started",
                "records": [],
            },
        )
    )

    row = await create_domain_with_recovery(db_session, org.id, "clinic.example.com")

    assert route.called
    assert row.id is not None


@pytest.mark.asyncio
async def test_create_success_updates_row_with_resend_id(db_session, respx_mock):
    org = await _org(db_session)
    respx_mock.post(RESEND_DOMAINS_API_URL).mock(
        return_value=httpx.Response(
            200,
            json={
                "id": "domain_abc",
                "name": "clinic.example.com",
                "status": "not_started",
                "records": [{"record": "SPF", "type": "TXT"}],
            },
        )
    )

    row = await create_domain_with_recovery(db_session, org.id, "clinic.example.com")

    assert row.resend_domain_id == "domain_abc"
    assert row.status == "not_started"
    assert row.dns_records["records"][0]["type"] == "TXT"
    assert row.last_checked_at is not None


@pytest.mark.asyncio
async def test_create_failure_marks_row_failed(db_session, respx_mock):
    org = await _org(db_session)
    respx_mock.post(RESEND_DOMAINS_API_URL).mock(return_value=httpx.Response(500, json={}))

    row = await create_domain_with_recovery(db_session, org.id, "clinic.example.com")

    assert row.status == "failed"
    assert row.resend_domain_id is None


@pytest.mark.asyncio
async def test_create_timeout_leaves_row_creating_for_reconciliation(db_session, respx_mock):
    """GitHub #98 (DF-97): a lost/timed-out response must NOT be treated
    as a confirmed rejection. The row has to stay in "creating" (no
    resend_domain_id) so the existing reconciliation sweep — already
    proven by test_reconciliation_adopts_orphaned_resend_domain_found_via_list
    above — gets the chance to cross-reference Resend's own list() by
    hostname later, instead of the domain being stranded: remotely
    created (maybe), locally marked "failed" and unreachable by any
    automated path, forever occupying the hostname and a quota slot."""
    import httpx as httpx_module

    org = await _org(db_session)
    respx_mock.post(RESEND_DOMAINS_API_URL).mock(
        side_effect=httpx_module.ConnectTimeout("timed out")
    )

    row = await create_domain_with_recovery(db_session, org.id, "clinic.example.com")

    assert row.status == "creating"
    assert row.resend_domain_id is None


@pytest.mark.asyncio
async def test_reconciliation_adopts_orphaned_resend_domain_found_via_list(db_session, respx_mock):
    org = await _org(db_session)
    stuck = OrganizationEmailDomain(
        organization_id=org.id,
        hostname="orphan.example.com",
        region="us-east-1",
        status="creating",
        dns_records={},
    )
    db_session.add(stuck)
    await db_session.commit()
    stale = datetime.now(UTC) - timedelta(minutes=60)
    await db_session.execute(
        OrganizationEmailDomain.__table__.update()
        .where(OrganizationEmailDomain.id == stuck.id)
        .values(updated_at=stale)
    )
    await db_session.commit()

    respx_mock.get(RESEND_DOMAINS_API_URL).mock(
        return_value=httpx.Response(
            200,
            json={
                "data": [{"id": "domain_found", "name": "orphan.example.com", "status": "pending"}]
            },
        )
    )

    counts = await reconcile_stuck_domain_operations(db_session, stuck_after_minutes=30)

    assert counts["adopted"] == 1
    await db_session.refresh(stuck)
    assert stuck.resend_domain_id == "domain_found"
    assert stuck.status == "pending"


@pytest.mark.asyncio
async def test_reconciliation_marks_create_failed_when_resend_has_no_matching_domain(
    db_session, respx_mock
):
    org = await _org(db_session)
    stuck = OrganizationEmailDomain(
        organization_id=org.id,
        hostname="nowhere.example.com",
        region="us-east-1",
        status="creating",
        dns_records={},
    )
    db_session.add(stuck)
    await db_session.commit()
    stale = datetime.now(UTC) - timedelta(minutes=60)
    await db_session.execute(
        OrganizationEmailDomain.__table__.update()
        .where(OrganizationEmailDomain.id == stuck.id)
        .values(updated_at=stale)
    )
    await db_session.commit()

    respx_mock.get(RESEND_DOMAINS_API_URL).mock(return_value=httpx.Response(200, json={"data": []}))

    counts = await reconcile_stuck_domain_operations(db_session, stuck_after_minutes=30)

    assert counts["failed"] == 1
    await db_session.refresh(stuck)
    assert stuck.status == "failed"


async def _stuck_creating_row(db_session, org, hostname: str) -> OrganizationEmailDomain:
    stuck = OrganizationEmailDomain(
        organization_id=org.id,
        hostname=hostname,
        region="us-east-1",
        status="creating",
        dns_records={},
    )
    db_session.add(stuck)
    await db_session.commit()
    stale = datetime.now(UTC) - timedelta(minutes=60)
    await db_session.execute(
        OrganizationEmailDomain.__table__.update()
        .where(OrganizationEmailDomain.id == stuck.id)
        .values(updated_at=stale)
    )
    await db_session.commit()
    return stuck


@pytest.mark.asyncio
async def test_reconciliation_leaves_create_pending_when_list_call_fails(db_session, respx_mock):
    """GitHub #99 (DF-98): a failed list() call (timeout, 5xx, etc.) used
    to be treated as an empty inventory — every stuck row then failed to
    match and was marked "failed" permanently, even though the real
    reason was "couldn't check", not "confirmed this domain doesn't
    exist at Resend". Authoritative absence (a real, successful response
    with no matching hostname) is required before a terminal failure."""
    org = await _org(db_session)
    stuck = await _stuck_creating_row(db_session, org, "outage.example.com")

    respx_mock.get(RESEND_DOMAINS_API_URL).mock(return_value=httpx.Response(503))

    counts = await reconcile_stuck_domain_operations(db_session, stuck_after_minutes=30)

    assert counts["failed"] == 0
    assert counts["adopted"] == 0
    assert counts["still_stuck"] == 1
    await db_session.refresh(stuck)
    assert stuck.status == "creating"


@pytest.mark.asyncio
async def test_reconciliation_recovers_after_a_prior_list_outage(db_session, respx_mock):
    """A row left pending by a failed sweep must still be adoptable once
    the provider recovers on a later sweep — the outage must not have
    consumed the row's only chance to match."""
    org = await _org(db_session)
    stuck = await _stuck_creating_row(db_session, org, "recovers.example.com")

    respx_mock.get(RESEND_DOMAINS_API_URL).mock(return_value=httpx.Response(503))
    await reconcile_stuck_domain_operations(db_session, stuck_after_minutes=30)
    await db_session.refresh(stuck)
    assert stuck.status == "creating"

    respx_mock.get(RESEND_DOMAINS_API_URL).mock(
        return_value=httpx.Response(
            200,
            json={
                "data": [
                    {"id": "domain_recovered", "name": "recovers.example.com", "status": "pending"}
                ]
            },
        )
    )
    counts = await reconcile_stuck_domain_operations(db_session, stuck_after_minutes=30)

    assert counts["adopted"] == 1
    await db_session.refresh(stuck)
    assert stuck.resend_domain_id == "domain_recovered"
    assert stuck.status == "pending"


@pytest.mark.asyncio
async def test_reconciliation_successful_empty_inventory_still_fails_unmatched_rows(
    db_session, respx_mock
):
    """A genuinely successful, empty inventory (the pre-existing case
    this fix must not regress) must still terminally fail an unmatched
    row — only an unsuccessful/incomplete read should hold it pending."""
    org = await _org(db_session)
    stuck = await _stuck_creating_row(db_session, org, "genuinely-absent.example.com")

    respx_mock.get(RESEND_DOMAINS_API_URL).mock(return_value=httpx.Response(200, json={"data": []}))

    counts = await reconcile_stuck_domain_operations(db_session, stuck_after_minutes=30)

    assert counts["failed"] == 1
    await db_session.refresh(stuck)
    assert stuck.status == "failed"


@pytest.mark.asyncio
async def test_delete_retries_until_success_via_reconciliation(db_session, respx_mock):
    org = await _org(db_session)
    row = OrganizationEmailDomain(
        organization_id=org.id,
        resend_domain_id="domain_to_delete",
        hostname="delete-me.example.com",
        region="us-east-1",
        status="verified",
        dns_records={},
    )
    db_session.add(row)
    await db_session.commit()
    row_id = row.id

    # First attempt: Resend is unreachable -> stays "deleting".
    respx_mock.delete(f"{RESEND_DOMAINS_API_URL}/domain_to_delete").mock(
        side_effect=httpx.ConnectTimeout("timed out")
    )
    success = await delete_domain_with_recovery(db_session, row)
    assert success is False

    still_there = await db_session.get(OrganizationEmailDomain, row_id)
    assert still_there is not None
    assert still_there.status == "deleting"

    # Mark it stale so the sweep picks it up, then let Resend succeed.
    stale = datetime.now(UTC) - timedelta(minutes=60)
    await db_session.execute(
        OrganizationEmailDomain.__table__.update()
        .where(OrganizationEmailDomain.id == row_id)
        .values(updated_at=stale)
    )
    await db_session.commit()

    respx_mock.delete(f"{RESEND_DOMAINS_API_URL}/domain_to_delete").mock(
        return_value=httpx.Response(200)
    )
    counts = await reconcile_stuck_domain_operations(db_session, stuck_after_minutes=30)

    assert counts["deleted"] == 1
    gone = await db_session.get(OrganizationEmailDomain, row_id)
    assert gone is None
