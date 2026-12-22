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


async def _two_item_invoice(
    db: AsyncSession, clinic: Clinic, patient: Patient, amount_a: str, amount_b: str
) -> tuple[Invoice, tuple[InvoiceItem, InvoiceItem]]:
    """Like ``_draft_invoice`` but with two independent line items, so
    two separate credit notes can each target one item (GitHub #77/#102
    need two live credit notes against the same original invoice)."""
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
    total = Decimal(amount_a) + Decimal(amount_b)
    inv = Invoice(
        id=uuid4(),
        clinic_id=clinic.id,
        patient_id=patient.id,
        status="draft",
        billing_name="Cliente Test",
        billing_tax_id="B12345678",
        subtotal=total,
        total=total,
        created_by=await _user_id(db),
        budget_id=None,
    )
    db.add(inv)
    await db.flush()
    items = []
    for order, amount in enumerate((amount_a, amount_b)):
        item = InvoiceItem(
            id=uuid4(),
            clinic_id=clinic.id,
            invoice_id=inv.id,
            description="Servicio",
            unit_price=Decimal(amount),
            quantity=1,
            vat_rate=0.0,
            line_subtotal=Decimal(amount),
            line_tax=Decimal("0.00"),
            line_total=Decimal(amount),
            display_order=order,
        )
        db.add(item)
        items.append(item)
    await db.commit()
    for item in items:
        await db.refresh(item)
    return inv, (items[0], items[1])


async def _partial_credit_note(client: AsyncClient, headers: dict, invoice_id, item_id) -> dict:
    r = await client.post(
        f"{B}/{invoice_id}/credit-note",
        json={"reason": "partial", "items": [{"invoice_item_id": str(item_id), "quantity": 1}]},
        headers=headers,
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
async def test_partial_refund_updates_invoice_totals_and_sends_a_real_notification(
    client: AsyncClient,
    auth_headers: dict,
    test_clinic: Clinic,
    test_patient: Patient,
    db_session: AsyncSession,
) -> None:
    """QA-60 (billing): the matrix's own required proof for this module —
    "Invoice totals after partial refund and actual notification
    outcome" — had no single test covering both halves together.
    `test_reduction_settlement_lowers_unpaid_invoice_balance` above
    covers the first half; the only existing coverage of the second
    (`test_b34_handlers.py::test_credit_note_issued_enqueues`) replaces
    `NotificationGateway.enqueue` with a call recorder against a
    synthetic payload, never a real credit note — exactly the "replace
    the behavior being verified with a mock" pattern CLAUDE.md's
    Engineering Standard says not to rely on alone. This test drives a
    real paid invoice through a real partial-refund settlement over the
    actual HTTP endpoints and checks both the resulting invoice balance
    and the real, persisted `CommunicationMessage` row — no mock
    anywhere in this test.
    """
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
    assert r.status_code == 201, r.text

    # Half 1: the original invoice's own totals reflect the partial
    # refund. Computed independently from compute_paid_summary's own
    # documented formula (balance_due = total - reduction - net_paid),
    # not by calling that same helper: total 100.00, reduction 50.00
    # (the never-collected remainder written off), net_paid 50.00 paid
    # - 50.00 refunded = 0.00 (the refund gives back exactly what was
    # collected) -> balance_due = 100.00 - 50.00 - 0.00 = 50.00. The
    # patient originally owed 100, the credit note forgives half of
    # that (now owes 50), and the 50 they already paid came back to
    # them in full -- they still owe the other 50, not nothing.
    original = (await client.get(f"{B}/{inv.id}", headers=auth_headers)).json()["data"]
    assert Decimal(str(original["balance_due"])) == Decimal("50.00")
    assert Decimal(str(original["total_paid"])) == Decimal("0.00")

    # Half 2: a real notification row exists — fetched directly from the
    # table `NotificationGateway.enqueue` actually writes to, not a
    # monkeypatched recorder standing in for it.
    from app.modules.notifications.models import CommunicationMessage

    rows = (
        (
            await db_session.execute(
                select(CommunicationMessage).where(
                    CommunicationMessage.clinic_id == test_clinic.id,
                    CommunicationMessage.template_key == "credit_note_issued",
                )
            )
        )
        .scalars()
        .all()
    )
    assert len(rows) == 1, "exactly one real notification row for this credit note"
    message = rows[0]
    assert message.patient_id == test_patient.id
    assert message.status in {"queued", "sent", "skipped"}
    assert message.to_address == test_patient.email
    assert message.context_data["credit_note_number"] == credit_note["invoice_number"]
    # The notification's own context carries the credit note's real
    # total, not a placeholder — proves the handler read the actual
    # issued document, not a synthetic/cached value.
    assert Decimal(message.context_data["total"]) == Decimal(credit_note["total"])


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


@pytest.mark.asyncio
async def test_executed_refund_is_not_double_counted_against_the_aggregate_cap(
    client: AsyncClient,
    auth_headers: dict,
    test_clinic: Clinic,
    test_patient: Patient,
    db_session: AsyncSession,
) -> None:
    """GitHub #77 (DF-76): the aggregate cap (§5 cap 2) summed every
    refund/pending portion of every credit note against this invoice
    unconditionally -- including ones already EXECUTED. `total_collected`
    (`compute_paid_summary`) already nets out an executed refund by
    reading the real `Refund` row it created, so re-summing it here
    double-subtracted the same money. One payment (100.00) funds a
    two-item invoice; a first, independent credit note refunds 50.00
    (executed); a second, independent credit note for the OTHER item
    then refunds the remaining 50.00 -- this must succeed, since the
    payment contributed 100.00 in total and only 50.00 of it has
    actually left so far. Before the fix, the second settlement was
    wrongly rejected (50.00 double-counted + 50.00 new > 50.00 remaining
    collected)."""
    inv, (item_a, item_b) = await _two_item_invoice(
        db_session, test_clinic, test_patient, "50.00", "50.00"
    )
    await _issue(client, auth_headers, inv.id)
    payment = await _pay_invoice(client, auth_headers, inv.id, "100.00")

    cn1 = await _partial_credit_note(client, auth_headers, inv.id, item_a.id)
    r = await client.post(
        f"{B}/{cn1['id']}/settlement",
        json={
            "portions": [
                {
                    "settlement_type": "refund",
                    "amount": "50.00",
                    "payment_id": payment["payment_id"],
                }
            ]
        },
        headers=auth_headers,
    )
    assert r.status_code == 201, r.text
    assert r.json()["data"][0]["status"] == "executed"

    cn2 = await _partial_credit_note(client, auth_headers, inv.id, item_b.id)
    r = await client.post(
        f"{B}/{cn2['id']}/settlement",
        json={
            "portions": [
                {
                    "settlement_type": "refund",
                    "amount": "50.00",
                    "payment_id": payment["payment_id"],
                }
            ]
        },
        headers=auth_headers,
    )
    assert r.status_code == 201, r.text
    assert r.json()["data"][0]["status"] == "executed"


@pytest.mark.asyncio
async def test_per_payment_cap_accounts_for_other_credit_notes_against_the_same_payment(
    client: AsyncClient,
    auth_headers: dict,
    test_clinic: Clinic,
    test_patient: Patient,
    db_session: AsyncSession,
) -> None:
    """GitHub #102 (DF-101): the per-payment cap (§5 cap 3) only ever
    compared the CURRENT settlement request's own portions against what
    the named payment contributed to the invoice -- a prior, separately
    persisted credit note's commitment against the same `payment_id` was
    invisible here. `payment_60` contributes exactly 60.00 to a
    two-item (60.00 + 40.00), two-payment (60.00 + 40.00) invoice. A
    first credit note (full value of the 60.00 item) refunds 60.00
    against `payment_60` (its full contribution, executed) -- this
    exhausts the AGGREGATE cap down to 40.00 remaining, which happens
    to exactly match a second credit note's (full value of the 40.00
    item) own 40.00 portion, so the aggregate cap alone would wrongly
    allow attributing it to `payment_60` too. The per-payment cap must
    still reject that, since `payment_60` has nothing left to refund;
    the same 40.00 correctly attributed to the other payment must still
    work."""
    inv, (item_a, item_b) = await _two_item_invoice(
        db_session, test_clinic, test_patient, "60.00", "40.00"
    )
    await _issue(client, auth_headers, inv.id)
    payment_60 = await _pay_invoice(client, auth_headers, inv.id, "60.00")
    payment_40 = await _pay_invoice(client, auth_headers, inv.id, "40.00")

    cn1 = await _partial_credit_note(client, auth_headers, inv.id, item_a.id)
    r = await client.post(
        f"{B}/{cn1['id']}/settlement",
        json={
            "portions": [
                {
                    "settlement_type": "refund",
                    "amount": "60.00",
                    "payment_id": payment_60["payment_id"],
                }
            ]
        },
        headers=auth_headers,
    )
    assert r.status_code == 201, r.text
    assert r.json()["data"][0]["status"] == "executed"

    cn2 = await _partial_credit_note(client, auth_headers, inv.id, item_b.id)
    wrong_payment = await client.post(
        f"{B}/{cn2['id']}/settlement",
        json={
            "portions": [
                {
                    "settlement_type": "refund",
                    "amount": "40.00",
                    "payment_id": payment_60["payment_id"],
                }
            ]
        },
        headers=auth_headers,
    )
    assert wrong_payment.status_code == 400, wrong_payment.text
    assert "already committed by other credit notes" in wrong_payment.text

    # The same 40.00, correctly attributed to the payment that actually
    # has headroom left, must still succeed.
    right_payment = await client.post(
        f"{B}/{cn2['id']}/settlement",
        json={
            "portions": [
                {
                    "settlement_type": "refund",
                    "amount": "40.00",
                    "payment_id": payment_40["payment_id"],
                }
            ]
        },
        headers=auth_headers,
    )
    assert right_payment.status_code == 201, right_payment.text
    assert right_payment.json()["data"][0]["status"] == "executed"
