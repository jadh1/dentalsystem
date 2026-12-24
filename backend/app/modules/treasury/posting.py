"""TreasuryPostingService — connects a recorded payment, and a refund of
one, to the treasury ledger via plain, payload-only functions (financial
architecture program, F6, Tasks 12 and 13).

``post_payment_recorded(db, payload)`` and
``post_payment_refunded(db, payload, explicit_funding=None)`` are called
**directly** by these tasks' own tests with hand-built payload dicts;
wiring them to the real ``payment.recorded``/``payment.refunded``
event-bus subscriptions is Task 14, not these.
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

import logging
from datetime import datetime
from decimal import Decimal
from uuid import UUID, uuid4

from sqlalchemy import and_, func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from .models import FundConsumption, TreasuryAccount, TreasuryEntry
from .routing import EXPENSE_METHOD_TO_KIND, METHOD_TO_KIND, resolve_account
from .service import TreasuryIdempotencyConflictError

logger = logging.getLogger(__name__)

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


async def post_payment_refunded(
    db: AsyncSession, payload: dict, explicit_funding: list[tuple[UUID, Decimal]] | None = None
) -> list[TreasuryEntry]:
    """Post the treasury leg(s) that fund one refund (F6, Task 13).

    Payload: ``{clinic_id, payment_id, refund_id, amount, currency,
    reason_code, refunded_by, occurred_at}`` — the real
    ``PAYMENT_REFUNDED`` event (``payments/workflow.py:601-611``), every
    value a string, same convention as :func:`post_payment_recorded`.

    **Resolution order.**

    1. ``explicit_funding`` — a list of real ``(account_id, amount)``
       pairs an authorized caller supplied. Each account must exist, be
       active, belong to this clinic and match the refund's currency;
       the amounts must sum **exactly** to the refund amount. Used
       verbatim: one confirmed outflow per pair, keyed
       ``refund:{refund_id}:explicit:{account_id}``, and none of the
       cascade below runs. Any validation failure is a plain
       :class:`ValueError` — never a silent fallback to automatic
       routing (the same contract ``routing.resolve_account``'s own
       override path enforces).

    2. Otherwise the three-tier cascade, in this order:

       * **Tier 1 — the payment's own original entry**, whatever its
         status (at most one; :func:`post_payment_recorded` creates
         exactly one per payment). For a ``card`` payment that entry is
         the unsettled *clearing* entry; for every other method it is the
         already-``confirmed`` cash/bank entry — and matching it is what
         makes a cash refund leave the **cash drawer the payment arrived
         in** rather than the clinic's generic bank account (see
         :func:`_lock_funding_sources` for the full correction note).
         Funds ``min(refund, entry.amount - Σ consumptions)``. Records a
         **positive** ``FundConsumption`` only when the entry is a
         genuine, still-unsettled fund (:func:`_is_consumable_fund`) — a
         refund drawing on pending funds is a real consumption, not a
         restoration; a confirmed entry's money is already in its final
         account and is not a consumable fund at all.
       * **Tier 2 — this payment's settled bank leg(s).** Every
         confirmed ``source_type='settlement'`` entry carrying this
         ``origin_payment_id``, **oldest settlement first** (FIFO by
         ``at``), each funded against its own remaining availability and
         each keyed ``refund:{refund_id}:bank:{settlement_entry_id}`` —
         a refund spanning two settlements gets two distinct keys, never
         one merged leg.
       * **Tier 3 — ordinary bank balance.** Anything still unfunded
         (the fee-shortfall case: a processor fee means the bank never
         received the full gross, so a *full* refund needs the
         difference from the clinic's general funds) comes from the
         clinic's routing-default ``bank`` account for this currency,
         keyed ``refund:{refund_id}:bank:general``, with **no**
         ``FundConsumption`` row — it is an ordinary withdrawal, not the
         draw-down of a specific prior inflow, and recording it as one
         would both misstate that inflow's availability and violate the
         bounds trigger's own rules.

    **Serialization across both resolution paths.** Before either branch
    above does anything, a Postgres advisory transaction lock keyed on
    ``(clinic_id, refund_id)`` is taken — scoped to this specific refund's
    own lineage, never a broader lock that would serialize unrelated
    refunds against each other. This is in addition to, not a replacement
    for, the ``FOR UPDATE`` row lock below: that row lock only protects
    two *cascade* calls against each other (both take it on the same
    lineage rows), but the explicit-funding branch never touched it at
    all, and its derived idempotency keys
    (``refund:{id}:explicit:{account_id}``) never collide with the
    cascade's own (``refund:{id}:clearing`` /
    ``refund:{id}:bank:{settlement_id}`` / ``refund:{id}:bank:general``).
    Without this lock, an explicit-funding call and a cascade call for the
    *same* ``refund_id`` could each run its own ``_existing_refund_legs``
    replay check before the other's row is visible, and both commit —
    funding the same refund twice. With the lock, whichever call goes
    second blocks until the first commits, then its own replay check sees
    the first one's now-committed legs and returns them unchanged instead
    of posting a second, independent set.

    **Locking (cascade path).** Tier 1's and tier 2's candidate entries are
    selected and locked ``FOR UPDATE`` in a single statement ordered by
    ``id`` ascending — one deterministic order across both tiers, so a
    concurrent refund or settlement touching the same lineage can never
    take them in the opposite order and deadlock. Availability is
    computed only *after* the lock, so a refund that went second
    genuinely sees what the first one already consumed.

    **Idempotency, as a whole unit.** A redelivered event must not
    re-fund anything, and per-leg keys alone are not sufficient for
    that: once the first delivery has drawn a tier down to zero, a
    re-run of the cascade would skip that tier and fund the same money
    from a *different* tier under a *different* key, colliding with
    nothing. So after taking the locks (and therefore after any
    concurrent first delivery has committed), this re-reads every entry
    already posted for this ``refund_id`` and, if the total matches the
    refund amount, returns them unchanged. A total that disagrees raises
    :class:`TreasuryIdempotencyConflictError` rather than topping up or
    silently returning stale legs. Each individual leg additionally
    follows the established ``begin_nested()`` + unique-key pattern, so
    a concurrent duplicate that passes the replay check anyway still
    resolves against the real constraint instead of double-posting.

    Raise-not-swallow, same as :func:`post_payment_recorded`: the only
    exceptions caught are the deliberate idempotent-replay cases below.
    ``created_by`` is deliberately **not** set from ``refunded_by`` — it
    is an FK to ``users.id``, and a second ``IntegrityError`` source
    inside the exact ``except`` branch that implements idempotency would
    make a genuine FK failure indistinguishable from a key collision.
    The acting user is already recorded authoritatively on the
    ``payments.Refund`` row itself.
    """
    clinic_id = UUID(payload["clinic_id"])
    payment_id = UUID(payload["payment_id"])
    refund_id = UUID(payload["refund_id"])
    amount = Decimal(payload["amount"])
    currency = payload["currency"]
    occurred_at = datetime.fromisoformat(payload["occurred_at"])
    memo = payload.get("reason_code")

    if amount <= 0:
        raise ValueError(f"Refund amount must be positive, got {amount}")

    # Advisory lock keyed on (clinic_id, refund_id), taken before either
    # resolution path below does anything — see the "Serialization across
    # both resolution paths" section of this function's own docstring.
    # Same idiom as routing._create_default_account /
    # core.utils.currency.lock_organization_currency_change: never
    # Python's built-in hash(), which is per-process-salted and does not
    # agree across two different connections.
    await db.execute(
        select(
            func.pg_advisory_xact_lock(func.hashtextextended(f"{clinic_id}:refund:{refund_id}", 0))
        )
    )

    if explicit_funding is not None:
        validated = await _validated_explicit_funding(
            db, clinic_id, currency, amount, explicit_funding
        )
        replay = await _existing_refund_legs(db, clinic_id, refund_id)
        if replay:
            return _replayed(replay, amount, refund_id)
        group_id = uuid4()
        return [
            await _post_leg(
                db,
                clinic_id=clinic_id,
                account_id=account.id,
                group_id=group_id,
                amount=leg_amount,
                at=occurred_at,
                memo=memo,
                payment_id=payment_id,
                refund_id=refund_id,
                idempotency_key=f"refund:{refund_id}:explicit:{account.id}",
            )
            for account, leg_amount in validated
        ]

    sources = await _lock_funding_sources(db, clinic_id, payment_id)
    if not sources:
        # post_payment_recorded guarantees exactly one source_type='payment'
        # entry per payment, so zero tier-1 candidates for a real
        # payment_id is itself an anomaly, not a legitimate "nothing to
        # see here" — out-of-order event delivery, a failed earlier
        # posting, or a refund of a payment that predates treasury's
        # installation in this clinic. Never raise for it (that would be
        # worse than paying the refund from the general bank account),
        # but it must not fall through to tier 3 with zero signal either.
        logger.warning(
            "No treasury entry exists for payment %s (clinic %s) — refund %s is being "
            "funded entirely from the clinic's general bank account, not the account "
            "the original payment is tied to",
            payment_id,
            clinic_id,
            refund_id,
        )

    # After the lock, so a concurrent first delivery of this same refund
    # has necessarily committed by now and is visible here.
    replay = await _existing_refund_legs(db, clinic_id, refund_id)
    if replay:
        return _replayed(replay, amount, refund_id)

    consumed = await _consumed_by_source(db, clinic_id, [source.id for source in sources])
    pending = [source for source in sources if source.source_type == "payment"]
    settlements = sorted(
        (source for source in sources if source.source_type == "settlement"),
        key=lambda source: (source.at, source.id),
    )
    tiered: list[tuple[TreasuryEntry, str]] = [
        (entry, f"refund:{refund_id}:clearing") for entry in pending
    ] + [(entry, f"refund:{refund_id}:bank:{entry.id}") for entry in settlements]

    group_id = uuid4()
    legs: list[TreasuryEntry] = []
    unfunded = amount
    for source, idempotency_key in tiered:
        if unfunded <= 0:
            break
        remaining = source.amount - consumed.get(source.id, Decimal("0"))
        take = min(unfunded, remaining)
        if take <= 0:
            continue
        legs.append(
            await _post_leg(
                db,
                clinic_id=clinic_id,
                account_id=source.account_id,
                group_id=group_id,
                amount=take,
                at=occurred_at,
                memo=memo,
                payment_id=payment_id,
                refund_id=refund_id,
                idempotency_key=idempotency_key,
            )
        )
        if _is_consumable_fund(source):
            await _record_consumption(
                db,
                clinic_id=clinic_id,
                source_entry_id=source.id,
                refund_id=refund_id,
                amount=take,
                consumed_at=occurred_at,
            )
        unfunded -= take

    if unfunded > 0:
        # Raises (ValueError) uncaught on a genuine routing failure, same
        # as post_payment_recorded; a zero-eligible-accounts case is not a
        # failure (resolve_account auto-creates the clinic's default).
        account = await resolve_account(db, clinic_id, "bank", currency)
        legs.append(
            await _post_leg(
                db,
                clinic_id=clinic_id,
                account_id=account.id,
                group_id=group_id,
                amount=unfunded,
                at=occurred_at,
                memo=memo,
                payment_id=payment_id,
                refund_id=refund_id,
                idempotency_key=f"refund:{refund_id}:bank:general",
            )
        )

    return legs


async def _validated_explicit_funding(
    db: AsyncSession,
    clinic_id: UUID,
    currency: str,
    amount: Decimal,
    explicit_funding: list[tuple[UUID, Decimal]],
) -> list[tuple[TreasuryAccount, Decimal]]:
    """Resolve and validate an authorized caller's explicit funding list.

    Every failure here is a :class:`ValueError` and nothing is posted —
    an explicit override that doesn't check out must never fall back to
    the automatic cascade, because the caller's whole point was that the
    cascade's answer was not the one they wanted.
    """
    if not explicit_funding:
        raise ValueError(
            "explicit_funding was given but is empty — pass None to use the default cascade"
        )
    validated: list[tuple[TreasuryAccount, Decimal]] = []
    total = Decimal("0")
    seen: set[UUID] = set()
    for account_id, leg_amount in explicit_funding:
        if account_id in seen:
            # The derived key is refund:{refund_id}:explicit:{account_id},
            # which cannot represent two legs on one account — reject
            # rather than silently merging or colliding.
            raise ValueError(f"explicit_funding names account {account_id} more than once")
        seen.add(account_id)
        if leg_amount <= 0:
            raise ValueError(
                f"explicit_funding amount for account {account_id} must be positive, "
                f"got {leg_amount}"
            )
        account = await db.get(TreasuryAccount, account_id)
        if (
            account is None
            or account.clinic_id != clinic_id
            or not account.is_active
            or account.currency != currency
        ):
            raise ValueError(
                f"Account {account_id} is not a valid refund funding source for "
                f"clinic={clinic_id} currency={currency!r} (must exist, be active, "
                "belong to this clinic, and match the refund's currency)"
            )
        validated.append((account, leg_amount))
        total += leg_amount
    if total != amount:
        raise ValueError(
            f"explicit_funding amounts sum to {total}, which does not equal the "
            f"refund amount {amount}"
        )
    return validated


def _is_consumable_fund(entry: TreasuryEntry) -> bool:
    """Whether a ``FundConsumption`` may be written against this entry.

    Mirrors ``fn_check_fund_consumption_bounds()``'s own "valid direction"
    rule exactly (``tre_0008``, Task 6, read from the migration's SQL):
    ``IF v_source_status <> 'pending' AND v_source_type IS DISTINCT FROM
    'settlement' THEN RAISE EXCEPTION``. Writing a row the trigger would
    refuse is not a recoverable condition — it aborts the whole refund —
    so this check exists to never attempt one.

    The rule is also the semantically right one, not merely the one the
    database happens to enforce. ``fund_consumptions`` tracks the
    availability of money that is **not yet in its final place**: pending
    clearing funds a settlement may still claim, and settlement bank legs
    a refund may still draw against. A *confirmed* payment entry (cash,
    insurance, upi, netbanking, other) is money already sitting in its
    final account — its availability simply *is* that account's derived
    balance, and tracking it a second time here would be exactly the
    drift-prone duplicate the fund ledger exists to avoid. The guarantee
    that a payment can never be over-refunded lives upstream, where it
    belongs: ``payments.refund_payment`` enforces ``already_refunded +
    other_reserved + amount <= payment.amount`` under a row lock on the
    payment itself.
    """
    return entry.status == "pending" or entry.source_type == "settlement"


async def _lock_funding_sources(
    db: AsyncSession, clinic_id: UUID, payment_id: UUID
) -> list[TreasuryEntry]:
    """Tier 1 + tier 2 candidates, locked ``FOR UPDATE`` in ``id`` order.

    One statement, one deterministic order across both tiers: Postgres's
    ``LockRows`` node sits above the ``Sort``, so the rows are locked in
    exactly the ``ORDER BY id`` sequence — the property that keeps a
    concurrent refund/settlement touching the same lineage from taking
    them in the opposite order and deadlocking.

    **Tier 1 is the payment's own original entry whatever its ``status``
    — pending *or* confirmed.** This is a correction to this task's
    original specification, which filtered tier 1 on ``status='pending'``
    alone. ``post_payment_recorded`` only posts ``pending`` for ``card``;
    every other method (cash, insurance, upi, netbanking, other) posts
    ``confirmed``. Under the old filter those payments matched nothing in
    tier 1, nothing in tier 2 (they have no settlement concept at all),
    and fell through to tier 3 — paying a cash refund out of the clinic's
    generic routing-default *bank* account while the cash drawer it
    actually came from was left untouched. Real money misattribution.
    With the status condition dropped, tier 1 matches the confirmed entry
    too and the refund leaves the same account the payment arrived in,
    with tiers 2/3 correctly never reached.

    The "unsettled-first" ordering this cascade is named for still holds
    where it means anything: only a ``card`` payment can have a tier-2
    fallback, and its own original entry is ``pending`` already, so it is
    picked up by tier 1 under either filter — card behaviour is
    unchanged by this correction.

    ``status='confirmed'`` stays on the ``settlement`` branch, where it is
    the only status that type ever has anyway (a settlement's bank leg is
    settled money from the moment it exists — see ``tre_0008``).

    Whether a matched entry also gets a ``FundConsumption`` row is a
    separate question, answered by :func:`_is_consumable_fund` — a
    confirmed payment entry is **not** a consumable fund.

    ``kind`` is deliberately not part of the filter: which ``kind`` a
    settlement's bank leg carries is Task 15's decision, and tier-2
    membership is defined by ``source_type``/``status``/
    ``origin_payment_id`` alone.
    """
    stmt = (
        select(TreasuryEntry)
        .where(
            TreasuryEntry.clinic_id == clinic_id,
            TreasuryEntry.origin_payment_id == payment_id,
            or_(
                TreasuryEntry.source_type == "payment",
                and_(
                    TreasuryEntry.source_type == "settlement",
                    TreasuryEntry.status == "confirmed",
                ),
            ),
        )
        .order_by(TreasuryEntry.id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    return list((await db.execute(stmt)).scalars().all())


async def _consumed_by_source(
    db: AsyncSession, clinic_id: UUID, source_entry_ids: list[UUID]
) -> dict[UUID, Decimal]:
    """Signed consumption total per source entry (``fund_consumptions``
    is signed by design: positive consumes, negative restores).

    ``clinic_id`` is in the filter even though every id here came from a
    query already scoped to this clinic: this sum is what decides how
    much real money a refund draws, so it is scoped at its own query
    rather than relying on its caller having done it (root ``CLAUDE.md``'s
    multi-tenancy rule, enforced by
    ``tests/test_tenant_scope_convention.py``).
    """
    if not source_entry_ids:
        return {}
    rows = (
        await db.execute(
            select(
                FundConsumption.source_entry_id,
                func.coalesce(func.sum(FundConsumption.amount), 0),
            )
            .where(
                FundConsumption.clinic_id == clinic_id,
                FundConsumption.source_entry_id.in_(source_entry_ids),
            )
            .group_by(FundConsumption.source_entry_id)
        )
    ).all()
    return {source_entry_id: total for source_entry_id, total in rows}


async def _existing_refund_legs(
    db: AsyncSession, clinic_id: UUID, refund_id: UUID
) -> list[TreasuryEntry]:
    stmt = (
        select(TreasuryEntry)
        .where(
            TreasuryEntry.clinic_id == clinic_id,
            TreasuryEntry.source_type == "refund",
            TreasuryEntry.source_id == refund_id,
        )
        .order_by(TreasuryEntry.id)
    )
    return list((await db.execute(stmt)).scalars().all())


def _replayed(
    existing: list[TreasuryEntry], amount: Decimal, refund_id: UUID
) -> list[TreasuryEntry]:
    """This refund is already funded. Return its legs if what's there
    actually matches this delivery, conflict if it doesn't.

    The comparison is on the **total** rather than leg-by-leg on purpose:
    the same refund amount can legitimately be funded by a different
    split of legs (an explicit override versus the cascade, or a cascade
    that ran when a different amount was still unsettled), and all of
    those mean the same thing — the money already left. A total that
    disagrees means something genuinely different was funded under this
    refund's id, which is never safe to paper over.
    """
    total = sum((entry.amount for entry in existing), Decimal("0"))
    if total != amount:
        raise TreasuryIdempotencyConflictError(
            f"refund {refund_id} is already funded for {total}, which does not match "
            f"this delivery's amount {amount}"
        )
    return existing


async def _post_leg(
    db: AsyncSession,
    *,
    clinic_id: UUID,
    account_id: UUID,
    group_id: UUID,
    amount: Decimal,
    at: datetime,
    memo: str | None,
    payment_id: UUID,
    refund_id: UUID,
    idempotency_key: str,
) -> TreasuryEntry:
    """One confirmed refund outflow leg, with the same optimistic
    insert-or-recover shape as :func:`post_payment_recorded`: ``db.add()``
    inside ``begin_nested()``, never a plain ``db.rollback()`` on
    conflict, re-read and compare on ``IntegrityError``."""
    try:
        async with db.begin_nested():
            entry = TreasuryEntry(
                clinic_id=clinic_id,
                account_id=account_id,
                group_id=group_id,
                kind="payment_out",
                amount=amount,
                at=at,
                memo=memo,
                status="confirmed",
                source_type="refund",
                source_id=refund_id,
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
        if existing.account_id == account_id and existing.amount == amount:
            return existing
        raise TreasuryIdempotencyConflictError(
            f"idempotency_key {idempotency_key!r} already used for a refund leg with "
            "different content"
        ) from exc
    return entry


async def _record_consumption(
    db: AsyncSession,
    *,
    clinic_id: UUID,
    source_entry_id: UUID,
    refund_id: UUID,
    amount: Decimal,
    consumed_at: datetime,
) -> FundConsumption:
    """Record what this refund drew from one specific prior inflow.

    ``amount`` is **positive**: a refund draw-down consumes availability
    exactly like a settlement's does (``fund_consumptions.amount`` is
    signed, and only a reversal ever restores). The duplicate guard is
    the real ``uq_fund_consumptions_source_consumer`` constraint on
    ``(source_entry_id, consumer_type, consumer_id)``, handled with the
    same begin_nested/re-read shape as :func:`_post_leg`.
    """
    try:
        async with db.begin_nested():
            row = FundConsumption(
                clinic_id=clinic_id,
                source_entry_id=source_entry_id,
                consumer_type="refund",
                consumer_id=refund_id,
                amount=amount,
                consumed_at=consumed_at,
            )
            db.add(row)
            await db.flush()
    except IntegrityError as exc:
        existing = (
            await db.execute(
                select(FundConsumption).where(
                    FundConsumption.source_entry_id == source_entry_id,
                    FundConsumption.consumer_type == "refund",
                    FundConsumption.consumer_id == refund_id,
                )
            )
        ).scalar_one()
        if existing.amount == amount:
            return existing
        raise TreasuryIdempotencyConflictError(
            f"refund {refund_id} already consumed {existing.amount} from entry "
            f"{source_entry_id}, not the {amount} this delivery would consume"
        ) from exc
    return row


async def post_expense_recorded(db: AsyncSession, payload: dict) -> TreasuryEntry:
    """Post a confirmed outflow for a recorded (paid) expense (F6, Task 23).

    Payload: ``{clinic_id, expense_id, amount, currency, category,
    method, expense_date, occurred_at}`` — the real ``EXPENSE_RECORDED``
    event (``expenses/service.py``'s ``_publish_recorded``), every value
    a string, same convention as :func:`post_payment_recorded`.

    Routes ``method`` through :data:`EXPENSE_METHOD_TO_KIND` — a
    separate table from the payment-side ``METHOD_TO_KIND``, since an
    expense's methods describe how a clinic pays a vendor, not how a
    patient pays the clinic. Unlike a payment, there is no pending
    status here: an expense payment is real money leaving an account the
    moment it's recorded, always posted ``status="confirmed"``.

    Idempotent via ``idempotency_key=f"expense:{expense_id}:recorded:
    {occurred_at}"`` — the ``occurred_at`` component (not just
    ``expense_id`` alone) is load-bearing: an expense can legitimately
    be marked paid, then unpaid, then paid again (``ExpenseService
    .mark_paid``), firing ``EXPENSE_RECORDED`` more than once for the
    same ``expense_id`` over its lifetime. A fixed ``f"expense:
    {expense_id}"`` key (the ``payment_in`` convention) would wrongly
    treat the second recording as a replay of the first. ``occurred_at``
    is generated fresh by the publisher for each genuinely distinct
    transition, but is byte-identical across a true redelivery of the
    *same* transition — exactly what makes it safe to key on.
    """
    clinic_id = UUID(payload["clinic_id"])
    expense_id = UUID(payload["expense_id"])
    amount = Decimal(payload["amount"])
    currency = payload["currency"]
    method = payload["method"]
    occurred_at = datetime.fromisoformat(payload["occurred_at"])

    # Raises (KeyError) uncaught for an unmapped method, same contract as
    # post_payment_recorded's own METHOD_TO_KIND lookup.
    kind = EXPENSE_METHOD_TO_KIND[method]
    account = await resolve_account(db, clinic_id, kind, currency)
    idempotency_key = f"expense:{expense_id}:recorded:{payload['occurred_at']}"

    try:
        async with db.begin_nested():
            entry = TreasuryEntry(
                clinic_id=clinic_id,
                account_id=account.id,
                group_id=uuid4(),
                kind="expense_out",
                amount=amount,
                at=occurred_at,
                status="confirmed",
                source_type="expense",
                source_id=expense_id,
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
        if existing.account_id == account.id and existing.amount == amount:
            return existing
        raise TreasuryIdempotencyConflictError(
            f"idempotency_key {idempotency_key!r} already used for an expense posting "
            "with different content"
        ) from exc
    return entry


async def post_expense_reversed(db: AsyncSession, payload: dict) -> TreasuryEntry:
    """Post a confirmed inflow undoing a previously-recorded expense
    (F6, Task 23) — the counterpart to :func:`post_expense_recorded`.

    Payload: ``{clinic_id, expense_id, amount, currency, method,
    occurred_at}`` — the real ``EXPENSE_REVERSED`` event. ``method`` is
    the expense's method *at the moment of reversal*, which is always
    its original method (``ExpenseService``'s correction path never lets
    a correction and a payment-status change land in the same call —
    see Task 22's own ``correct_expense`` rejecting ``payment_status``/
    ``source_ref`` in ``changes``), so this restores the exact same
    account :func:`post_expense_recorded` debited, "account-aware" in
    the sense the task brief names, without needing to look anything up
    in this module's own ledger.

    Idempotent via ``idempotency_key=f"expense:{expense_id}:reversed:
    {occurred_at}"`` — same reasoning as the ``:recorded:`` key above: an
    expense can be posted and reversed more than once over its lifetime
    (``mark_paid``/``paid_to_unpaid`` toggling), so the key must vary
    per genuine occurrence while staying stable across a true replay of
    one specific occurrence.
    """
    clinic_id = UUID(payload["clinic_id"])
    expense_id = UUID(payload["expense_id"])
    amount = Decimal(payload["amount"])
    currency = payload["currency"]
    method = payload["method"]
    occurred_at = datetime.fromisoformat(payload["occurred_at"])

    kind = EXPENSE_METHOD_TO_KIND[method]
    account = await resolve_account(db, clinic_id, kind, currency)
    idempotency_key = f"expense:{expense_id}:reversed:{payload['occurred_at']}"

    try:
        async with db.begin_nested():
            entry = TreasuryEntry(
                clinic_id=clinic_id,
                account_id=account.id,
                group_id=uuid4(),
                kind="expense_in",
                amount=amount,
                at=occurred_at,
                status="confirmed",
                source_type="expense",
                source_id=expense_id,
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
        if existing.account_id == account.id and existing.amount == amount:
            return existing
        raise TreasuryIdempotencyConflictError(
            f"idempotency_key {idempotency_key!r} already used for an expense reversal "
            "with different content"
        ) from exc
    return entry


async def post_expense_corrected(db: AsyncSession, payload: dict) -> list[TreasuryEntry]:
    """Reverse the original posting and post the corrected one (F6, Task
    23) — the "account-aware reversal" the task brief names: when a
    correction changes ``currency``/``method``, the money is moved out
    of the *original* account and into the *corrected* one, never left
    split across both or silently re-pointed in place.

    Payload: ``{clinic_id, expense_id, correction_id, reason,
    occurred_at, payment_status, previous_amount, previous_currency,
    previous_method, amount, currency, method}`` — the real
    ``EXPENSE_CORRECTED`` event, widened in this same task (F6 Task 23)
    from the thinner payload Task 22 originally shipped (``clinic_id,
    expense_id, correction_id, reason, occurred_at`` only) specifically
    because this handler needs both the before and after state to
    reverse-and-repost; ``expenses/service.py``'s own module docstring
    and this event's row in ``docs/technical/expenses/events.md`` record
    the widening.

    ``payment_status`` gates whether anything is posted at all:
    ``correct_expense`` (Task 22) forbids changing ``payment_status`` as
    part of a correction, so it is identical before and after — an
    ``'unpaid'`` expense was never posted by :func:`post_expense_recorded`
    in the first place, so correcting it posts nothing either, not a
    reversal of a posting that never happened.

    Returns an empty list for an unpaid expense, or a two-element list
    ``[reversal, repost]`` otherwise. Both legs share the established
    ``begin_nested()``/re-read-on-``IntegrityError`` shape, keyed off
    ``correction_id`` (already a genuine per-correction UUID — no
    ``occurred_at`` component needed here, unlike the two functions
    above, since one ``correction_id`` can only ever mean one specific
    correction).
    """
    if payload["payment_status"] != "paid":
        return []

    clinic_id = UUID(payload["clinic_id"])
    expense_id = UUID(payload["expense_id"])
    correction_id = payload["correction_id"]
    occurred_at = datetime.fromisoformat(payload["occurred_at"])

    previous_amount = Decimal(payload["previous_amount"])
    previous_currency = payload["previous_currency"]
    previous_method = payload["previous_method"]
    previous_kind = EXPENSE_METHOD_TO_KIND[previous_method]
    previous_account = await resolve_account(db, clinic_id, previous_kind, previous_currency)

    amount = Decimal(payload["amount"])
    currency = payload["currency"]
    method = payload["method"]
    kind = EXPENSE_METHOD_TO_KIND[method]
    new_account = await resolve_account(db, clinic_id, kind, currency)

    reversal = await _post_expense_correction_leg(
        db,
        clinic_id=clinic_id,
        account_id=previous_account.id,
        kind="expense_in",
        amount=previous_amount,
        at=occurred_at,
        expense_id=expense_id,
        idempotency_key=f"expense:{expense_id}:corrected:{correction_id}:reverse",
    )
    repost = await _post_expense_correction_leg(
        db,
        clinic_id=clinic_id,
        account_id=new_account.id,
        kind="expense_out",
        amount=amount,
        at=occurred_at,
        expense_id=expense_id,
        idempotency_key=f"expense:{expense_id}:corrected:{correction_id}:repost",
    )
    return [reversal, repost]


async def _post_expense_correction_leg(
    db: AsyncSession,
    *,
    clinic_id: UUID,
    account_id: UUID,
    kind: str,
    amount: Decimal,
    at: datetime,
    expense_id: UUID,
    idempotency_key: str,
) -> TreasuryEntry:
    """One leg of :func:`post_expense_corrected` — same optimistic
    insert-or-recover shape as every other posting function in this
    module."""
    try:
        async with db.begin_nested():
            entry = TreasuryEntry(
                clinic_id=clinic_id,
                account_id=account_id,
                group_id=uuid4(),
                kind=kind,
                amount=amount,
                at=at,
                status="confirmed",
                source_type="expense",
                source_id=expense_id,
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
        if existing.account_id == account_id and existing.amount == amount:
            return existing
        raise TreasuryIdempotencyConflictError(
            f"idempotency_key {idempotency_key!r} already used for an expense correction "
            "leg with different content"
        ) from exc
    return entry
