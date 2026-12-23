"""GAP-01 (financial architecture program F5): payment receipts,
generated and sent.

``on_payment_recorded`` attaches a real PDF receipt to the email
notification when a real ``Payment`` row exists for the event's own
``payment_id`` (the existing B34 test suite only exercises a
synthetic id, so the attachment path was never covered there).
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from uuid import uuid4

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth.models import Clinic, User
from app.modules.notifications.gateway import NotificationGateway
from app.modules.notifications.handlers import NotificationHandlers
from app.modules.patients.models import Patient
from app.modules.payments.models import Payment


async def _patient(db: AsyncSession, clinic: Clinic) -> Patient:
    patient = Patient(
        id=uuid4(),
        clinic_id=clinic.id,
        first_name="Ana",
        last_name="Test",
        email="ana@example.com",
        status="active",
    )
    db.add(patient)
    await db.flush()
    return patient


async def _payment(db: AsyncSession, clinic: Clinic, patient: Patient) -> Payment:
    recorded_by = (await db.execute(select(User.id))).scalars().first()
    payment = Payment(
        id=uuid4(),
        clinic_id=clinic.id,
        patient_id=patient.id,
        amount=Decimal("100.00"),
        currency="EUR",
        base_currency_equivalent=Decimal("100.00"),
        method="card",
        payment_date=date(2026, 12, 18),
        recorded_by=recorded_by,
    )
    db.add(payment)
    await db.flush()
    return payment


def _record_enqueues(monkeypatch: pytest.MonkeyPatch) -> list[dict]:
    calls: list[dict] = []

    async def fake_enqueue(**kwargs: object) -> None:
        calls.append(kwargs)

    monkeypatch.setattr(NotificationGateway, "enqueue", staticmethod(fake_enqueue))
    return calls


@pytest.mark.asyncio
async def test_payment_recorded_attaches_a_real_receipt_pdf(
    db_session: AsyncSession, test_clinic: Clinic, monkeypatch: pytest.MonkeyPatch
) -> None:
    patient = await _patient(db_session, test_clinic)
    payment = await _payment(db_session, test_clinic, patient)
    await db_session.commit()
    calls = _record_enqueues(monkeypatch)

    await NotificationHandlers.on_payment_recorded(
        {
            "clinic_id": str(test_clinic.id),
            "patient_id": str(patient.id),
            "payment_id": str(payment.id),
            "amount": "100.00",
            "currency": "EUR",
            "method": "card",
            "payment_date": "2026-12-18",
        },
        db=db_session,
    )

    assert len(calls) == 1
    attachment = calls[0]["context"].get("_receipt_attachment")
    assert attachment is not None
    assert attachment["filename"].endswith(".pdf")
    assert len(attachment["content"]) > 0


@pytest.mark.asyncio
async def test_payment_recorded_with_no_matching_payment_row_sends_without_attachment(
    db_session: AsyncSession, test_clinic: Clinic, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A malformed/foreign payment_id must never block the notification
    itself -- the attachment is simply skipped."""
    patient = await _patient(db_session, test_clinic)
    await db_session.commit()
    calls = _record_enqueues(monkeypatch)

    await NotificationHandlers.on_payment_recorded(
        {
            "clinic_id": str(test_clinic.id),
            "patient_id": str(patient.id),
            "payment_id": str(uuid4()),
            "amount": "100.00",
            "currency": "EUR",
            "method": "card",
            "payment_date": "2026-12-18",
        },
        db=db_session,
    )

    assert len(calls) == 1
    assert calls[0]["context"].get("_receipt_attachment") is None


@pytest.mark.asyncio
async def test_download_payment_receipt_endpoint(
    db_session: AsyncSession, test_clinic: Clinic, auth_headers: dict, client
) -> None:
    patient = await _patient(db_session, test_clinic)
    payment = await _payment(db_session, test_clinic, patient)
    await db_session.commit()

    resp = await client.get(f"/api/v1/payments/{payment.id}/receipt", headers=auth_headers)
    assert resp.status_code == 200, resp.text
    assert resp.headers["content-type"] == "application/pdf"
    assert len(resp.content) > 0
