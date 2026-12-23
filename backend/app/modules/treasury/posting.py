"""TreasuryPostingService — connects a recorded payment to the treasury
ledger via a plain, payload-only function (financial architecture
program, F6, Task 12).

``post_payment_recorded(db, payload)`` is called **directly** by this
task's own tests with a hand-built payload dict; wiring it to the real
``payment.recorded`` event-bus subscription is Task 14, not this one.
Payload-only, zero-``depends``: this module never imports
``payments.models`` — the payload's shape is the only contract (see
``payments/workflow.py``'s real ``PAYMENT_RECORDED`` publish call,
``app/modules/payments/workflow.py:336-346``). Every payload value is a
string, even ``amount`` — this is how every event in this codebase is
already serialized; it is parsed into real Python types here, at the
one boundary that needs them.

Raise-not-swallow (root ``CLAUDE.md``'s own standing rule, and this
plan's explicit instruction): the only exception this function ever
catches is the one, deliberate idempotent-replay case below
(``IntegrityError`` from the real unique partial index on
``TreasuryEntry.idempotency_key``). Anything else — a routing failure
from ``AccountRoutingService.resolve_account``, a malformed payload, a
genuinely mismatched replay — propagates uncaught, aborting the whole
caller transaction (ADR 0019). This is the opposite of an earlier,
since-corrected design elsewhere in this program that wrongly
logged-and-continued on a posting failure.
"""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from uuid import UUID, uuid4

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from .models import TreasuryEntry
from .routing import METHOD_TO_KIND, resolve_account
from .service import TreasuryIdempotencyConflictError

#: Payment methods that land in a pending-settlement (card_clearing)
#: account rather than confirmed, immediately-settled cash — see
#: routing.py's own module docstring for the full per-method reasoning.
_PENDING_METHODS = frozenset({"card"})


async def post_payment_recorded(db: AsyncSession, payload: dict) -> TreasuryEntry:
    """Post one ``TreasuryEntry`` for a recorded payment.

    Idempotent via ``idempotency_key=f"payment:{payment_id}"`` — the
    real, existing ``uq_treasury_entries_clinic_idempotency`` partial
    unique index, not a bare pre-check. The row is inserted **inside**
    ``begin_nested()`` (the established optimistic insert-or-recover
    pattern, root ``CLAUDE.md``): ``db.add()`` happens inside the
    savepoint block, never before it, and the handler never calls a
    plain ``db.rollback()`` on conflict — ``begin_nested()``'s own
    ``__aexit__`` already leaves the session usable.

    On a genuine collision (a redelivered event, or two concurrent
    deliveries of the same payment): re-read the existing row by the
    same key. If its ``clinic_id``/``account_id``/``amount`` match what
    this call would have produced, return it as-is (an idempotent
    replay — not a second row). Otherwise raise
    :class:`TreasuryIdempotencyConflictError` — never a silent return of
    stale/wrong data.
    """
    clinic_id = UUID(payload["clinic_id"])
    payment_id = UUID(payload["payment_id"])
    amount = Decimal(payload["amount"])
    currency = payload["currency"]
    method = payload["method"]
    occurred_at = datetime.fromisoformat(payload["occurred_at"])

    # Raises (KeyError) uncaught for an unmapped method — deliberately
    # not defaulted; every method this table routes is a considered
    # decision (routing.py's own docstring).
    kind = METHOD_TO_KIND[method]

    # Raises (ValueError) uncaught on a genuine routing failure (e.g. a
    # data-integrity state with multiple eligible accounts and none
    # flagged default) — never caught here. A zero-eligible-accounts
    # case is NOT a failure: resolve_account auto-creates the clinic's
    # default account for this (kind, currency) just-in-time.
    account = await resolve_account(db, clinic_id, kind, currency)

    status = "pending" if method in _PENDING_METHODS else "confirmed"
    idempotency_key = f"payment:{payment_id}"

    try:
        async with db.begin_nested():
            entry = TreasuryEntry(
                clinic_id=clinic_id,
                account_id=account.id,
                group_id=uuid4(),
                kind="payment_in",
                amount=amount,
                at=occurred_at,
                status=status,
                source_type="payment",
                source_id=payment_id,
                origin_payment_id=payment_id,
                idempotency_key=idempotency_key,
            )
            db.add(entry)
            await db.flush()
    except IntegrityError as exc:
        existing = (
            await db.execute(
                select(TreasuryEntry).where(
                    TreasuryEntry.clinic_id == clinic_id,
                    TreasuryEntry.idempotency_key == idempotency_key,
                )
            )
        ).scalar_one()
        if (
            existing.clinic_id == clinic_id
            and existing.account_id == account.id
            and existing.amount == amount
        ):
            return existing
        raise TreasuryIdempotencyConflictError(
            f"idempotency_key {idempotency_key!r} already used for a payment posting "
            "with different content"
        ) from exc
    return entry
