"""TreasuryService — accounts, transfers, corrections, balances.

The ledger is append-only: money moves via paired transfer legs sharing
a ``group_id``, or single manual corrections (memo required — silent
money edits are an audit hole). Balances are always derived
(opening + signed entries), never stored. Payment/expense auto-posting
is explicitly Later.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal
from uuid import UUID, uuid4
from zoneinfo import ZoneInfo

from fastapi import HTTPException
from fastapi import status as http_status
from sqlalchemy import and_, case, func, or_, select
from sqlalchemy import update as sa_update
from sqlalchemy.exc import DataError, IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.events import EventType, event_bus
from app.core.utils.currency import minor_unit
from app.core.utils.dates import as_utc, clinic_zone_for

from .models import TreasuryAccount, TreasuryEntry

# Tolerance for device clock skew on manual timestamps. Anything further
# ahead of now is a typo — same house rule as staff_attendance.
CLOCK_SKEW = timedelta(minutes=5)


class TreasuryIdempotencyConflictError(ValueError):
    """GitHub #193: the caller's idempotency_key was already used for a
    movement whose content doesn't match this one. Maps to 409."""


def _is_duplicate_name_violation(exc: IntegrityError) -> bool:
    """GitHub #175: ``update_account``/``create_account`` used to map
    *every* ``IntegrityError`` to "An account with this name already
    exists" — including a NOT NULL violation on an unrelated column
    (``is_active``, before ``AccountUpdate`` rejected an explicit
    ``null`` at the schema layer). Scopes the 409 translation to the
    actual unique constraint, same pattern as
    ``agenda.router._is_end_after_start_violation``."""
    orig = getattr(exc, "orig", None)
    sqlstate = getattr(orig, "sqlstate", None)
    return sqlstate == "23505" and "uq_treasury_accounts_clinic_name" in str(orig)


_SIGN = {
    "transfer_out": Decimal("-1"),
    "transfer_in": Decimal("1"),
    "correction_in": Decimal("1"),
    "correction_out": Decimal("-1"),
    "opening": Decimal("1"),
    # tre_0010, F6 Task 12: a payment-recorded posting (posting.py).
    # Listed explicitly for readability only — balances()'s own case()
    # already defaults any kind absent from this dict's *negative* keys
    # to a positive sign, so this entry doesn't change behavior.
    "payment_in": Decimal("1"),
    # tre_0011, F6 Task 13: a refund funding leg (posting.py's
    # post_payment_refunded). Unlike "payment_in" above, this entry is
    # genuinely load-bearing, not documentation: balances()'s case()
    # derives its negative list from exactly this dict, so a refund
    # outflow omitted here would be summed as a positive inflow.
    "payment_out": Decimal("-1"),
    # tre_0012, F6 Task 15: a settlement's clearing-side outflow legs
    # (settlement.py's SettlementService.confirm_settlement —
    # clearing_net and clearing_fee, both posted with this one kind;
    # the purpose distinction between them lives in each leg's own
    # derived idempotency-key suffix, not in kind). Genuinely
    # load-bearing, same reasoning as "payment_out" above.
    "settlement_out": Decimal("-1"),
    # tre_0012, F6 Task 15: a settlement's bank-side inflow leg
    # (confirm_settlement's bank_net leg). Documentation only, same as
    # "payment_in" above — case()'s default already produces +1 for any
    # kind absent from the negative list.
    "settlement_in": Decimal("1"),
    # tre_0013, F6 Task 18: reverse_settlement's bank-outflow leg
    # (undoes the original bank_net deposit). Genuinely load-bearing,
    # same reasoning as "payment_out"/"settlement_out" above.
    "reversal_out": Decimal("-1"),
    # tre_0013, F6 Task 18: reverse_settlement's clearing-inflow leg (the
    # one and only place reopened money is represented). Documentation
    # only, same as "payment_in"/"settlement_in" above.
    "reversal_in": Decimal("1"),
    # tre_0014, F6 Task 23: post_expense_recorded's outflow (posting.py) —
    # an expense paid in cash/bank/card/check leaving the account
    # immediately. Genuinely load-bearing, same reasoning as
    # "payment_out"/"settlement_out"/"reversal_out" above.
    "expense_out": Decimal("-1"),
    # tre_0014, F6 Task 23: post_expense_reversed's inflow (posting.py) —
    # an expense correction/reversal restoring the account. Documentation
    # only, same as every other inflow kind above.
    "expense_in": Decimal("1"),
}


class TreasuryService:
    @staticmethod
    async def _clinic_zone(db: AsyncSession, clinic_id: UUID) -> ZoneInfo:
        """Clinic-local, effective (org-inherited-or-overridden) zone.

        2026-12-08: redirected to the shared resolver — was its own
        direct ``Clinic.timezone`` read, which no longer tells the
        whole story once that column became an optional override.
        """
        return await clinic_zone_for(db, clinic_id)

    @staticmethod
    def _as_utc(at: datetime, tz: ZoneInfo) -> datetime:
        """Naive → attach clinic tz; aware → keep instant. Always UTC."""
        return as_utc(at, tz)

    @staticmethod
    async def list_accounts(db: AsyncSession, clinic_id: UUID) -> list[TreasuryAccount]:
        stmt = (
            select(TreasuryAccount)
            .where(TreasuryAccount.clinic_id == clinic_id)
            .order_by(TreasuryAccount.name)
        )
        return (await db.execute(stmt)).scalars().all()

    @staticmethod
    async def get_account(
        db: AsyncSession, clinic_id: UUID, account_id: UUID
    ) -> TreasuryAccount | None:
        stmt = select(TreasuryAccount).where(
            TreasuryAccount.id == account_id, TreasuryAccount.clinic_id == clinic_id
        )
        return (await db.execute(stmt)).scalar_one_or_none()

    @staticmethod
    async def balance(db: AsyncSession, account: TreasuryAccount) -> Decimal:
        return (await TreasuryService.balances(db, account.clinic_id)).get(
            account.id, account.opening_balance or Decimal("0")
        )

    @staticmethod
    async def balances(db: AsyncSession, clinic_id: UUID) -> dict[UUID, Decimal]:
        """All account balances in one aggregate query (no N+1).

        The sign map is derived from ``_SIGN`` so SQL and Python can
        never drift apart.
        """
        negative = [kind for kind, sign in _SIGN.items() if sign < 0]
        sign = case((TreasuryEntry.kind.in_(negative), -1), else_=1)
        rows = (
            await db.execute(
                select(
                    TreasuryEntry.account_id,
                    func.sum(TreasuryEntry.amount * sign),
                )
                .where(TreasuryEntry.clinic_id == clinic_id)
                .group_by(TreasuryEntry.account_id)
            )
        ).all()
        out = {account_id: total or Decimal("0") for account_id, total in rows}
        accounts = await TreasuryService.list_accounts(db, clinic_id)
        return {
            account.id: (account.opening_balance or Decimal("0"))
            + out.get(account.id, Decimal("0"))
            for account in accounts
        }

    @staticmethod
    async def create_account(db: AsyncSession, clinic_id: UUID, data: dict) -> TreasuryAccount:
        row = TreasuryAccount(clinic_id=clinic_id, **data)
        # tre_0006 widened opening_balance to Numeric(13, 3) specifically so
        # a 3-decimal currency (KWD/BHD/OMR) doesn't silently round — quantize
        # to THIS account's own minor unit, never a hardcoded 2 decimals (see
        # CLAUDE.md's "Currency decimal-precision convention"). currency is
        # nullable (an account created before currency reconciliation may not
        # have one yet); with no currency there is no correct precision to
        # assume, so leave the value exactly as given rather than guessing.
        if row.opening_balance is not None and row.currency is not None:
            row.opening_balance = row.opening_balance.quantize(minor_unit(row.currency))
        db.add(row)
        try:
            await db.flush()
        except IntegrityError as exc:
            await db.rollback()
            if not _is_duplicate_name_violation(exc):
                raise
            raise HTTPException(
                status_code=http_status.HTTP_409_CONFLICT,
                detail="An account with this name already exists",
            ) from exc
        except DataError as exc:
            await db.rollback()
            raise HTTPException(
                status_code=http_status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="Opening balance is out of range",
            ) from exc
        return row

    @staticmethod
    async def update_account(db: AsyncSession, row: TreasuryAccount, data: dict) -> TreasuryAccount:
        if data.get("is_active") is False and row.kind == "card_clearing":
            # Task 18 (F6): formalized into SettlementService
            # .outstanding_clearing_balance(db, account) — this used to be
            # a deliberate, temporary inline duplication of that formula
            # (see Task 11's own comment, which stated it would be
            # consolidated once that helper existed; it mistakenly named
            # "Task 14" rather than this task, a stale renumbering
            # artifact from this plan's own history). Local import to
            # avoid a circular import: settlement.py imports
            # TreasuryIdempotencyConflictError from this module.
            from .settlement import SettlementService

            outstanding = await SettlementService.outstanding_clearing_balance(db, row)
            if outstanding != 0:
                raise HTTPException(
                    status_code=http_status.HTTP_409_CONFLICT,
                    detail=(
                        "Account has an outstanding card-clearing balance — "
                        "settle it before deactivating"
                    ),
                )

        for key, value in data.items():
            setattr(row, key, value)
        try:
            await db.flush()
        except IntegrityError as exc:
            await db.rollback()
            if not _is_duplicate_name_violation(exc):
                raise
            raise HTTPException(
                status_code=http_status.HTTP_409_CONFLICT,
                detail="An account with this name already exists",
            ) from exc
        return row

    @staticmethod
    async def set_default_account(
        db: AsyncSession, clinic_id: UUID, account_id: UUID
    ) -> TreasuryAccount:
        """Task 11 (F6): atomically make ``account_id`` the routing
        default for its own ``(clinic_id, kind, currency)`` triple,
        clearing the flag on every other account sharing that triple.

        Takes the same deterministic Postgres advisory transaction lock
        as ``routing._create_default_account`` (Task 9) — identical key
        shape (``f"{clinic_id}:{kind}:{currency}"``) — so this and
        just-in-time default auto-creation can never race each other for
        the same triple. The lock is acquired before the clear-then-set
        update so a second concurrent caller genuinely blocks until the
        first commits, rather than both racing the UPDATE itself.
        """
        account = await TreasuryService.get_account(db, clinic_id, account_id)
        if account is None:
            raise HTTPException(
                status_code=http_status.HTTP_404_NOT_FOUND, detail="Account not found"
            )
        if not account.is_active:
            raise HTTPException(
                status_code=http_status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="Deactivated accounts cannot be set as the routing default",
            )
        if account.currency is None:
            # Mirrors ck_treasury_accounts_default_requires_currency — give
            # this courtesy before the DB does (same pattern create_account
            # already extends for other constraints).
            raise HTTPException(
                status_code=http_status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="Account has no currency set — cannot become a routing default",
            )

        await db.execute(
            select(
                func.pg_advisory_xact_lock(
                    func.hashtextextended(f"{clinic_id}:{account.kind}:{account.currency}", 0)
                )
            )
        )
        await db.execute(
            sa_update(TreasuryAccount)
            .where(
                TreasuryAccount.clinic_id == clinic_id,
                TreasuryAccount.kind == account.kind,
                TreasuryAccount.currency == account.currency,
                TreasuryAccount.id != account.id,
                TreasuryAccount.is_default.is_(True),
            )
            .values(is_default=False)
        )
        account.is_default = True
        await db.flush()
        return account

    @staticmethod
    async def delete_account(db: AsyncSession, row: TreasuryAccount) -> None:
        """GitHub #194: two independent fixes against the same race —
        ``account_id``'s FK was CASCADE, so a transfer/correction posted
        against this account between the count check below and the
        actual DELETE could have its entry silently wiped, orphaning
        the other leg of a transfer pair. The FK is now RESTRICT
        (migration tre_0004); the ``IntegrityError`` catch below is
        what turns that into the same clean 409 instead of a 500 —
        closing the race regardless of timing, not just making it
        less likely. A nonzero ``opening_balance`` with zero entries
        is also refused: ``balance()``/``balances()`` include it in
        the account's real total, so deleting would silently drop real
        funds with no audit trail at all (no ``TreasuryEntry`` is ever
        posted for it)."""
        if row.opening_balance:
            raise HTTPException(
                status_code=http_status.HTTP_409_CONFLICT,
                detail="Account has a nonzero opening balance — zero it out before deleting",
            )
        # Refuse when ledger history exists — deleting an account with
        # entries would drop its audit trail. Deactivate via PATCH
        # instead (AccountUpdate.is_active).
        entries = (
            await db.execute(
                select(func.count())
                .select_from(TreasuryEntry)
                .where(TreasuryEntry.account_id == row.id)
            )
        ).scalar_one()
        if entries:
            raise HTTPException(
                status_code=http_status.HTTP_409_CONFLICT,
                detail="Account has ledger entries — deactivate it instead of deleting",
            )
        try:
            async with db.begin_nested():
                await db.delete(row)
                await db.flush()
        except IntegrityError as exc:
            raise HTTPException(
                status_code=http_status.HTTP_409_CONFLICT,
                detail="Account has ledger entries — deactivate it instead of deleting",
            ) from exc

    @staticmethod
    def _transfer_quantized_amount(
        amount: Decimal, from_account: TreasuryAccount, to_account: TreasuryAccount
    ) -> Decimal:
        """tre_0006 widened ``TreasuryEntry.amount`` to ``Numeric(13, 3)``
        specifically so a 3-decimal currency (KWD/BHD/OMR) doesn't
        silently round — quantize to THIS transfer's own minor unit,
        never a hardcoded 2 decimals (see CLAUDE.md's "Currency
        decimal-precision convention"), and never guess at it either.
        ``transfer`` only ever supports a same-currency movement today
        (cross-currency is a separate, not-yet-built F6 task), so both
        legs share one minor unit by construction — resolve it only when
        both accounts agree on a currency; otherwise (either account has
        no currency yet, or — a data-integrity case that shouldn't occur
        in practice — the two disagree) there is no single correct
        precision to assume, so leave the amount exactly as given rather
        than rounding to the wrong one. Used identically for the
        idempotency-replay comparison and the stored value, so a
        legitimate retry can never spuriously conflict with itself."""
        if from_account.currency is not None and from_account.currency == to_account.currency:
            return amount.quantize(minor_unit(from_account.currency))
        return amount

    @staticmethod
    async def transfer(
        db: AsyncSession,
        clinic_id: UUID,
        from_account: TreasuryAccount,
        to_account: TreasuryAccount,
        amount: Decimal,
        memo: str | None,
        at: datetime | None,
        created_by: UUID | None = None,
        *,
        idempotency_key: str | None = None,
        fx_rate: Decimal | None = None,
    ) -> list[TreasuryEntry]:
        """GitHub #193: ``idempotency_key`` makes a lost-response retry
        safe. The two legs get derived keys (``f"{key}:out"``/
        ``f"{key}:in"``) — a full match on both, with matching
        account/amount, replays the original legs; a partial match (or a
        mismatch) is rejected rather than guessed at. A genuine
        concurrent duplicate resolves via the same savepoint-then-reread
        pattern ``payments.record_payment`` uses.

        **Cross-currency (F6 Task 27).** ``fx_rate`` is required when
        ``from_account.currency`` and ``to_account.currency`` are both
        set and differ, and rejected otherwise (a same-currency transfer
        must not carry one — the caller is confused, not just wrong by
        a rounding margin). ``amount`` is always what leaves
        ``from_account``, in its own currency; ``to_account`` receives
        ``amount * fx_rate``, quantized to *its own* minor unit — never
        the same raw ``amount`` value the same-currency path shares
        between both legs. Each leg's own ``counter_amount``/
        ``counter_currency``/``fx_rate`` record the *other* leg's
        currency/rate on itself (``tre_0009``'s own schema comment);
        the ``to_account`` leg's ``fx_rate`` is the reciprocal, quantized
        to the column's own 6-decimal scale — the rate to convert back
        from its currency to ``from_account``'s.

        Deliberately **not** auto-resolved from
        ``core.utils.currency.latest_exchange_rate`` — that organization-
        level historical rate exists for patient billing (CUR-04), a
        different real-world question from "what rate did the bank
        actually apply to this specific account-to-account movement,
        entered by the operator who has the real receipt." Trusting the
        caller's own figure, validated for internal consistency via the
        quantization above, is the correct contract here.
        """
        cross_currency = (
            from_account.currency is not None
            and to_account.currency is not None
            and from_account.currency != to_account.currency
        )
        if cross_currency and fx_rate is None:
            raise HTTPException(
                status_code=http_status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="fx_rate is required for a cross-currency transfer",
            )
        if not cross_currency and fx_rate is not None:
            raise HTTPException(
                status_code=http_status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="fx_rate is only accepted for a cross-currency transfer",
            )
        if fx_rate is not None and fx_rate <= 0:
            raise HTTPException(
                status_code=http_status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="fx_rate must be positive",
            )

        if cross_currency:
            from_amount = amount.quantize(minor_unit(from_account.currency))
            to_amount = (amount * fx_rate).quantize(minor_unit(to_account.currency))
        else:
            from_amount = TreasuryService._transfer_quantized_amount(
                amount, from_account, to_account
            )
            to_amount = from_amount

        out_key = f"{idempotency_key}:out" if idempotency_key else None
        in_key = f"{idempotency_key}:in" if idempotency_key else None
        if idempotency_key:
            existing_by_key = {
                e.idempotency_key: e
                for e in (
                    await db.execute(
                        select(TreasuryEntry).where(
                            TreasuryEntry.clinic_id == clinic_id,
                            TreasuryEntry.idempotency_key.in_([out_key, in_key]),
                        )
                    )
                )
                .scalars()
                .all()
            }
            if existing_by_key:
                out_row = existing_by_key.get(out_key)
                in_row = existing_by_key.get(in_key)
                if (
                    out_row is None
                    or in_row is None
                    or out_row.account_id != from_account.id
                    or in_row.account_id != to_account.id
                    or out_row.amount != from_amount
                    or in_row.amount != to_amount
                ):
                    raise TreasuryIdempotencyConflictError(
                        "idempotency_key already used for a different transfer"
                    )
                return [out_row, in_row]

        if from_account.id == to_account.id:
            raise HTTPException(
                status_code=http_status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="Source and destination must differ",
            )
        for account in (from_account, to_account):
            if not account.is_active:
                raise HTTPException(
                    status_code=http_status.HTTP_422_UNPROCESSABLE_ENTITY,
                    detail=f"Account '{account.name}' is deactivated",
                )
        tz = await TreasuryService._clinic_zone(db, clinic_id)
        stamp = TreasuryService._as_utc(at or datetime.now(UTC), tz)
        if stamp > datetime.now(UTC) + CLOCK_SKEW:
            raise HTTPException(
                status_code=http_status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="Movement timestamp is in the future",
            )
        group_id = uuid4()
        out_leg = TreasuryEntry(
            clinic_id=clinic_id,
            account_id=from_account.id,
            group_id=group_id,
            kind="transfer_out",
            amount=from_amount,
            at=stamp,
            memo=memo,
            created_by=created_by,
            idempotency_key=out_key,
        )
        in_leg = TreasuryEntry(
            clinic_id=clinic_id,
            account_id=to_account.id,
            group_id=group_id,
            kind="transfer_in",
            amount=to_amount,
            at=stamp,
            memo=memo,
            created_by=created_by,
            idempotency_key=in_key,
        )
        if cross_currency:
            out_leg.fx_rate = fx_rate
            out_leg.counter_amount = to_amount
            out_leg.counter_currency = to_account.currency
            in_leg.fx_rate = (Decimal(1) / fx_rate).quantize(Decimal("0.000001"))
            in_leg.counter_amount = from_amount
            in_leg.counter_currency = from_account.currency
        legs = [out_leg, in_leg]
        if idempotency_key:
            # Two concurrent identical transfers both miss the pre-check
            # above; the partial unique index arbitrates. Savepoint so
            # the loser's failed INSERT doesn't poison the caller's
            # transaction, then adopt the winner's legs.
            try:
                async with db.begin_nested():
                    db.add_all(legs)
                    await db.flush()
            except IntegrityError:
                winner_by_key = {
                    e.idempotency_key: e
                    for e in (
                        await db.execute(
                            select(TreasuryEntry).where(
                                TreasuryEntry.clinic_id == clinic_id,
                                TreasuryEntry.idempotency_key.in_([out_key, in_key]),
                            )
                        )
                    )
                    .scalars()
                    .all()
                }
                return [winner_by_key[out_key], winner_by_key[in_key]]
        else:
            db.add_all(legs)
            await db.flush()
        payload = {
            "clinic_id": str(clinic_id),
            "group_id": str(group_id),
            "from_account_id": str(from_account.id),
            "to_account_id": str(to_account.id),
            "amount": str(from_amount),
            "created_by": str(created_by) if created_by else None,
        }
        if cross_currency:
            payload["counter_amount"] = str(to_amount)
            payload["counter_currency"] = to_account.currency
            payload["fx_rate"] = str(fx_rate)
        await event_bus.publish(EventType.TREASURY_TRANSFERRED, payload, db=db)
        return legs

    @staticmethod
    def _correction_quantized_amount(amount: Decimal, account: TreasuryAccount) -> Decimal:
        """Same reasoning as ``_transfer_quantized_amount``/
        ``create_account``'s ``opening_balance`` fix: quantize to THIS
        account's own minor unit, never a hardcoded 2 decimals. ``currency``
        is nullable (an account created before currency reconciliation may
        not have one yet); with no currency there is no correct precision
        to assume, so leave the value exactly as given. Used identically
        for the idempotency-replay comparison and the stored value, so a
        legitimate retry can never spuriously conflict with itself."""
        if account.currency is not None:
            return amount.quantize(minor_unit(account.currency))
        return amount

    @staticmethod
    async def correct(
        db: AsyncSession,
        clinic_id: UUID,
        account: TreasuryAccount,
        amount: Decimal,
        direction: str,
        memo: str,
        at: datetime | None,
        created_by: UUID | None = None,
        *,
        idempotency_key: str | None = None,
    ) -> TreasuryEntry:
        """GitHub #193: same idempotency shape as :meth:`transfer`, for a
        single-row manual correction."""
        if idempotency_key:
            existing = (
                await db.execute(
                    select(TreasuryEntry).where(
                        TreasuryEntry.clinic_id == clinic_id,
                        TreasuryEntry.idempotency_key == idempotency_key,
                    )
                )
            ).scalar_one_or_none()
            if existing is not None:
                quantized = TreasuryService._correction_quantized_amount(amount, account)
                if (
                    existing.account_id != account.id
                    or existing.amount != quantized
                    or existing.kind != f"correction_{direction}"
                ):
                    raise TreasuryIdempotencyConflictError(
                        "idempotency_key already used for a different correction"
                    )
                return existing

        if not account.is_active:
            raise HTTPException(
                status_code=http_status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=f"Account '{account.name}' is deactivated",
            )
        tz = await TreasuryService._clinic_zone(db, clinic_id)
        stamp = TreasuryService._as_utc(at or datetime.now(UTC), tz)
        if stamp > datetime.now(UTC) + CLOCK_SKEW:
            raise HTTPException(
                status_code=http_status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="Movement timestamp is in the future",
            )
        row = TreasuryEntry(
            clinic_id=clinic_id,
            account_id=account.id,
            group_id=uuid4(),
            kind=f"correction_{direction}",
            amount=TreasuryService._correction_quantized_amount(amount, account),
            at=stamp,
            memo=memo,
            created_by=created_by,
            idempotency_key=idempotency_key,
        )
        if idempotency_key:
            try:
                async with db.begin_nested():
                    db.add(row)
                    await db.flush()
            except IntegrityError:
                winner = (
                    await db.execute(
                        select(TreasuryEntry).where(
                            TreasuryEntry.clinic_id == clinic_id,
                            TreasuryEntry.idempotency_key == idempotency_key,
                        )
                    )
                ).scalar_one()
                return winner
        else:
            db.add(row)
            await db.flush()
        await event_bus.publish(
            EventType.TREASURY_CORRECTED,
            {
                "clinic_id": str(clinic_id),
                "account_id": str(account.id),
                "entry_id": str(row.id),
                "amount": str(row.amount),
                "direction": direction,
                "memo": memo,
                "created_by": str(created_by) if created_by else None,
            },
            db=db,
        )
        return row

    @staticmethod
    async def statement(
        db: AsyncSession,
        clinic_id: UUID,
        account_id: UUID,
        limit: int = 100,
        before_id: UUID | None = None,
    ) -> tuple[list[TreasuryEntry], bool]:
        """One cursor page of an account's statement, newest first.

        GitHub #197: the old unconditional ``ORDER BY ... LIMIT`` (no
        secondary tie-break on ``created_at``/``id``, and no way to
        page past the 500-row cap at all) meant a statement past that
        size could never retrieve its oldest entries through this
        endpoint, and two entries sharing the same ``at`` had no
        deterministic order between them. ``before_id`` (the id of the
        oldest entry already seen) walks further back in history; the
        ``(at, created_at, id)`` tuple is the deterministic cursor —
        ``at`` is the movement time staff actually care about ordering
        by (a manual correction can be backdated), ``created_at``/``id``
        break ties when two entries share it. Fetches one extra row to
        learn whether an older page exists without a second COUNT.
        """
        conditions = [
            TreasuryEntry.account_id == account_id,
            TreasuryEntry.clinic_id == clinic_id,
        ]
        if before_id is not None:
            anchor = await db.get(TreasuryEntry, before_id)
            if (
                anchor is not None
                and anchor.clinic_id == clinic_id
                and anchor.account_id == account_id
            ):
                conditions.append(
                    or_(
                        TreasuryEntry.at < anchor.at,
                        and_(
                            TreasuryEntry.at == anchor.at,
                            TreasuryEntry.created_at < anchor.created_at,
                        ),
                        and_(
                            TreasuryEntry.at == anchor.at,
                            TreasuryEntry.created_at == anchor.created_at,
                            TreasuryEntry.id < anchor.id,
                        ),
                    )
                )
        page_size = min(limit, 500)
        stmt = (
            select(TreasuryEntry)
            .where(*conditions)
            .order_by(
                TreasuryEntry.at.desc(), TreasuryEntry.created_at.desc(), TreasuryEntry.id.desc()
            )
            .limit(page_size + 1)
        )
        rows = list((await db.execute(stmt)).scalars().all())
        has_more = len(rows) > page_size
        return rows[:page_size], has_more
