"""SUB-H: verifactu's two admin-alert call sites route through the
notification outbox (``NotificationGateway.enqueue``) instead of calling
``email_service.send_templated`` directly — so they get the same
audit/retry/rate-limit coverage every other clinic email already gets.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from sqlalchemy import select

from app.core.auth.models import ClinicMembership, User
from app.core.auth.service import hash_password
from app.database import async_session_maker
from app.modules.notifications.models import CommunicationMessage
from app.modules.verifactu.models import VerifactuCertificate, VerifactuSettings
from app.modules.verifactu.services.cert_expiry import check_expiring_certs
from app.modules.verifactu.tasks import _notify_rejected


async def _make_admin(db, clinic_id) -> User:
    user = User(
        email=f"admin-{uuid4().hex[:8]}@test.clinic",
        password_hash=hash_password("TestPass1234"),
        first_name="Admin",
        last_name="User",
        is_active=True,
    )
    db.add(user)
    await db.flush()
    db.add(ClinicMembership(user_id=user.id, clinic_id=clinic_id, role="admin"))
    await db.commit()
    return user


@pytest.mark.asyncio
async def test_notify_rejected_enqueues_through_outbox(db_session, test_clinic):
    admin = await _make_admin(db_session, test_clinic.id)
    record_id = uuid4()
    db_session.add(VerifactuSettings(clinic_id=test_clinic.id, numero_instalacion="DP0000000001"))
    await db_session.commit()

    await _notify_rejected(
        {
            "clinic_id": str(test_clinic.id),
            "record_id": str(record_id),
            "serie_numero": "F-0001",
            "codigo_error": "1234",
            "descripcion_error": "NIF invalido",
        }
    )

    # test_clinic's own fixture already makes the auth_headers user an
    # admin of the clinic, so an alert batch here targets 2 admins, not 1
    # — assert on this test's own admin's row specifically.
    rows = (
        (
            await db_session.execute(
                select(CommunicationMessage).where(
                    CommunicationMessage.clinic_id == test_clinic.id,
                    CommunicationMessage.template_key == "verifactu_record_rejected",
                    CommunicationMessage.to_address == admin.email,
                )
            )
        )
        .scalars()
        .all()
    )
    assert len(rows) == 1
    assert rows[0].status == "queued"
    assert rows[0].dedup_key == f"verifactu_record_rejected:{record_id}:{admin.id}"

    settings_row = (
        await db_session.execute(
            select(VerifactuSettings).where(VerifactuSettings.clinic_id == test_clinic.id)
        )
    ).scalar_one()
    assert settings_row.last_rejected_alert_at is not None


@pytest.mark.asyncio
async def test_check_expiring_certs_enqueues_through_outbox(db_session, test_clinic):
    admin = await _make_admin(db_session, test_clinic.id)

    cert = VerifactuCertificate(
        clinic_id=test_clinic.id,
        pfx_encrypted=b"stub",
        password_encrypted="stub",
        subject_cn="Test Cert",
        is_active=True,
        valid_until=datetime.now(UTC) + timedelta(days=5),
    )
    db_session.add(cert)
    await db_session.commit()

    alerts = await check_expiring_certs(async_session_maker)

    assert len(alerts) == 1
    assert admin.email in alerts[0].sent_to

    # test_clinic's own fixture already makes the auth_headers user an
    # admin too — assert on this test's own admin's row specifically.
    rows = (
        (
            await db_session.execute(
                select(CommunicationMessage).where(
                    CommunicationMessage.clinic_id == test_clinic.id,
                    CommunicationMessage.template_key == "verifactu_cert_expiry",
                    CommunicationMessage.to_address == admin.email,
                )
            )
        )
        .scalars()
        .all()
    )
    assert len(rows) == 1
    assert rows[0].status == "queued"
    assert rows[0].context_data["valid_until"] == cert.valid_until.strftime("%d/%m/%Y")
