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
from uuid import UUID, uuid4

import pytest
from httpx import AsyncClient
from sqlalchemy import func, select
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
from app.modules.billing.models import Invoice, InvoiceItem, InvoicePayment, InvoiceSeries
from app.modules.billing.service import InvoiceService
from app.modules.billing.settlement import build_reversal_settlement_portions, create_settlement
from app.modules.budget.models import Budget
from app.modules.patients.models import Patient
from app.modules.payments.models import Payment, Refund

ZERO = Decimal("0.00")

TODAY = date.today().isoformat()


def _headers(user: User) -> dict[str, str]:
    token = create_access_token(user.id, token_version=user.token_version)
    return {"Authorization": f"Bearer {token}"}


async def _setup(db: AsyncSession, *, rate: str = "100000") -> dict:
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
            rate=Decimal(rate),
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


async def _native_payment_into_invoice(
    db: AsyncSession, ctx: dict, inv: Invoice, native_amount: str, base_equivalent: str, rate: str
) -> Payment:
    """Direct construction (bypassing the HTTP endpoint) so the native
    amount, its base-currency equivalent, and the frozen fx_rate_applied
    are each exactly what the test chooses - needed to pin the precise
    worked examples from GitHub #168 rather than relying on whatever a
    fresh conversion happens to compute."""
    created_by = (await db.execute(select(User))).scalars().first().id
    payment = Payment(
        id=uuid4(),
        clinic_id=ctx["clinic"].id,
        patient_id=ctx["patient"].id,
        amount=Decimal(native_amount),
        currency="LBP",
        base_currency_equivalent=Decimal(base_equivalent),
        fx_rate_applied=Decimal(rate),
        method="cash",
        payment_date=date.today(),
        recorded_by=created_by,
    )
    db.add(payment)
    await db.flush()
    db.add(
        InvoicePayment(
            id=uuid4(),
            clinic_id=ctx["clinic"].id,
            invoice_id=inv.id,
            payment_id=payment.id,
            amount=Decimal(base_equivalent),
            created_by=created_by,
        )
    )
    await db.commit()
    return payment


@pytest.mark.asyncio
async def test_automatic_reversal_refunds_the_exact_native_headroom_on_overshoot(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    """GitHub #168: at 89,500 LBP/USD, a 100,000 LBP payment's base
    equivalent rounds UP to 1.12 USD (true value 1.1173...). Converting
    that 1.12 back to native for execution (the old code path) gives
    100,240 LBP - 240 MORE than the payment ever held, which
    refund_payment's own cap correctly rejects. The automatic FIN-13
    reversal flow (build_reversal_settlement_portions + create_settlement,
    the exact pair events.py calls together) must settle this without
    error, refunding exactly 100,000 LBP - not fail, and not overshoot.

    Invoice issuance and credit-note creation go through HTTP (like
    every other test in this file) - direct service calls on a bare
    db_session object need every relationship the service touches
    (invoice.clinic.organization, etc.) pre-eager-loaded exactly the
    way the real request's ClinicContext dependency does, which this
    fixture doesn't replicate; the HTTP layer already does it
    correctly. Only the two functions under test here - which the
    real on_treatment_reversed handler also calls directly, never via
    HTTP - are called as plain service functions.
    """
    ctx = await _setup(db_session, rate="89500")
    clinic_id = UUID(ctx["clinic_id"])
    budget, inv = await _budget_with_invoice(db_session, ctx, "1.12")
    payment = await _native_payment_into_invoice(db_session, ctx, inv, "100000", "1.12", "89500")
    payment_id = payment.id
    invoice_id = inv.id
    await _issue(client, ctx, invoice_id)
    credit_note_data = await _credit_note(client, ctx, invoice_id)
    credit_note_id = UUID(credit_note_data["id"])

    # Capture every id needed below as a plain value before expiring -
    # touching an already-expired ORM attribute (even `.id`) triggers an
    # implicit reload this fixture's session can't do outside a request.
    created_by = (await db_session.execute(select(User))).scalars().first().id
    db_session.expire_all()
    inv = await InvoiceService.get_invoice(db_session, clinic_id, invoice_id)
    credit_note = await InvoiceService.get_invoice(db_session, clinic_id, credit_note_id)

    portions = await build_reversal_settlement_portions(
        db_session,
        clinic_id=clinic_id,
        original_invoice=inv,
        credit_note_value=-credit_note.total,
        settlement_preference="refund",
    )
    assert any(p.get("drain_full_native_headroom") for p in portions), (
        "the only payment is fully drained by this reversal - must be flagged"
    )

    created = await create_settlement(
        db_session,
        clinic_id=clinic_id,
        credit_note=credit_note,
        portions=portions,
        created_by=created_by,
    )
    assert all(p.status == "executed" for p in created)

    db_session.expire_all()
    refund_total = await db_session.scalar(
        select(func.coalesce(func.sum(Refund.amount), ZERO)).where(Refund.payment_id == payment_id)
    )
    assert refund_total == Decimal("100000.00"), (
        f"expected exactly 100,000 LBP refunded, got {refund_total}"
    )


@pytest.mark.asyncio
async def test_automatic_reversal_refunds_the_exact_native_headroom_on_undershoot(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    """GitHub #168: at 89,500 LBP/USD, a 1,000,000 LBP payment's base
    equivalent rounds DOWN to 11.17 USD (true value 11.1731...).
    Converting that 11.17 back to native for execution (the old code
    path) gives 999,715 LBP - 285 LESS than the patient is actually
    owed on this true final reversal, with no error raised to flag the
    shortfall. The automatic FIN-13 reversal flow must refund exactly
    1,000,000 LBP, not silently leave 285 LBP unrefunded.

    See the overshoot test above for why invoice issuance and credit-
    note creation go through HTTP here.
    """
    ctx = await _setup(db_session, rate="89500")
    clinic_id = UUID(ctx["clinic_id"])
    budget, inv = await _budget_with_invoice(db_session, ctx, "11.17")
    payment = await _native_payment_into_invoice(db_session, ctx, inv, "1000000", "11.17", "89500")
    payment_id = payment.id
    invoice_id = inv.id
    await _issue(client, ctx, invoice_id)
    credit_note_data = await _credit_note(client, ctx, invoice_id)
    credit_note_id = UUID(credit_note_data["id"])

    created_by = (await db_session.execute(select(User))).scalars().first().id
    db_session.expire_all()
    inv = await InvoiceService.get_invoice(db_session, clinic_id, invoice_id)
    credit_note = await InvoiceService.get_invoice(db_session, clinic_id, credit_note_id)

    portions = await build_reversal_settlement_portions(
        db_session,
        clinic_id=clinic_id,
        original_invoice=inv,
        credit_note_value=-credit_note.total,
        settlement_preference="refund",
    )
    assert any(p.get("drain_full_native_headroom") for p in portions)

    created = await create_settlement(
        db_session,
        clinic_id=clinic_id,
        credit_note=credit_note,
        portions=portions,
        created_by=created_by,
    )
    assert all(p.status == "executed" for p in created)

    db_session.expire_all()
    refund_total = await db_session.scalar(
        select(func.coalesce(func.sum(Refund.amount), ZERO)).where(Refund.payment_id == payment_id)
    )
    assert refund_total == Decimal("1000000.00"), (
        f"expected exactly 1,000,000 LBP refunded (the patient's full entitlement), "
        f"got {refund_total} - a silent {Decimal('1000000.00') - refund_total} LBP shortfall"
    )
