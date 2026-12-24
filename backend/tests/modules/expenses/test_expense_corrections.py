"""``ExpenseService.correct_expense`` — audited correction, locked,
idempotent, conflict-aware (financial architecture program, F6, Task 22).

The counterpart to the plain ``PATCH /expenses/{id}`` (``update_expense``)
covered in ``test_expenses.py`` — same split ``treasury``'s own
``update_account``/``correct`` already established.
"""

from __future__ import annotations

import asyncio
import time
from datetime import date
from decimal import Decimal
from uuid import uuid4

import pytest
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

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


# --- F6 Task 38 (QA-03): database integrity, real two-connection concurrency ---

_HOLD_SECONDS = 1.0
_HEAD_START_SECONDS = 0.3


async def _correct_on_its_own_connection(
    engine,
    *,
    clinic_id,
    expense_id,
    changes: dict,
    reason: str,
    idempotency_key: str,
    delay_before_start: float,
    label: str,
    results: dict[str, dict],
) -> None:
    if delay_before_start:
        await asyncio.sleep(delay_before_start)
    maker = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    async with maker() as db:
        started_at = time.monotonic()
        expense = await ExpenseService.correct_expense(
            db, clinic_id, expense_id, changes, None, reason, idempotency_key
        )
        resolved_at = time.monotonic()
        results[label] = {
            "amount": expense.amount,
            "started_at": started_at,
            "resolved_at": resolved_at,
        }


@pytest.mark.asyncio
async def test_concurrent_corrections_on_the_same_expense_serialize_correctly(
    db_session: AsyncSession, test_clinic: Clinic, monkeypatch: pytest.MonkeyPatch
):
    """Two genuinely concurrent corrections, each on its own connection
    and transaction, targeting the *same* expense.

    ``correct_expense`` checks its ``idempotency_key`` (a plain SELECT,
    no lock) *before* taking ``_lock_expense``'s ``FOR UPDATE`` — using
    two distinct keys here deliberately, so that pre-check can never
    short-circuit either call; the real serialization point under test
    is the row lock itself.

    **Found while writing this test, not assumed**: unlike
    ``SettlementService.confirm_settlement``/``reverse_settlement``
    (which leave the commit to their caller), ``correct_expense``
    **commits internally** (``service.py``'s own final ``await
    db.commit()``) — so there is no way to hold its row lock open from
    *outside* the call by sleeping after it returns; by the time it
    returns, the lock is already released. The hold has to happen
    *inside* the call instead, at a point already reached while the
    lock is still held and before that internal commit: the
    ``EXPENSE_CORRECTED`` publish, called from inside
    ``begin_nested()``. Confirmed via a real ``echo=True`` trace before
    settling on this fix — the first draft of this test (holding via
    an external ``asyncio.sleep`` after the call returned) showed
    ``COMMIT`` in the SQL log *before* the call even returned, and
    consequently B never blocked on A's lock at all.

    Worked example: the expense starts at 1200.00. Correction A changes
    it to 1300.00; its own ``EXPENSE_CORRECTED`` publish is patched to
    sleep for ``_HOLD_SECONDS`` before delegating to the real publish,
    holding its row lock open throughout. Correction B, given a head
    start before A even starts the critical section, changes it to
    1400.00. B must genuinely block until A's hold ends and commits;
    B's own ``previous_amount`` snapshot must then reflect A's new
    value (1300.00), never the stale original (1200.00).
    """
    from tests.conftest import TEST_DATABASE_URL

    expense = await _create(db_session, test_clinic)
    await db_session.commit()
    expense_id, clinic_id = expense.id, test_clinic.id

    real_publish = event_bus.publish

    async def _holding_publish(event_type, data, **kwargs):
        if data.get("reason") == "correction A":
            await asyncio.sleep(_HOLD_SECONDS)
        return await real_publish(event_type, data, **kwargs)

    monkeypatch.setattr(event_bus, "publish", _holding_publish)

    engine_a = create_async_engine(TEST_DATABASE_URL, poolclass=NullPool)
    engine_b = create_async_engine(TEST_DATABASE_URL, poolclass=NullPool)
    results: dict[str, dict] = {}
    try:
        await asyncio.gather(
            _correct_on_its_own_connection(
                engine_a,
                clinic_id=clinic_id,
                expense_id=expense_id,
                changes={"amount": Decimal("1300.00")},
                reason="correction A",
                idempotency_key=f"qa03-correct-a-{uuid4()}",
                delay_before_start=0.0,
                label="a",
                results=results,
            ),
            _correct_on_its_own_connection(
                engine_b,
                clinic_id=clinic_id,
                expense_id=expense_id,
                changes={"amount": Decimal("1400.00")},
                reason="correction B",
                idempotency_key=f"qa03-correct-b-{uuid4()}",
                delay_before_start=_HEAD_START_SECONDS,
                label="b",
                results=results,
            ),
        )
    finally:
        await engine_a.dispose()
        await engine_b.dispose()

    assert set(results) == {"a", "b"}
    # A holds its own row lock open for _HOLD_SECONDS (the patched publish's
    # sleep) before its call even returns — so A's own "resolved_at" already
    # reflects the full hold, and is not useful as B's comparison point. The
    # real evidence B genuinely blocked (rather than resolving independently
    # in well under 0.1s, as the first, buggy draft of this test showed via
    # a real echo=True trace) is B's *own* elapsed time: it must be close to
    # the remaining hold after its head start (_HOLD_SECONDS -
    # _HEAD_START_SECONDS ≈ 0.7s), not near-instant.
    b_elapsed = results["b"]["resolved_at"] - results["b"]["started_at"]
    assert b_elapsed >= (_HOLD_SECONDS - _HEAD_START_SECONDS) * 0.5, (
        f"B must have blocked on A's row lock, not resolved independently: {results}"
    )

    # db_session still has the original expense object in its identity
    # map from _create() above — without this, the SELECT below would
    # silently return that same cached, stale object instead of the
    # real persisted row (root CLAUDE.md's own "stored value re-read
    # after expire_all()" convention).
    db_session.expire_all()
    final = (await db_session.execute(select(Expense).where(Expense.id == expense_id))).scalar_one()
    assert final.amount == Decimal("1400.00")

    corrections = (
        (
            await db_session.execute(
                select(ExpenseCorrection)
                .where(ExpenseCorrection.expense_id == expense_id)
                .order_by(ExpenseCorrection.corrected_at)
            )
        )
        .scalars()
        .all()
    )
    assert len(corrections) == 2
    by_reason = {c.reason: c for c in corrections}
    assert by_reason["correction A"].previous_amount == Decimal("1200.00")
    # B resolved after A committed — its own snapshot must reflect A's
    # new value, never the stale original.
    assert by_reason["correction B"].previous_amount == Decimal("1300.00")
