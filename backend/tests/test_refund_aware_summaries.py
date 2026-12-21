"""FIN-03 (financial architecture program F4): budget and patient
bulk-summary calculations must be consistently refund-aware (budget's
own "collected" figure) and tax-inclusive (patient summary's "debt" --
the same FIN-01 root cause, in a separate bulk code path).
"""

from __future__ import annotations

from datetime import UTC, date, datetime
from decimal import Decimal
from uuid import uuid4

import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth.models import Clinic, ClinicMembership
from app.modules.budget.models import Budget
from app.modules.patients.models import Patient
from app.modules.payments.models import PatientEarnedEntry, Payment, PaymentAllocation, Refund


async def _setup_clinic(db: AsyncSession, auth_headers: dict, client: AsyncClient) -> dict:
    me = await client.get("/api/v1/auth/me", headers=auth_headers)
    user_id = me.json()["data"]["user"]["id"]

    clinic = Clinic(
        id=uuid4(),
        name="Refund Summary Test Clinic",
        tax_id=f"B{uuid4().int % 10**8:08d}",
        settings={},
    )
    db.add(clinic)
    await db.flush()
    db.add(ClinicMembership(id=uuid4(), clinic_id=clinic.id, user_id=user_id, role="admin"))

    patient = Patient(
        id=uuid4(),
        clinic_id=clinic.id,
        first_name="Refund",
        last_name="Summary",
    )
    db.add(patient)
    await db.commit()

    return {"clinic_id": clinic.id, "user_id": user_id, "patient_id": patient.id}


@pytest.mark.asyncio
async def test_budget_collected_nets_refunds(
    client: AsyncClient, auth_headers: dict, db_session: AsyncSession
) -> None:
    setup = await _setup_clinic(db_session, auth_headers, client)

    budget = Budget(
        id=uuid4(),
        clinic_id=setup["clinic_id"],
        patient_id=setup["patient_id"],
        budget_number="PRES-TEST-0001",
        valid_from=date.today(),
        created_by=setup["user_id"],
        status="accepted",
        total=Decimal("200.00"),
    )
    db_session.add(budget)
    await db_session.flush()

    payment = Payment(
        id=uuid4(),
        clinic_id=setup["clinic_id"],
        patient_id=setup["patient_id"],
        amount=Decimal("200.00"),
        currency="USD",
        base_currency_equivalent=Decimal("200.00"),
        method="cash",
        payment_date=date.today(),
        recorded_by=setup["user_id"],
    )
    db_session.add(payment)
    await db_session.flush()
    db_session.add(
        PaymentAllocation(
            id=uuid4(),
            clinic_id=setup["clinic_id"],
            payment_id=payment.id,
            target_type="budget",
            budget_id=budget.id,
            amount=Decimal("200.00"),
            created_by=setup["user_id"],
        )
    )
    await db_session.flush()

    # Patient later gets 50 refunded from that same payment.
    db_session.add(
        Refund(
            id=uuid4(),
            clinic_id=setup["clinic_id"],
            payment_id=payment.id,
            amount=Decimal("50.00"),
            method="cash",
            reason_code="overpaid",
            refunded_at=date.today(),
            refunded_by=setup["user_id"],
        )
    )
    await db_session.commit()

    resp = await client.post(
        f"/api/v1/payments/summary/by-budgets?clinic_id={setup['clinic_id']}",
        headers=auth_headers,
        json={"budget_ids": [str(budget.id)]},
    )
    assert resp.status_code == 200, resp.text
    summary = resp.json()["data"]["summaries"][str(budget.id)]
    assert Decimal(summary["collected"]) == Decimal("150.00"), (
        "the refunded 50 must not still count as collected"
    )
    assert Decimal(summary["pending"]) == Decimal("50.00")
    assert summary["payment_status"] == "partial"


@pytest.mark.asyncio
async def test_patient_summary_debt_is_tax_inclusive(
    client: AsyncClient, auth_headers: dict, db_session: AsyncSession
) -> None:
    setup = await _setup_clinic(db_session, auth_headers, client)

    db_session.add(
        PatientEarnedEntry(
            id=uuid4(),
            clinic_id=setup["clinic_id"],
            patient_id=setup["patient_id"],
            treatment_id=uuid4(),
            amount=Decimal("100.00"),
            vat_rate=Decimal("21.000"),
            performed_at=datetime.now(UTC),
            source_event="test",
        )
    )
    await db_session.commit()

    resp = await client.post(
        f"/api/v1/payments/summary/by-patients?clinic_id={setup['clinic_id']}",
        headers=auth_headers,
        json={"patient_ids": [str(setup["patient_id"])]},
    )
    assert resp.status_code == 200, resp.text
    summary = resp.json()["data"]["summaries"][str(setup["patient_id"])]
    # test_clinic/this fixture's clinic has no organization, so
    # taxation_enabled_for_clinic defaults True (no-org clinics are
    # never affected by the new-organization taxation-off default).
    assert Decimal(summary["debt"]) == Decimal("121.00"), (
        "debt must be tax-inclusive (100 net + 21 VAT), not the bare net amount"
    )


@pytest.mark.asyncio
async def test_patients_with_debt_filter_is_tax_inclusive(
    client: AsyncClient, auth_headers: dict, db_session: AsyncSession
) -> None:
    """GitHub #159: same root cause as the patient-summary debt figure
    above, in ``patient_ids_with_debt`` — a patient who paid exactly the
    net amount of a taxed treatment still owes the VAT and must still
    appear in the "has debt" filter.
    """
    setup = await _setup_clinic(db_session, auth_headers, client)

    db_session.add(
        PatientEarnedEntry(
            id=uuid4(),
            clinic_id=setup["clinic_id"],
            patient_id=setup["patient_id"],
            treatment_id=uuid4(),
            amount=Decimal("100.00"),
            vat_rate=Decimal("21.000"),
            performed_at=datetime.now(UTC),
            source_event="test",
        )
    )
    payment = Payment(
        id=uuid4(),
        clinic_id=setup["clinic_id"],
        patient_id=setup["patient_id"],
        amount=Decimal("100.00"),
        currency="USD",
        base_currency_equivalent=Decimal("100.00"),
        method="cash",
        payment_date=date.today(),
        recorded_by=setup["user_id"],
    )
    db_session.add(payment)
    await db_session.commit()

    resp = await client.get(
        f"/api/v1/payments/filters/patients-with-debt?clinic_id={setup['clinic_id']}",
        headers=auth_headers,
    )
    assert resp.status_code == 200, resp.text
    patient_ids = resp.json()["data"]["patient_ids"]
    assert str(setup["patient_id"]) in patient_ids, (
        "paying the net amount of a taxed treatment leaves the 21 VAT still owed — "
        "a pretax comparison would read this patient as fully settled"
    )


@pytest.mark.asyncio
async def test_pending_charges_is_tax_inclusive(
    client: AsyncClient, auth_headers: dict, db_session: AsyncSession
) -> None:
    """GitHub #159: same root cause in ``compute_pending_charges`` — a
    payment equal to an entry's net amount must leave its VAT portion
    reported as pending, not silently absorbed.
    """
    setup = await _setup_clinic(db_session, auth_headers, client)

    db_session.add(
        PatientEarnedEntry(
            id=uuid4(),
            clinic_id=setup["clinic_id"],
            patient_id=setup["patient_id"],
            treatment_id=uuid4(),
            amount=Decimal("100.00"),
            vat_rate=Decimal("21.000"),
            performed_at=datetime.now(UTC),
            source_event="test",
        )
    )
    payment = Payment(
        id=uuid4(),
        clinic_id=setup["clinic_id"],
        patient_id=setup["patient_id"],
        amount=Decimal("100.00"),
        currency="USD",
        base_currency_equivalent=Decimal("100.00"),
        method="cash",
        payment_date=date.today(),
        recorded_by=setup["user_id"],
    )
    db_session.add(payment)
    await db_session.commit()

    resp = await client.get(
        f"/api/v1/payments/patients/{setup['patient_id']}/pending-charges"
        f"?clinic_id={setup['clinic_id']}",
        headers=auth_headers,
    )
    assert resp.status_code == 200, resp.text
    pending = resp.json()["data"]
    assert len(pending) == 1
    assert Decimal(pending[0]["amount"]) == Decimal("21.00")


@pytest.mark.asyncio
async def test_clinic_wide_receivable_total_is_tax_inclusive(
    client: AsyncClient, auth_headers: dict, db_session: AsyncSession
) -> None:
    """GitHub #159: same root cause in ``PaymentReportsService._patient_totals``
    (feeding ``/reports/summary``'s ``clinic_receivable_total``)."""
    setup = await _setup_clinic(db_session, auth_headers, client)

    db_session.add(
        PatientEarnedEntry(
            id=uuid4(),
            clinic_id=setup["clinic_id"],
            patient_id=setup["patient_id"],
            treatment_id=uuid4(),
            amount=Decimal("100.00"),
            vat_rate=Decimal("21.000"),
            performed_at=datetime.now(UTC),
            source_event="test",
        )
    )
    payment = Payment(
        id=uuid4(),
        clinic_id=setup["clinic_id"],
        patient_id=setup["patient_id"],
        amount=Decimal("100.00"),
        currency="USD",
        base_currency_equivalent=Decimal("100.00"),
        method="cash",
        payment_date=date.today(),
        recorded_by=setup["user_id"],
    )
    db_session.add(payment)
    await db_session.commit()

    resp = await client.get(
        "/api/v1/payments/reports/summary"
        f"?clinic_id={setup['clinic_id']}"
        f"&date_from={date.today().isoformat()}&date_to={date.today().isoformat()}",
        headers=auth_headers,
    )
    assert resp.status_code == 200, resp.text
    summary = resp.json()["data"]
    assert Decimal(summary["clinic_receivable_total"]) == Decimal("21.00")
