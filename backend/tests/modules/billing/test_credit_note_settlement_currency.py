"""GitHub #76 (DF-75): credit-note settlement refunds must be recorded
and capped in the ORIGINAL payment's own currency, not the invoice's
(generally base) currency. ``settlement.py``'s ``refund_payment`` call
sites were passing the settlement portion's amount straight through —
at 100,000 LBP per USD, a USD 40 refund against a 4,000,000 LBP
payment was recorded (and capped) as 40.00 LBP instead of its real
4,000,000 LBP equivalent.

Fixture setup mirrors test_currency_selection.py's own
Organization/User/Clinic/Patient recipe (secondary currency + exchange
rate row) combined with test_reserved_advance.py's budget/invoice
helpers, since this needs both a configured secondary currency AND a
real invoice a credit note can be raised against.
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


def _headers(user: User) -> dict[str, str]:
    token = create_access_token(user.id, token_version=user.token_version)
    return {"Authorization": f"Bearer {token}"}


async def _setup(db: AsyncSession) -> dict:
    org = Organization(
        id=uuid4(),
        name="Settlement Currency Test Org",
        base_currency="USD",
        secondary_currency="LBP",
    )
    db.add(org)
    await db.flush()

    db.add(
        OrganizationExchangeRateHistory(
            id=uuid4(),
            organization_id=org.id,
            base_currency="USD",
            secondary_currency="LBP",
            rate=Decimal("100000"),
            effective_from=datetime.now(UTC),
        )
    )

    user = User(
        id=uuid4(),
        email=f"settlecur-{uuid4().hex[:8]}@example.com",
        password_hash=hash_password("Str0ngPassw0rd!!"),
        first_name="SettleCur",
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
        name="Settlement Currency Test Clinic",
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
        first_name="SettleCur",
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


async def _pay_lbp_into_budget(client: AsyncClient, ctx: dict, budget_id, base_amount: str) -> dict:
    lbp_amount = str(Decimal(base_amount) * Decimal("100000"))
    r = await client.post(
        f"/api/v1/payments?clinic_id={ctx['clinic_id']}",
        headers=ctx["headers"],
        json={
            "patient_id": ctx["patient_id"],
            "amount": lbp_amount,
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


@pytest.mark.asyncio
async def test_refund_settlement_converts_base_amount_to_the_payments_own_currency(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    """A USD 40 credit note refunded against a 4,000,000 LBP payment
    must record (and be capped at) 4,000,000 LBP -- not 40.00 LBP."""
    ctx = await _setup(db_session)
    budget, inv = await _budget_with_invoice(db_session, ctx, "40.00")
    payment = await _pay_lbp_into_budget(client, ctx, budget.id, "40.00")
    await _issue(client, ctx, inv.id)

    invj = (await client.get(f"/api/v1/billing/invoices/{inv.id}", headers=ctx["headers"])).json()[
        "data"
    ]
    assert invj["status"] == "paid", invj

    credit_note = await _credit_note(client, ctx, inv.id)

    r = await client.post(
        f"/api/v1/billing/invoices/{credit_note['id']}/settlement",
        json={
            "portions": [
                {"settlement_type": "refund", "amount": "40.00", "payment_id": payment["id"]}
            ]
        },
        headers=ctx["headers"],
    )
    assert r.status_code == 201, r.text
    assert r.json()["data"][0]["status"] == "executed"

    # GitHub #378: the shared-session `client` fixture can leave `payment`'s
    # `.refunds` collection cached from an earlier load, stale relative to
    # the refund just inserted by the settlement call above (conftest.py's
    # own documented caveat for this fixture — same established idiom as
    # test_remove_budget_item and others).
    db_session.expire_all()
    refunds = (
        await client.get(f"/api/v1/payments/{payment['id']}/refunds", headers=ctx["headers"])
    ).json()["data"]
    assert len(refunds) == 1
    assert Decimal(str(refunds[0]["amount"])) == Decimal("4000000.00"), (
        "the refund must be recorded in the payment's own currency (LBP), not the invoice's "
        "base-currency amount passed through unconverted"
    )


@pytest.mark.asyncio
async def test_pending_settlement_execution_converts_base_amount_to_the_payments_own_currency(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    """Same conversion, via the 'pending' -> execute path (execute_pending_settlement
    has its own, separate refund_payment call site)."""
    ctx = await _setup(db_session)
    budget, inv = await _budget_with_invoice(db_session, ctx, "40.00")
    payment = await _pay_lbp_into_budget(client, ctx, budget.id, "40.00")
    await _issue(client, ctx, inv.id)

    credit_note = await _credit_note(client, ctx, inv.id)

    r = await client.post(
        f"/api/v1/billing/invoices/{credit_note['id']}/settlement",
        json={
            "portions": [
                {"settlement_type": "pending", "amount": "40.00", "payment_id": payment["id"]}
            ]
        },
        headers=ctx["headers"],
    )
    assert r.status_code == 201, r.text
    portion_id = r.json()["data"][0]["id"]

    execute = await client.post(
        f"/api/v1/billing/settlement-portions/{portion_id}/execute",
        json={"method": "cash"},
        headers=ctx["headers"],
    )
    assert execute.status_code == 200, execute.text

    # GitHub #378: see the matching comment in the 'refund' test above.
    db_session.expire_all()
    refunds = (
        await client.get(f"/api/v1/payments/{payment['id']}/refunds", headers=ctx["headers"])
    ).json()["data"]
    assert len(refunds) == 1
    assert Decimal(str(refunds[0]["amount"])) == Decimal("4000000.00")


@pytest.mark.asyncio
async def test_refund_settlement_correctly_reopens_the_invoice_balance(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    """``compute_paid_summary``'s proportional-refund-netting ratio
    (``refunded * imputed / full_amount``) is only dimensionally valid
    when ``refunded`` (``Refund.amount``) and ``full_amount``
    (``Payment.amount``) are in the same, native-payment currency --
    which is exactly what the #76 fix guarantees. Before the fix,
    ``refunded`` stayed in base-currency units, so a full LBP-funded
    refund barely moved the ratio at all: the original invoice would
    stay reported as fully paid despite having just been fully
    refunded. After the fix, a full refund must genuinely reopen the
    invoice's balance."""
    ctx = await _setup(db_session)
    budget, inv = await _budget_with_invoice(db_session, ctx, "40.00")
    payment = await _pay_lbp_into_budget(client, ctx, budget.id, "40.00")
    await _issue(client, ctx, inv.id)

    credit_note = await _credit_note(client, ctx, inv.id)

    r = await client.post(
        f"/api/v1/billing/invoices/{credit_note['id']}/settlement",
        json={
            "portions": [
                {"settlement_type": "refund", "amount": "40.00", "payment_id": payment["id"]}
            ]
        },
        headers=ctx["headers"],
    )
    assert r.status_code == 201, r.text

    after = (await client.get(f"/api/v1/billing/invoices/{inv.id}", headers=ctx["headers"])).json()[
        "data"
    ]
    assert Decimal(str(after["total_paid"])) == Decimal("0.00"), (
        "the full 40.00 must be recognized as refunded, not left at ~40.00 due to a "
        "unit-mismatched ratio"
    )
    assert Decimal(str(after["balance_due"])) == Decimal("40.00")
