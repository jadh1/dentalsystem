"""expenses: happy-path CRUD + tenant isolation."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from uuid import UUID, uuid4

import pytest
from fastapi import HTTPException
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth.models import Clinic
from app.modules.expenses.schemas import ExpenseCreate, ExpenseUpdate
from app.modules.expenses.service import ExpenseService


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
