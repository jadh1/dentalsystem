"""ExpenseService — business logic for expense CRUD and monthly summaries."""

from __future__ import annotations

from datetime import UTC, date, datetime
from uuid import UUID

from fastapi import HTTPException, status
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from .models import Expense
from .schemas import ExpenseCreate, ExpenseMonthlyTotal, ExpenseUpdate


class ExpenseImportConflictError(ValueError):
    """GitHub #192: the caller's idempotency_key was already used for an
    import whose rows don't match this one. Maps to 409 in the router."""


class ExpenseService:
    @staticmethod
    async def create_expense(
        db: AsyncSession,
        clinic_id: UUID,
        payload: ExpenseCreate,
        created_by: UUID | None,
    ) -> Expense:
        expense = Expense(
            clinic_id=clinic_id,
            category=payload.category,
            amount=payload.amount,
            expense_date=payload.expense_date,
            description=payload.description,
            created_by=created_by,
        )
        db.add(expense)
        await db.commit()
        await db.refresh(expense)
        return expense

    @staticmethod
    async def bulk_create(
        db: AsyncSession,
        clinic_id: UUID,
        rows: list[ExpenseCreate],
        created_by: UUID | None,
        *,
        idempotency_key: str | None = None,
    ) -> list[Expense]:
        """Create many expenses with a single flush (all-or-nothing).

        Unlike :meth:`create_expense` (which commits per call for the
        single-create endpoint), this flushes only — the request
        transaction commits, so a mid-import failure rolls everything
        back instead of partially persisting.

        GitHub #192: ``idempotency_key`` makes a lost-response retry of
        the whole import safe. Each row gets a derived key
        (``f"{idempotency_key}:{i}"``, same shape as the mixed-currency
        checkout fix, #171) so a concurrent duplicate commit resolves
        via the partial unique index rather than a plain race. A full
        match on every derived key replays the original rows (verified
        against this call's own content first); a *partial* match —
        a different row count, e.g. a corrected resubmission reusing
        the same key — is rejected rather than guessed at: the caller
        must use a new key for a genuinely different file.
        """
        derived_keys: list[str] | None = None
        if idempotency_key:
            derived_keys = [f"{idempotency_key}:{i}" for i in range(len(rows))]
            existing_by_key = {
                e.idempotency_key: e
                for e in (
                    await db.execute(
                        select(Expense).where(
                            Expense.clinic_id == clinic_id,
                            Expense.idempotency_key.in_(derived_keys),
                        )
                    )
                )
                .scalars()
                .all()
            }
            if existing_by_key:
                if len(existing_by_key) != len(rows):
                    raise ExpenseImportConflictError(
                        "idempotency_key already used for a different import"
                    )
                replay: list[Expense] = []
                for i, row in enumerate(rows):
                    existing = existing_by_key[derived_keys[i]]
                    if (
                        existing.category != row.category
                        or existing.amount != row.amount
                        or existing.expense_date != row.expense_date
                        or (existing.description or None) != (row.description or None)
                    ):
                        raise ExpenseImportConflictError(
                            "idempotency_key already used for a different import"
                        )
                    replay.append(existing)
                return replay

        expenses = [
            Expense(
                clinic_id=clinic_id,
                category=row.category,
                amount=row.amount,
                expense_date=row.expense_date,
                description=row.description,
                created_by=created_by,
                idempotency_key=derived_keys[i] if derived_keys else None,
            )
            for i, row in enumerate(rows)
        ]
        if idempotency_key:
            # Two concurrent identical commits both miss the pre-check
            # above; the partial unique index arbitrates. Savepoint so
            # the loser's failed bulk INSERT doesn't poison the caller's
            # transaction, then adopt the winner's rows — same shape as
            # payments.record_payment's own idempotency_key handling.
            try:
                async with db.begin_nested():
                    db.add_all(expenses)
                    await db.flush()
            except IntegrityError:
                winner_by_key = {
                    e.idempotency_key: e
                    for e in (
                        await db.execute(
                            select(Expense).where(
                                Expense.clinic_id == clinic_id,
                                Expense.idempotency_key.in_(derived_keys),
                            )
                        )
                    )
                    .scalars()
                    .all()
                }
                return [winner_by_key[k] for k in derived_keys]
        else:
            db.add_all(expenses)
            await db.flush()
        for expense in expenses:
            await db.refresh(expense)
        return expenses

    @staticmethod
    async def list_expenses(
        db: AsyncSession,
        clinic_id: UUID,
        category: str | None = None,
        date_from: date | None = None,
        date_to: date | None = None,
        page: int = 1,
        page_size: int = 20,
    ) -> tuple[list[Expense], int]:
        stmt = select(Expense).where(Expense.clinic_id == clinic_id, Expense.deleted_at.is_(None))
        if category:
            stmt = stmt.where(Expense.category == category)
        if date_from:
            stmt = stmt.where(Expense.expense_date >= date_from)
        if date_to:
            stmt = stmt.where(Expense.expense_date <= date_to)

        count_stmt = select(func.count()).select_from(stmt.subquery())
        total = (await db.execute(count_stmt)).scalar_one()

        stmt = (
            stmt.order_by(Expense.expense_date.desc(), Expense.id)
            .offset((page - 1) * page_size)
            .limit(page_size)
        )
        rows = (await db.execute(stmt)).scalars().all()
        return list(rows), total

    @staticmethod
    async def get_expense(db: AsyncSession, clinic_id: UUID, expense_id: UUID) -> Expense:
        stmt = select(Expense).where(
            Expense.id == expense_id,
            Expense.clinic_id == clinic_id,
            Expense.deleted_at.is_(None),
        )
        expense = (await db.execute(stmt)).scalar_one_or_none()
        if expense is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Expense not found")
        return expense

    @staticmethod
    async def update_expense(
        db: AsyncSession, clinic_id: UUID, expense_id: UUID, payload: ExpenseUpdate
    ) -> Expense:
        expense = await ExpenseService.get_expense(db, clinic_id, expense_id)
        for field, value in payload.model_dump(exclude_unset=True).items():
            setattr(expense, field, value)
        await db.commit()
        await db.refresh(expense)
        return expense

    @staticmethod
    async def delete_expense(db: AsyncSession, clinic_id: UUID, expense_id: UUID) -> None:
        """Soft delete (FIN-09): rent/salaries/other fixed-cost rows are
        exactly the data a clinic most needs for audit/accounting, so a
        mis-click must stay recoverable. Sets ``deleted_at`` instead of
        issuing a DELETE; every read path filters it out.
        """
        expense = await ExpenseService.get_expense(db, clinic_id, expense_id)
        expense.deleted_at = datetime.now(UTC)
        await db.commit()

    @staticmethod
    async def monthly_totals_by_category(
        db: AsyncSession, clinic_id: UUID, year: int, month: int
    ) -> list[ExpenseMonthlyTotal]:
        stmt = (
            select(Expense.category, func.sum(Expense.amount).label("total"))
            .where(
                Expense.clinic_id == clinic_id,
                Expense.deleted_at.is_(None),
                func.extract("year", Expense.expense_date) == year,
                func.extract("month", Expense.expense_date) == month,
            )
            .group_by(Expense.category)
        )
        rows = (await db.execute(stmt)).all()
        return [ExpenseMonthlyTotal(category=r.category, total=r.total) for r in rows]
