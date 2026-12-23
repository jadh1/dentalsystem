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


@pytest.mark.asyncio
async def test_refunded_on_account_payment_no_longer_counts_as_available_credit(
    client: AsyncClient,
    auth_headers: dict,
    test_clinic: Clinic,
    test_patient: Patient,
    db_session: AsyncSession,
) -> None:
    """GitHub #74 (DF-73): a fully-refunded on-account payment used to
    keep contributing its original, pre-refund amount to available
    credit forever -- the allocation sum had no refund awareness at
    all, unlike every invoice-side figure (`compute_paid_summary`)."""
    payment = await _pay(
        client, auth_headers, test_patient.id, [{"target_type": "on_account", "amount": "100.00"}]
    )

    before = await _receivable(client, auth_headers, test_patient.id)
    assert Decimal(before["available_credit"]) == Decimal("100.00")

    refund = await client.post(
        f"/api/v1/payments/{payment['id']}/refunds",
        json={"amount": "100.00", "method": "cash", "reason_code": "overpaid"},
        headers=auth_headers,
    )
    assert refund.status_code == 201, refund.text

    after = await _receivable(client, auth_headers, test_patient.id)
    assert Decimal(after["available_credit"]) == Decimal("0.00"), (
        "a fully refunded on-account payment must not keep contributing to available credit"
    )


@pytest.mark.asyncio
async def test_partially_refunded_reserved_advance_no_longer_displays_at_its_gross_amount(
    client: AsyncClient,
    auth_headers: dict,
    test_clinic: Clinic,
    test_patient: Patient,
    db_session: AsyncSession,
) -> None:
    """GitHub #74 (DF-73): the reserved-advance figure itself is also
    refund-unaware -- a partial refund of a reserved payment must
    shrink it, not leave it displayed at its original gross amount."""
    budget = await _budget(db_session, test_clinic, test_patient, "200.00")
    payment = await _pay(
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

    refund = await client.post(
        f"/api/v1/payments/{payment['id']}/refunds",
        json={"amount": "60.00", "method": "cash", "reason_code": "overpaid"},
        headers=auth_headers,
    )
    assert refund.status_code == 201, refund.text

    summary = await _receivable(client, auth_headers, test_patient.id)
    assert Decimal(summary["reserved_advance"]) == Decimal("90.00"), (
        "the reservation must shrink by the refunded share, not stay at its gross 150.00"
    )
    assert Decimal(summary["available_credit"]) == Decimal("0.00"), (
        "the remaining 90 is still entirely reserved, not spendable"
    )


@pytest.mark.asyncio
async def test_split_payment_leaves_the_on_account_share_free_even_after_a_budget_link(
    client: AsyncClient,
    auth_headers: dict,
    test_clinic: Clinic,
    test_patient: Patient,
    db_session: AsyncSession,
) -> None:
    """GitHub #75 (DF-74): a single payment split 60/40 between a
    budget allocation and on-account used to have its free 40 wiped out
    by the budget share's own `InvoicePayment` link -- the receivable
    summary's FIN-05 correction only checked whether the *payment* had
    an on-account allocation at all, then subtracted *every*
    `InvoicePayment` row for that payment, including ones created by
    `payment_bridge` for the completely unrelated budget allocation."""
    budget = await _budget(db_session, test_clinic, test_patient, "60.00")
    inv = await _draft_invoice(db_session, test_clinic, test_patient, "60.00", budget)
    await _issue(client, auth_headers, inv.id)

    await _pay(
        client,
        auth_headers,
        test_patient.id,
        [
            {"target_type": "budget", "target_id": str(budget.id), "amount": "60.00"},
            {"target_type": "on_account", "amount": "40.00"},
        ],
    )

    invj = (await client.get(f"/api/v1/billing/invoices/{inv.id}", headers=auth_headers)).json()[
        "data"
    ]
    assert (invj["status"], Decimal(str(invj["total_paid"]))) == ("paid", Decimal("60.00")), (
        "sanity check -- the budget share really did fund the invoice"
    )

    summary = await _receivable(client, auth_headers, test_patient.id)
    assert Decimal(summary["available_credit"]) == Decimal("40.00"), (
        "the on-account 40 must stay free -- the 60 invoice link came from the budget "
        "allocation on this same payment, not from the on-account one"
    )


@pytest.mark.asyncio
async def test_partially_refunded_advance_fully_funds_a_smaller_invoice_in_one_pass(
    client: AsyncClient,
    auth_headers: dict,
    test_clinic: Clinic,
    test_patient: Patient,
    db_session: AsyncSession,
) -> None:
    """GitHub #190: 150 collected on account reserved for a budget, 60
    refunded (net 90 available), then a 90 invoice is issued for that
    budget. Expected: the invoice is fully paid (0 due) -- there is
    exactly enough real net money. Before the fix, capping the new
    gross link directly at the net balance_due (90) applied the
    refund ratio a second time at read time: paid=90-60*(90/150)=54,
    due=36, even though 90 of real net money exists.
    """
    budget = await _budget(db_session, test_clinic, test_patient, "90.00")
    payment = await _pay(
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
    refund = await client.post(
        f"/api/v1/payments/{payment['id']}/refunds",
        json={"amount": "60.00", "method": "cash", "reason_code": "overpaid"},
        headers=auth_headers,
    )
    assert refund.status_code == 201, refund.text

    inv = await _draft_invoice(db_session, test_clinic, test_patient, "90.00", budget)
    await _issue(client, auth_headers, inv.id)

    invj = (await client.get(f"/api/v1/billing/invoices/{inv.id}", headers=auth_headers)).json()[
        "data"
    ]
    assert invj["status"] == "paid", invj
    assert Decimal(str(invj["total_paid"])) == Decimal("90.00")
    assert Decimal(str(invj["balance_due"])) == Decimal("0.00")

    # Idempotency: a second reconciliation of the same payment, no new
    # cash, must be a genuine no-op -- not a second, further-wrong link.
    from app.modules.billing.payment_bridge import reconcile_payment

    inv_id = inv.id  # read before expire_all (async greenlet gotcha, see #378)
    await reconcile_payment(
        db_session,
        clinic_id=test_clinic.id,
        payment_id=payment["id"],
        actor_id=await _user_id(db_session),
    )
    await db_session.commit()

    db_session.expire_all()
    invj_after = (
        await client.get(f"/api/v1/billing/invoices/{inv_id}", headers=auth_headers)
    ).json()["data"]
    assert invj_after["status"] == "paid"
    assert Decimal(str(invj_after["total_paid"])) == Decimal("90.00"), (
        "a repeat reconciliation with no new cash must not add another, further-wrong link"
    )
    assert Decimal(str(invj_after["balance_due"])) == Decimal("0.00")


# --------------------------------------------------------------- GitHub #188
# PaymentHistory must record enough to reconstruct which quote held a
# reservation, at every transition (creation, reassignment, release) — not
# just "on_account -> budget" with no distinguishing detail.


async def _history(db: AsyncSession, payment_id) -> list:
    from app.modules.payments.models import PaymentHistory

    rows = (
        (
            await db.execute(
                select(PaymentHistory)
                .where(PaymentHistory.payment_id == payment_id)
                .order_by(PaymentHistory.changed_at)
            )
        )
        .scalars()
        .all()
    )
    return list(rows)


@pytest.mark.asyncio
async def test_history_records_reserved_for_budget_id_on_creation(
    client: AsyncClient,
    auth_headers: dict,
    test_clinic: Clinic,
    test_patient: Patient,
    db_session: AsyncSession,
) -> None:
    budget = await _budget(db_session, test_clinic, test_patient, "200.00")
    payment = await _pay(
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

    rows = await _history(db_session, payment["id"])
    assert len(rows) == 1
    created = rows[0]
    assert created.action == "created"
    [alloc_snapshot] = created.new_state["allocations"]
    assert alloc_snapshot["reserved_for_budget_id"] == str(budget.id)
    assert alloc_snapshot["id"] == payment["allocations"][0]["id"]
    assert alloc_snapshot["amount"] == "150.00"


@pytest.mark.asyncio
async def test_history_records_reservation_reassignment_a_to_b(
    client: AsyncClient,
    auth_headers: dict,
    test_clinic: Clinic,
    test_patient: Patient,
    db_session: AsyncSession,
) -> None:
    budget_a = await _budget(db_session, test_clinic, test_patient, "200.00")
    budget_b = await _budget(db_session, test_clinic, test_patient, "300.00")
    payment = await _pay(
        client,
        auth_headers,
        test_patient.id,
        [
            {
                "target_type": "on_account",
                "amount": "100.00",
                "reserved_for_budget_id": str(budget_a.id),
            }
        ],
    )

    resp = await client.post(
        f"/api/v1/payments/{payment['id']}/reallocate",
        json={
            "allocations": [
                {
                    "target_type": "on_account",
                    "amount": "100.00",
                    "reserved_for_budget_id": str(budget_b.id),
                }
            ]
        },
        headers=auth_headers,
    )
    assert resp.status_code == 200, resp.text

    rows = await _history(db_session, payment["id"])
    assert [r.action for r in rows] == ["created", "reallocated"]
    reallocated = rows[1]
    [before] = reallocated.previous_state["allocations"]
    [after] = reallocated.new_state["allocations"]
    assert before["reserved_for_budget_id"] == str(budget_a.id)
    assert after["reserved_for_budget_id"] == str(budget_b.id)
    assert after["amount"] == "100.00"
    assert after["id"], "the new allocation's own id must be captured, not just its target"


@pytest.mark.asyncio
async def test_history_records_unreserve_to_plain_on_account(
    client: AsyncClient,
    auth_headers: dict,
    test_clinic: Clinic,
    test_patient: Patient,
    db_session: AsyncSession,
) -> None:
    budget = await _budget(db_session, test_clinic, test_patient, "200.00")
    payment = await _pay(
        client,
        auth_headers,
        test_patient.id,
        [
            {
                "target_type": "on_account",
                "amount": "100.00",
                "reserved_for_budget_id": str(budget.id),
            }
        ],
    )

    resp = await client.post(
        f"/api/v1/payments/{payment['id']}/reallocate",
        json={"allocations": [{"target_type": "on_account", "amount": "100.00"}]},
        headers=auth_headers,
    )
    assert resp.status_code == 200, resp.text

    rows = await _history(db_session, payment["id"])
    [after] = rows[1].new_state["allocations"]
    assert after["reserved_for_budget_id"] is None


@pytest.mark.asyncio
async def test_history_records_split_across_two_targets(
    client: AsyncClient,
    auth_headers: dict,
    test_clinic: Clinic,
    test_patient: Patient,
    db_session: AsyncSession,
) -> None:
    budget_a = await _budget(db_session, test_clinic, test_patient, "200.00")
    budget_b = await _budget(db_session, test_clinic, test_patient, "300.00")
    payment = await _pay(
        client,
        auth_headers,
        test_patient.id,
        [
            {
                "target_type": "on_account",
                "amount": "100.00",
                "reserved_for_budget_id": str(budget_a.id),
            }
        ],
    )

    resp = await client.post(
        f"/api/v1/payments/{payment['id']}/reallocate",
        json={
            "allocations": [
                {
                    "target_type": "on_account",
                    "amount": "60.00",
                    "reserved_for_budget_id": str(budget_a.id),
                },
                {
                    "target_type": "on_account",
                    "amount": "40.00",
                    "reserved_for_budget_id": str(budget_b.id),
                },
            ]
        },
        headers=auth_headers,
    )
    assert resp.status_code == 200, resp.text

    rows = await _history(db_session, payment["id"])
    after = rows[1].new_state["allocations"]
    assert len(after) == 2
    by_budget = {a["reserved_for_budget_id"]: a["amount"] for a in after}
    assert by_budget == {str(budget_a.id): "60.00", str(budget_b.id): "40.00"}
    assert len({a["id"] for a in after}) == 2, "each split row needs its own distinct id"


@pytest.mark.asyncio
async def test_history_records_automatic_release_with_allocation_id_and_amount(
    client: AsyncClient,
    auth_headers: dict,
    test_clinic: Clinic,
    test_patient: Patient,
    db_session: AsyncSession,
) -> None:
    budget = await _budget(db_session, test_clinic, test_patient, "200.00")
    payment = await _pay(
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
    allocation_id = payment["allocations"][0]["id"]

    inv = await _draft_invoice(db_session, test_clinic, test_patient, "200.00", budget)
    await _issue(client, auth_headers, inv.id)

    rows = await _history(db_session, payment["id"])
    released = next(r for r in rows if r.action == "reserved_advance_released")
    assert released.previous_state["id"] == allocation_id
    assert Decimal(released.previous_state["amount"]) == Decimal("150.00")
    assert released.new_state["id"] == allocation_id
    assert Decimal(released.new_state["amount"]) == Decimal("150.00")


@pytest.mark.asyncio
async def test_rolled_back_reallocation_creates_no_history_entry(
    client: AsyncClient,
    auth_headers: dict,
    test_clinic: Clinic,
    test_patient: Patient,
    db_session: AsyncSession,
) -> None:
    """A reallocation rejected for summing to the wrong total must leave
    no trace in the audit log — the transaction never committed."""
    budget = await _budget(db_session, test_clinic, test_patient, "200.00")
    payment = await _pay(
        client,
        auth_headers,
        test_patient.id,
        [
            {
                "target_type": "on_account",
                "amount": "100.00",
                "reserved_for_budget_id": str(budget.id),
            }
        ],
    )

    resp = await client.post(
        f"/api/v1/payments/{payment['id']}/reallocate",
        json={"allocations": [{"target_type": "on_account", "amount": "999.00"}]},
        headers=auth_headers,
    )
    assert resp.status_code == 422, resp.text

    rows = await _history(db_session, payment["id"])
    assert [r.action for r in rows] == ["created"], (
        "a rejected reallocation must not leave a partial or phantom history row"
    )


# --------------------------------------------------------------- GitHub #189
# The collection UI's "inspect" need: the patient ledger's payment rows
# must surface which budget (if any) a payment is reserved for, and the
# reserved amount — without a second round-trip per row.


@pytest.mark.asyncio
async def test_ledger_payment_row_surfaces_reservation_for_inspect_ui(
    client: AsyncClient,
    auth_headers: dict,
    test_clinic: Clinic,
    test_patient: Patient,
    db_session: AsyncSession,
) -> None:
    budget = await _budget(db_session, test_clinic, test_patient, "200.00")
    payment = await _pay(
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

    ledger = (
        await client.get(
            f"/api/v1/payments/patients/{test_patient.id}/ledger", headers=auth_headers
        )
    ).json()["data"]
    row = next(e for e in ledger["timeline"] if e["reference_id"] == payment["id"])
    assert row["reserved_for_budget_id"] == str(budget.id)
    assert Decimal(row["reserved_amount"]) == Decimal("150.00")

    # Releasing it (the UI's action) must clear both fields on the next read.
    release = await client.post(
        f"/api/v1/payments/{payment['id']}/reallocate",
        json={"allocations": [{"target_type": "on_account", "amount": "150.00"}]},
        headers=auth_headers,
    )
    assert release.status_code == 200, release.text

    ledger_after = (
        await client.get(
            f"/api/v1/payments/patients/{test_patient.id}/ledger", headers=auth_headers
        )
    ).json()["data"]
    row_after = next(e for e in ledger_after["timeline"] if e["reference_id"] == payment["id"])
    assert row_after["reserved_for_budget_id"] is None
    assert row_after["reserved_amount"] is None
