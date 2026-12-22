"""Regression coverage for GitHub #168, #173, #182, #186 — the
credit-note settlement / refund-reservation cluster.

Fixture shape borrows directly from ``test_credit_note_settlement_
currency.py`` (Organization/User/Clinic/Patient + budget/invoice
helpers) since every one of these needs a real invoice a credit note
can be raised and settled against, and #168 specifically needs an FX
payment at the ticket's own exchange rate.
"""

from __future__ import annotations

from datetime import UTC, date, datetime
from decimal import Decimal
from uuid import uuid4

import pytest
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth.models import (
    Clinic,
    ClinicMembership,
    Organization,
    OrganizationExchangeRateHistory,
    OrganizationMembership,
    Role,
    User,
)
from app.core.auth.service import create_access_token, hash_password
from app.modules.billing.models import Invoice, InvoiceItem, InvoiceSeries
from app.modules.budget.models import Budget
from app.modules.patients.models import Patient

TODAY = date.today().isoformat()
RATE = Decimal("89500")  # the ticket's own worked rate


def _headers(user: User) -> dict[str, str]:
    token = create_access_token(user.id, token_version=user.token_version)
    return {"Authorization": f"Bearer {token}"}


async def _setup(db: AsyncSession, *, secondary_currency: str = "LBP") -> dict:
    org = Organization(
        id=uuid4(),
        name="Reservation Cluster Test Org",
        base_currency="USD",
        secondary_currency=secondary_currency,
    )
    db.add(org)
    await db.flush()

    db.add(
        OrganizationExchangeRateHistory(
            id=uuid4(),
            organization_id=org.id,
            base_currency="USD",
            secondary_currency=secondary_currency,
            rate=RATE,
            effective_from=datetime.now(UTC),
        )
    )

    user = User(
        id=uuid4(),
        email=f"resv-{uuid4().hex[:8]}@example.com",
        password_hash=hash_password("Str0ngPassw0rd!!"),
        first_name="Resv",
        last_name="Tester",
    )
    db.add(user)
    await db.flush()

    role = (
        await db.execute(select(Role).where(Role.name == "org_admin", Role.scope == "organization"))
    ).scalar_one()
    db.add(
        OrganizationMembership(id=uuid4(), user_id=user.id, organization_id=org.id, role_id=role.id)
    )

    clinic = Clinic(
        id=uuid4(),
        name="Reservation Cluster Test Clinic",
        tax_id=f"B{uuid4().int % 10**8:08d}",
        organization_id=org.id,
        address={},
        settings={},
    )
    db.add(clinic)
    await db.flush()
    db.add(ClinicMembership(id=uuid4(), user_id=user.id, clinic_id=clinic.id, role="admin"))

    patient = Patient(
        id=uuid4(),
        clinic_id=clinic.id,
        first_name="Resv",
        last_name="Patient",
        billing_tax_id=f"X{uuid4().int % 10**7:07d}Z",
    )
    db.add(patient)

    db.add(
        InvoiceSeries(
            id=uuid4(), clinic_id=clinic.id, prefix="FAC", series_type="invoice", is_default=True
        )
    )
    db.add(
        InvoiceSeries(
            id=uuid4(),
            clinic_id=clinic.id,
            prefix="RECT",
            series_type="credit_note",
            is_default=True,
        )
    )
    await db.commit()

    return {
        "headers": _headers(user),
        "clinic": clinic,
        "patient": patient,
        "clinic_id": str(clinic.id),
        "patient_id": str(patient.id),
    }


async def _budget_with_invoice(db: AsyncSession, ctx: dict, total: str) -> tuple[Budget, Invoice]:
    clinic: Clinic = ctx["clinic"]
    patient: Patient = ctx["patient"]
    created_by = (await db.execute(select(User))).scalars().first().id
    budget = Budget(
        id=uuid4(),
        clinic_id=clinic.id,
        patient_id=patient.id,
        budget_number=f"PRES-{uuid4().hex[:6]}",
        status="accepted",
        valid_from=date.today(),
        created_by=created_by,
        total=Decimal(total),
    )
    db.add(budget)
    await db.flush()

    inv = Invoice(
        id=uuid4(),
        clinic_id=clinic.id,
        patient_id=patient.id,
        status="draft",
        billing_name="Cliente Test",
        billing_tax_id="B12345678",
        subtotal=Decimal(total),
        total=Decimal(total),
        created_by=created_by,
        budget_id=budget.id,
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
    return budget, inv


async def _issue(client: AsyncClient, ctx: dict, invoice_id) -> dict:
    r = await client.post(
        f"/api/v1/billing/invoices/{invoice_id}/issue", json={}, headers=ctx["headers"]
    )
    assert r.status_code == 200, r.text
    return r.json()["data"]


async def _pay_native_into_budget(
    client: AsyncClient, ctx: dict, budget_id, native_amount: str, base_amount: str
) -> dict:
    r = await client.post(
        f"/api/v1/payments?clinic_id={ctx['clinic_id']}",
        headers=ctx["headers"],
        json={
            "patient_id": ctx["patient_id"],
            "amount": native_amount,
            "currency": "LBP",
            "method": "cash",
            "payment_date": TODAY,
            "allocations": [
                {"target_type": "budget", "target_id": str(budget_id), "amount": base_amount}
            ],
        },
    )
    assert r.status_code == 201, r.text
    return r.json()["data"]


async def _credit_note(client: AsyncClient, ctx: dict, invoice_id) -> dict:
    r = await client.post(
        f"/api/v1/billing/invoices/{invoice_id}/credit-note",
        json={"reason": "error"},
        headers=ctx["headers"],
    )
    assert r.status_code == 201, r.text
    return await _issue(client, ctx, r.json()["data"]["id"])


# ---------------------------------------------------------------- #168
# A full refund's base->native round trip can land a few native units
# on either side of the payment's real remaining balance.


@pytest.mark.asyncio
async def test_full_refund_exceeding_the_native_cap_by_rounding_snaps_to_exact_balance(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    """100,000 LBP @ 89,500 -> base equivalent 1.12 USD -> converted back
    at settlement time: 1.12 * 89,500 = 100,240 LBP, 240 MORE than the
    payment's real 100,000 LBP balance. Independently verified:
    Decimal("100000") / Decimal("89500") quantized to 2dp is 1.12, and
    Decimal("1.12") * Decimal("89500") is exactly 100240.00 -- the
    ticket's own numbers, not derived from the code under test.
    """
    base_equiv = (Decimal("100000") / RATE).quantize(Decimal("0.01"))
    assert base_equiv == Decimal("1.12")
    assert (base_equiv * RATE) == Decimal("100240.00")

    ctx = await _setup(db_session)
    budget, inv = await _budget_with_invoice(db_session, ctx, str(base_equiv))
    payment = await _pay_native_into_budget(client, ctx, budget.id, "100000", str(base_equiv))
    await _issue(client, ctx, inv.id)

    credit_note = await _credit_note(client, ctx, inv.id)
    r = await client.post(
        f"/api/v1/billing/invoices/{credit_note['id']}/settlement",
        json={
            "portions": [
                {
                    "settlement_type": "refund",
                    "amount": str(base_equiv),
                    "payment_id": payment["id"],
                }
            ]
        },
        headers=ctx["headers"],
    )
    assert r.status_code == 201, r.text

    db_session.expire_all()
    refunds = (
        await client.get(f"/api/v1/payments/{payment['id']}/refunds", headers=ctx["headers"])
    ).json()["data"]
    assert len(refunds) == 1
    # Must snap to the EXACT native balance (100000), never 100240
    # (over the cap) and never rejected outright.
    assert Decimal(str(refunds[0]["amount"])) == Decimal("100000.000")


@pytest.mark.asyncio
async def test_full_refund_leaving_a_native_remainder_by_rounding_snaps_to_exact_balance(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    """1,000,000 LBP @ 89,500 -> base equivalent 11.17 USD -> converted
    back: 11.17 * 89,500 = 999,715 LBP, 285 LESS than the payment's real
    1,000,000 LBP balance -- a final refund must not strand those 285.
    """
    base_equiv = (Decimal("1000000") / RATE).quantize(Decimal("0.01"))
    assert base_equiv == Decimal("11.17")
    assert (base_equiv * RATE) == Decimal("999715.00")

    ctx = await _setup(db_session)
    budget, inv = await _budget_with_invoice(db_session, ctx, str(base_equiv))
    payment = await _pay_native_into_budget(client, ctx, budget.id, "1000000", str(base_equiv))
    await _issue(client, ctx, inv.id)

    credit_note = await _credit_note(client, ctx, inv.id)
    r = await client.post(
        f"/api/v1/billing/invoices/{credit_note['id']}/settlement",
        json={
            "portions": [
                {
                    "settlement_type": "refund",
                    "amount": str(base_equiv),
                    "payment_id": payment["id"],
                }
            ]
        },
        headers=ctx["headers"],
    )
    assert r.status_code == 201, r.text

    db_session.expire_all()
    refunds = (
        await client.get(f"/api/v1/payments/{payment['id']}/refunds", headers=ctx["headers"])
    ).json()["data"]
    assert len(refunds) == 1
    assert Decimal(str(refunds[0]["amount"])) == Decimal("1000000.000"), (
        "the final refund must drain the payment exactly, not strand 285 LBP unrefunded"
    )


# ---------------------------------------------------------------- #173


@pytest.mark.asyncio
async def test_reduction_cannot_exceed_the_unpaid_principal(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    """100 invoice, 80 paid (unpaid headroom = 20). A 50 'reduction'
    portion must be rejected -- not silently drive the original
    invoice to a negative balance."""
    ctx = await _setup(db_session, secondary_currency="EUR")
    budget, inv = await _budget_with_invoice(db_session, ctx, "100.00")
    await _issue(client, ctx, inv.id)
    # Pay 80 directly against the invoice via the manual invoice-payment
    # endpoint (budget-linked invoices also accept direct payments).
    r = await client.post(
        f"/api/v1/billing/invoices/{inv.id}/payments",
        json={"amount": "80.00", "method": "cash", "payment_date": TODAY},
        headers=ctx["headers"],
    )
    assert r.status_code == 201, r.text
    payment = r.json()["data"]

    # A FULL credit note (value -100) must settle via portions summing
    # to exactly 100: 50 reduction (more than the real 20 unpaid
    # headroom) + 50 refund against the payment. The sum-matches-value
    # check alone would accept this; the #173 fix must reject it on the
    # reduction-vs-unpaid-headroom cap specifically.
    credit_note = await _credit_note(client, ctx, inv.id)
    r = await client.post(
        f"/api/v1/billing/invoices/{credit_note['id']}/settlement",
        json={
            "portions": [
                {"settlement_type": "reduction", "amount": "50.00"},
                {
                    "settlement_type": "refund",
                    "amount": "50.00",
                    "payment_id": payment["id"],
                },
            ]
        },
        headers=ctx["headers"],
    )
    assert r.status_code == 400, r.text

    after = (await client.get(f"/api/v1/billing/invoices/{inv.id}", headers=ctx["headers"])).json()[
        "data"
    ]
    assert Decimal(str(after["balance_due"])) == Decimal("20.00"), (
        "rejected reduction must leave the original invoice's balance unchanged"
    )
