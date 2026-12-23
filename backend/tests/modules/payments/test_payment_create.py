"""Smoke tests for the payments module (issue #53)."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from uuid import uuid4

import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth.models import Clinic, ClinicMembership
from app.core.events import EventType, event_bus
from app.modules.patients.models import Patient


async def _setup_clinic(db: AsyncSession, auth_headers: dict, client: AsyncClient) -> dict:
    me = await client.get("/api/v1/auth/me", headers=auth_headers)
    user_id = me.json()["data"]["user"]["id"]

    clinic = Clinic(
        id=uuid4(),
        name="Test Clinic",
        tax_id="A28000000",
        timezone="Europe/Madrid",
        currency="EUR",
        settings={},
    )
    db.add(clinic)
    await db.flush()
    db.add(ClinicMembership(id=uuid4(), clinic_id=clinic.id, user_id=user_id, role="admin"))

    patient = Patient(
        id=uuid4(),
        clinic_id=clinic.id,
        first_name="Ana",
        last_name="García",
    )
    db.add(patient)
    await db.commit()

    return {
        "clinic_id": str(clinic.id),
        "user_id": user_id,
        "patient_id": str(patient.id),
    }


@pytest.mark.asyncio
async def test_create_payment_with_on_account_allocation(
    client: AsyncClient,
    auth_headers: dict,
    db_session: AsyncSession,
):
    setup = await _setup_clinic(db_session, auth_headers, client)

    body = {
        "patient_id": setup["patient_id"],
        "amount": "150.00",
        "method": "cash",
        "payment_date": date.today().isoformat(),
        "allocations": [{"target_type": "on_account", "amount": "150.00"}],
    }
    resp = await client.post(
        f"/api/v1/payments?clinic_id={setup['clinic_id']}",
        headers=auth_headers,
        json=body,
    )
    assert resp.status_code == 201, resp.text
    data = resp.json()["data"]
    assert Decimal(data["amount"]) == Decimal("150.00")
    assert data["currency"] == "EUR"
    assert len(data["allocations"]) == 1
    assert data["allocations"][0]["target_type"] == "on_account"
    assert Decimal(data["net_amount"]) == Decimal("150.00")


@pytest.mark.asyncio
async def test_allocation_sum_invariant_enforced(
    client: AsyncClient,
    auth_headers: dict,
    db_session: AsyncSession,
):
    setup = await _setup_clinic(db_session, auth_headers, client)

    body = {
        "patient_id": setup["patient_id"],
        "amount": "100.00",
        "method": "cash",
        "payment_date": date.today().isoformat(),
        "allocations": [
            {"target_type": "on_account", "amount": "60.00"}
            # Missing 40 → must fail (record_payment's own check against
            # base_currency_equivalent — GitHub #157 removed the
            # redundant, narrower schema-level check).
        ],
    }
    resp = await client.post(
        f"/api/v1/payments?clinic_id={setup['clinic_id']}",
        headers=auth_headers,
        json=body,
    )
    assert resp.status_code == 422, resp.text


@pytest.mark.asyncio
async def test_refund_partial_then_full(
    client: AsyncClient,
    auth_headers: dict,
    db_session: AsyncSession,
):
    setup = await _setup_clinic(db_session, auth_headers, client)

    create_resp = await client.post(
        f"/api/v1/payments?clinic_id={setup['clinic_id']}",
        headers=auth_headers,
        json={
            "patient_id": setup["patient_id"],
            "amount": "200.00",
            "method": "card",
            "payment_date": date.today().isoformat(),
            "allocations": [{"target_type": "on_account", "amount": "200.00"}],
        },
    )
    payment_id = create_resp.json()["data"]["id"]

    # First refund — partial
    r1 = await client.post(
        f"/api/v1/payments/{payment_id}/refunds?clinic_id={setup['clinic_id']}",
        headers=auth_headers,
        json={
            "amount": "50.00",
            "method": "card",
            "reason_code": "overpaid",
        },
    )
    assert r1.status_code == 201, r1.text

    # Second refund — would exceed cap
    r2 = await client.post(
        f"/api/v1/payments/{payment_id}/refunds?clinic_id={setup['clinic_id']}",
        headers=auth_headers,
        json={
            "amount": "200.00",
            "method": "card",
            "reason_code": "duplicate",
        },
    )
    assert r2.status_code == 422, r2.text


@pytest.mark.asyncio
async def test_refund_event_payload_includes_currency_and_accepts_payment_returned_reason(
    client: AsyncClient,
    auth_headers: dict,
    db_session: AsyncSession,
):
    """``PAYMENT_REFUNDED`` must carry the refunded payment's own currency
    (F6 groundwork — a later task needs it to post a treasury-side
    journal entry without re-querying the payment), and
    ``"payment_returned"`` must be accepted as a reason code (F6 Task 16's
    direct-debit-bounce path).
    """
    setup = await _setup_clinic(db_session, auth_headers, client)

    captured: list[dict] = []

    def _capture(data: dict) -> None:
        captured.append(data)

    event_bus.subscribe(EventType.PAYMENT_REFUNDED, _capture)
    try:
        create_resp = await client.post(
            f"/api/v1/payments?clinic_id={setup['clinic_id']}",
            headers=auth_headers,
            json={
                "patient_id": setup["patient_id"],
                "amount": "80.00",
                # F6 Task 16: "direct_debit" (the method this test originally
                # used — arbitrarily, this test is about the refund payload's
                # currency/reason_code, not about any particular method) is
                # now a staged-collection method — record_payment rejects it
                # without a `pending_collection_id` from a prior claim(). Not
                # what this test is exercising, so "cash" (never gated)
                # stands in instead; see test_staged_collection.py for the
                # staging behavior itself.
                "method": "cash",
                "payment_date": date.today().isoformat(),
                "allocations": [{"target_type": "on_account", "amount": "80.00"}],
            },
        )
        assert create_resp.status_code == 201, create_resp.text
        payment_id = create_resp.json()["data"]["id"]

        refund_resp = await client.post(
            f"/api/v1/payments/{payment_id}/refunds?clinic_id={setup['clinic_id']}",
            headers=auth_headers,
            json={
                "amount": "80.00",
                "method": "cash",
                "reason_code": "payment_returned",
            },
        )
        assert refund_resp.status_code == 201, refund_resp.text
    finally:
        event_bus.unsubscribe(EventType.PAYMENT_REFUNDED, _capture)

    assert len(captured) == 1
    payload = captured[0]
    assert payload["reason_code"] == "payment_returned"
    # The clinic in `_setup_clinic` is created with currency="EUR"; the
    # payload's currency must match the refunded payment's own currency,
    # not be hardcoded or absent.
    assert payload["currency"] == "EUR"


@pytest.mark.asyncio
async def test_patient_ledger_endpoint(
    client: AsyncClient,
    auth_headers: dict,
    db_session: AsyncSession,
):
    setup = await _setup_clinic(db_session, auth_headers, client)

    create_resp = await client.post(
        f"/api/v1/payments?clinic_id={setup['clinic_id']}",
        headers=auth_headers,
        json={
            "patient_id": setup["patient_id"],
            "amount": "300.00",
            # F6 Task 16: "bank_transfer" is now a staged-collection method
            # — see the matching comment on the test above for why "cash"
            # (not what this test is about either) stands in instead.
            "method": "cash",
            "payment_date": date.today().isoformat(),
            "allocations": [{"target_type": "on_account", "amount": "300.00"}],
        },
    )
    # This create call's status was never asserted before F6 Task 16 — the
    # silent failure that gap allowed is exactly how this test broke here
    # (a 422 from the newly-gated "bank_transfer" showed up three lines
    # below as a wrong ledger total, not as an obvious create failure).
    assert create_resp.status_code == 201, create_resp.text

    resp = await client.get(
        f"/api/v1/payments/patients/{setup['patient_id']}/ledger?clinic_id={setup['clinic_id']}",
        headers=auth_headers,
    )
    assert resp.status_code == 200
    ledger = resp.json()["data"]
    assert Decimal(ledger["total_paid"]) == Decimal("300.00")
    # No earned entries seeded, so the entire amount sits as patient credit.
    assert Decimal(ledger["patient_credit"]) == Decimal("300.00")
    assert Decimal(ledger["clinic_receivable"]) == Decimal("0.00")


@pytest.mark.asyncio
async def test_patient_ledger_receivable_is_tax_inclusive(
    client: AsyncClient,
    auth_headers: dict,
    db_session: AsyncSession,
):
    """FIN-01 (financial architecture program F4): a €100 net + €21 VAT
    treatment paid in full for €121 must read as €0 receivable and €0
    credit — not a phantom €21 "overpayment" from comparing gross cash
    against net (ex-tax) production."""
    from datetime import UTC, datetime
    from uuid import uuid4

    from app.modules.payments.models import PatientEarnedEntry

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

    await client.post(
        f"/api/v1/payments?clinic_id={setup['clinic_id']}",
        headers=auth_headers,
        json={
            "patient_id": setup["patient_id"],
            "amount": "121.00",
            "method": "cash",
            "payment_date": date.today().isoformat(),
            "allocations": [{"target_type": "on_account", "amount": "121.00"}],
        },
    )

    resp = await client.get(
        f"/api/v1/payments/patients/{setup['patient_id']}/ledger?clinic_id={setup['clinic_id']}",
        headers=auth_headers,
    )
    assert resp.status_code == 200
    ledger = resp.json()["data"]
    assert Decimal(ledger["total_earned"]) == Decimal("100.00"), (
        "net clinical production stays net -- a distinct number from gross"
    )
    assert Decimal(ledger["total_earned_gross"]) == Decimal("121.00")
    assert Decimal(ledger["clinic_receivable"]) == Decimal("0.00")
    assert Decimal(ledger["patient_credit"]) == Decimal("0.00")


@pytest.mark.asyncio
async def test_idempotency_key_returns_existing_payment(
    client: AsyncClient,
    auth_headers: dict,
    db_session: AsyncSession,
):
    """#365: retrying record_payment with the same key never double-records."""
    setup = await _setup_clinic(db_session, auth_headers, client)
    body = {
        "patient_id": setup["patient_id"],
        "amount": "80.00",
        "method": "card",
        "payment_date": date.today().isoformat(),
        "allocations": [{"target_type": "on_account", "amount": "80.00"}],
        "idempotency_key": "gw-txn-0001",
    }
    first = await client.post(
        f"/api/v1/payments?clinic_id={setup['clinic_id']}", headers=auth_headers, json=body
    )
    assert first.status_code == 201, first.text
    second = await client.post(
        f"/api/v1/payments?clinic_id={setup['clinic_id']}", headers=auth_headers, json=body
    )
    assert second.status_code == 201, second.text
    assert second.json()["data"]["id"] == first.json()["data"]["id"]

    listing = await client.get(
        f"/api/v1/payments?clinic_id={setup['clinic_id']}", headers=auth_headers
    )
    assert listing.json()["total"] == 1

    # A different key is a different payment.
    other = await client.post(
        f"/api/v1/payments?clinic_id={setup['clinic_id']}",
        headers=auth_headers,
        json={**body, "idempotency_key": "gw-txn-0002"},
    )
    assert other.json()["data"]["id"] != first.json()["data"]["id"]


@pytest.mark.asyncio
async def test_india_methods_accepted(
    client: AsyncClient,
    auth_headers: dict,
    db_session: AsyncSession,
):
    setup = await _setup_clinic(db_session, auth_headers, client)
    for method in ("upi", "netbanking"):
        resp = await client.post(
            f"/api/v1/payments?clinic_id={setup['clinic_id']}",
            headers=auth_headers,
            json={
                "patient_id": setup["patient_id"],
                "amount": "10.00",
                "method": method,
                "payment_date": date.today().isoformat(),
                "allocations": [{"target_type": "on_account", "amount": "10.00"}],
            },
        )
        assert resp.status_code == 201, resp.text
        assert resp.json()["data"]["method"] == method


@pytest.mark.asyncio
async def test_idempotency_key_concurrent_race_adopts_winner(
    client: AsyncClient,
    auth_headers: dict,
    db_session: AsyncSession,
    monkeypatch,
):
    """Two concurrent record_payment calls with one key: the loser of the
    unique index must return the winner's payment, not 500 (#365 follow-up)."""
    from sqlalchemy import text

    from app.modules.payments import workflow as wf

    setup = await _setup_clinic(db_session, auth_headers, client)
    original = wf._validate_allocations_for_clinic

    async def validate_then_race(db, clinic_id, allocations, patient_id):
        # Runs after the pre-check SELECT and before the INSERT — inject the
        # concurrent writer's row here so our INSERT collides.
        await original(db, clinic_id, allocations, patient_id)
        await db.execute(
            text(
                "INSERT INTO payments (id, clinic_id, patient_id, amount, currency, "
                " base_currency_equivalent, method, "
                " payment_date, recorded_by, idempotency_key, created_at, updated_at) "
                "VALUES (gen_random_uuid(), :clinic, :patient, 80.00, 'EUR', 80.00, 'card', "
                " CURRENT_DATE, :user, 'gw-race-1', now(), now())"
            ),
            {
                "clinic": setup["clinic_id"],
                "patient": setup["patient_id"],
                "user": setup["user_id"],
            },
        )

    monkeypatch.setattr(wf, "_validate_allocations_for_clinic", validate_then_race)
    resp = await client.post(
        f"/api/v1/payments?clinic_id={setup['clinic_id']}",
        headers=auth_headers,
        json={
            "patient_id": setup["patient_id"],
            "amount": "80.00",
            "method": "card",
            "payment_date": date.today().isoformat(),
            "allocations": [{"target_type": "on_account", "amount": "80.00"}],
            "idempotency_key": "gw-race-1",
        },
    )
    assert resp.status_code == 201, resp.text
    listing = await client.get(
        f"/api/v1/payments?clinic_id={setup['clinic_id']}", headers=auth_headers
    )
    assert listing.json()["total"] == 1


# --------------------------------------------------------------- GitHub #185
# Budget allocation/reservation targets must belong to the SAME patient as
# the payment, not just the same clinic — a staff selection error or a
# stale form must not be able to credit one patient's invoice (or reserve
# an advance) using another patient's receipt.


async def _add_second_patient(db: AsyncSession, clinic_id: str) -> str:
    patient = Patient(
        id=uuid4(),
        clinic_id=clinic_id,
        first_name="Otro",
        last_name="Paciente",
    )
    db.add(patient)
    await db.commit()
    return str(patient.id)


async def _create_budget_for(db: AsyncSession, clinic_id: str, patient_id: str, user_id: str):
    from datetime import date as _date

    from app.modules.budget.models import Budget

    budget = Budget(
        id=uuid4(),
        clinic_id=clinic_id,
        patient_id=patient_id,
        budget_number=f"PRES-OWN-{uuid4().hex[:6]}",
        version=1,
        status="accepted",
        valid_from=_date.today(),
        created_by=user_id,
        subtotal=Decimal("500.00"),
        total_discount=Decimal("0"),
        total_tax=Decimal("0"),
        total=Decimal("500.00"),
    )
    db.add(budget)
    await db.commit()
    await db.refresh(budget)
    return budget


@pytest.mark.asyncio
async def test_payment_cannot_allocate_to_another_patients_budget(
    client: AsyncClient,
    auth_headers: dict,
    db_session: AsyncSession,
):
    setup = await _setup_clinic(db_session, auth_headers, client)
    other_patient_id = await _add_second_patient(db_session, setup["clinic_id"])
    other_budget = await _create_budget_for(
        db_session, setup["clinic_id"], other_patient_id, setup["user_id"]
    )

    resp = await client.post(
        f"/api/v1/payments?clinic_id={setup['clinic_id']}",
        headers=auth_headers,
        json={
            "patient_id": setup["patient_id"],
            "amount": "80.00",
            "method": "card",
            "payment_date": date.today().isoformat(),
            "allocations": [
                {"target_type": "budget", "target_id": str(other_budget.id), "amount": "80.00"}
            ],
        },
    )
    assert resp.status_code == 422, resp.text
    assert "another patient" in resp.text

    listing = await client.get(
        f"/api/v1/payments?clinic_id={setup['clinic_id']}", headers=auth_headers
    )
    assert listing.json()["total"] == 0, "the rejected payment must not have been created"


@pytest.mark.asyncio
async def test_payment_cannot_reserve_against_another_patients_budget(
    client: AsyncClient,
    auth_headers: dict,
    db_session: AsyncSession,
):
    """SET-01 reservation targets go through the same ownership check."""
    setup = await _setup_clinic(db_session, auth_headers, client)
    other_patient_id = await _add_second_patient(db_session, setup["clinic_id"])
    other_budget = await _create_budget_for(
        db_session, setup["clinic_id"], other_patient_id, setup["user_id"]
    )

    resp = await client.post(
        f"/api/v1/payments?clinic_id={setup['clinic_id']}",
        headers=auth_headers,
        json={
            "patient_id": setup["patient_id"],
            "amount": "80.00",
            "method": "card",
            "payment_date": date.today().isoformat(),
            "allocations": [
                {
                    "target_type": "on_account",
                    "amount": "80.00",
                    "reserved_for_budget_id": str(other_budget.id),
                }
            ],
        },
    )
    assert resp.status_code == 422, resp.text
    assert "another patient" in resp.text


@pytest.mark.asyncio
async def test_reallocate_cannot_target_another_patients_budget(
    client: AsyncClient,
    auth_headers: dict,
    db_session: AsyncSession,
):
    setup = await _setup_clinic(db_session, auth_headers, client)
    other_patient_id = await _add_second_patient(db_session, setup["clinic_id"])
    other_budget = await _create_budget_for(
        db_session, setup["clinic_id"], other_patient_id, setup["user_id"]
    )

    created = await client.post(
        f"/api/v1/payments?clinic_id={setup['clinic_id']}",
        headers=auth_headers,
        json={
            "patient_id": setup["patient_id"],
            "amount": "80.00",
            "method": "card",
            "payment_date": date.today().isoformat(),
            "allocations": [{"target_type": "on_account", "amount": "80.00"}],
        },
    )
    assert created.status_code == 201, created.text
    payment_id = created.json()["data"]["id"]

    resp = await client.post(
        f"/api/v1/payments/{payment_id}/reallocate?clinic_id={setup['clinic_id']}",
        headers=auth_headers,
        json={
            "allocations": [
                {"target_type": "budget", "target_id": str(other_budget.id), "amount": "80.00"}
            ]
        },
    )
    assert resp.status_code == 422, resp.text
    assert "another patient" in resp.text
