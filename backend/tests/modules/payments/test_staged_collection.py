"""Staged (pending) bank_transfer/direct_debit collections (F6 Task 16).

``workflow.record_payment`` is the one chokepoint that rejects a
``bank_transfer``/``direct_debit`` method unless it's been staged first
via ``staged_collection.claim()`` and confirmed via
``pending_collection_id``. These tests prove:

1. the two staged methods are rejected when posted directly (both
   independently — a prior bug elsewhere in this program came from
   testing only one of two similar methods);
2. the *same* rejection holds through billing's real manual-invoice-
   payment call site, not just the payments module's own endpoint;
3. confirming a staged collection atomically commits the staging-state
   flip, the Payment row, and the treasury posting together — a forced
   failure in the treasury leg rolls back all three;
4. a bogus/nonexistent ``pending_collection_id`` is rejected, not
   silently accepted;
5. two concurrent confirmation attempts on the same staged row only let
   one through, via the real ``FOR UPDATE`` lock (genuine two-connection
   concurrency, not a simulation on one shared session);
6. ``claim()``/``cancel()`` their own direct unit-level behaviour —
   wrong clinic, bad status transitions, idempotent replay, mismatched
   replay content.
"""

from __future__ import annotations

import asyncio
from datetime import UTC, date, datetime
from decimal import Decimal
from uuid import UUID, uuid4

import pytest
from httpx import AsyncClient
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth.models import Clinic, ClinicMembership
from app.modules.billing.models import Invoice, InvoiceItem, InvoiceSeries
from app.modules.patients.models import Patient
from app.modules.payments.exceptions import PaymentWorkflowError
from app.modules.payments.models import Payment
from app.modules.payments.staged_collection import StagedCollection, cancel, claim
from app.modules.payments.workflow import record_payment


async def _acting_user_id(db: AsyncSession, clinic_id: UUID) -> UUID:
    membership = (
        await db.execute(select(ClinicMembership).where(ClinicMembership.clinic_id == clinic_id))
    ).scalar_one()
    return membership.user_id


async def _draft_invoice(
    db: AsyncSession, clinic: Clinic, patient: Patient, user_id: UUID
) -> Invoice:
    """Same shape as test_issue_and_payment_guards.py's own helper — a
    minimal, already-issuable draft invoice."""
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
        subtotal=Decimal("100.00"),
        total=Decimal("100.00"),
        created_by=user_id,
    )
    db.add(inv)
    await db.flush()
    db.add(
        InvoiceItem(
            id=uuid4(),
            clinic_id=clinic.id,
            invoice_id=inv.id,
            description="Servicio",
            unit_price=Decimal("100.00"),
            quantity=1,
            vat_rate=0.0,
            line_subtotal=Decimal("100.00"),
            line_tax=Decimal("0.00"),
            line_total=Decimal("100.00"),
            display_order=0,
        )
    )
    await db.commit()
    return inv


# --- 1/2: direct POST rejection, both methods independently --------------


@pytest.mark.asyncio
async def test_direct_post_payments_with_bank_transfer_is_rejected(
    client: AsyncClient, auth_headers: dict, test_clinic: Clinic, test_patient: Patient
) -> None:
    body = {
        "patient_id": str(test_patient.id),
        "amount": "50.00",
        "method": "bank_transfer",
        "payment_date": date.today().isoformat(),
        "allocations": [{"target_type": "on_account", "amount": "50.00"}],
    }
    resp = await client.post("/api/v1/payments", headers=auth_headers, json=body)
    assert resp.status_code == 422, resp.text
    assert "pending_collection_id" in resp.text


@pytest.mark.asyncio
async def test_direct_post_payments_with_direct_debit_is_rejected(
    client: AsyncClient, auth_headers: dict, test_clinic: Clinic, test_patient: Patient
) -> None:
    body = {
        "patient_id": str(test_patient.id),
        "amount": "50.00",
        "method": "direct_debit",
        "payment_date": date.today().isoformat(),
        "allocations": [{"target_type": "on_account", "amount": "50.00"}],
    }
    resp = await client.post("/api/v1/payments", headers=auth_headers, json=body)
    assert resp.status_code == 422, resp.text
    assert "pending_collection_id" in resp.text


# --- 3: through billing's real manual-invoice-payment call site ----------


@pytest.mark.asyncio
@pytest.mark.parametrize("method", ["bank_transfer", "direct_debit"])
async def test_manual_invoice_payment_with_either_staged_method_is_also_rejected(
    client: AsyncClient,
    auth_headers: dict,
    test_clinic: Clinic,
    test_patient: Patient,
    db_session: AsyncSession,
    method: str,
) -> None:
    """``billing.router.apply_payment_to_invoice`` (``POST
    /invoices/{id}/payments``) funnels directly into
    ``payments.workflow.record_payment`` (confirmed by reading that
    function — no ``pending_collection_id`` is threaded through it at
    all). A staged method must be rejected there exactly the same way,
    not just at the payments module's own ``POST /`` endpoint."""
    user_id = await _acting_user_id(db_session, test_clinic.id)
    inv = await _draft_invoice(db_session, test_clinic, test_patient, user_id)
    issued = await client.post(
        f"/api/v1/billing/invoices/{inv.id}/issue", json={}, headers=auth_headers
    )
    assert issued.status_code == 200, issued.text

    resp = await client.post(
        f"/api/v1/billing/invoices/{inv.id}/payments",
        json={"amount": "50.00", "method": method, "payment_date": date.today().isoformat()},
        headers=auth_headers,
    )
    assert resp.status_code == 422, resp.text
    assert "pending_collection_id" in resp.text


# --- 4: atomic confirmation (staging + payment + treasury posting) -------


@pytest.mark.asyncio
async def test_confirming_atomically_commits_staging_state_payment_and_treasury_posting_together(
    test_clinic: Clinic, test_patient: Patient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Same forced-failure mechanism as
    ``tests/modules/treasury/test_events.py::
    test_posting_failure_rolls_back_the_whole_payment`` — monkeypatch
    treasury's own posting function to raise, and prove the *staged
    row* is rolled back to ``pending`` alongside the Payment and the
    TreasuryEntry, on a fresh read from an independent connection."""
    from app.database import async_session_maker
    from app.modules.treasury.models import TreasuryEntry

    async def _boom(*_args: object, **_kwargs: object) -> None:
        raise RuntimeError("simulated treasury posting failure")

    monkeypatch.setattr("app.modules.treasury.events.post_payment_recorded", _boom)

    async with async_session_maker() as db:
        user_id = await _acting_user_id(db, test_clinic.id)
        staged = await claim(
            db,
            clinic_id=test_clinic.id,
            patient_id=test_patient.id,
            method="bank_transfer",
            amount=Decimal("80.00"),
            currency="USD",
            allocations=[{"target_type": "on_account", "amount": "80.00"}],
            claimed_by=user_id,
        )
        staged_id = staged.id
        await db.commit()

    async with async_session_maker() as db:
        user_id = await _acting_user_id(db, test_clinic.id)
        with pytest.raises(RuntimeError, match="simulated treasury posting failure"):
            await record_payment(
                db,
                clinic_id=test_clinic.id,
                currency="USD",
                patient_id=test_patient.id,
                amount=Decimal("80.00"),
                method="bank_transfer",
                payment_date=date.today(),
                recorded_by=user_id,
                allocations=[{"target_type": "on_account", "amount": "80.00"}],
                pending_collection_id=staged_id,
            )
        await db.rollback()

    async with async_session_maker() as verify_db:
        fresh_staged = await verify_db.get(StagedCollection, staged_id)
        assert fresh_staged is not None
        assert fresh_staged.status == "pending", "the staged row must roll back to pending"
        assert fresh_staged.confirmed_payment_id is None
        assert fresh_staged.confirmed_at is None

        payment_count = (
            await verify_db.execute(
                select(func.count()).select_from(Payment).where(Payment.clinic_id == test_clinic.id)
            )
        ).scalar_one()
        assert payment_count == 0, "the Payment row must not survive a rolled-back posting failure"

        treasury_count = (
            await verify_db.execute(
                select(func.count())
                .select_from(TreasuryEntry)
                .where(TreasuryEntry.clinic_id == test_clinic.id)
            )
        ).scalar_one()
        assert treasury_count == 0


# --- 5: bogus pending_collection_id ---------------------------------------


@pytest.mark.asyncio
async def test_a_fake_uuid_passed_as_pending_collection_id_is_rejected_not_silently_accepted(
    db_session: AsyncSession, test_clinic: Clinic, test_patient: Patient
) -> None:
    user_id = await _acting_user_id(db_session, test_clinic.id)
    bogus_id = uuid4()

    with pytest.raises(PaymentWorkflowError, match="not found"):
        await record_payment(
            db_session,
            clinic_id=test_clinic.id,
            currency="USD",
            patient_id=test_patient.id,
            amount=Decimal("30.00"),
            method="bank_transfer",
            payment_date=date.today(),
            recorded_by=user_id,
            allocations=[{"target_type": "on_account", "amount": "30.00"}],
            pending_collection_id=bogus_id,
        )


# --- 6: real two-connection concurrency -----------------------------------


@pytest.mark.asyncio
async def test_concurrent_confirmation_attempts_on_the_same_staged_row_only_one_succeeds(
    test_clinic: Clinic, test_patient: Patient
) -> None:
    """Genuine concurrency via two independent connections
    (``async_session_maker()``, not the shared ``db_session`` fixture) —
    same shape as
    ``test_direct_treatment_invoicing.py::
    test_concurrent_linking_never_links_the_same_earned_entry_twice``.
    The ``FOR UPDATE`` lock ``record_payment`` takes on the staged row
    must serialize the two attempts: exactly one succeeds, the loser
    gets a clean rejection (the row is no longer ``pending`` by the time
    its lock is granted), never a double-spent staged collection."""
    from app.database import async_session_maker

    async with async_session_maker() as db:
        user_id = await _acting_user_id(db, test_clinic.id)
        staged = await claim(
            db,
            clinic_id=test_clinic.id,
            patient_id=test_patient.id,
            method="direct_debit",
            amount=Decimal("40.00"),
            currency="USD",
            allocations=[{"target_type": "on_account", "amount": "40.00"}],
            claimed_by=user_id,
        )
        staged_id = staged.id
        await db.commit()

    async def _confirm() -> str:
        async with async_session_maker() as db:
            user_id = await _acting_user_id(db, test_clinic.id)
            try:
                await record_payment(
                    db,
                    clinic_id=test_clinic.id,
                    currency="USD",
                    patient_id=test_patient.id,
                    amount=Decimal("40.00"),
                    method="direct_debit",
                    payment_date=date.today(),
                    recorded_by=user_id,
                    allocations=[{"target_type": "on_account", "amount": "40.00"}],
                    pending_collection_id=staged_id,
                )
                await db.commit()
                return "confirmed"
            except PaymentWorkflowError:
                await db.rollback()
                return "lost_race"

    results = await asyncio.gather(_confirm(), _confirm(), return_exceptions=True)
    for outcome in results:
        assert not isinstance(outcome, Exception), outcome
    assert sorted(results) == ["confirmed", "lost_race"]

    async with async_session_maker() as verify_db:
        fresh_staged = await verify_db.get(StagedCollection, staged_id)
        assert fresh_staged.status == "confirmed"

        payment_count = (
            await verify_db.execute(
                select(func.count()).select_from(Payment).where(Payment.clinic_id == test_clinic.id)
            )
        ).scalar_one()
        assert payment_count == 1, "exactly one Payment must have been created"


# --- claim()/cancel() unit coverage ---------------------------------------


@pytest.mark.asyncio
async def test_claim_rejects_a_non_staged_method(
    db_session: AsyncSession, test_clinic: Clinic, test_patient: Patient
) -> None:
    user_id = await _acting_user_id(db_session, test_clinic.id)
    with pytest.raises(PaymentWorkflowError, match="not a staged-collection method"):
        await claim(
            db_session,
            clinic_id=test_clinic.id,
            patient_id=test_patient.id,
            method="cash",
            amount=Decimal("10.00"),
            currency="USD",
            allocations=[{"target_type": "on_account", "amount": "10.00"}],
            claimed_by=user_id,
        )


@pytest.mark.asyncio
async def test_claim_requires_at_least_one_allocation(
    db_session: AsyncSession, test_clinic: Clinic, test_patient: Patient
) -> None:
    user_id = await _acting_user_id(db_session, test_clinic.id)
    with pytest.raises(PaymentWorkflowError, match="allocation required"):
        await claim(
            db_session,
            clinic_id=test_clinic.id,
            patient_id=test_patient.id,
            method="bank_transfer",
            amount=Decimal("10.00"),
            currency="USD",
            allocations=[],
            claimed_by=user_id,
        )


@pytest.mark.asyncio
async def test_claim_idempotent_replay_returns_the_existing_row(
    db_session: AsyncSession, test_clinic: Clinic, test_patient: Patient
) -> None:
    user_id = await _acting_user_id(db_session, test_clinic.id)
    key = f"staged-{uuid4()}"

    first = await claim(
        db_session,
        clinic_id=test_clinic.id,
        patient_id=test_patient.id,
        method="bank_transfer",
        amount=Decimal("20.00"),
        currency="USD",
        allocations=[{"target_type": "on_account", "amount": "20.00"}],
        claimed_by=user_id,
        idempotency_key=key,
    )
    await db_session.commit()

    second = await claim(
        db_session,
        clinic_id=test_clinic.id,
        patient_id=test_patient.id,
        method="bank_transfer",
        amount=Decimal("20.00"),
        currency="USD",
        allocations=[{"target_type": "on_account", "amount": "20.00"}],
        claimed_by=user_id,
        idempotency_key=key,
    )
    assert second.id == first.id

    count = (
        await db_session.execute(
            select(func.count())
            .select_from(StagedCollection)
            .where(StagedCollection.clinic_id == test_clinic.id)
        )
    ).scalar_one()
    assert count == 1, "a replay must not insert a second row"


@pytest.mark.asyncio
async def test_claim_mismatched_replay_content_is_rejected(
    db_session: AsyncSession, test_clinic: Clinic, test_patient: Patient
) -> None:
    """Deliberately stricter than record_payment's own idempotency-key
    precedent (that function returns the winner on any key match with
    no content check) — see claim()'s own docstring for why a staged
    collection's replay needs a content match."""
    user_id = await _acting_user_id(db_session, test_clinic.id)
    key = f"staged-{uuid4()}"

    await claim(
        db_session,
        clinic_id=test_clinic.id,
        patient_id=test_patient.id,
        method="bank_transfer",
        amount=Decimal("20.00"),
        currency="USD",
        allocations=[{"target_type": "on_account", "amount": "20.00"}],
        claimed_by=user_id,
        idempotency_key=key,
    )
    await db_session.commit()

    with pytest.raises(PaymentWorkflowError, match="different staged collection"):
        await claim(
            db_session,
            clinic_id=test_clinic.id,
            patient_id=test_patient.id,
            method="bank_transfer",
            amount=Decimal("999.00"),  # different amount under the same key
            currency="USD",
            allocations=[{"target_type": "on_account", "amount": "999.00"}],
            claimed_by=user_id,
            idempotency_key=key,
        )


@pytest.mark.asyncio
async def test_cancel_a_pending_claim(
    db_session: AsyncSession, test_clinic: Clinic, test_patient: Patient
) -> None:
    user_id = await _acting_user_id(db_session, test_clinic.id)
    staged = await claim(
        db_session,
        clinic_id=test_clinic.id,
        patient_id=test_patient.id,
        method="bank_transfer",
        amount=Decimal("15.00"),
        currency="USD",
        allocations=[{"target_type": "on_account", "amount": "15.00"}],
        claimed_by=user_id,
    )
    await db_session.commit()

    cancelled = await cancel(
        db_session, clinic_id=test_clinic.id, staged_id=staged.id, cancelled_by=user_id
    )
    assert cancelled.status == "cancelled"
    assert cancelled.cancelled_by == user_id
    assert cancelled.cancelled_at is not None


@pytest.mark.asyncio
async def test_cancel_wrong_clinic_is_rejected(
    db_session: AsyncSession, test_clinic: Clinic, test_patient: Patient
) -> None:
    user_id = await _acting_user_id(db_session, test_clinic.id)
    staged = await claim(
        db_session,
        clinic_id=test_clinic.id,
        patient_id=test_patient.id,
        method="bank_transfer",
        amount=Decimal("15.00"),
        currency="USD",
        allocations=[{"target_type": "on_account", "amount": "15.00"}],
        claimed_by=user_id,
    )
    await db_session.commit()

    with pytest.raises(PaymentWorkflowError, match="not found"):
        await cancel(db_session, clinic_id=uuid4(), staged_id=staged.id, cancelled_by=user_id)


@pytest.mark.asyncio
async def test_cancel_already_cancelled_is_rejected(
    db_session: AsyncSession, test_clinic: Clinic, test_patient: Patient
) -> None:
    user_id = await _acting_user_id(db_session, test_clinic.id)
    staged = await claim(
        db_session,
        clinic_id=test_clinic.id,
        patient_id=test_patient.id,
        method="bank_transfer",
        amount=Decimal("15.00"),
        currency="USD",
        allocations=[{"target_type": "on_account", "amount": "15.00"}],
        claimed_by=user_id,
    )
    await db_session.commit()
    await cancel(db_session, clinic_id=test_clinic.id, staged_id=staged.id, cancelled_by=user_id)
    await db_session.commit()

    with pytest.raises(PaymentWorkflowError, match="cannot be cancelled"):
        await cancel(
            db_session, clinic_id=test_clinic.id, staged_id=staged.id, cancelled_by=user_id
        )


@pytest.mark.asyncio
async def test_cancel_an_already_confirmed_claim_is_rejected(
    db_session: AsyncSession, test_clinic: Clinic, test_patient: Patient
) -> None:
    user_id = await _acting_user_id(db_session, test_clinic.id)
    staged = await claim(
        db_session,
        clinic_id=test_clinic.id,
        patient_id=test_patient.id,
        method="bank_transfer",
        amount=Decimal("25.00"),
        currency="USD",
        allocations=[{"target_type": "on_account", "amount": "25.00"}],
        claimed_by=user_id,
    )
    await db_session.commit()

    await record_payment(
        db_session,
        clinic_id=test_clinic.id,
        currency="USD",
        patient_id=test_patient.id,
        amount=Decimal("25.00"),
        method="bank_transfer",
        payment_date=date.today(),
        recorded_by=user_id,
        allocations=[{"target_type": "on_account", "amount": "25.00"}],
        pending_collection_id=staged.id,
    )
    await db_session.commit()

    with pytest.raises(PaymentWorkflowError, match="cannot be cancelled"):
        await cancel(
            db_session, clinic_id=test_clinic.id, staged_id=staged.id, cancelled_by=user_id
        )


# --- HTTP surface for claim/cancel -----------------------------------------


@pytest.mark.asyncio
async def test_staged_collections_http_claim_confirm_round_trip(
    client: AsyncClient,
    auth_headers: dict,
    test_clinic: Clinic,
    test_patient: Patient,
    db_session: AsyncSession,
) -> None:
    claim_resp = await client.post(
        "/api/v1/payments/staged-collections",
        headers=auth_headers,
        json={
            "patient_id": str(test_patient.id),
            "method": "bank_transfer",
            "amount": "60.00",
            "allocations": [{"target_type": "on_account", "amount": "60.00"}],
        },
    )
    assert claim_resp.status_code == 201, claim_resp.text
    staged_data = claim_resp.json()["data"]
    assert staged_data["status"] == "pending"

    confirm_resp = await client.post(
        "/api/v1/payments",
        headers=auth_headers,
        json={
            "patient_id": str(test_patient.id),
            "amount": "60.00",
            "method": "bank_transfer",
            "payment_date": date.today().isoformat(),
            "allocations": [{"target_type": "on_account", "amount": "60.00"}],
            "pending_collection_id": staged_data["id"],
        },
    )
    assert confirm_resp.status_code == 201, confirm_resp.text
    payment_id = confirm_resp.json()["data"]["id"]

    # The positive-path flip itself: without workflow.record_payment's
    # `if staged is not None: staged.status = "confirmed"; ...` block,
    # this would still read back "pending" forever — nothing else in
    # this test exercises that assignment (the forced-failure test
    # above only proves the *rollback* half, which holds trivially even
    # if the flip were never implemented at all).
    db_session.expire_all()
    fresh_staged = await db_session.get(StagedCollection, UUID(staged_data["id"]))
    assert fresh_staged.status == "confirmed"
    assert str(fresh_staged.confirmed_payment_id) == payment_id
    assert fresh_staged.confirmed_at is not None


@pytest.mark.asyncio
async def test_staged_collections_http_claim_then_cancel(
    client: AsyncClient, auth_headers: dict, test_clinic: Clinic, test_patient: Patient
) -> None:
    claim_resp = await client.post(
        "/api/v1/payments/staged-collections",
        headers=auth_headers,
        json={
            "patient_id": str(test_patient.id),
            "method": "direct_debit",
            "amount": "35.00",
            "allocations": [{"target_type": "on_account", "amount": "35.00"}],
        },
    )
    assert claim_resp.status_code == 201, claim_resp.text
    staged_id = claim_resp.json()["data"]["id"]

    cancel_resp = await client.post(
        f"/api/v1/payments/staged-collections/{staged_id}/cancel",
        headers=auth_headers,
    )
    assert cancel_resp.status_code == 200, cancel_resp.text
    assert cancel_resp.json()["data"]["status"] == "cancelled"


async def _claim_http(
    client: AsyncClient,
    auth_headers: dict,
    patient_id: UUID,
    *,
    method: str = "bank_transfer",
    amount: str = "25.00",
) -> dict:
    resp = await client.post(
        "/api/v1/payments/staged-collections",
        headers=auth_headers,
        json={
            "patient_id": str(patient_id),
            "method": method,
            "amount": amount,
            "allocations": [{"target_type": "on_account", "amount": amount}],
        },
    )
    assert resp.status_code == 201, resp.text
    return resp.json()["data"]


@pytest.mark.asyncio
async def test_list_staged_collections_returns_patient_name_and_defaults_to_clinic_scope(
    client: AsyncClient, auth_headers: dict, test_clinic: Clinic, test_patient: Patient
) -> None:
    """F6 Task 32: GET /staged-collections must stay reachable (the
    documented routing gotcha, payments/CLAUDE.md — a static-prefix
    route registered after GET /{payment_id} never gets reached) and
    must include the patient's display name, which the row-level
    claim()/cancel() endpoints deliberately never eager-load."""
    staged = await _claim_http(client, auth_headers, test_patient.id, amount="42.50")

    resp = await client.get("/api/v1/payments/staged-collections", headers=auth_headers)
    assert resp.status_code == 200, resp.text
    body = resp.json()
    row = next(r for r in body["data"] if r["id"] == staged["id"])
    assert row["patient"]["first_name"] == "Test"
    assert row["patient"]["last_name"] == "Patient"
    assert row["status"] == "pending"


@pytest.mark.asyncio
async def test_list_staged_collections_filters_by_status_and_method(
    client: AsyncClient, auth_headers: dict, test_clinic: Clinic, test_patient: Patient
) -> None:
    pending = await _claim_http(
        client, auth_headers, test_patient.id, method="bank_transfer", amount="10.00"
    )
    cancelled = await _claim_http(
        client, auth_headers, test_patient.id, method="direct_debit", amount="20.00"
    )
    cancel_resp = await client.post(
        f"/api/v1/payments/staged-collections/{cancelled['id']}/cancel", headers=auth_headers
    )
    assert cancel_resp.status_code == 200, cancel_resp.text

    pending_only = await client.get(
        "/api/v1/payments/staged-collections?status=pending", headers=auth_headers
    )
    assert pending_only.status_code == 200, pending_only.text
    ids = [r["id"] for r in pending_only.json()["data"]]
    assert pending["id"] in ids
    assert cancelled["id"] not in ids

    bank_transfer_only = await client.get(
        "/api/v1/payments/staged-collections?method=bank_transfer", headers=auth_headers
    )
    assert bank_transfer_only.status_code == 200, bank_transfer_only.text
    bt_ids = [r["id"] for r in bank_transfer_only.json()["data"]]
    assert pending["id"] in bt_ids
    assert cancelled["id"] not in bt_ids


@pytest.mark.asyncio
async def test_list_staged_collections_is_clinic_scoped(
    client: AsyncClient,
    auth_headers: dict,
    test_clinic: Clinic,
    test_patient: Patient,
    db_session: AsyncSession,
) -> None:
    """Multi-tenancy (root CLAUDE.md, mandatory): a staged collection
    claimed in a different clinic must never leak into this clinic's
    list — confirmed directly via a row inserted in another clinic,
    not just by trusting the WHERE clause in isolation."""
    own = await _claim_http(client, auth_headers, test_patient.id, amount="15.00")

    other_clinic = Clinic(
        name="Other Clinic (staged-list isolation)", tax_id="B77777777", timezone="UTC", settings={}
    )
    db_session.add(other_clinic)
    await db_session.flush()
    other_patient = Patient(clinic_id=other_clinic.id, first_name="Other", last_name="Clinic")
    db_session.add(other_patient)
    await db_session.flush()
    other_staged = StagedCollection(
        clinic_id=other_clinic.id,
        patient_id=other_patient.id,
        method="bank_transfer",
        amount=Decimal("99.00"),
        currency="USD",
        allocations=[{"target_type": "on_account", "amount": "99.00"}],
        status="pending",
        claimed_at=datetime.now(UTC),
        claimed_by=(await _acting_user_id(db_session, test_clinic.id)),
    )
    db_session.add(other_staged)
    await db_session.commit()

    resp = await client.get("/api/v1/payments/staged-collections", headers=auth_headers)
    assert resp.status_code == 200, resp.text
    ids = [r["id"] for r in resp.json()["data"]]
    assert own["id"] in ids
    assert str(other_staged.id) not in ids


# --- F6 Task 41 (QA-06): RBAC, full matrix ---------------------------------


@pytest.mark.asyncio
async def test_denies_roles_without_payments_grant_on_staged_collection_routes(
    client: AsyncClient, db_session: AsyncSession, test_clinic: Clinic
):
    """Same shape as treasury's own ``test_denies_roles_without_treasury_
    grant``/expenses' own ``test_denies_roles_without_expenses_grant``.
    The staged-collection routes reuse the module's pre-existing
    ``payments.record.{read,write}`` permissions (not new ones), but a
    new route can still wire the wrong permission string by typo — this
    confirms the three routes this task added actually enforce it."""
    from app.core.auth.models import ClinicMembership, User
    from app.core.auth.service import create_access_token, hash_password

    user = User(
        id=uuid4(),
        email=f"no-payments-grant-{uuid4().hex[:6]}@t.c",
        password_hash=hash_password("TestPass1234"),
        first_name="N",
        last_name="G",
        is_active=True,
    )
    db_session.add(user)
    await db_session.flush()
    db_session.add(
        ClinicMembership(id=uuid4(), user_id=user.id, clinic_id=test_clinic.id, role="guest")
    )
    await db_session.commit()
    headers = {"Authorization": f"Bearer {create_access_token(user.id, token_version=0)}"}

    assert (
        await client.get("/api/v1/payments/staged-collections", headers=headers)
    ).status_code == 403
    assert (
        await client.post(
            "/api/v1/payments/staged-collections",
            json={
                "patient_id": str(uuid4()),
                "method": "bank_transfer",
                "amount": 10,
                "allocations": [{"target_type": "on_account", "amount": 10}],
            },
            headers=headers,
        )
    ).status_code == 403
    assert (
        await client.post(f"/api/v1/payments/staged-collections/{uuid4()}/cancel", headers=headers)
    ).status_code == 403
