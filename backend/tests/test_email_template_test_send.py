"""Communications Repair Program Stage 2: POST /templates/test-send.

Test-send must flow through the real NotificationGateway.enqueue_test_send
-> dispatch_outbox -> EmailService.send_templated path (console provider
under TESTING=true, same as every other notification test in this
suite) while being excluded from clinic/org email quota and from
operational delivery statistics, rate-limited separately, and never
settable as a client-supplied flag.
"""

from __future__ import annotations

import datetime
from uuid import uuid4

import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth.models import Clinic, Organization
from app.modules.notifications.gateway import NotificationGateway
from app.modules.notifications.models import CommunicationMessage, OrganizationEmailQuota
from app.modules.notifications.service import NotificationService

TEST_SEND_URL = "/api/v1/notifications/templates/test-send"


@pytest.mark.asyncio
async def test_test_send_queues_and_dispatches_through_real_path(
    client: AsyncClient, auth_headers: dict, test_clinic: Clinic, db_session: AsyncSession
) -> None:
    resp = await client.post(
        TEST_SEND_URL,
        json={"template_key": "welcome", "locale": "en", "to_email": "qa-test@example.com"},
        headers=auth_headers,
    )
    assert resp.status_code == 200, resp.text
    data = resp.json()["data"]
    assert data["success"] is True
    message_id = data["message_id"]

    msg = await db_session.get(CommunicationMessage, message_id)
    assert msg is not None
    assert msg.is_test_send is True
    assert msg.status == "queued"
    assert msg.channel == "email"
    assert msg.to_address == "qa-test@example.com"

    await NotificationGateway.dispatch_outbox(db_session)
    await db_session.commit()
    await db_session.refresh(msg)
    # GitHub #94 (DF-93): the test environment's console provider never
    # transmits for real — its success maps to SendStatus.SIMULATED at
    # the adapter boundary, not SENT.
    assert msg.status == "simulated"


@pytest.mark.asyncio
async def test_test_send_with_no_context_uses_sample_data(
    client: AsyncClient, auth_headers: dict, test_clinic: Clinic, db_session: AsyncSession
) -> None:
    resp = await client.post(
        TEST_SEND_URL,
        json={
            "template_key": "invoice_sent",
            "locale": "en",
            "to_email": "qa-test@example.com",
        },
        headers=auth_headers,
    )
    assert resp.status_code == 200, resp.text
    msg = await db_session.get(CommunicationMessage, resp.json()["data"]["message_id"])
    assert "items" in (msg.context_data or {})


@pytest.mark.asyncio
async def test_test_send_rejects_malformed_recipient(
    client: AsyncClient, auth_headers: dict, test_clinic: Clinic
) -> None:
    resp = await client.post(
        TEST_SEND_URL,
        json={"template_key": "welcome", "locale": "en", "to_email": "not-an-email"},
        headers=auth_headers,
    )
    assert resp.status_code == 422


@pytest.mark.asyncio
async def test_test_send_ignores_client_supplied_is_test_send_flag(
    client: AsyncClient, auth_headers: dict, test_clinic: Clinic, db_session: AsyncSession
) -> None:
    """The flag is server-set only -- a client trying to pass
    ``is_test_send: false`` in the body must have zero effect; the row
    enqueued through this endpoint is always flagged True."""
    resp = await client.post(
        TEST_SEND_URL,
        json={
            "template_key": "welcome",
            "locale": "en",
            "to_email": "qa-test@example.com",
            "is_test_send": False,
        },
        headers=auth_headers,
    )
    assert resp.status_code == 200, resp.text
    msg = await db_session.get(CommunicationMessage, resp.json()["data"]["message_id"])
    assert msg.is_test_send is True


@pytest.mark.asyncio
async def test_test_send_bypasses_organization_quota_at_limit(
    client: AsyncClient, auth_headers: dict, test_clinic: Clinic, db_session: AsyncSession
) -> None:
    org = Organization(id=uuid4(), name="Stage 2 Quota-Exhausted Org")
    db_session.add(org)
    await db_session.flush()
    db_session.add(
        OrganizationEmailQuota(
            organization_id=org.id,
            monthly_allowance_override=1,
            emails_sent_this_period=1,
            period_start=datetime.date.today().replace(day=1),
        )
    )
    test_clinic.organization_id = org.id
    await db_session.commit()

    resp = await client.post(
        TEST_SEND_URL,
        json={"template_key": "welcome", "locale": "en", "to_email": "qa-test@example.com"},
        headers=auth_headers,
    )
    assert resp.status_code == 200, resp.text
    msg = await db_session.get(CommunicationMessage, resp.json()["data"]["message_id"])

    await NotificationGateway.dispatch_outbox(db_session)
    await db_session.commit()
    await db_session.refresh(msg)
    # A real (non-test) send against this same at-limit org would be
    # skipped with provider="org_quota_exceeded" -- the test-send must
    # not be, proving the bypass holds through the real dispatch path,
    # not just by construction. GitHub #94 (DF-94): the console
    # provider's dev-mode EmailStatus.SUCCESS now maps to
    # SendStatus.SIMULATED, not SENT (console never transmits for
    # real) -- this assertion proves the quota bypass independently of
    # which terminal status the test environment's console provider
    # happens to report, rather than coupling it to "sent" specifically.
    assert msg.status in ("sent", "simulated")
    assert msg.provider != "org_quota_exceeded"


@pytest.mark.asyncio
async def test_test_send_excluded_from_operational_stats(
    client: AsyncClient, auth_headers: dict, test_clinic: Clinic, db_session: AsyncSession
) -> None:
    before = await NotificationService.message_counts_by_status(db_session, test_clinic.id, "email")

    resp = await client.post(
        TEST_SEND_URL,
        json={"template_key": "welcome", "locale": "en", "to_email": "qa-test@example.com"},
        headers=auth_headers,
    )
    assert resp.status_code == 200, resp.text
    msg_id = resp.json()["data"]["message_id"]
    await NotificationGateway.dispatch_outbox(db_session)
    await db_session.commit()

    after = await NotificationService.message_counts_by_status(db_session, test_clinic.id, "email")
    assert after == before, (
        f"test-send row {msg_id} leaked into operational stats: {before} -> {after}"
    )


@pytest.mark.asyncio
async def test_test_send_isolated_across_clinics(
    client: AsyncClient, auth_headers: dict, test_clinic: Clinic, db_session: AsyncSession
) -> None:
    """A test-send is always scoped to the authenticated session's own
    clinic -- never another tenant's, regardless of what the request
    claims."""
    other_clinic = Clinic(
        id=uuid4(),
        name="Other Clinic",
        tax_id="B99999997",
        address={"street": "x", "city": "y"},
        settings={},
    )
    db_session.add(other_clinic)
    await db_session.commit()

    resp = await client.post(
        TEST_SEND_URL,
        json={"template_key": "welcome", "locale": "en", "to_email": "qa-test@example.com"},
        headers=auth_headers,
    )
    assert resp.status_code == 200, resp.text
    msg = await db_session.get(CommunicationMessage, resp.json()["data"]["message_id"])
    assert msg.clinic_id == test_clinic.id
    assert msg.clinic_id != other_clinic.id


@pytest.mark.asyncio
async def test_test_send_is_rate_limited(
    client: AsyncClient, auth_headers: dict, test_clinic: Clinic, db_session: AsyncSession
) -> None:
    from app.core.auth.router import limiter

    limiter.enabled = True
    try:
        statuses = []
        for _ in range(11):
            resp = await client.post(
                TEST_SEND_URL,
                json={
                    "template_key": "welcome",
                    "locale": "en",
                    "to_email": "qa-test@example.com",
                },
                headers=auth_headers,
            )
            statuses.append(resp.status_code)
        assert statuses[:10] == [200] * 10, statuses
        assert statuses[10] == 429, statuses
    finally:
        limiter.enabled = False


@pytest.mark.asyncio
async def test_connectivity_test_endpoints_still_work_unmodified(
    client: AsyncClient, auth_headers: dict, test_clinic: Clinic
) -> None:
    """Binding requirement #6: the generic connectivity test must stay
    fully distinct from, and unaffected by, the new template test-send
    endpoint."""
    resp = await client.post(
        "/api/v1/notifications/test",
        json={"to_email": "connectivity-check@example.com"},
        headers=auth_headers,
    )
    assert resp.status_code == 200, resp.text
    data = resp.json()["data"]
    assert "provider" in data
    assert "message_id" not in data
