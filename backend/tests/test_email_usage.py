"""Local email usage accounting, distinguished from provider-reported
quota (SUB-A task 8).

``local_counts`` is always available (our own DB, any provider).
``provider_reported`` is explicitly best-effort/process-local — the most
recent Resend response headers captured on an ``EmailResult``, never a
guarantee of the account's true current quota.
"""

from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest

from app.core.auth.models import Clinic
from app.modules.notifications.models import CommunicationMessage
from app.modules.notifications.usage import get_local_email_usage


async def _message(
    db, clinic_id, patient_id, *, status: str, created_at=None
) -> CommunicationMessage:
    msg = CommunicationMessage(
        clinic_id=clinic_id,
        channel="email",
        to_address="patient@example.com",
        patient_id=patient_id,
        template_key="appointment_reminder",
        status=status,
    )
    db.add(msg)
    await db.commit()
    if created_at is not None:
        msg.created_at = created_at
        await db.commit()
    return msg


@pytest.mark.asyncio
async def test_local_usage_counts_by_status(db_session, test_clinic, test_patient):
    since = datetime.now(UTC) - timedelta(days=1)
    await _message(db_session, test_clinic.id, test_patient.id, status="sent")
    await _message(db_session, test_clinic.id, test_patient.id, status="sent")
    await _message(db_session, test_clinic.id, test_patient.id, status="failed")
    await _message(db_session, test_clinic.id, test_patient.id, status="delivered")
    # A different clinic's row must never count — cross-tenant isolation.
    other_clinic = Clinic(
        id=uuid4(), name="Other Clinic", tax_id="B87654321", address={"street": "Other St"}
    )
    db_session.add(other_clinic)
    await db_session.commit()
    await _message(db_session, other_clinic.id, test_patient.id, status="sent")
    # A row older than `since` must not count either.
    await _message(
        db_session,
        test_clinic.id,
        test_patient.id,
        status="sent",
        created_at=datetime.now(UTC) - timedelta(days=10),
    )

    summary = await get_local_email_usage(db_session, test_clinic.id, since)

    assert summary.local_counts["sent"] == 2
    assert summary.local_counts["failed"] == 1
    assert summary.local_counts["delivered"] == 1
    assert summary.local_counts.get("queued", 0) == 0


@pytest.mark.asyncio
async def test_provider_reported_is_none_when_provider_not_resend(db_session, test_clinic):
    since = datetime.now(UTC) - timedelta(days=1)
    summary = await get_local_email_usage(db_session, test_clinic.id, since)
    assert summary.provider_reported is None


@pytest.mark.asyncio
async def test_email_usage_endpoint_returns_clinic_scoped_counts(client, auth_headers, test_clinic):
    resp = await client.get(
        "/api/v1/notifications/email-usage", headers=auth_headers, params={"days": 7}
    )
    assert resp.status_code == 200
    data = resp.json()["data"]
    assert "local_counts" in data
    assert data["provider_reported"] is None
