"""GitHub #187: a reserved advance must not stay stuck once its named
budget becomes terminal without ever being billed (rejected, cancelled,
or expired) — the only existing release path fires on the budget's own
first invoice issue, which never happens for these three.
"""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from uuid import uuid4

import pytest
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth.models import Clinic, ClinicMembership
from app.modules.budget.models import Budget
from app.modules.budget.workflow import BudgetWorkflowService
from app.modules.patients.models import Patient
from app.modules.payments.models import PaymentAllocation


async def _setup_clinic(db: AsyncSession, auth_headers: dict, client: AsyncClient) -> dict:
    me = await client.get("/api/v1/auth/me", headers=auth_headers)
    user_id = me.json()["data"]["user"]["id"]

    clinic = Clinic(
        id=uuid4(),
        name="Reserved-Release Clinic",
        tax_id="A28000111",
        timezone="Europe/Madrid",
        currency="EUR",
        settings={},
    )
    db.add(clinic)
    await db.flush()
    db.add(ClinicMembership(id=uuid4(), clinic_id=clinic.id, user_id=user_id, role="admin"))

    patient = Patient(id=uuid4(), clinic_id=clinic.id, first_name="Reserva", last_name="Test")
    db.add(patient)
    await db.commit()

    return {
        "clinic_id": str(clinic.id),
        "user_id": user_id,
        "patient_id": str(patient.id),
    }


async def _budget(db: AsyncSession, clinic_id: str, patient_id: str, user_id: str, **kw) -> Budget:
    budget = Budget(
        id=uuid4(),
        clinic_id=clinic_id,
        patient_id=patient_id,
        budget_number=f"PRES-REL-{uuid4().hex[:6]}",
        version=1,
        status=kw.pop("status", "sent"),
        valid_from=date.today(),
        created_by=user_id,
        subtotal=Decimal("500.00"),
        total_discount=Decimal("0"),
        total_tax=Decimal("0"),
        total=Decimal("500.00"),
        **kw,
    )
    db.add(budget)
    await db.commit()
    await db.refresh(budget)
    return budget


async def _reserve(
    client: AsyncClient, auth_headers: dict, clinic_id: str, patient_id: str, budget_id: str
) -> str:
    resp = await client.post(
        f"/api/v1/payments?clinic_id={clinic_id}",
        headers=auth_headers,
        json={
            "patient_id": patient_id,
            "amount": "150.00",
            "method": "cash",
            "payment_date": date.today().isoformat(),
            "allocations": [
                {
                    "target_type": "on_account",
                    "amount": "150.00",
                    "reserved_for_budget_id": budget_id,
                }
            ],
        },
    )
    assert resp.status_code == 201, resp.text
    return resp.json()["data"]["id"]


async def _reservation_row(db: AsyncSession, payment_id: str) -> PaymentAllocation:
    row = (
        await db.execute(
            select(PaymentAllocation).where(PaymentAllocation.payment_id == payment_id)
        )
    ).scalar_one()
    return row


@pytest.mark.asyncio
async def test_rejecting_budget_releases_its_reservation(
    client: AsyncClient, auth_headers: dict, db_session: AsyncSession
):
    setup = await _setup_clinic(db_session, auth_headers, client)
    budget = await _budget(db_session, setup["clinic_id"], setup["patient_id"], setup["user_id"])
    payment_id = await _reserve(
        client, auth_headers, setup["clinic_id"], setup["patient_id"], str(budget.id)
    )

    row = await _reservation_row(db_session, payment_id)
    assert row.reserved_for_budget_id == budget.id

    await BudgetWorkflowService.reject_budget(db_session, budget, reason="Patient declined")
    await db_session.commit()

    db_session.expire_all()
    row = await _reservation_row(db_session, payment_id)
    assert row.reserved_for_budget_id is None
    assert row.target_type == "on_account"


@pytest.mark.asyncio
async def test_cancelling_budget_releases_its_reservation(
    client: AsyncClient, auth_headers: dict, db_session: AsyncSession
):
    setup = await _setup_clinic(db_session, auth_headers, client)
    budget = await _budget(
        db_session, setup["clinic_id"], setup["patient_id"], setup["user_id"], status="accepted"
    )
    payment_id = await _reserve(
        client, auth_headers, setup["clinic_id"], setup["patient_id"], str(budget.id)
    )

    await BudgetWorkflowService.cancel_budget(
        db_session, budget, cancelled_by=setup["user_id"], reason="Renegotiated"
    )
    await db_session.commit()

    db_session.expire_all()
    row = await _reservation_row(db_session, payment_id)
    assert row.reserved_for_budget_id is None


@pytest.mark.asyncio
async def test_expiring_budget_releases_its_reservation(
    client: AsyncClient, auth_headers: dict, db_session: AsyncSession
):
    setup = await _setup_clinic(db_session, auth_headers, client)
    budget = await _budget(
        db_session,
        setup["clinic_id"],
        setup["patient_id"],
        setup["user_id"],
        status="sent",
        valid_until=(datetime.now(UTC) - timedelta(days=1)).date(),
    )
    payment_id = await _reserve(
        client, auth_headers, setup["clinic_id"], setup["patient_id"], str(budget.id)
    )

    # check_expired_budgets flushes the status change in this session,
    # then the subscriber opens its OWN session (budget.expired isn't
    # published transactionally) — commit first so that session can see it.
    await db_session.commit()
    await BudgetWorkflowService.check_expired_budgets(db_session, budget.clinic_id)
    await db_session.commit()

    # Give the subscriber's own async session a moment to land — event_bus
    # awaits handlers inline, so by the time publish() returns the release
    # has already committed in its own session; no sleep needed.
    db_session.expire_all()
    row = await _reservation_row(db_session, payment_id)
    assert row.reserved_for_budget_id is None, (
        "the automatic expiry sweep must release the reservation just like "
        "an explicit reject/cancel"
    )
