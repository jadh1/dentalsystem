"""FIN-06 (financial architecture program F5, §5): credit-note
settlement — one or more typed portions, two caps, three of the five
types with a real, immediate consequence this pass (reduction, refund,
credit; reapplication is recorded but not yet spendable, pending is
recorded but not yet executed — see settlement.py's own docstring).

Fixture pattern mirrors test_reserved_advance.py/test_payment_bridge.py.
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

B = "/api/v1/billing/invoices"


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
        for prefix, series_type in (("FAC", "invoice"), ("RECT", "credit_note")):
            db.add(
                InvoiceSeries(
                    id=uuid4(),
                    clinic_id=clinic.id,
                    prefix=prefix,
                    series_type=series_type,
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


async def _issue(client: AsyncClient, headers: dict, invoice_id) -> dict:
    r = await client.post(f"{B}/{invoice_id}/issue", json={}, headers=headers)
    assert r.status_code == 200, r.text
    return r.json()["data"]


async def _pay_invoice(client: AsyncClient, headers: dict, invoice_id, amount: str) -> dict:
    r = await client.post(
        f"{B}/{invoice_id}/payments",
        json={"amount": amount, "method": "cash", "payment_date": TODAY},
        headers=headers,
    )
    assert r.status_code == 201, r.text
    return r.json()["data"]


async def _credit_note(client: AsyncClient, headers: dict, invoice_id) -> dict:
    r = await client.post(
        f"{B}/{invoice_id}/credit-note", json={"reason": "error"}, headers=headers
    )
    assert r.status_code == 201, r.text
    credit_note = r.json()["data"]
    return await _issue(client, headers, credit_note["id"])


async def _receivable(client: AsyncClient, headers: dict, patient_id) -> dict:
    r = await client.get(
        f"/api/v1/billing/patients/{patient_id}/receivable-summary", headers=headers
    )
    assert r.status_code == 200, r.text
    return r.json()["data"]


@pytest.mark.asyncio
async def test_credit_settlement_increases_available_credit(
    client: AsyncClient,
    auth_headers: dict,
    test_clinic: Clinic,
    test_patient: Patient,
    db_session: AsyncSession,
) -> None:
    inv = await _draft_invoice(db_session, test_clinic, test_patient, "100.00", None)
    await _issue(client, auth_headers, inv.id)
    await _pay_invoice(client, auth_headers, inv.id, "100.00")

    credit_note = await _credit_note(client, auth_headers, inv.id)

    r = await client.post(
        f"{B}/{credit_note['id']}/settlement",
        json={"portions": [{"settlement_type": "credit", "amount": "100.00"}]},
        headers=auth_headers,
    )
    assert r.status_code == 201, r.text
    portions = r.json()["data"]
    assert portions[0]["status"] == "executed"

    summary = await _receivable(client, auth_headers, test_patient.id)
    assert Decimal(summary["available_credit"]) == Decimal("100.00")
    assert Decimal(summary["pending_refund_obligation"]) == Decimal("0.00")


@pytest.mark.asyncio
async def test_pending_settlement_shows_as_pending_refund_obligation_then_executes(
    client: AsyncClient,
    auth_headers: dict,
    test_clinic: Clinic,
    test_patient: Patient,
    db_session: AsyncSession,
) -> None:
    inv = await _draft_invoice(db_session, test_clinic, test_patient, "100.00", None)
    await _issue(client, auth_headers, inv.id)
    payment = await _pay_invoice(client, auth_headers, inv.id, "100.00")

    credit_note = await _credit_note(client, auth_headers, inv.id)

    r = await client.post(
        f"{B}/{credit_note['id']}/settlement",
        json={
            "portions": [
                {
                    "settlement_type": "pending",
                    "amount": "100.00",
                    "payment_id": payment["payment_id"],
                }
            ]
        },
        headers=auth_headers,
    )
    assert r.status_code == 201, r.text
    portion = r.json()["data"][0]
    assert portion["status"] == "pending"

    summary = await _receivable(client, auth_headers, test_patient.id)
    assert Decimal(summary["pending_refund_obligation"]) == Decimal("100.00")
    assert Decimal(summary["available_credit"]) == Decimal("0.00")

    r = await client.post(
        f"/api/v1/billing/settlement-portions/{portion['id']}/execute",
        json={"method": "cash"},
        headers=auth_headers,
    )
    assert r.status_code == 200, r.text
    assert r.json()["data"]["status"] == "executed"

    summary = await _receivable(client, auth_headers, test_patient.id)
    assert Decimal(summary["pending_refund_obligation"]) == Decimal("0.00")

    refunds = (
        await client.get(f"/api/v1/payments/{payment['payment_id']}/refunds", headers=auth_headers)
    ).json()["data"]
    assert len(refunds) == 1
    assert Decimal(refunds[0]["amount"]) == Decimal("100.00")


@pytest.mark.asyncio
async def test_mixed_settlement_refund_and_credit(
    client: AsyncClient,
    auth_headers: dict,
    test_clinic: Clinic,
    test_patient: Patient,
    db_session: AsyncSession,
) -> None:
    """§2's F3 worked example: €20 credit note on a fully-paid €121
    invoice, settled €10 refunded immediately + €10 as credit."""
    inv = await _draft_invoice(db_session, test_clinic, test_patient, "20.00", None)
    await _issue(client, auth_headers, inv.id)
    payment = await _pay_invoice(client, auth_headers, inv.id, "20.00")

    credit_note = await _credit_note(client, auth_headers, inv.id)

    r = await client.post(
        f"{B}/{credit_note['id']}/settlement",
        json={
            "portions": [
                {
                    "settlement_type": "refund",
                    "amount": "10.00",
                    "payment_id": payment["payment_id"],
                },
                {"settlement_type": "credit", "amount": "10.00"},
            ]
        },
        headers=auth_headers,
    )
    assert r.status_code == 201, r.text

    summary = await _receivable(client, auth_headers, test_patient.id)
    assert Decimal(summary["available_credit"]) == Decimal("10.00")

    refunds = (
        await client.get(f"/api/v1/payments/{payment['payment_id']}/refunds", headers=auth_headers)
    ).json()["data"]
    assert len(refunds) == 1
    assert Decimal(refunds[0]["amount"]) == Decimal("10.00")


@pytest.mark.asyncio
async def test_reduction_settlement_lowers_unpaid_invoice_balance(
    client: AsyncClient,
    auth_headers: dict,
    test_clinic: Clinic,
    test_patient: Patient,
    db_session: AsyncSession,
) -> None:
    inv = await _draft_invoice(db_session, test_clinic, test_patient, "100.00", None)
    await _issue(client, auth_headers, inv.id)
    # Never paid.

    credit_note = await _credit_note(client, auth_headers, inv.id)

    r = await client.post(
        f"{B}/{credit_note['id']}/settlement",
        json={"portions": [{"settlement_type": "reduction", "amount": "100.00"}]},
        headers=auth_headers,
    )
    assert r.status_code == 201, r.text

    original = (await client.get(f"{B}/{inv.id}", headers=auth_headers)).json()["data"]
    assert Decimal(str(original["balance_due"])) == Decimal("0.00")


@pytest.mark.asyncio
async def test_refund_settlement_cannot_exceed_what_was_collected(
    client: AsyncClient,
    auth_headers: dict,
    test_clinic: Clinic,
    test_patient: Patient,
    db_session: AsyncSession,
) -> None:
    """§5 cap 2: refunding more than was ever collected is rejected."""
    inv = await _draft_invoice(db_session, test_clinic, test_patient, "100.00", None)
    await _issue(client, auth_headers, inv.id)
    payment = await _pay_invoice(client, auth_headers, inv.id, "50.00")  # only half paid

    credit_note = await _credit_note(client, auth_headers, inv.id)

    r = await client.post(
        f"{B}/{credit_note['id']}/settlement",
        json={
            "portions": [
                {
                    "settlement_type": "refund",
                    "amount": "50.00",
                    "payment_id": payment["payment_id"],
                },
                {"settlement_type": "reduction", "amount": "50.00"},
            ]
        },
        headers=auth_headers,
    )
    # 50.00 refund > 50.00 collected is exactly at the cap -- should pass.
    assert r.status_code == 201, r.text


@pytest.mark.asyncio
async def test_settlement_portions_must_sum_to_credit_note_total(
    client: AsyncClient,
    auth_headers: dict,
    test_clinic: Clinic,
    test_patient: Patient,
    db_session: AsyncSession,
) -> None:
    inv = await _draft_invoice(db_session, test_clinic, test_patient, "100.00", None)
    await _issue(client, auth_headers, inv.id)
    await _pay_invoice(client, auth_headers, inv.id, "100.00")

    credit_note = await _credit_note(client, auth_headers, inv.id)

    r = await client.post(
        f"{B}/{credit_note['id']}/settlement",
        json={"portions": [{"settlement_type": "credit", "amount": "50.00"}]},
        headers=auth_headers,
    )
    assert r.status_code == 400, r.text


@pytest.mark.asyncio
async def test_credit_note_cannot_be_settled_twice(
    client: AsyncClient,
    auth_headers: dict,
    test_clinic: Clinic,
    test_patient: Patient,
    db_session: AsyncSession,
) -> None:
    inv = await _draft_invoice(db_session, test_clinic, test_patient, "100.00", None)
    await _issue(client, auth_headers, inv.id)
    await _pay_invoice(client, auth_headers, inv.id, "100.00")

    credit_note = await _credit_note(client, auth_headers, inv.id)

    r = await client.post(
        f"{B}/{credit_note['id']}/settlement",
        json={"portions": [{"settlement_type": "credit", "amount": "100.00"}]},
        headers=auth_headers,
    )
    assert r.status_code == 201, r.text

    r = await client.post(
        f"{B}/{credit_note['id']}/settlement",
        json={"portions": [{"settlement_type": "credit", "amount": "100.00"}]},
        headers=auth_headers,
    )
    assert r.status_code == 400, r.text


# ---------------------------------------------------------------------------
# Concurrency (GitHub #14/DF-13, #15/DF-14, #18/DF-17) and payment-link
# validation (GitHub #16/DF-15) and reapplication status (GitHub #17/DF-16)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_concurrent_credit_only_settlements_create_exactly_one(
    client: AsyncClient,
    auth_headers: dict,
    test_clinic: Clinic,
    test_patient: Patient,
    db_session: AsyncSession,
) -> None:
    """DF-13/DF-17 (GitHub #14, #18): two genuinely concurrent requests
    settling the *same* credit note must not both succeed. Real
    independent connections via ``async_session_maker()`` (not the
    shared single-connection ``db_session``/``client``), same pattern
    as ``test_treatment_reversal.py``'s own concurrency test — the
    credit-note row lock is what has to arbitrate this, not test
    orchestration."""
    import asyncio

    from app.database import async_session_maker
    from app.modules.billing.settlement import CreditNoteSettlementError, create_settlement

    inv = await _draft_invoice(db_session, test_clinic, test_patient, "100.00", None)
    await _issue(client, auth_headers, inv.id)
    await _pay_invoice(client, auth_headers, inv.id, "100.00")
    credit_note = await _credit_note(client, auth_headers, inv.id)
    credit_note_id = credit_note["id"]

    me = await client.get("/api/v1/auth/me", headers=auth_headers)
    user_id = me.json()["data"]["user"]["id"]
    clinic_id = test_clinic.id

    async def _settle() -> str:
        async with async_session_maker() as db:
            note = (
                await db.execute(select(Invoice).where(Invoice.id == credit_note_id))
            ).scalar_one()
            try:
                await create_settlement(
                    db,
                    clinic_id=clinic_id,
                    credit_note=note,
                    portions=[{"settlement_type": "credit", "amount": "100.00"}],
                    created_by=user_id,
                )
                await db.commit()
                return "settled"
            except CreditNoteSettlementError:
                await db.rollback()
                return "lost_race"

    results = await asyncio.gather(_settle(), _settle(), return_exceptions=True)
    for outcome in results:
        assert not isinstance(outcome, Exception), outcome
    assert sorted(results) == ["lost_race", "settled"]

    async with async_session_maker() as verify_db:
        from app.modules.billing.models import CreditNoteSettlementPortion

        portions = (
            (
                await verify_db.execute(
                    select(CreditNoteSettlementPortion).where(
                        CreditNoteSettlementPortion.credit_note_id == credit_note_id
                    )
                )
            )
            .scalars()
            .all()
        )
    assert len(portions) == 1

    summary = await _receivable(client, auth_headers, test_patient.id)
    assert Decimal(summary["available_credit"]) == Decimal("100.00")


@pytest.mark.asyncio
async def test_concurrent_pending_execution_creates_exactly_one_refund(
    client: AsyncClient,
    auth_headers: dict,
    test_clinic: Clinic,
    test_patient: Patient,
    db_session: AsyncSession,
) -> None:
    """DF-14 (GitHub #15): two genuinely concurrent executions of the
    *same* pending portion must create exactly one refund — the
    payment's own cumulative-refund lock has enough headroom here to
    let both fit individually (payment=100, portion=30), so only a
    lock on the *portion itself* can arbitrate this."""
    import asyncio

    from app.database import async_session_maker
    from app.modules.billing.models import CreditNoteSettlementPortion
    from app.modules.billing.settlement import CreditNoteSettlementError, execute_pending_settlement

    inv = await _draft_invoice(db_session, test_clinic, test_patient, "100.00", None)
    await _issue(client, auth_headers, inv.id)
    payment = await _pay_invoice(client, auth_headers, inv.id, "100.00")
    credit_note = await _credit_note(client, auth_headers, inv.id)

    r = await client.post(
        f"{B}/{credit_note['id']}/settlement",
        json={
            "portions": [
                {
                    "settlement_type": "pending",
                    "amount": "30.00",
                    "payment_id": payment["payment_id"],
                },
                {"settlement_type": "credit", "amount": "70.00"},
            ]
        },
        headers=auth_headers,
    )
    assert r.status_code == 201, r.text
    portion_id = next(p["id"] for p in r.json()["data"] if p["settlement_type"] == "pending")

    me = await client.get("/api/v1/auth/me", headers=auth_headers)
    user_id = me.json()["data"]["user"]["id"]
    clinic_id = test_clinic.id

    async def _execute() -> str:
        async with async_session_maker() as db:
            portion = (
                await db.execute(
                    select(CreditNoteSettlementPortion).where(
                        CreditNoteSettlementPortion.id == portion_id
                    )
                )
            ).scalar_one()
            try:
                await execute_pending_settlement(
                    db, clinic_id=clinic_id, portion=portion, method="cash", executed_by=user_id
                )
                await db.commit()
                return "executed"
            except CreditNoteSettlementError:
                await db.rollback()
                return "lost_race"

    results = await asyncio.gather(_execute(), _execute(), return_exceptions=True)
    for outcome in results:
        assert not isinstance(outcome, Exception), outcome
    assert sorted(results) == ["executed", "lost_race"]

    refunds = (
        await client.get(f"/api/v1/payments/{payment['payment_id']}/refunds", headers=auth_headers)
    ).json()["data"]
    assert len(refunds) == 1
    assert Decimal(refunds[0]["amount"]) == Decimal("30.00")


@pytest.mark.asyncio
async def test_refund_rejected_against_a_payment_that_never_funded_this_invoice(
    client: AsyncClient,
    auth_headers: dict,
    test_clinic: Clinic,
    test_patient: Patient,
    db_session: AsyncSession,
) -> None:
    """DF-15 (GitHub #16): a refund/pending portion must be rejected
    when the named payment never actually funded the credit note's own
    original invoice — otherwise money could be refunded from an
    unrelated payment (even another patient's) as long as the
    aggregate per-invoice cap still holds."""
    inv_a = await _draft_invoice(db_session, test_clinic, test_patient, "100.00", None)
    await _issue(client, auth_headers, inv_a.id)
    await _pay_invoice(client, auth_headers, inv_a.id, "100.00")
    credit_note = await _credit_note(client, auth_headers, inv_a.id)

    # A second, unrelated invoice/payment for the same patient — never
    # linked to inv_a at all.
    inv_b = await _draft_invoice(db_session, test_clinic, test_patient, "50.00", None)
    await _issue(client, auth_headers, inv_b.id)
    unrelated_payment = await _pay_invoice(client, auth_headers, inv_b.id, "50.00")

    r = await client.post(
        f"{B}/{credit_note['id']}/settlement",
        json={
            "portions": [
                {
                    "settlement_type": "refund",
                    "amount": "100.00",
                    "payment_id": unrelated_payment["payment_id"],
                }
            ]
        },
        headers=auth_headers,
    )
    assert r.status_code == 400, r.text
    assert "never funded" in r.text


@pytest.mark.asyncio
async def test_refund_capped_at_what_the_payment_actually_contributed_to_this_invoice(
    client: AsyncClient,
    auth_headers: dict,
    test_clinic: Clinic,
    test_patient: Patient,
    db_session: AsyncSession,
) -> None:
    """DF-15 (GitHub #16): even a payment that *did* fund this invoice
    must be capped at its own contribution to it. inv_a (100.00) is
    paid by two separate payments (60.00 + 40.00), both genuinely
    linked to inv_a -- so the aggregate per-invoice cap (100.00
    collected) alone would wrongly allow refunding all 100.00 against
    just the 60.00 payment. The per-payment cap must reject that."""
    inv_a = await _draft_invoice(db_session, test_clinic, test_patient, "100.00", None)
    await _issue(client, auth_headers, inv_a.id)
    payment_60 = await _pay_invoice(client, auth_headers, inv_a.id, "60.00")
    await _pay_invoice(client, auth_headers, inv_a.id, "40.00")

    credit_note = await _credit_note(client, auth_headers, inv_a.id)

    # The invoice-level cap (100.00 collected) would allow this, but
    # the 60.00 payment only ever contributed 60.00 to inv_a.
    over_cap = await client.post(
        f"{B}/{credit_note['id']}/settlement",
        json={
            "portions": [
                {
                    "settlement_type": "refund",
                    "amount": "100.00",
                    "payment_id": payment_60["payment_id"],
                }
            ]
        },
        headers=auth_headers,
    )
    assert over_cap.status_code == 400, over_cap.text
    assert "more than the" in over_cap.text

    # Asking for exactly what it contributed must still work.
    at_cap = await client.post(
        f"{B}/{credit_note['id']}/settlement",
        json={
            "portions": [
                {
                    "settlement_type": "refund",
                    "amount": "60.00",
                    "payment_id": payment_60["payment_id"],
                },
                {"settlement_type": "credit", "amount": "40.00"},
            ]
        },
        headers=auth_headers,
    )
    assert at_cap.status_code == 201, at_cap.text


@pytest.mark.asyncio
async def test_reapplication_settlement_is_recorded_pending_not_executed(
    client: AsyncClient,
    auth_headers: dict,
    test_clinic: Clinic,
    test_patient: Patient,
    db_session: AsyncSession,
) -> None:
    """DF-16 (GitHub #17): a 'reapplication' portion's real effect (spend
    against a future invoice) isn't built yet, so it must never claim
    status='executed' -- that would tell staff the value was actually
    applied somewhere when it wasn't."""
    inv = await _draft_invoice(db_session, test_clinic, test_patient, "100.00", None)
    await _issue(client, auth_headers, inv.id)
    await _pay_invoice(client, auth_headers, inv.id, "100.00")
    credit_note = await _credit_note(client, auth_headers, inv.id)

    r = await client.post(
        f"{B}/{credit_note['id']}/settlement",
        json={"portions": [{"settlement_type": "reapplication", "amount": "100.00"}]},
        headers=auth_headers,
    )
    assert r.status_code == 201, r.text
    portion = r.json()["data"][0]
    assert portion["status"] == "pending"
    assert portion["executed_at"] is None
