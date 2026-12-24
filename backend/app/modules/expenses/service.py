"""ExpenseService — business logic for expense CRUD, lifecycle, and monthly summaries."""

from __future__ import annotations

from datetime import UTC, date, datetime
from decimal import Decimal
from uuid import UUID

from fastapi import HTTPException, status
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.events import EventType, event_bus

from .models import Expense, ExpenseCorrection
from .schemas import ExpenseCreate, ExpenseMonthlyTotal, ExpenseUpdate


class ExpenseImportConflictError(ValueError):
    """GitHub #192: the caller's idempotency_key was already used for an
    import whose rows don't match this one. Maps to 409 in the router."""


class ExpenseCorrectionConflictError(ValueError):
    """F6 Task 22: ``correct_expense``'s ``idempotency_key`` was already
    used for a correction targeting a different expense or reason. Maps
    to 409 in the router — same convention as ``ExpenseImportConflictError``."""


class SystemGeneratedExpenseError(ValueError):
    """F6 Task 22, Global Constraints: an ordinary user-facing endpoint
    (``update_expense``/``correct_expense``/``delete_expense``/``mark_paid``/
    ``paid_to_unpaid``) tried to act on a ``source_ref``-tagged
    (system-generated) row. "A system-generated row is not editable by
    the normal workflow, full stop." Maps to 409 in the router — a
    conflict with the row's own state, not a malformed request."""


class ExpenseService:
    @staticmethod
    async def create_expense(
        db: AsyncSession,
        clinic_id: UUID,
        payload: ExpenseCreate,
        created_by: UUID | None,
    ) -> Expense:
        """``payload.payment_status`` lets a clinic record a bill received
        but not yet paid (F6 Task 22) — defaults to ``'paid'`` (the only
        behavior that existed before this task), in which case
        ``EXPENSE_RECORDED`` publishes immediately. An ``'unpaid'`` row
        publishes nothing yet; ``mark_paid`` is what posts it later."""
        expense = Expense(
            clinic_id=clinic_id,
            category=payload.category,
            amount=payload.amount,
            expense_date=payload.expense_date,
            description=payload.description,
            created_by=created_by,
            currency=payload.currency or "USD",
            method=payload.method,
            payment_status=payload.payment_status,
        )
        db.add(expense)
        await db.flush()
        # Refresh before publishing: Expense.amount is Numeric(13, 3), and
        # the just-constructed Python Decimal (e.g. "1200.00") doesn't carry
        # the DB's canonical scale until re-read — without this, EXPENSE_RECORDED
        # would serialize a different string ("1200.00") than EXPENSE_REVERSED
        # does for the same row later ("1200.000", read post-lock from the DB),
        # a real cross-event inconsistency a Task 23 reconciliation subscriber
        # could trip on.
        await db.refresh(expense)
        if expense.payment_status == "paid":
            await ExpenseService._publish_recorded(db, expense)
        await db.commit()
        await db.refresh(expense)
        return expense

    @staticmethod
    async def _publish_recorded(db: AsyncSession, expense: Expense) -> None:
        """``EXPENSE_RECORDED`` — payload-only, transactional (``db=db``,
        ADR 0019) so a future transactional subscriber's own failure
        correctly rolls this posting back too, same convention as every
        other event this program publishes."""
        await event_bus.publish(
            EventType.EXPENSE_RECORDED,
            {
                "clinic_id": str(expense.clinic_id),
                "expense_id": str(expense.id),
                "amount": str(expense.amount),
                "currency": expense.currency,
                "category": expense.category,
                "method": expense.method,
                "expense_date": expense.expense_date.isoformat(),
                "occurred_at": datetime.now(UTC).isoformat(),
            },
            db=db,
        )

    @staticmethod
    async def _publish_reversed(db: AsyncSession, expense: Expense) -> None:
        """``EXPENSE_REVERSED`` — fired by ``delete_expense``/``paid_to_unpaid``
        whenever a currently-posted (``payment_status == 'paid'``) row stops
        being posted. Same payload-only, transactional shape as
        ``_publish_recorded``.

        ``method`` was added in F6 Task 23 — ``treasury``'s own
        ``post_expense_reversed`` subscriber needs it to resolve the
        exact same account :func:`_publish_recorded`'s matching posting
        originally debited, without looking anything up in its own
        ledger (see that function's own docstring)."""
        await event_bus.publish(
            EventType.EXPENSE_REVERSED,
            {
                "clinic_id": str(expense.clinic_id),
                "expense_id": str(expense.id),
                "amount": str(expense.amount),
                "currency": expense.currency,
                "method": expense.method,
                "occurred_at": datetime.now(UTC).isoformat(),
            },
            db=db,
        )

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
    async def _lock_expense(db: AsyncSession, clinic_id: UUID, expense_id: UUID) -> Expense:
        """``FOR UPDATE``-locked read, 404 if missing/foreign/already
        soft-deleted — the real guard every lifecycle transition
        (``correct_expense``/``mark_paid``/``paid_to_unpaid``/
        ``delete_expense``) locks against before reading current state,
        so two concurrent transitions on the same row can't race."""
        stmt = (
            select(Expense)
            .where(
                Expense.id == expense_id,
                Expense.clinic_id == clinic_id,
                Expense.deleted_at.is_(None),
            )
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        expense = (await db.execute(stmt)).scalar_one_or_none()
        if expense is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Expense not found")
        return expense

    @staticmethod
    def _reject_system_generated(expense: Expense) -> None:
        """Global Constraints: ``source_ref IS NOT NULL`` rows are never
        editable through the ordinary user-facing endpoints — the only
        legal way to touch them is F6 Task 23's internal event-handler
        path, which bypasses this check entirely by calling the ORM
        directly rather than through these service methods."""
        if expense.source_ref is not None:
            raise SystemGeneratedExpenseError(
                f"expense {expense.id} is system-generated (source_ref={expense.source_ref!r}) "
                "and cannot be acted on through the ordinary workflow"
            )

    @staticmethod
    async def update_expense(
        db: AsyncSession, clinic_id: UUID, expense_id: UUID, payload: ExpenseUpdate
    ) -> Expense:
        """Plain, unaudited quick edit — ``payment_status``/``source_ref``
        are deliberately not fields on ``ExpenseUpdate`` at all (see that
        schema), so this can never bypass ``mark_paid``/``paid_to_unpaid``'s
        own event-publishing side effects. For an audited correction with
        a reason and an idempotency key, see ``correct_expense`` instead —
        same "plain PATCH vs. a separate, audited corrections mechanism"
        split ``treasury``'s own ``update_account``/``correct`` already
        established."""
        expense = await ExpenseService._lock_expense(db, clinic_id, expense_id)
        ExpenseService._reject_system_generated(expense)
        for field, value in payload.model_dump(exclude_unset=True).items():
            setattr(expense, field, value)
        await db.commit()
        await db.refresh(expense)
        return expense

    @staticmethod
    async def correct_expense(
        db: AsyncSession,
        clinic_id: UUID,
        expense_id: UUID,
        changes: dict,
        actor: UUID | None,
        reason: str,
        idempotency_key: str,
    ) -> Expense:
        """Audited correction (F6 Task 22) — locks the row, snapshots its
        *pre-correction* state into a new ``ExpenseCorrection`` row, then
        applies ``changes``. ``changes`` may never touch ``source_ref``
        (never user-settable) or ``payment_status`` (that transition has
        its own dedicated, event-aware mechanism — ``mark_paid``/
        ``paid_to_unpaid`` — mixing it into this general-purpose
        correction path would let a payment-status flip slip through
        without the matching ``EXPENSE_RECORDED``/``_REVERSED`` publish).

        Idempotent via ``idempotency_key`` (real, globally-unique column —
        ``exp_0006``): checked *before* locking the row or computing a
        snapshot, so a genuine retry is recognized by its key alone and
        returns the already-corrected row unchanged, rather than
        attempting to re-derive "previous state" against whatever the row
        looks like *now* (which could be wrong if something else corrected
        it again since). A key reused for a different expense or reason
        raises :class:`ExpenseCorrectionConflictError`. The correction
        insert and the field mutations both happen *inside* one
        ``begin_nested()`` block — `db.add()`/`setattr()` before the
        block, never after, would risk the exact "no SAVEPOINT ever
        existed to roll back to" trap root ``CLAUDE.md`` documents for
        this pattern.
        """
        if not reason:
            raise ValueError("reason must not be empty")
        forbidden = {"source_ref", "payment_status"} & changes.keys()
        if forbidden:
            raise ValueError(
                f"correct_expense cannot change {sorted(forbidden)} — payment_status "
                "transitions go through mark_paid/paid_to_unpaid, source_ref is never "
                "user-settable"
            )

        existing = (
            await db.execute(
                select(ExpenseCorrection).where(
                    ExpenseCorrection.idempotency_key == idempotency_key
                )
            )
        ).scalar_one_or_none()
        if existing is not None:
            if existing.expense_id != expense_id or existing.reason != reason:
                raise ExpenseCorrectionConflictError(
                    f"idempotency_key {idempotency_key!r} already used for a different correction"
                )
            return await ExpenseService.get_expense(db, clinic_id, expense_id)

        expense = await ExpenseService._lock_expense(db, clinic_id, expense_id)
        ExpenseService._reject_system_generated(expense)

        now = datetime.now(UTC)
        correction = ExpenseCorrection(
            expense_id=expense.id,
            corrected_by=actor,
            corrected_at=now,
            reason=reason,
            previous_amount=expense.amount,
            previous_expense_date=expense.expense_date,
            previous_category=expense.category,
            previous_currency=expense.currency,
            previous_method=expense.method,
            previous_payment_status=expense.payment_status,
            previous_posting_reference=(
                f"expense:{expense.id}" if expense.payment_status == "paid" else None
            ),
            idempotency_key=idempotency_key,
        )

        try:
            async with db.begin_nested():
                db.add(correction)
                for field, value in changes.items():
                    setattr(expense, field, value)
                await db.flush()
                # Same fix as create_expense's own (F6 Task 22/23): a
                # just-setattr'd amount is the raw Python Decimal
                # (e.g. "1150.00"), not yet Numeric(13, 3)'s canonical
                # scale — without this refresh, EXPENSE_CORRECTED's
                # "amount" would disagree with every other event's own
                # "1150.000"-shaped formatting for the same value.
                await db.refresh(expense)
                await event_bus.publish(
                    EventType.EXPENSE_CORRECTED,
                    {
                        "clinic_id": str(clinic_id),
                        "expense_id": str(expense.id),
                        "correction_id": str(correction.id),
                        "reason": reason,
                        "occurred_at": now.isoformat(),
                        # F6 Task 23: widened from the original
                        # clinic_id/expense_id/correction_id/reason/
                        # occurred_at-only payload — treasury's own
                        # post_expense_corrected subscriber needs both
                        # the before and after state to reverse the
                        # original posting and repost the corrected one
                        # against (possibly) a different account.
                        # payment_status gates whether anything was ever
                        # posted at all (correct_expense forbids
                        # changing it, so it's identical before/after).
                        "payment_status": expense.payment_status,
                        "previous_amount": str(correction.previous_amount),
                        "previous_currency": correction.previous_currency,
                        "previous_method": correction.previous_method,
                        "amount": str(expense.amount),
                        "currency": expense.currency,
                        "method": expense.method,
                    },
                    db=db,
                )
        except IntegrityError as exc:
            winner = (
                await db.execute(
                    select(ExpenseCorrection).where(
                        ExpenseCorrection.idempotency_key == idempotency_key
                    )
                )
            ).scalar_one()
            if winner.expense_id != expense_id or winner.reason != reason:
                raise ExpenseCorrectionConflictError(
                    f"idempotency_key {idempotency_key!r} already used for a different correction"
                ) from exc
            return await ExpenseService.get_expense(db, clinic_id, expense_id)

        await db.commit()
        await db.refresh(expense)
        return expense

    @staticmethod
    async def mark_paid(db: AsyncSession, clinic_id: UUID, expense_id: UUID) -> Expense:
        """``unpaid`` → ``paid`` (F6 Task 22) — not a separate reversal-style
        mechanism, just the ordinary creation-time publish applied later.
        Naturally idempotent: locks the row first, so a second concurrent
        call sees the already-``'paid'`` state and no-ops (returns the row
        unchanged) rather than re-publishing ``EXPENSE_RECORDED`` a second
        time for the same real-world payment."""
        expense = await ExpenseService._lock_expense(db, clinic_id, expense_id)
        ExpenseService._reject_system_generated(expense)
        if expense.payment_status == "paid":
            return expense
        expense.payment_status = "paid"
        await ExpenseService._publish_recorded(db, expense)
        await db.commit()
        await db.refresh(expense)
        return expense

    @staticmethod
    async def paid_to_unpaid(db: AsyncSession, clinic_id: UUID, expense_id: UUID) -> Expense:
        """``paid`` → ``unpaid`` (F6 Task 22) — reuses the *existing*
        reversal path (``_publish_reversed``, the same one
        ``delete_expense`` uses below), then resets ``payment_status``
        on the same row rather than soft-deleting it. Not a third
        mechanism: a plain-delete reversal and this reversal differ only
        in what happens to the row afterward (gone vs. still live,
        unpaid). Naturally idempotent the same way ``mark_paid`` is."""
        expense = await ExpenseService._lock_expense(db, clinic_id, expense_id)
        ExpenseService._reject_system_generated(expense)
        if expense.payment_status == "unpaid":
            return expense
        await ExpenseService._publish_reversed(db, expense)
        expense.payment_status = "unpaid"
        await db.commit()
        await db.refresh(expense)
        return expense

    @staticmethod
    async def delete_expense(db: AsyncSession, clinic_id: UUID, expense_id: UUID) -> None:
        """Soft delete (FIN-09): rent/salaries/other fixed-cost rows are
        exactly the data a clinic most needs for audit/accounting, so a
        mis-click must stay recoverable. Sets ``deleted_at`` instead of
        issuing a DELETE; every read path filters it out.

        F6 Task 22: rejects a system-generated row through this ordinary
        endpoint (same guard as every other lifecycle transition).
        Publishes ``EXPENSE_REVERSED`` only when the row is currently
        "posted" (``payment_status == 'paid'``) — a row created/left
        ``'unpaid'`` was never posted in the first place, and one already
        flipped to ``'unpaid'`` via ``paid_to_unpaid`` was already
        reversed then; deleting it a second time (in either state) fires
        no second reversal. "Already reversed" is derived entirely from
        ``payment_status`` — no separate tracking column needed, since
        the only way to become ``'unpaid'`` after being ``'paid'`` is
        through ``paid_to_unpaid``, which always publishes the reversal
        in the same transaction as the flip.
        """
        expense = await ExpenseService._lock_expense(db, clinic_id, expense_id)
        ExpenseService._reject_system_generated(expense)
        if expense.payment_status == "paid":
            await ExpenseService._publish_reversed(db, expense)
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


# ---------------------------------------------------------------------------
# F6 Task 23: internal, non-public service path for treasury's own
# TREASURY_FEE_RECORDED/_ADJUSTED/_REVERSED subscriber (expenses/events.py).
#
# These are deliberately module-level functions, not ExpenseService
# methods — the point is that they bypass ExpenseService's own public
# contract (SystemGeneratedExpenseError, the ordinary HTTP-facing
# schemas) entirely, so keeping them visibly separate from that class
# matters more than the usual "business logic lives on the service"
# convention. Nothing here is reachable from any HTTP endpoint.
#
# The fee-expense row they create/mutate is a pure *reporting* artifact
# (so a settlement fee shows up in the clinic's expense categories/
# totals) — it never goes through create_expense/_publish_recorded, so
# it never re-publishes EXPENSE_RECORDED and never causes treasury to
# post the fee a second time. The fee itself is already reflected in
# treasury's own ledger via confirm_settlement's clearing_fee leg
# (Task 15); this module's job is display only.
# ---------------------------------------------------------------------------


async def record_fee_expense(db: AsyncSession, payload: dict) -> Expense | None:
    """``TREASURY_FEE_RECORDED`` — create a reportable, ``source_ref``-
    tagged ``Expense`` row for a settlement's processing fee.

    Payload: ``{clinic_id, settlement_id, fee_amount, currency,
    settled_at}`` — the real ``TREASURY_FEE_RECORDED`` event
    (``treasury/settlement.py``'s ``confirm_settlement``), every value
    a string.

    ``source_ref=f"settlement_fee:{settlement_id}"`` — the exact
    convention ``expenses/CLAUDE.md``/``models.py`` already document for
    this column, so one settlement can never produce two reportable fee
    rows (the real ``uq_expenses_clinic_source_ref`` partial unique
    index, not a bare pre-check — same optimistic insert-or-recover
    shape as every other financial posting in this program).

    A zero-fee settlement (legal — nothing requires a processor fee)
    creates no row: a $0 "fee" is reporting noise with no benefit, not
    a financial fact worth a line item.

    ``payment_status="paid"`` (the fee was already deducted — there is
    no later "mark paid" step for a fact that already happened) but this
    never calls ``create_expense``/``_publish_recorded``: see this
    section's own module-level comment for why re-publishing
    ``EXPENSE_RECORDED`` here would double-post the fee in treasury.
    """
    fee_amount = Decimal(payload["fee_amount"])
    if fee_amount <= 0:
        return None

    clinic_id = UUID(payload["clinic_id"])
    settlement_id = payload["settlement_id"]
    currency = payload["currency"]
    settled_at = datetime.fromisoformat(payload["settled_at"])
    source_ref = f"settlement_fee:{settlement_id}"

    try:
        async with db.begin_nested():
            expense = Expense(
                clinic_id=clinic_id,
                category="other",
                amount=fee_amount,
                expense_date=settled_at.date(),
                description="Card settlement processing fee",
                currency=currency,
                method="other",
                payment_status="paid",
                source_ref=source_ref,
            )
            db.add(expense)
            await db.flush()
    except IntegrityError:
        existing = (
            await db.execute(
                select(Expense).where(
                    Expense.clinic_id == clinic_id, Expense.source_ref == source_ref
                )
            )
        ).scalar_one()
        return existing
    return expense


async def reduce_fee_expense(db: AsyncSession, payload: dict) -> Expense | None:
    """``TREASURY_FEE_ADJUSTED``/``TREASURY_FEE_REVERSED`` — reduce the
    reportable fee-expense row by ``fee_amount`` (the reversed/adjusted
    amount, not the settlement's original fee — same payload shape both
    events share, per ``treasury``'s own event docs).

    Locks the row first (``FOR UPDATE``, same convention as
    ``ExpenseService._lock_expense``) — a genuine settlement-reversal
    race is already serialized upstream by treasury's own
    ``reverse_settlement`` lock, but locking here too costs nothing and
    keeps this function correct on its own terms rather than trusting a
    caller's locking discipline.

    If the reduction drives the row to zero or below (a full reversal
    reaching exactly zero, or a defended-against double-delivery), the
    row is soft-deleted (``deleted_at``) instead of left at a
    non-positive amount — ``Expense.amount`` has no ``CHECK amount > 0``
    at the DB level (unlike the public schemas, which do), so a
    lingering zero/negative row would be a silent landmine for any
    future public-facing read path.

    Returns ``None``, doing nothing, if no fee-expense row exists for
    this ``settlement_id`` — e.g. the original fee was ``0`` (never
    created one) or this clinic installed ``expenses`` after the
    settlement was confirmed. Never fabricates a row here; only
    :func:`record_fee_expense` creates one.
    """
    clinic_id = UUID(payload["clinic_id"])
    settlement_id = payload["settlement_id"]
    fee_amount = Decimal(payload["fee_amount"])
    source_ref = f"settlement_fee:{settlement_id}"

    expense = (
        await db.execute(
            select(Expense)
            .where(Expense.clinic_id == clinic_id, Expense.source_ref == source_ref)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
    ).scalar_one_or_none()
    if expense is None:
        return None

    new_amount = expense.amount - fee_amount
    if new_amount <= 0:
        expense.deleted_at = datetime.now(UTC)
    else:
        expense.amount = new_amount
    await db.flush()
    return expense
