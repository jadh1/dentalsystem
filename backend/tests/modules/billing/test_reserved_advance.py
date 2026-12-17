"""SET-01 (financial architecture program F4): reserved advances.

An on-account allocation earmarked for one specific future budget must
be excluded from Available Unrestricted Credit and from the general
FIFO sweep — it applies only once its named budget is actually billed.
Fixture pattern mirrors test_payment_bridge.py's own helpers.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from uuid import uuid4

import pytest
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth.models import Clinic, User
from app.modules.billing.models import Invoice, InvoiceItem, InvoiceSeries
from app.modules.budget.models import Budget
from app.modules.patients.models import Patient

TODAY = date.today().isoformat()


async def _user_id(db: AsyncSession):
    return (await db.execute(select(User))).scalars().first().id


async def _budget(db: AsyncSession, clinic: Clinic, patient: Patient, total: str) -> Budget:
    budget = Budget(
        id=uuid4(),
        clinic_id=clinic.id,
        patient_id=patient.id,
        budget_number=f"PRES-{uuid4().hex[:6]}",
        status="accepted",
        valid_from=date.today(),
        created_by=await _user_id(db),
        total=Decimal(total),
    )
    db.add(budget)
    await db.commit()
    return budget


async def _draft_invoice(
    db: AsyncSession, clinic: Clinic, patient: Patient, total: str, budget: Budget | None
) -> Invoice:
    if not (
        await db.execute(select(InvoiceSeries.id).where(InvoiceSeries.clinic_id == clinic.id))
    ).first():
        db.add(
            InvoiceSeries(
                id=uuid4(),
                clinic_id=clinic.id,
                prefix="FAC",
                series_type="invoice",
                is_default=True,
            )
        )
    inv = Invoice(
        id=uuid4(),
        clinic_id=clinic.id,
        patient_id=patient.id,
        status="draft",
        billing_name="Cliente Test",
        billing_tax_id="B12345678",
        subtotal=Decimal(total),
        total=Decimal(total),
        created_by=await _user_id(db),
        budget_id=budget.id if budget else None,
    )
    db.add(inv)
    await db.flush()
    db.add(
        InvoiceItem(
            id=uuid4(),
            clinic_id=clinic.id,
            invoice_id=inv.id,
            description="Servicio",
            unit_price=Decimal(total),
            quantity=1,
            vat_rate=0.0,
            line_subtotal=Decimal(total),
            line_tax=Decimal("0.00"),
            line_total=Decimal(total),
            display_order=0,
        )
    )
    await db.commit()
    return inv


async def _issue(client: AsyncClient, headers: dict, invoice_id) -> None:
    r = await client.post(f"/api/v1/billing/invoices/{invoice_id}/issue", json={}, headers=headers)
    assert r.status_code == 200, r.text


async def _pay(client: AsyncClient, headers: dict, patient_id, allocations: list[dict]) -> dict:
    amount = sum(Decimal(a["amount"]) for a in allocations)
    r = await client.post(
        "/api/v1/payments",
        json={
            "patient_id": str(patient_id),
            "amount": str(amount),
            "method": "cash",
            "payment_date": TODAY,
            "allocations": allocations,
        },
        headers=headers,
    )
    assert r.status_code == 201, r.text
    return r.json()["data"]


async def _receivable(client: AsyncClient, headers: dict, patient_id) -> dict:
    r = await client.get(
        f"/api/v1/billing/patients/{patient_id}/receivable-summary", headers=headers
    )
    assert r.status_code == 200, r.text
    return r.json()["data"]


@pytest.mark.asyncio
async def test_reserved_advance_excluded_from_available_credit(
    client: AsyncClient,
    auth_headers: dict,
    test_clinic: Clinic,
    test_patient: Patient,
    db_session: AsyncSession,
) -> None:
    budget = await _budget(db_session, test_clinic, test_patient, "200.00")

    await _pay(
        client,
        auth_headers,
        test_patient.id,
        [
            {
                "target_type": "on_account",
                "amount": "150.00",
                "reserved_for_budget_id": str(budget.id),
            }
        ],
    )

    summary = await _receivable(client, auth_headers, test_patient.id)
    assert Decimal(summary["reserved_advance"]) == Decimal("150.00")
    assert Decimal(summary["available_credit"]) == Decimal("0.00"), (
        "reserved money must not count as spendable unrestricted credit"
    )

    ledger = (
        await client.get(
            f"/api/v1/payments/patients/{test_patient.id}/ledger", headers=auth_headers
        )
    ).json()["data"]
    assert Decimal(ledger["on_account_balance"]) == Decimal("150.00"), (
        "still a real on-account allocation — reserved_advance narrows what's spendable, "
        "it doesn't remove the money from the account"
    )
    assert Decimal(ledger["reserved_advance"]) == Decimal("150.00")


@pytest.mark.asyncio
async def test_reserved_advance_released_and_applied_when_its_budget_is_billed(
    client: AsyncClient,
    auth_headers: dict,
    test_clinic: Clinic,
    test_patient: Patient,
    db_session: AsyncSession,
) -> None:
    budget = await _budget(db_session, test_clinic, test_patient, "200.00")
    await _pay(
        client,
        auth_headers,
        test_patient.id,
        [
            {
                "target_type": "on_account",
                "amount": "150.00",
                "reserved_for_budget_id": str(budget.id),
            }
        ],
    )

    inv = await _draft_invoice(db_session, test_clinic, test_patient, "200.00", budget)
    await _issue(client, auth_headers, inv.id)

    invj = (await client.get(f"/api/v1/billing/invoices/{inv.id}", headers=auth_headers)).json()[
        "data"
    ]
    assert (invj["status"], Decimal(str(invj["total_paid"]))) == ("partial", Decimal("150.00")), (
        "billing the named budget must release and apply the reserved advance via the "
        "existing FIFO sweep"
    )

    summary = await _receivable(client, auth_headers, test_patient.id)
    assert Decimal(summary["reserved_advance"]) == Decimal("0.00"), (
        "released on issue — no longer sitting as a reservation"
    )


@pytest.mark.asyncio
async def test_reserved_advance_does_not_apply_to_a_different_budgets_invoice(
    client: AsyncClient,
    auth_headers: dict,
    test_clinic: Clinic,
    test_patient: Patient,
    db_session: AsyncSession,
) -> None:
    """A reservation applies only to its own named target — billing an
    unrelated budget must never pull it in."""
    reserved_budget = await _budget(db_session, test_clinic, test_patient, "200.00")
    other_budget = await _budget(db_session, test_clinic, test_patient, "100.00")
    await _pay(
        client,
        auth_headers,
        test_patient.id,
        [
            {
                "target_type": "on_account",
                "amount": "150.00",
                "reserved_for_budget_id": str(reserved_budget.id),
            }
        ],
    )

    other_invoice = await _draft_invoice(
        db_session, test_clinic, test_patient, "100.00", other_budget
    )
    await _issue(client, auth_headers, other_invoice.id)

    invj = (
        await client.get(f"/api/v1/billing/invoices/{other_invoice.id}", headers=auth_headers)
    ).json()["data"]
    assert (invj["status"], Decimal(str(invj["total_paid"]))) == ("issued", Decimal("0.00"))

    summary = await _receivable(client, auth_headers, test_patient.id)
    assert Decimal(summary["reserved_advance"]) == Decimal("150.00"), (
        "still reserved — the billed budget was not its named target"
    )


@pytest.mark.asyncio
async def test_reserved_for_budget_id_rejected_on_a_budget_allocation(
    client: AsyncClient,
    auth_headers: dict,
    test_clinic: Clinic,
    test_patient: Patient,
    db_session: AsyncSession,
) -> None:
    budget = await _budget(db_session, test_clinic, test_patient, "100.00")
    r = await client.post(
        "/api/v1/payments",
        json={
            "patient_id": str(test_patient.id),
            "amount": "50.00",
            "method": "cash",
            "payment_date": TODAY,
            "allocations": [
                {
                    "target_type": "budget",
                    "target_id": str(budget.id),
                    "amount": "50.00",
                    "reserved_for_budget_id": str(budget.id),
                }
            ],
        },
        headers=auth_headers,
    )
    assert r.status_code == 422, r.text
