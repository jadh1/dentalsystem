"""Unified cross-channel integration health (B24).

GET /api/v1/integrations/health aggregates each active module's own
`get_integration_health` answer (loose-coupling, same shape as GDPR
erasure contributors) — not email alone. Covers: permission gate,
"nothing configured yet" defaults, a configured channel reporting real
counts, and tenant isolation.
"""

from __future__ import annotations

from datetime import UTC, datetime
from uuid import uuid4

import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth.models import Clinic, ClinicMembership, User
from app.core.auth.service import create_access_token, hash_password
from app.modules.notifications.models import ClinicSmtpSettings, CommunicationMessage
from app.modules.whatsapp_kapso.models import WhatsappKapsoSettings

HEALTH_URL = "/api/v1/integrations/health"


async def _staff_headers(db_session: AsyncSession, clinic: Clinic, *, role: str) -> dict[str, str]:
    user = User(
        email=f"{role}-{uuid4().hex[:8]}@example.com",
        password_hash=hash_password("SomePass1234"),
        first_name="Test",
        last_name=role.title(),
    )
    db_session.add(user)
    await db_session.flush()
    db_session.add(ClinicMembership(user_id=user.id, clinic_id=clinic.id, role=role))
    await db_session.commit()
    token = create_access_token(user.id, clinic_id=clinic.id, token_version=user.token_version)
    return {"Authorization": f"Bearer {token}"}


@pytest.mark.asyncio
async def test_requires_admin_integrations_read(
    client: AsyncClient, db_session: AsyncSession, test_clinic: Clinic
) -> None:
    headers = await _staff_headers(db_session, test_clinic, role="receptionist")
    r = await client.get(HEALTH_URL, headers=headers)
    assert r.status_code == 403


@pytest.mark.asyncio
async def test_admin_sees_unconfigured_channels(
    client: AsyncClient, auth_headers: dict[str, str], test_clinic: Clinic
) -> None:
    r = await client.get(HEALTH_URL, headers=auth_headers)
    assert r.status_code == 200, r.text
    rows = {row["channel"]: row for row in r.json()["data"]}

    assert "email" in rows
    assert rows["email"]["state"] == "not_configured"
    assert rows["email"]["configured"] is False

    assert "whatsapp" in rows
    assert rows["whatsapp"]["configured"] is False

    assert "copilot" in rows
    assert rows["copilot"]["configured"] is False
    assert rows["copilot"]["verified"] is None


@pytest.mark.asyncio
async def test_configured_verified_email_reports_ok_with_counts(
    client: AsyncClient, db_session: AsyncSession, auth_headers: dict[str, str], test_clinic: Clinic
) -> None:
    db_session.add(
        ClinicSmtpSettings(
            clinic_id=test_clinic.id,
            provider="smtp",
            is_active=True,
            is_verified=True,
        )
    )
    db_session.add(
        CommunicationMessage(
            clinic_id=test_clinic.id,
            channel="email",
            to_address="patient@example.com",
            template_key="appointment_reminder",
            status="sent",
            sent_at=datetime.now(UTC),
        )
    )
    await db_session.commit()

    r = await client.get(HEALTH_URL, headers=auth_headers)
    assert r.status_code == 200
    rows = {row["channel"]: row for row in r.json()["data"]}

    assert rows["email"]["state"] == "ok"
    assert rows["email"]["configured"] is True
    assert rows["email"]["verified"] is True
    assert rows["email"]["counts"]["sent"] == 1


@pytest.mark.asyncio
async def test_unverified_whatsapp_reports_degraded(
    client: AsyncClient, db_session: AsyncSession, auth_headers: dict[str, str], test_clinic: Clinic
) -> None:
    db_session.add(
        WhatsappKapsoSettings(
            clinic_id=test_clinic.id,
            api_key_encrypted="enc",
            phone_number_id="123",
            webhook_secret_encrypted="enc",
            is_active=True,
            is_verified=False,
        )
    )
    await db_session.commit()

    r = await client.get(HEALTH_URL, headers=auth_headers)
    rows = {row["channel"]: row for row in r.json()["data"]}
    assert rows["whatsapp"]["configured"] is True
    assert rows["whatsapp"]["verified"] is False
    assert rows["whatsapp"]["state"] == "degraded"


@pytest.mark.asyncio
async def test_failing_contributor_does_not_hide_healthy_channels(
    client: AsyncClient, auth_headers: dict[str, str], test_clinic: Clinic, monkeypatch
) -> None:
    """GitHub #34 (DF-33): the aggregator used to await each contributor in
    a plain, un-isolated loop — one unhandled error interrupted the whole
    response, hiding every other channel's real status too."""
    from app.core.plugins import module_registry

    whatsapp_module = module_registry.get("whatsapp_kapso")

    async def _boom(db, clinic_id):
        raise RuntimeError("provider timeout")

    monkeypatch.setattr(whatsapp_module, "get_integration_health", _boom)

    r = await client.get(HEALTH_URL, headers=auth_headers)
    assert r.status_code == 200, r.text
    rows = {row["channel"]: row for row in r.json()["data"]}

    # the failing contributor reports its own error row...
    assert rows["whatsapp_kapso"]["state"] == "error"
    assert rows["whatsapp_kapso"]["configured"] is False
    # ...without blocking a healthy, unrelated channel from appearing.
    assert "email" in rows
    assert rows["email"]["state"] == "not_configured"


@pytest.mark.asyncio
async def test_tenant_isolation_counts_do_not_leak(
    client: AsyncClient, db_session: AsyncSession, auth_headers: dict[str, str], test_clinic: Clinic
) -> None:
    other_clinic = Clinic(
        id=uuid4(),
        name="Other Clinic",
        tax_id=f"B{uuid4().int % 10**8:08d}",
        address={},
        settings={},
    )
    db_session.add(other_clinic)
    await db_session.flush()
    db_session.add(
        CommunicationMessage(
            clinic_id=other_clinic.id,
            channel="email",
            to_address="someoneelse@example.com",
            template_key="welcome",
            status="sent",
            sent_at=datetime.now(UTC),
        )
    )
    await db_session.commit()

    r = await client.get(HEALTH_URL, headers=auth_headers)
    rows = {row["channel"]: row for row in r.json()["data"]}
    # test_clinic has no email messages of its own — the other clinic's
    # row must not leak into this clinic's count.
    assert rows["email"]["counts"] is None or rows["email"]["counts"].get("sent", 0) == 0
