"""``ExpenseService.correct_expense`` — audited correction, locked,
idempotent, conflict-aware (financial architecture program, F6, Task 22).

The counterpart to the plain ``PATCH /expenses/{id}`` (``update_expense``)
covered in ``test_expenses.py`` — same split ``treasury``'s own
``update_account``/``correct`` already established.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from uuid import uuid4

import pytest
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth.models import Clinic
from app.core.events import event_bus
from app.modules.expenses.models import Expense, ExpenseCorrection
from app.modules.expenses.schemas import ExpenseCreate
from app.modules.expenses.service import (
    ExpenseCorrectionConflictError,
    ExpenseService,
    SystemGeneratedExpenseError,
)


def _record_published(monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, dict]]:
    calls: list[tuple[str, dict]] = []
    original_publish = event_bus.publish

    async def recording_publish(event_type, data, **kwargs):
        calls.append((event_type, data))
        return await original_publish(event_type, data, **kwargs)

    monkeypatch.setattr(event_bus, "publish", recording_publish)
    return calls


async def _create(db: AsyncSession, clinic: Clinic, **overrides) -> Expense:
    defaults = {
        "category": "rent",
        "amount": Decimal("1200.00"),
        "expense_date": date(2026, 8, 1),
    }
    defaults.update(overrides)
    return await ExpenseService.create_expense(db, clinic.id, ExpenseCreate(**defaults), None)


@pytest.mark.asyncio
async def test_correct_expense_records_audit_and_applies_changes(
    db_session: AsyncSession, test_clinic: Clinic
):
    expense = await _create(db_session, test_clinic)
    await db_session.commit()

    updated = await ExpenseService.correct_expense(
        db_session,
        test_clinic.id,
        expense.id,
        {"amount": Decimal("1150.00"), "description": "corrected a typo"},
        actor=None,
        reason="typo in the original amount",
        idempotency_key=f"correct-{uuid4()}",
    )
    assert updated.amount == Decimal("1150.00")
    assert updated.description == "corrected a typo"
    assert updated.category == "rent"  # untouched field preserved

    corrections = (
        (
            await db_session.execute(
                select(ExpenseCorrection).where(ExpenseCorrection.expense_id == expense.id)
            )
        )
        .scalars()
        .all()
    )
    assert len(corrections) == 1
    correction = corrections[0]
    assert correction.reason == "typo in the original amount"
    # The snapshot is the PRE-correction state, not the post-correction one.
    assert correction.previous_amount == Decimal("1200.00")
    assert correction.previous_payment_status == "paid"
    assert correction.previous_posting_reference == f"expense:{expense.id}"


@pytest.mark.asyncio
async def test_correcting_a_system_generated_fee_expense_is_rejected(
    db_session: AsyncSession, test_clinic: Clinic
):
    """Task 22's own named test. A system-generated row (what F6 Task 23's
    event subscriber will create) is tagged by ``source_ref`` — ORM-direct
    here since that subscriber doesn't exist yet, same pattern Task 21's
    own schema-only tests used."""
    expense = Expense(
        clinic_id=test_clinic.id,
        category="other",
        amount=Decimal("5.00"),
        expense_date=date(2026, 8, 1),
        source_ref=f"settlement_fee:{uuid4()}",
    )
    db_session.add(expense)
    await db_session.commit()

    with pytest.raises(SystemGeneratedExpenseError, match="system-generated"):
        await ExpenseService.correct_expense(
            db_session,
            test_clinic.id,
            expense.id,
            {"amount": Decimal("6.00")},
            actor=None,
            reason="trying to touch a system row",
            idempotency_key=f"correct-{uuid4()}",
        )


@pytest.mark.asyncio
async def test_repeated_correction_request_with_the_same_idempotency_key_does_not_duplicate_the_audit_row(  # noqa: E501
    db_session: AsyncSession, test_clinic: Clinic
):
    """Task 22's own named test."""
    expense = await _create(db_session, test_clinic)
    await db_session.commit()
    key = f"correct-{uuid4()}"

    first = await ExpenseService.correct_expense(
        db_session,
        test_clinic.id,
        expense.id,
        {"amount": Decimal("1150.00")},
        actor=None,
        reason="typo in the original amount",
        idempotency_key=key,
    )
    await db_session.commit()
    assert first.amount == Decimal("1150.00")

    second = await ExpenseService.correct_expense(
        db_session,
        test_clinic.id,
        expense.id,
        {"amount": Decimal("1150.00")},
        actor=None,
        reason="typo in the original amount",
        idempotency_key=key,
    )
    assert second.id == first.id
    assert second.amount == Decimal("1150.00")

    corrections = (
        (
            await db_session.execute(
                select(ExpenseCorrection).where(ExpenseCorrection.expense_id == expense.id)
            )
        )
        .scalars()
        .all()
    )
    assert len(corrections) == 1, "a replay must not create a second audit row"


@pytest.mark.asyncio
async def test_correction_with_same_key_different_content_is_rejected(
    db_session: AsyncSession, test_clinic: Clinic
):
    expense_a = await _create(db_session, test_clinic)
    expense_b = await _create(db_session, test_clinic, category="utilities")
    await db_session.commit()
    key = f"correct-{uuid4()}"

    await ExpenseService.correct_expense(
        db_session,
        test_clinic.id,
        expense_a.id,
        {"amount": Decimal("1150.00")},
        actor=None,
        reason="typo",
        idempotency_key=key,
    )
    await db_session.commit()

    with pytest.raises(ExpenseCorrectionConflictError):
        await ExpenseService.correct_expense(
            db_session,
            test_clinic.id,
            expense_b.id,
            {"amount": Decimal("50.00")},
            actor=None,
            reason="a completely different correction",
            idempotency_key=key,
        )


@pytest.mark.asyncio
async def test_correct_expense_rejects_changing_payment_status_or_source_ref(
    db_session: AsyncSession, test_clinic: Clinic
):
    """payment_status has its own dedicated, event-publishing transition
    (mark_paid/paid_to_unpaid) — letting correct_expense touch it would
    let a status flip slip through with no matching event."""
    expense = await _create(db_session, test_clinic)
    await db_session.commit()

    with pytest.raises(ValueError, match="payment_status"):
        await ExpenseService.correct_expense(
            db_session,
            test_clinic.id,
            expense.id,
            {"payment_status": "unpaid"},
            actor=None,
            reason="trying to sneak a status change in",
            idempotency_key=f"correct-{uuid4()}",
        )

    with pytest.raises(ValueError, match="source_ref"):
        await ExpenseService.correct_expense(
            db_session,
            test_clinic.id,
            expense.id,
            {"source_ref": "fake"},
            actor=None,
            reason="trying to fake a system reference",
            idempotency_key=f"correct-{uuid4()}",
        )


@pytest.mark.asyncio
async def test_correct_expense_requires_a_non_empty_reason(
    db_session: AsyncSession, test_clinic: Clinic
):
    expense = await _create(db_session, test_clinic)
    await db_session.commit()

    with pytest.raises(ValueError, match="reason"):
        await ExpenseService.correct_expense(
            db_session,
            test_clinic.id,
            expense.id,
            {"amount": Decimal("1150.00")},
            actor=None,
            reason="",
            idempotency_key=f"correct-{uuid4()}",
        )


@pytest.mark.asyncio
async def test_correct_expense_publishes_expense_corrected_payload_only(
    db_session: AsyncSession, test_clinic: Clinic, monkeypatch: pytest.MonkeyPatch
):
    calls = _record_published(monkeypatch)
    expense = await _create(db_session, test_clinic)
    await db_session.commit()

    await ExpenseService.correct_expense(
        db_session,
        test_clinic.id,
        expense.id,
        {"amount": Decimal("1150.00")},
        actor=None,
        reason="typo",
        idempotency_key=f"correct-{uuid4()}",
    )

    corrected_calls = [c for c in calls if c[0] == "expense.corrected"]
    assert len(corrected_calls) == 1
    payload = corrected_calls[0][1]
    assert payload["expense_id"] == str(expense.id)
    assert payload["reason"] == "typo"
    assert payload["amount"] == "1150.000"
    assert payload["previous_amount"] == "1200.000"
    # Payload-only: an exact, flat key set — no nested object, no leaked
    # ORM/module internals. Widened in F6 Task 23 (previously just
    # clinic_id/expense_id/correction_id/reason/occurred_at) so
    # treasury's own post_expense_corrected subscriber has both the
    # before and after state to reverse-and-repost with.
    assert set(payload.keys()) == {
        "clinic_id",
        "expense_id",
        "correction_id",
        "reason",
        "occurred_at",
        "payment_status",
        "previous_amount",
        "previous_currency",
        "previous_method",
        "amount",
        "currency",
        "method",
    }


@pytest.mark.asyncio
async def test_correction_endpoint_happy_path_over_http(
    client: AsyncClient, auth_headers: dict, test_clinic: Clinic
):
    created = await client.post(
        "/api/v1/expenses/",
        json={"category": "rent", "amount": "1200.00", "expense_date": "2026-08-01"},
        headers=auth_headers,
    )
    assert created.status_code == 201, created.text
    expense_id = created.json()["data"]["id"]

    corrected = await client.post(
        f"/api/v1/expenses/{expense_id}/corrections",
        json={
            "amount": "1150.00",
            "reason": "typo in the original amount",
            "idempotency_key": f"correct-{uuid4()}",
        },
        headers=auth_headers,
    )
    assert corrected.status_code == 201, corrected.text
    assert Decimal(corrected.json()["data"]["amount"]) == Decimal("1150.00")


@pytest.mark.asyncio
async def test_correction_endpoint_requires_a_reason_at_the_schema_layer(
    client: AsyncClient, auth_headers: dict, test_clinic: Clinic
):
    created = await client.post(
        "/api/v1/expenses/",
        json={"category": "rent", "amount": "1200.00", "expense_date": "2026-08-01"},
        headers=auth_headers,
    )
    expense_id = created.json()["data"]["id"]

    response = await client.post(
        f"/api/v1/expenses/{expense_id}/corrections",
        json={"amount": "1150.00", "idempotency_key": f"correct-{uuid4()}"},
        headers=auth_headers,
    )
    assert response.status_code == 422
