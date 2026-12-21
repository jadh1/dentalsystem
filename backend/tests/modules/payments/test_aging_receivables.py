"""GitHub #160: receivables aging must anchor on the oldest still-OPEN
earned entry, not the patient's oldest earned entry overall.

Before the fix, ``aging_receivables`` took ``MIN(performed_at)`` across
*every* earned entry for a patient and used that single date to bucket
the patient's *entire* remaining receivable — even when the oldest
charge had already been paid off in full. An old charge paid 120 days
ago plus a brand-new unpaid charge from yesterday landed the whole
receivable in "90+" instead of "0-30".

No prior test file covered this endpoint at all.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal
from uuid import uuid4

import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth.models import Clinic, ClinicMembership
from app.modules.patients.models import Patient
from app.modules.payments.models import PatientEarnedEntry, Payment


async def _setup_clinic(db: AsyncSession, auth_headers: dict, client: AsyncClient) -> dict:
    me = await client.get("/api/v1/auth/me", headers=auth_headers)
    user_id = me.json()["data"]["user"]["id"]
    clinic = Clinic(
        id=uuid4(),
        name="Aging Test Clinic",
        tax_id=f"B{uuid4().int % 10**8:08d}",
        settings={},
    )
    db.add(clinic)
    await db.flush()
    db.add(ClinicMembership(id=uuid4(), clinic_id=clinic.id, user_id=user_id, role="admin"))
    patient = Patient(id=uuid4(), clinic_id=clinic.id, first_name="Aging", last_name="Patient")
    db.add(patient)
    await db.commit()
    return {"clinic_id": str(clinic.id), "patient_id": str(patient.id), "user_id": user_id}


async def _aging(client: AsyncClient, ctx: dict, auth_headers: dict) -> dict:
    resp = await client.get(
        f"/api/v1/payments/reports/aging-receivables?clinic_id={ctx['clinic_id']}",
        headers=auth_headers,
    )
    assert resp.status_code == 200, resp.text
    return {b["label"]: b for b in resp.json()["data"]["buckets"]}


@pytest.mark.asyncio
async def test_a_paid_off_old_charge_does_not_age_a_new_unpaid_one(
    client: AsyncClient, auth_headers: dict, db_session: AsyncSession
) -> None:
    """The ticket's own worked example: a 100 charge from 120 days ago,
    paid in full, plus a 20 charge from yesterday, unpaid — the 20 must
    land in "0-30", not "90+".
    """
    ctx = await _setup_clinic(db_session, auth_headers, client)
    old_entry = PatientEarnedEntry(
        id=uuid4(),
        clinic_id=ctx["clinic_id"],
        patient_id=ctx["patient_id"],
        treatment_id=uuid4(),
        amount=Decimal("100.00"),
        performed_at=datetime.now(UTC) - timedelta(days=120),
        source_event="test",
    )
    new_entry = PatientEarnedEntry(
        id=uuid4(),
        clinic_id=ctx["clinic_id"],
        patient_id=ctx["patient_id"],
        treatment_id=uuid4(),
        amount=Decimal("20.00"),
        performed_at=datetime.now(UTC) - timedelta(days=1),
        source_event="test",
    )
    db_session.add_all([old_entry, new_entry])
    db_session.add(
        Payment(
            id=uuid4(),
            clinic_id=ctx["clinic_id"],
            patient_id=ctx["patient_id"],
            amount=Decimal("100.00"),
            currency="USD",
            base_currency_equivalent=Decimal("100.00"),
            method="cash",
            payment_date=(datetime.now(UTC) - timedelta(days=119)).date(),
            recorded_by=ctx["user_id"],
        )
    )
    await db_session.commit()

    buckets = await _aging(client, ctx, auth_headers)
    assert buckets["0-30"]["total"] == "20.00"
    assert buckets["0-30"]["patient_count"] == 1
    assert buckets["90+"]["total"] == "0"
    assert buckets["90+"]["patient_count"] == 0


@pytest.mark.asyncio
async def test_a_fully_paid_patient_contributes_nothing(
    client: AsyncClient, auth_headers: dict, db_session: AsyncSession
) -> None:
    ctx = await _setup_clinic(db_session, auth_headers, client)
    db_session.add(
        PatientEarnedEntry(
            id=uuid4(),
            clinic_id=ctx["clinic_id"],
            patient_id=ctx["patient_id"],
            treatment_id=uuid4(),
            amount=Decimal("50.00"),
            performed_at=datetime.now(UTC) - timedelta(days=200),
            source_event="test",
        )
    )
    db_session.add(
        Payment(
            id=uuid4(),
            clinic_id=ctx["clinic_id"],
            patient_id=ctx["patient_id"],
            amount=Decimal("50.00"),
            currency="USD",
            base_currency_equivalent=Decimal("50.00"),
            method="cash",
            payment_date=(datetime.now(UTC) - timedelta(days=199)).date(),
            recorded_by=ctx["user_id"],
        )
    )
    await db_session.commit()

    buckets = await _aging(client, ctx, auth_headers)
    assert all(b["total"] == "0" for b in buckets.values())
    assert all(b["patient_count"] == 0 for b in buckets.values())


@pytest.mark.asyncio
async def test_two_patients_age_independently(
    client: AsyncClient, auth_headers: dict, db_session: AsyncSession
) -> None:
    """Two different patients' unpaid balances must land in their own
    age buckets — one patient's old debt never drags a different
    patient's recent one into the wrong bucket."""
    ctx = await _setup_clinic(db_session, auth_headers, client)
    patient_b = Patient(
        id=uuid4(), clinic_id=ctx["clinic_id"], first_name="Second", last_name="Patient"
    )
    db_session.add(patient_b)
    await db_session.flush()

    db_session.add(
        PatientEarnedEntry(
            id=uuid4(),
            clinic_id=ctx["clinic_id"],
            patient_id=ctx["patient_id"],
            treatment_id=uuid4(),
            amount=Decimal("10.00"),
            performed_at=datetime.now(UTC) - timedelta(days=10),
            source_event="test",
        )
    )
    db_session.add(
        PatientEarnedEntry(
            id=uuid4(),
            clinic_id=ctx["clinic_id"],
            patient_id=patient_b.id,
            treatment_id=uuid4(),
            amount=Decimal("30.00"),
            performed_at=datetime.now(UTC) - timedelta(days=100),
            source_event="test",
        )
    )
    await db_session.commit()

    buckets = await _aging(client, ctx, auth_headers)
    assert buckets["0-30"]["total"] == "10.00"
    assert buckets["0-30"]["patient_count"] == 1
    assert buckets["90+"]["total"] == "30.00"
    assert buckets["90+"]["patient_count"] == 1
