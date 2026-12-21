"""GitHub #164: refund reports must bucket by the clinic's own local
calendar day, not raw UTC midnight.

Asia/Beirut is UTC+02:00 in December (no DST in winter) — a refund at
2026-12-10 00:30 local is 2026-12-09 22:30 UTC. No prior test file
covered ``refunds_report``/``trends``'s own refund-date handling at all.
"""

from __future__ import annotations

from datetime import UTC, date, datetime
from decimal import Decimal
from uuid import uuid4

import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth.models import Clinic, ClinicMembership
from app.modules.patients.models import Patient
from app.modules.payments.models import Payment, Refund


async def _setup_clinic(db: AsyncSession, auth_headers: dict, client: AsyncClient) -> dict:
    me = await client.get("/api/v1/auth/me", headers=auth_headers)
    user_id = me.json()["data"]["user"]["id"]
    clinic = Clinic(
        id=uuid4(),
        name="Clinic-Local Day Test Clinic",
        tax_id=f"B{uuid4().int % 10**8:08d}",
        timezone="Asia/Beirut",
        settings={},
    )
    db.add(clinic)
    await db.flush()
    db.add(ClinicMembership(id=uuid4(), clinic_id=clinic.id, user_id=user_id, role="admin"))
    patient = Patient(id=uuid4(), clinic_id=clinic.id, first_name="Local", last_name="Day")
    db.add(patient)
    await db.commit()
    return {"clinic_id": str(clinic.id), "patient_id": str(patient.id), "user_id": user_id}


@pytest.mark.asyncio
async def test_refund_near_local_midnight_lands_on_the_local_day(
    client: AsyncClient, auth_headers: dict, db_session: AsyncSession
) -> None:
    ctx = await _setup_clinic(db_session, auth_headers, client)

    payment = Payment(
        id=uuid4(),
        clinic_id=ctx["clinic_id"],
        patient_id=ctx["patient_id"],
        amount=Decimal("100.00"),
        currency="USD",
        base_currency_equivalent=Decimal("100.00"),
        method="cash",
        payment_date=date(2026, 12, 9),
        recorded_by=ctx["user_id"],
    )
    db_session.add(payment)
    await db_session.flush()
    # 2026-12-10 00:30 local (Asia/Beirut, UTC+02:00 in December) == 2026-12-09 22:30 UTC.
    refunded_at = datetime(2026, 12, 9, 22, 30, tzinfo=UTC)
    db_session.add(
        Refund(
            id=uuid4(),
            clinic_id=ctx["clinic_id"],
            payment_id=payment.id,
            amount=Decimal("30.00"),
            method="cash",
            reason_code="overpaid",
            refunded_at=refunded_at,
            refunded_by=ctx["user_id"],
        )
    )
    await db_session.commit()

    # Querying the LOCAL day (Dec 10) must include this refund.
    resp = await client.get(
        "/api/v1/payments/reports/refunds"
        f"?clinic_id={ctx['clinic_id']}&date_from=2026-12-10&date_to=2026-12-10",
        headers=auth_headers,
    )
    assert resp.status_code == 200, resp.text
    assert Decimal(resp.json()["data"]["total_refunded"]) == Decimal("30.00")

    # Querying the (wrong, UTC-day) day before must NOT include it.
    resp_before = await client.get(
        "/api/v1/payments/reports/refunds"
        f"?clinic_id={ctx['clinic_id']}&date_from=2026-12-09&date_to=2026-12-09",
        headers=auth_headers,
    )
    assert resp_before.status_code == 200, resp_before.text
    assert Decimal(resp_before.json()["data"]["total_refunded"]) == Decimal("0")

    # Daily trends must bucket it under the local day too.
    trends_resp = await client.get(
        "/api/v1/payments/reports/trends"
        f"?clinic_id={ctx['clinic_id']}&date_from=2026-12-01&date_to=2026-12-15&granularity=day",
        headers=auth_headers,
    )
    assert trends_resp.status_code == 200, trends_resp.text
    points = {p["bucket_start"]: p for p in trends_resp.json()["data"]["points"]}
    assert Decimal(points["2026-12-10"]["refunded"]) == Decimal("30.00")
    assert "2026-12-09" not in points or Decimal(points["2026-12-09"]["refunded"]) == Decimal("0")


@pytest.mark.asyncio
async def test_production_by_professional_window_is_clinic_local(
    client: AsyncClient, auth_headers: dict, db_session: AsyncSession
) -> None:
    """GitHub #164's second surface: ``by_professional``'s ``performed_at``
    window must also use the clinic-local day, not raw UTC midnight."""
    from app.modules.payments.models import PatientEarnedEntry

    ctx = await _setup_clinic(db_session, auth_headers, client)
    # 2026-12-10 00:30 local == 2026-12-09 22:30 UTC.
    performed_at = datetime(2026, 12, 9, 22, 30, tzinfo=UTC)
    db_session.add(
        PatientEarnedEntry(
            id=uuid4(),
            clinic_id=ctx["clinic_id"],
            patient_id=ctx["patient_id"],
            treatment_id=uuid4(),
            amount=Decimal("75.00"),
            performed_at=performed_at,
            source_event="test",
        )
    )
    await db_session.commit()

    resp = await client.get(
        "/api/v1/payments/reports/by-professional"
        f"?clinic_id={ctx['clinic_id']}&date_from=2026-12-10&date_to=2026-12-10",
        headers=auth_headers,
    )
    assert resp.status_code == 200, resp.text
    rows = resp.json()["data"]
    assert len(rows) == 1
    assert Decimal(rows[0]["total_earned"]) == Decimal("75.00")
