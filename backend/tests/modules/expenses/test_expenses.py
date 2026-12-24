"""expenses: happy-path CRUD + tenant isolation."""

from __future__ import annotations

from datetime import UTC, date, datetime
from decimal import Decimal
from uuid import UUID, uuid4

import pytest
from fastapi import HTTPException
from httpx import AsyncClient
from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth.models import Clinic, ClinicMembership
from app.core.events import event_bus
from app.modules.expenses.models import Expense, ExpenseCorrection, ExpenseReceipt
from app.modules.expenses.schemas import ExpenseCreate, ExpenseUpdate
from app.modules.expenses.service import ExpenseService, SystemGeneratedExpenseError


async def _acting_user_id(db: AsyncSession, clinic_id: UUID) -> UUID:
    membership = (
        await db.execute(select(ClinicMembership).where(ClinicMembership.clinic_id == clinic_id))
    ).scalar_one()
    return membership.user_id


def _record_published(monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, dict]]:
    calls: list[tuple[str, dict]] = []
    original_publish = event_bus.publish

    async def recording_publish(event_type, data, **kwargs):
        calls.append((event_type, data))
        return await original_publish(event_type, data, **kwargs)

    monkeypatch.setattr(event_bus, "publish", recording_publish)
    return calls


@pytest.mark.asyncio
async def test_create_list_update_delete_happy_path(db_session: AsyncSession, test_clinic: Clinic):
    expense = await ExpenseService.create_expense(
        db_session,
        test_clinic.id,
        ExpenseCreate(category="rent", amount=Decimal("1200.00"), expense_date=date(2026, 8, 1)),
        created_by=None,
    )
    assert expense.category == "rent"
    assert expense.amount == Decimal("1200.00")

    rows, total = await ExpenseService.list_expenses(db_session, test_clinic.id)
    assert total == 1
    assert rows[0].id == expense.id

    updated = await ExpenseService.update_expense(
        db_session, test_clinic.id, expense.id, ExpenseUpdate(amount=Decimal("1250.00"))
    )
    assert updated.amount == Decimal("1250.00")
    assert updated.category == "rent"  # unset fields untouched

    await ExpenseService.delete_expense(db_session, test_clinic.id, expense.id)

    rows, total = await ExpenseService.list_expenses(db_session, test_clinic.id)
    assert total == 0


@pytest.mark.asyncio
async def test_delete_is_soft_not_hard(db_session: AsyncSession, test_clinic: Clinic):
    """FIN-09: delete must not destroy the row — rent/salary history must
    stay recoverable (a DB-level un-delete, not a self-service UI
    restore, is in scope for F1)."""
    expense = await ExpenseService.create_expense(
        db_session,
        test_clinic.id,
        ExpenseCreate(category="rent", amount=Decimal("1200.00"), expense_date=date(2026, 8, 1)),
        created_by=None,
    )
    await ExpenseService.delete_expense(db_session, test_clinic.id, expense.id)

    # Excluded from normal reads...
    with pytest.raises(HTTPException) as exc_info:
        await ExpenseService.get_expense(db_session, test_clinic.id, expense.id)
    assert exc_info.value.status_code == 404

    # ...but the row itself still exists, with a recovery timestamp.
    from sqlalchemy import select

    from app.modules.expenses.models import Expense

    result = await db_session.execute(select(Expense).where(Expense.id == expense.id))
    row = result.scalar_one()
    assert row.deleted_at is not None
    assert row.amount == Decimal("1200.00")


@pytest.mark.asyncio
async def test_monthly_totals_by_category(db_session: AsyncSession, test_clinic: Clinic):
    await ExpenseService.create_expense(
        db_session,
        test_clinic.id,
        ExpenseCreate(category="rent", amount=Decimal("1000.00"), expense_date=date(2026, 8, 5)),
        created_by=None,
    )
    await ExpenseService.create_expense(
        db_session,
        test_clinic.id,
        ExpenseCreate(
            category="utilities", amount=Decimal("150.00"), expense_date=date(2026, 8, 10)
        ),
        created_by=None,
    )
    # Different month -- must not be included in the August total.
    await ExpenseService.create_expense(
        db_session,
        test_clinic.id,
        ExpenseCreate(category="rent", amount=Decimal("1000.00"), expense_date=date(2026, 9, 1)),
        created_by=None,
    )

    totals = await ExpenseService.monthly_totals_by_category(db_session, test_clinic.id, 2026, 8)
    by_category = {t.category: t.total for t in totals}
    assert by_category["rent"] == Decimal("1000.00")
    assert by_category["utilities"] == Decimal("150.00")


@pytest.mark.asyncio
async def test_expenses_are_clinic_scoped(db_session: AsyncSession, test_clinic: Clinic):
    other_clinic = Clinic(
        id=uuid4(), name="Other Clinic", tax_id="B22222222", address={}, settings={}
    )
    db_session.add(other_clinic)
    await db_session.commit()

    other_expense = await ExpenseService.create_expense(
        db_session,
        other_clinic.id,
        ExpenseCreate(
            category="salaries", amount=Decimal("5000.00"), expense_date=date(2026, 8, 1)
        ),
        created_by=None,
    )

    with pytest.raises(HTTPException) as exc_info:
        await ExpenseService.get_expense(db_session, test_clinic.id, other_expense.id)
    assert exc_info.value.status_code == 404

    rows, total = await ExpenseService.list_expenses(db_session, test_clinic.id)
    assert total == 0
    assert other_expense.id not in [r.id for r in rows]

    totals = await ExpenseService.monthly_totals_by_category(db_session, test_clinic.id, 2026, 8)
    assert totals == []


@pytest.mark.asyncio
async def test_date_range_filter_over_http(
    client: AsyncClient, auth_headers: dict, test_clinic: Clinic
):
    """HTTP-level regression for the date filters: they used to be typed
    as str in the router, which 500'd on asyncpg with ``operator does not
    exist: date >= character varying`` once a range was actually sent."""

    async def _create(category: str, day: str) -> None:
        res = await client.post(
            "/api/v1/expenses/",
            json={"category": category, "amount": "100.00", "expense_date": day},
            headers=auth_headers,
        )
        assert res.status_code == 201, res.text

    await _create("rent", "2026-08-01")
    await _create("utilities", "2026-08-15")
    await _create("rent", "2026-09-01")

    async def _list(**params: str) -> list[dict]:
        res = await client.get("/api/v1/expenses/", params=params, headers=auth_headers)
        assert res.status_code == 200, res.text
        return res.json()["data"]

    august = await _list(date_from="2026-08-01", date_to="2026-08-31")
    assert {e["category"] for e in august} == {"rent", "utilities"}

    # List is ordered by expense_date desc.
    only_from = await _list(date_from="2026-08-20")
    assert [e["expense_date"] for e in only_from] == ["2026-09-01"]

    only_to = await _list(date_to="2026-08-10")
    assert [e["expense_date"] for e in only_to] == ["2026-08-01"]

    combined_with_category = await _list(
        category="rent", date_from="2026-08-01", date_to="2026-09-30"
    )
    assert [e["expense_date"] for e in combined_with_category] == ["2026-09-01", "2026-08-01"]


# --------------------------------------------------------------- GitHub #175
# PATCH must reject explicit null on a NOT NULL column with a clear 422,
# never a 500 from a bare DB constraint violation falling through main.py's
# generic handler.


@pytest.mark.asyncio
async def test_patch_rejects_explicit_null_on_required_fields_over_http(
    client: AsyncClient, auth_headers: dict, test_clinic: Clinic, db_session: AsyncSession
):
    created = await client.post(
        "/api/v1/expenses/",
        json={"category": "rent", "amount": "1200.00", "expense_date": "2026-08-01"},
        headers=auth_headers,
    )
    assert created.status_code == 201, created.text
    expense_id = created.json()["data"]["id"]

    for field in ("category", "amount", "expense_date"):
        res = await client.patch(
            f"/api/v1/expenses/{expense_id}",
            json={field: None},
            headers=auth_headers,
        )
        assert res.status_code == 422, (field, res.text)
        assert field in res.text

    # The rejected attempts must not have mutated the row.
    from app.modules.expenses.models import Expense

    row = (
        await db_session.execute(select(Expense).where(Expense.id == UUID(expense_id)))
    ).scalar_one()
    assert row.category == "rent"
    assert row.amount == Decimal("1200.00")
    assert row.expense_date == date(2026, 8, 1)


@pytest.mark.asyncio
async def test_patch_still_allows_clearing_nullable_description(
    db_session: AsyncSession, test_clinic: Clinic
):
    expense = await ExpenseService.create_expense(
        db_session,
        test_clinic.id,
        ExpenseCreate(
            category="rent",
            amount=Decimal("1200.00"),
            expense_date=date(2026, 8, 1),
            description="initial note",
        ),
        created_by=None,
    )
    updated = await ExpenseService.update_expense(
        db_session, test_clinic.id, expense.id, ExpenseUpdate(description=None)
    )
    assert updated.description is None


def test_expense_update_schema_rejects_explicit_null_directly() -> None:
    """Unit-level proof the validator fires regardless of transport —
    the same guard the HTTP test above exercises end-to-end."""
    from pydantic import ValidationError

    with pytest.raises(ValidationError, match="category"):
        ExpenseUpdate(category=None)
    with pytest.raises(ValidationError, match="amount"):
        ExpenseUpdate(amount=None)
    with pytest.raises(ValidationError, match="expense_date"):
        ExpenseUpdate(expense_date=None)
    # Omitted (never passed) stays valid — this is the "leave unchanged" case.
    ExpenseUpdate()


# --------------------------------------------------------------------------
# F6 Task 21: currency/method/payment_status/source_ref, precision widening
# --------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_amount_precision_widened_to_three_decimals(
    db_session: AsyncSession, test_clinic: Clinic
):
    """Worked example: a genuine 3-decimal value (what a KWD/BHD/OMR
    expense amount can legitimately be) is accepted at BOTH the schema
    and the database layer, and round-trips exactly — not silently
    rounded to 2 decimals. Exercises the real end-to-end path
    (``ExpenseCreate`` -> ``create_expense`` -> a fresh DB read), not just
    the model in isolation, since a schema/service/DB mismatch is
    precisely the defect class this program has already found twice
    elsewhere (treasury's ``AccountCreate``/``TransferRequest``).
    """
    payload = ExpenseCreate(
        category="supplies", amount=Decimal("123.456"), expense_date=date(2026, 8, 1)
    )
    expense = await ExpenseService.create_expense(db_session, test_clinic.id, payload, None)
    assert expense.amount == Decimal("123.456")

    # Capture the plain id first: expire_all() also expires the fixture's
    # own id attribute, and an async session can't lazy-load inline.
    expense_id = expense.id
    db_session.expire_all()
    fresh = await db_session.get(Expense, expense_id)
    assert fresh.amount == Decimal("123.456")


def test_four_decimal_amount_is_422_not_silently_rounded() -> None:
    """The schema boundary: a 4th decimal digit is rejected outright
    (never silently truncated/rounded to fit)."""
    with pytest.raises(ValidationError):
        ExpenseCreate(category="supplies", amount=Decimal("123.4567"), expense_date=date.today())
    with pytest.raises(ValidationError):
        ExpenseUpdate(amount=Decimal("123.4567"))


@pytest.mark.asyncio
async def test_new_columns_have_correct_defaults_for_an_ordinary_create(
    db_session: AsyncSession, test_clinic: Clinic
):
    """An ordinary manual expense entry (the only kind ``ExpenseCreate``
    can produce — ``source_ref`` is never accepted on this schema) gets
    the honest backfill defaults: currency USD, method 'other' (not a
    guessed specific method), payment_status 'paid' (every pre-Task-21
    expense was implicitly already paid), source_ref NULL (never
    system-generated)."""
    expense = await ExpenseService.create_expense(
        db_session,
        test_clinic.id,
        ExpenseCreate(category="rent", amount=Decimal("500.00"), expense_date=date(2026, 8, 1)),
        None,
    )
    assert expense.currency == "USD"
    assert expense.method == "other"
    assert expense.payment_status == "paid"
    assert expense.source_ref is None


def test_source_ref_is_not_a_field_on_any_public_schema() -> None:
    """Global Constraints: source_ref is never accepted on any
    public-facing schema — the only legal way to set it is the internal
    event-handler path Task 23 builds. Proven here at the schema level
    (not present at all, so no caller can smuggle a value through),
    independent of whatever Task 22's router/service code ends up doing."""
    assert "source_ref" not in ExpenseCreate.model_fields
    assert "source_ref" not in ExpenseUpdate.model_fields


@pytest.mark.asyncio
async def test_method_and_payment_status_check_constraints_reject_bad_values(
    db_session: AsyncSession, test_clinic: Clinic
):
    """Direct model-level proof the new CHECK constraints are real —
    ExpenseCreate/ExpenseUpdate can't produce an invalid value (closed
    Literal), so this constructs the row directly, the same way a bug
    in a *future* internal code path (Task 23's event handler, which
    never goes through the public schemas) would be caught."""
    # Captured once: rollback() below expires the whole session, including
    # the fixture's own id attribute, and an async session can't lazy-load
    # inline.
    clinic_id = test_clinic.id

    bad_method = Expense(
        clinic_id=clinic_id,
        category="rent",
        amount=Decimal("100.00"),
        expense_date=date(2026, 8, 1),
        method="bitcoin",
    )
    db_session.add(bad_method)
    with pytest.raises(IntegrityError, match="ck_expenses_method"):
        await db_session.flush()
    await db_session.rollback()

    bad_status = Expense(
        clinic_id=clinic_id,
        category="rent",
        amount=Decimal("100.00"),
        expense_date=date(2026, 8, 1),
        payment_status="pending",
    )
    db_session.add(bad_status)
    with pytest.raises(IntegrityError, match="ck_expenses_payment_status"):
        await db_session.flush()
    await db_session.rollback()


@pytest.mark.asyncio
async def test_expense_correction_model_records_a_full_snapshot(
    db_session: AsyncSession, test_clinic: Clinic
):
    """Schema-only proof (ExpenseService.correct_expense is Task 22, not
    built yet) that ExpenseCorrection's own shape is correct: every
    snapshot field round-trips, reason can't be empty, and
    idempotency_key is genuinely unique."""
    expense = await ExpenseService.create_expense(
        db_session,
        test_clinic.id,
        ExpenseCreate(category="rent", amount=Decimal("1200.00"), expense_date=date(2026, 8, 1)),
        None,
    )

    correction = ExpenseCorrection(
        expense_id=expense.id,
        corrected_by=None,
        corrected_at=datetime.now(UTC),
        reason="typo in the original amount",
        previous_amount=expense.amount,
        previous_expense_date=expense.expense_date,
        previous_category=expense.category,
        previous_currency=expense.currency,
        previous_method=expense.method,
        previous_payment_status=expense.payment_status,
        previous_posting_reference=f"expense:{expense.id}",
        idempotency_key=f"correct-{uuid4()}",
    )
    db_session.add(correction)
    await db_session.flush()
    await db_session.refresh(correction)
    assert correction.previous_amount == Decimal("1200.00")
    assert correction.previous_posting_reference == f"expense:{expense.id}"


@pytest.mark.asyncio
async def test_expense_correction_reason_cannot_be_empty(
    db_session: AsyncSession, test_clinic: Clinic
):
    expense = await ExpenseService.create_expense(
        db_session,
        test_clinic.id,
        ExpenseCreate(category="rent", amount=Decimal("1200.00"), expense_date=date(2026, 8, 1)),
        None,
    )
    bad = ExpenseCorrection(
        expense_id=expense.id,
        corrected_by=None,
        corrected_at=datetime.now(UTC),
        reason="",
        previous_amount=expense.amount,
        previous_expense_date=expense.expense_date,
        previous_category=expense.category,
        previous_currency=expense.currency,
        previous_method=expense.method,
        previous_payment_status=expense.payment_status,
        idempotency_key=f"correct-{uuid4()}",
    )
    db_session.add(bad)
    with pytest.raises(IntegrityError, match="ck_expense_corrections_reason_not_empty"):
        await db_session.flush()
    await db_session.rollback()


@pytest.mark.asyncio
async def test_expense_correction_idempotency_key_is_unique(
    db_session: AsyncSession, test_clinic: Clinic
):
    expense = await ExpenseService.create_expense(
        db_session,
        test_clinic.id,
        ExpenseCreate(category="rent", amount=Decimal("1200.00"), expense_date=date(2026, 8, 1)),
        None,
    )
    key = f"correct-{uuid4()}"

    def _correction(reason: str) -> ExpenseCorrection:
        return ExpenseCorrection(
            expense_id=expense.id,
            corrected_by=None,
            corrected_at=datetime.now(UTC),
            reason=reason,
            previous_amount=expense.amount,
            previous_expense_date=expense.expense_date,
            previous_category=expense.category,
            previous_currency=expense.currency,
            previous_method=expense.method,
            previous_payment_status=expense.payment_status,
            idempotency_key=key,
        )

    db_session.add(_correction("first"))
    await db_session.flush()

    db_session.add(_correction("second, different content, same key"))
    with pytest.raises(IntegrityError):
        await db_session.flush()
    await db_session.rollback()


# --------------------------------------------------------------------------
# F6 Task 24: ExpenseReceipt — schema-only proof (ExpenseReceiptService
# .upload is Task 25, not built yet). Same pattern as ExpenseCorrection's
# own schema-only tests above before correct_expense existed.
# --------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_expense_receipt_model_round_trips(db_session: AsyncSession, test_clinic: Clinic):
    expense = await ExpenseService.create_expense(
        db_session,
        test_clinic.id,
        ExpenseCreate(category="rent", amount=Decimal("1200.00"), expense_date=date(2026, 8, 1)),
        None,
    )
    await db_session.commit()
    user_id = await _acting_user_id(db_session, test_clinic.id)

    receipt = ExpenseReceipt(
        clinic_id=test_clinic.id,
        expense_id=expense.id,
        original_filename="invoice.pdf",
        storage_path=f"{test_clinic.id}/expense_receipts/{expense.id}/2026-08/{uuid4()}.pdf",
        mime_type="application/pdf",
        file_size=12345,
        uploaded_by=user_id,
    )
    db_session.add(receipt)
    await db_session.commit()
    await db_session.refresh(receipt)

    assert receipt.id is not None
    assert receipt.expense_id == expense.id
    assert receipt.file_size == 12345


@pytest.mark.asyncio
async def test_expense_receipt_storage_path_is_unique(
    db_session: AsyncSession, test_clinic: Clinic
):
    expense = await ExpenseService.create_expense(
        db_session,
        test_clinic.id,
        ExpenseCreate(category="rent", amount=Decimal("1200.00"), expense_date=date(2026, 8, 1)),
        None,
    )
    await db_session.commit()
    user_id = await _acting_user_id(db_session, test_clinic.id)
    path = f"{test_clinic.id}/expense_receipts/{expense.id}/2026-08/{uuid4()}.pdf"

    db_session.add(
        ExpenseReceipt(
            clinic_id=test_clinic.id,
            expense_id=expense.id,
            original_filename="a.pdf",
            storage_path=path,
            mime_type="application/pdf",
            file_size=1,
            uploaded_by=user_id,
        )
    )
    await db_session.flush()

    db_session.add(
        ExpenseReceipt(
            clinic_id=test_clinic.id,
            expense_id=expense.id,
            original_filename="b.pdf",
            storage_path=path,
            mime_type="application/pdf",
            file_size=2,
            uploaded_by=user_id,
        )
    )
    with pytest.raises(IntegrityError):
        await db_session.flush()
    await db_session.rollback()


@pytest.mark.asyncio
async def test_expense_receipt_requires_an_existing_expense(
    db_session: AsyncSession, test_clinic: Clinic
):
    user_id = await _acting_user_id(db_session, test_clinic.id)
    db_session.add(
        ExpenseReceipt(
            clinic_id=test_clinic.id,
            expense_id=uuid4(),
            original_filename="a.pdf",
            storage_path=f"nonexistent/{uuid4()}.pdf",
            mime_type="application/pdf",
            file_size=1,
            uploaded_by=user_id,
        )
    )
    with pytest.raises(IntegrityError):
        await db_session.flush()
    await db_session.rollback()


# --------------------------------------------------------------------------
# F6 Task 22: lifecycle — create-as-unpaid, mark_paid, paid_to_unpaid,
# delete's reversal interaction, system-generated-row rejection.
# --------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_create_expense_as_paid_publishes_expense_recorded(
    db_session: AsyncSession, test_clinic: Clinic, monkeypatch: pytest.MonkeyPatch
):
    calls = _record_published(monkeypatch)
    expense = await ExpenseService.create_expense(
        db_session,
        test_clinic.id,
        ExpenseCreate(category="rent", amount=Decimal("1200.00"), expense_date=date(2026, 8, 1)),
        None,
    )
    recorded = [c for c in calls if c[0] == "expense.recorded"]
    assert len(recorded) == 1
    assert recorded[0][1]["expense_id"] == str(expense.id)
    # Numeric(13, 3)'s canonical scale — create_expense now refreshes from
    # the DB before publishing specifically so this matches EXPENSE_REVERSED's
    # own amount formatting for the same row (see create_expense's own
    # comment).
    assert recorded[0][1]["amount"] == "1200.000"


@pytest.mark.asyncio
async def test_create_expense_as_unpaid_publishes_nothing(
    db_session: AsyncSession, test_clinic: Clinic, monkeypatch: pytest.MonkeyPatch
):
    calls = _record_published(monkeypatch)
    await ExpenseService.create_expense(
        db_session,
        test_clinic.id,
        ExpenseCreate(
            category="rent",
            amount=Decimal("1200.00"),
            expense_date=date(2026, 8, 1),
            payment_status="unpaid",
        ),
        None,
    )
    assert [c for c in calls if c[0] == "expense.recorded"] == []


@pytest.mark.asyncio
async def test_mark_paid_publishes_recorded_and_flips_status(
    db_session: AsyncSession, test_clinic: Clinic, monkeypatch: pytest.MonkeyPatch
):
    expense = await ExpenseService.create_expense(
        db_session,
        test_clinic.id,
        ExpenseCreate(
            category="rent",
            amount=Decimal("1200.00"),
            expense_date=date(2026, 8, 1),
            payment_status="unpaid",
        ),
        None,
    )
    await db_session.commit()

    calls = _record_published(monkeypatch)
    paid = await ExpenseService.mark_paid(db_session, test_clinic.id, expense.id)
    assert paid.payment_status == "paid"
    recorded = [c for c in calls if c[0] == "expense.recorded"]
    assert len(recorded) == 1
    assert recorded[0][1]["expense_id"] == str(expense.id)


@pytest.mark.asyncio
async def test_mark_paid_is_idempotent_on_an_already_paid_expense(
    db_session: AsyncSession, test_clinic: Clinic, monkeypatch: pytest.MonkeyPatch
):
    """Naturally idempotent — a second mark_paid on an already-paid row
    is a no-op, never a second EXPENSE_RECORDED for the same real-world
    payment."""
    expense = await ExpenseService.create_expense(
        db_session,
        test_clinic.id,
        ExpenseCreate(category="rent", amount=Decimal("1200.00"), expense_date=date(2026, 8, 1)),
        None,
    )
    await db_session.commit()

    calls = _record_published(monkeypatch)
    again = await ExpenseService.mark_paid(db_session, test_clinic.id, expense.id)
    assert again.payment_status == "paid"
    assert [c for c in calls if c[0] == "expense.recorded"] == []


@pytest.mark.asyncio
async def test_paid_to_unpaid_reuses_the_existing_reversal_event_not_a_new_one(
    db_session: AsyncSession, test_clinic: Clinic, monkeypatch: pytest.MonkeyPatch
):
    """Task 22's own named test: paid_to_unpaid publishes the exact same
    EXPENSE_REVERSED event delete_expense publishes — not a separate,
    third mechanism."""
    expense = await ExpenseService.create_expense(
        db_session,
        test_clinic.id,
        ExpenseCreate(category="rent", amount=Decimal("1200.00"), expense_date=date(2026, 8, 1)),
        None,
    )
    await db_session.commit()

    calls = _record_published(monkeypatch)
    unpaid = await ExpenseService.paid_to_unpaid(db_session, test_clinic.id, expense.id)
    assert unpaid.payment_status == "unpaid"
    # The row still exists, alive — not soft-deleted.
    assert unpaid.deleted_at is None

    reversed_calls = [c for c in calls if c[0] == "expense.reversed"]
    assert len(reversed_calls) == 1
    assert reversed_calls[0][1]["expense_id"] == str(expense.id)
    assert reversed_calls[0][1]["amount"] == "1200.000"


@pytest.mark.asyncio
async def test_paid_to_unpaid_is_idempotent_on_an_already_unpaid_expense(
    db_session: AsyncSession, test_clinic: Clinic, monkeypatch: pytest.MonkeyPatch
):
    expense = await ExpenseService.create_expense(
        db_session,
        test_clinic.id,
        ExpenseCreate(
            category="rent",
            amount=Decimal("1200.00"),
            expense_date=date(2026, 8, 1),
            payment_status="unpaid",
        ),
        None,
    )
    await db_session.commit()

    calls = _record_published(monkeypatch)
    still_unpaid = await ExpenseService.paid_to_unpaid(db_session, test_clinic.id, expense.id)
    assert still_unpaid.payment_status == "unpaid"
    assert [c for c in calls if c[0] == "expense.reversed"] == []


@pytest.mark.asyncio
async def test_deleting_a_paid_expense_publishes_expense_reversed(
    db_session: AsyncSession, test_clinic: Clinic, monkeypatch: pytest.MonkeyPatch
):
    expense = await ExpenseService.create_expense(
        db_session,
        test_clinic.id,
        ExpenseCreate(category="rent", amount=Decimal("1200.00"), expense_date=date(2026, 8, 1)),
        None,
    )
    await db_session.commit()

    calls = _record_published(monkeypatch)
    await ExpenseService.delete_expense(db_session, test_clinic.id, expense.id)
    reversed_calls = [c for c in calls if c[0] == "expense.reversed"]
    assert len(reversed_calls) == 1
    assert reversed_calls[0][1]["expense_id"] == str(expense.id)


@pytest.mark.asyncio
async def test_deleting_an_unpaid_expense_publishes_nothing(
    db_session: AsyncSession, test_clinic: Clinic, monkeypatch: pytest.MonkeyPatch
):
    """Never posted, so nothing to reverse."""
    expense = await ExpenseService.create_expense(
        db_session,
        test_clinic.id,
        ExpenseCreate(
            category="rent",
            amount=Decimal("1200.00"),
            expense_date=date(2026, 8, 1),
            payment_status="unpaid",
        ),
        None,
    )
    await db_session.commit()

    calls = _record_published(monkeypatch)
    await ExpenseService.delete_expense(db_session, test_clinic.id, expense.id)
    assert [c for c in calls if c[0] == "expense.reversed"] == []


@pytest.mark.asyncio
async def test_deleting_an_already_unpaid_via_paid_to_unpaid_expense_fires_no_second_reversal(
    db_session: AsyncSession, test_clinic: Clinic, monkeypatch: pytest.MonkeyPatch
):
    """The exact "already reversed" case delete_expense's own docstring
    names: paid_to_unpaid already fired EXPENSE_REVERSED once; deleting
    the now-unpaid row afterward must not fire a second one."""
    expense = await ExpenseService.create_expense(
        db_session,
        test_clinic.id,
        ExpenseCreate(category="rent", amount=Decimal("1200.00"), expense_date=date(2026, 8, 1)),
        None,
    )
    await db_session.commit()
    await ExpenseService.paid_to_unpaid(db_session, test_clinic.id, expense.id)
    await db_session.commit()

    calls = _record_published(monkeypatch)
    await ExpenseService.delete_expense(db_session, test_clinic.id, expense.id)
    assert [c for c in calls if c[0] == "expense.reversed"] == []


@pytest.mark.asyncio
async def test_deleting_a_system_generated_fee_expense_is_rejected(
    db_session: AsyncSession, test_clinic: Clinic
):
    """Task 22's own named test."""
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
        await ExpenseService.delete_expense(db_session, test_clinic.id, expense.id)


@pytest.mark.asyncio
async def test_update_expense_rejects_a_system_generated_row(
    db_session: AsyncSession, test_clinic: Clinic
):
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
        await ExpenseService.update_expense(
            db_session, test_clinic.id, expense.id, ExpenseUpdate(amount=Decimal("6.00"))
        )


@pytest.mark.asyncio
async def test_mark_paid_and_mark_unpaid_endpoints_over_http(
    client: AsyncClient, auth_headers: dict, test_clinic: Clinic
):
    created = await client.post(
        "/api/v1/expenses/",
        json={
            "category": "rent",
            "amount": "1200.00",
            "expense_date": "2026-08-01",
            "payment_status": "unpaid",
        },
        headers=auth_headers,
    )
    assert created.status_code == 201, created.text
    expense_id = created.json()["data"]["id"]
    assert created.json()["data"]["payment_status"] == "unpaid"

    paid = await client.post(f"/api/v1/expenses/{expense_id}/mark-paid", headers=auth_headers)
    assert paid.status_code == 200, paid.text
    assert paid.json()["data"]["payment_status"] == "paid"

    unpaid = await client.post(f"/api/v1/expenses/{expense_id}/mark-unpaid", headers=auth_headers)
    assert unpaid.status_code == 200, unpaid.text
    assert unpaid.json()["data"]["payment_status"] == "unpaid"


# --- F6 Task 41 (QA-06): RBAC, full matrix ---------------------------------


@pytest.mark.asyncio
async def test_denies_roles_without_expenses_grant(
    client: AsyncClient, db_session: AsyncSession, test_clinic: Clinic
):
    """A clinic member whose role lacks ``expenses.read``/``expenses.write``
    gets 403 on every route. Same shape as treasury's own
    ``test_denies_roles_without_treasury_grant`` — this module had zero
    HTTP-level permission-denial coverage before this task, despite
    being admin-only by default (root CLAUDE.md's own "sensitive by
    default" design) specifically because rent/salaries are
    payroll-adjacent."""
    from app.core.auth.models import ClinicMembership, User
    from app.core.auth.service import create_access_token, hash_password

    user = User(
        id=uuid4(),
        email=f"no-expenses-grant-{uuid4().hex[:6]}@t.c",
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

    assert (await client.get("/api/v1/expenses/", headers=headers)).status_code == 403
    assert (
        await client.get("/api/v1/expenses/monthly-totals?year=2026&month=1", headers=headers)
    ).status_code == 403
    assert (
        await client.post(
            "/api/v1/expenses/",
            json={"category": "rent", "amount": "100.00", "expense_date": "2026-08-01"},
            headers=headers,
        )
    ).status_code == 403
    assert (
        await client.patch(f"/api/v1/expenses/{uuid4()}", json={"amount": "5.00"}, headers=headers)
    ).status_code == 403
    assert (
        await client.post(
            f"/api/v1/expenses/{uuid4()}/corrections",
            json={"amount": "5.00", "reason": "x", "idempotency_key": str(uuid4())},
            headers=headers,
        )
    ).status_code == 403
    assert (
        await client.post(f"/api/v1/expenses/{uuid4()}/mark-paid", headers=headers)
    ).status_code == 403
    assert (
        await client.post(f"/api/v1/expenses/{uuid4()}/mark-unpaid", headers=headers)
    ).status_code == 403
    assert (await client.delete(f"/api/v1/expenses/{uuid4()}", headers=headers)).status_code == 403
    assert (
        await client.get(f"/api/v1/expenses/{uuid4()}/receipts", headers=headers)
    ).status_code == 403
    assert (
        await client.get(f"/api/v1/expenses/{uuid4()}/receipts/{uuid4()}/download", headers=headers)
    ).status_code == 403
