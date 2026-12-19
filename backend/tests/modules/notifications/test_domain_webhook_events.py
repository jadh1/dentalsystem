"""domain.* webhook consumption (SUB-K task 5).

Routes through SUB-A's one shared webhook endpoint via the injectable
``domain_event_handler`` it reserved for this purpose — no second
webhook endpoint. Updates the matching ``OrganizationEmailDomain`` row
immediately, independent of the next poll cycle.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import time
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from httpx import AsyncClient
from pydantic import SecretStr
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings as app_settings
from app.core.auth.models import Organization
from app.modules.notifications.models import OrganizationEmailDomain, OrganizationEmailSettings

WEBHOOK = "/api/v1/notifications/public/resend-webhook"
_SECRET = "whsec_" + base64.b64encode(b"test-domain-webhook-secret!!").decode()


def _signed_headers(payload: dict, secret: str = _SECRET) -> tuple[bytes, dict]:
    raw = json.dumps(payload).encode()
    svix_id = f"msg_{payload.get('type', 'x')}_{id(payload)}"
    svix_timestamp = str(int(time.time()))
    decoded_key = base64.b64decode(secret.removeprefix("whsec_"))
    signed_content = f"{svix_id}.{svix_timestamp}.{raw.decode()}".encode()
    digest = hmac.new(decoded_key, signed_content, hashlib.sha256).digest()
    signature = f"v1,{base64.b64encode(digest).decode()}"
    headers = {
        "svix-id": svix_id,
        "svix-timestamp": svix_timestamp,
        "svix-signature": signature,
        "Content-Type": "application/json",
    }
    return raw, headers


@pytest.fixture(autouse=True)
def _resend_webhook_secret(monkeypatch):
    monkeypatch.setattr(app_settings, "RESEND_WEBHOOK_SECRET", SecretStr(_SECRET))


async def _org(db: AsyncSession, name: str = "SUB-K Webhook Test Org") -> Organization:
    org = Organization(id=uuid4(), name=name)
    db.add(org)
    await db.flush()
    return org


@pytest.mark.asyncio
async def test_domain_updated_webhook_immediately_reflects_new_status(
    client: AsyncClient, db_session: AsyncSession
):
    org = await _org(db_session)
    row = OrganizationEmailDomain(
        organization_id=org.id,
        resend_domain_id="domain_webhook_1",
        hostname="webhook-updated.example.com",
        region="us-east-1",
        status="pending",
        dns_records={},
    )
    db_session.add(row)
    await db_session.commit()

    payload = {
        "type": "domain.updated",
        "data": {
            "id": "domain_webhook_1",
            "status": "verified",
            "records": [{"record": "SPF", "type": "TXT"}],
        },
    }
    raw, headers = _signed_headers(payload)

    resp = await client.post(WEBHOOK, content=raw, headers=headers)
    assert resp.status_code == 200

    await db_session.refresh(row)
    assert row.status == "verified"
    assert row.dns_records["records"][0]["type"] == "TXT"
    assert row.last_checked_at is not None


@pytest.mark.asyncio
async def test_domain_deleted_webhook_marks_row_or_clears_active_reference(
    client: AsyncClient, db_session: AsyncSession
):
    org = await _org(db_session)
    row = OrganizationEmailDomain(
        organization_id=org.id,
        resend_domain_id="domain_webhook_deleted",
        hostname="webhook-deleted.example.com",
        region="us-east-1",
        status="verified",
        dns_records={},
    )
    db_session.add(row)
    await db_session.flush()
    db_session.add(OrganizationEmailSettings(organization_id=org.id, active_domain_id=row.id))
    await db_session.commit()
    row_id = row.id

    payload = {"type": "domain.deleted", "data": {"id": "domain_webhook_deleted"}}
    raw, headers = _signed_headers(payload)

    resp = await client.post(WEBHOOK, content=raw, headers=headers)
    assert resp.status_code == 200

    gone = await db_session.get(OrganizationEmailDomain, row_id)
    assert gone is None
    settings_row = await db_session.get(OrganizationEmailSettings, org.id)
    assert settings_row.active_domain_id is None


@pytest.mark.asyncio
async def test_domain_webhook_for_unknown_resend_id_is_acknowledged_not_crashed(
    client: AsyncClient, db_session: AsyncSession
):
    payload = {"type": "domain.updated", "data": {"id": "domain_never_seen", "status": "verified"}}
    raw, headers = _signed_headers(payload)

    resp = await client.post(WEBHOOK, content=raw, headers=headers)
    assert resp.status_code == 200


@pytest.mark.asyncio
async def test_a_status_update_webhook_cannot_resurrect_a_deleting_domain(
    client: AsyncClient, db_session: AsyncSession
):
    """GitHub #97 (DF-96): a late-arriving or out-of-order status
    update for a domain already mid-deletion must never overwrite the
    local removal intent -- "domain.deleted" is the only event type
    allowed to touch a "deleting" row."""
    org = await _org(db_session)
    row = OrganizationEmailDomain(
        organization_id=org.id,
        resend_domain_id="domain_webhook_deleting",
        hostname="webhook-deleting.example.com",
        region="us-east-1",
        status="deleting",
        dns_records={},
    )
    db_session.add(row)
    await db_session.commit()

    payload = {
        "type": "domain.updated",
        "data": {"id": "domain_webhook_deleting", "status": "verified"},
    }
    raw, headers = _signed_headers(payload)

    resp = await client.post(WEBHOOK, content=raw, headers=headers)
    assert resp.status_code == 200

    await db_session.refresh(row)
    assert row.status == "deleting"


@pytest.mark.asyncio
async def test_a_metadata_only_webhook_event_does_not_renew_verification_evidence(
    client: AsyncClient, db_session: AsyncSession
):
    """GitHub #101 (DF-100): an event carrying no "status" field at
    all must not be treated as fresh re-confirmation of whatever
    status is already stored."""
    org = await _org(db_session)
    stale = datetime.now(UTC) - timedelta(hours=25)
    row = OrganizationEmailDomain(
        organization_id=org.id,
        resend_domain_id="domain_metadata_only",
        hostname="metadata-only.example.com",
        region="us-east-1",
        status="verified",
        dns_records={},
        last_checked_at=stale,
        last_verified_at=stale,
    )
    db_session.add(row)
    await db_session.commit()

    payload = {
        "type": "domain.updated",
        "data": {"id": "domain_metadata_only", "records": [{"record": "SPF", "type": "TXT"}]},
    }
    raw, headers = _signed_headers(payload)

    resp = await client.post(WEBHOOK, content=raw, headers=headers)
    assert resp.status_code == 200

    await db_session.refresh(row)
    assert row.status == "verified"
    assert row.last_checked_at is not None and row.last_checked_at > stale
    assert row.last_verified_at == stale, (
        "no genuine verification evidence arrived -- last_verified_at must not advance"
    )
