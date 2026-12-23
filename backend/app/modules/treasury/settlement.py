"""SettlementService — post a card-processor settlement (financial
architecture program, F6, Task 15).

``confirm_settlement`` is the write side of ``CardSettlement``/
``FundConsumption`` (``tre_0008``, F6 Task 6 — schema only until now): it
moves money out of a ``card_clearing`` account and into a ``bank``
account, recording exactly which pending fund entries it drew down.

**The accounting model**, derived from ``CardSettlement``'s own
``ck_card_settlements_totals`` CHECK (``gross_amount = fee_amount +
net_amount``): a settlement draws ``gross_amount`` (the sum of whatever
pending clearing entries the caller selected) out of the clinic's
card-clearing account, deposits ``net_amount`` into its bank account,
and the ``fee_amount`` difference is what the processor kept. This
produces exactly three ``TreasuryEntry`` legs, all sharing one
``group_id``:

1. ``clearing_net`` — ``net_amount`` outflow from ``card_clearing_
   account_id``, ``kind="settlement_out"``.
2. ``clearing_fee`` — ``fee_amount`` outflow from ``card_clearing_
   account_id``, ``kind="settlement_out"``. Together, legs 1+2 remove
   exactly ``gross_amount`` from clearing — matching the total drawn
   down from the selected pending entries via the ``FundConsumption``
   rows below.
3. ``bank_net`` — ``net_amount`` inflow into ``bank_account_id``,
   ``kind="settlement_in"``. **This is the leg refund funding's tier 2
   depends on** (``posting._lock_funding_sources``, which matches on
   ``source_type == "settlement" AND status == "confirmed" AND
   origin_payment_id == <payment_id>``) — get ``source_type``/
   ``status``/``origin_payment_id`` wrong here and a refund silently
   falls through to tier 3 every time, with no error.

``clearing_net``/``clearing_fee`` carry ``source_type="settlement"``,
``source_id=settlement_id``, ``status="confirmed"`` for audit
traceability, but nothing downstream keys off them the way it does the
bank leg.

**Zero-amount legs are omitted, never posted.** ``TreasuryEntry.amount``
is ``CHECK amount > 0`` (``ck_treasury_entries_amount_positive``). A
zero-fee settlement (``fee_amount == 0``, legal on ``CardSettlement``
itself — nothing requires a processor fee) has no ``clearing_fee`` leg
at all; an all-fee settlement (``net_amount == 0``) has neither
``clearing_net`` nor ``bank_net``. ``gross_amount`` is always positive
(every selection amount must be, and ``selections`` must be non-empty),
so at least one leg always exists.

**``origin_payment_id`` propagation.** If every selected source entry
shares the same ``origin_payment_id``, the ``bank_net`` leg inherits it
(the common, single-payment-settlement case — this is what lets tier 2
find it with one indexed query). If the selections span pending entries
of *different* payments (a batch settlement), the ``bank_net`` leg's
``origin_payment_id`` is ``NULL`` — refund funding for that case falls
back to a direct ``fund_consumptions`` lookup instead of the
denormalized shortcut (this was documented as a known limitation,
deferred to this task, in ``posting.py``'s own "Refund funding" section
— see ``treasury/CLAUDE.md`` for how that's now handled).

**Idempotency, two layers.** ``CardSettlement.idempotency_key`` is
globally unique (not per-clinic, same as the model's own column) and is
the unit a retry is judged against: a repeated call with the exact same
key and the exact same resulting ``clinic_id``/``card_clearing_
account_id``/``bank_account_id``/``gross_amount``/``fee_amount``/
``net_amount``/``currency`` returns the original row unchanged — the
three legs and ``FundConsumption`` rows from the first successful
attempt are not re-created. A key reused with different content raises
:class:`TreasuryIdempotencyConflictError`. Each of the three legs
*additionally* carries its own derived key (``f"{idempotency_key}:
clearing_net"`` / ``":clearing_fee"`` / ``":bank_net"``) against the
real, pre-existing ``uq_treasury_entries_clinic_idempotency`` partial
index — the "two keys for three legs" gap this task's own brief named
explicitly, now one key per leg.

Same ``db.add()``-inside-``begin_nested()``, never-plain-``db.rollback()``
optimistic insert-or-recover pattern as ``posting.py`` (root ``CLAUDE.md``):
the existing-settlement check below runs *before* the insert attempt (so
an ordinary sequential retry never re-validates availability against
funds the original attempt already consumed — mirroring ``posting.
post_payment_refunded``'s own replay-before-tiering order), and the
``begin_nested()``/``IntegrityError`` catch handles the genuinely
concurrent race where two calls for the same key both miss that check.

Raise-not-swallow, same as every other function in this module: the only
exception ever caught is the deliberate idempotent-replay
``IntegrityError``. A routing/currency/availability failure is a plain
``ValueError``, propagated uncaught.

Payload-only event publish, zero ``depends``: ``TREASURY_FEE_RECORDED`` is
published with a plain dict (``clinic_id``, ``settlement_id``,
``fee_amount``, ``currency``, ``settled_at``) — never a direct call into
``expenses``' ``ExpenseService``. ``treasury.manifest.depends`` stays
``[]``.
"""

from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal
from uuid import UUID, uuid4

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.events import EventType, event_bus

from .models import CardSettlement, FundConsumption, TreasuryAccount, TreasuryEntry
from .posting import _consumed_by_source, _is_consumable_fund
from .service import TreasuryIdempotencyConflictError


async def _lock_selected_sources(
    db: AsyncSession, clinic_id: UUID, entry_ids: list[UUID]
) -> dict[UUID, TreasuryEntry]:
    """Lock every candidate source entry ``FOR UPDATE``, one statement,
    ``id`` ascending — same shape as ``posting._lock_funding_sources``,
    so a concurrent settlement/refund touching the same lineage can
    never take them in the opposite order and deadlock."""
    if not entry_ids:
        return {}
    stmt = (
        select(TreasuryEntry)
        .where(TreasuryEntry.clinic_id == clinic_id, TreasuryEntry.id.in_(entry_ids))
        .order_by(TreasuryEntry.id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    rows = (await db.execute(stmt)).scalars().all()
    return {row.id: row for row in rows}


def _settlement_matches(
    existing: CardSettlement,
    *,
    clinic_id: UUID,
    card_clearing_account_id: UUID,
    bank_account_id: UUID,
    gross_amount: Decimal,
    fee_amount: Decimal,
    net_amount: Decimal,
    currency: str,
) -> bool:
    return (
        existing.clinic_id == clinic_id
        and existing.card_clearing_account_id == card_clearing_account_id
        and existing.bank_account_id == bank_account_id
        and existing.gross_amount == gross_amount
        and existing.fee_amount == fee_amount
        and existing.net_amount == net_amount
        and existing.currency == currency
    )


class SettlementService:
    @staticmethod
    async def confirm_settlement(
        db: AsyncSession,
        clinic_id: UUID,
        idempotency_key: str,
        card_clearing_account_id: UUID,
        bank_account_id: UUID,
        selections: list[tuple[UUID, Decimal]],
        fee_amount: Decimal,
        confirmed_by: UUID,
    ) -> CardSettlement:
        if not selections:
            raise ValueError("selections must not be empty")

        entry_ids = list({entry_id for entry_id, _ in selections})
        locked = await _lock_selected_sources(db, clinic_id, entry_ids)

        clearing_account = await db.get(TreasuryAccount, card_clearing_account_id)
        if clearing_account is None or clearing_account.clinic_id != clinic_id:
            raise ValueError(
                f"card_clearing_account_id {card_clearing_account_id} is not a valid "
                f"account for clinic {clinic_id}"
            )
        if clearing_account.kind != "card_clearing":
            raise ValueError(
                f"card_clearing_account_id {card_clearing_account_id} has kind "
                f"{clearing_account.kind!r}, expected 'card_clearing'"
            )
        bank_account = await db.get(TreasuryAccount, bank_account_id)
        if bank_account is None or bank_account.clinic_id != clinic_id:
            raise ValueError(
                f"bank_account_id {bank_account_id} is not a valid account for clinic {clinic_id}"
            )
        if bank_account.kind != "bank":
            raise ValueError(
                f"bank_account_id {bank_account_id} has kind {bank_account.kind!r}, expected 'bank'"
            )
        if clearing_account.currency is None or clearing_account.currency != bank_account.currency:
            raise ValueError(
                "card_clearing_account_id and bank_account_id must share one currency, "
                f"got {clearing_account.currency!r} and {bank_account.currency!r}"
            )
        currency = clearing_account.currency

        gross_amount = sum((amount for _, amount in selections), Decimal("0"))
        net_amount = gross_amount - fee_amount
        if fee_amount < 0:
            raise ValueError(f"fee_amount must not be negative, got {fee_amount}")
        if net_amount < 0:
            raise ValueError(
                f"fee_amount {fee_amount} exceeds gross_amount {gross_amount} — "
                f"net_amount would be negative ({net_amount})"
            )

        existing = (
            await db.execute(
                select(CardSettlement).where(CardSettlement.idempotency_key == idempotency_key)
            )
        ).scalar_one_or_none()
        if existing is not None:
            if _settlement_matches(
                existing,
                clinic_id=clinic_id,
                card_clearing_account_id=card_clearing_account_id,
                bank_account_id=bank_account_id,
                gross_amount=gross_amount,
                fee_amount=fee_amount,
                net_amount=net_amount,
                currency=currency,
            ):
                return existing
            raise TreasuryIdempotencyConflictError(
                f"idempotency_key {idempotency_key!r} already used for a settlement "
                "with different content"
            )

        # Signed sum of every existing consumption against each locked
        # candidate — see posting._consumed_by_source's own docstring for
        # why this is always re-scoped to clinic_id rather than trusting
        # the caller.
        consumed = await _consumed_by_source(db, clinic_id, list(locked.keys()))
        allocated: dict[UUID, Decimal] = {}
        for entry_id, amount in selections:
            if amount <= 0:
                raise ValueError(
                    f"selection amount for source entry {entry_id} must be positive, got {amount}"
                )
            entry = locked.get(entry_id)
            if entry is None:
                raise ValueError(f"source entry {entry_id} does not exist for clinic {clinic_id}")
            if not _is_consumable_fund(entry):
                raise ValueError(
                    f"source entry {entry_id} is not a consumable fund "
                    f"(status={entry.status}, source_type={entry.source_type})"
                )
            if entry.account_id != card_clearing_account_id:
                raise ValueError(
                    f"source entry {entry_id} belongs to account {entry.account_id}, "
                    f"not the declared card_clearing_account_id {card_clearing_account_id} — "
                    "a selection must only name entries actually held by the clearing "
                    "account the settlement declares"
                )
            already_taken = consumed.get(entry_id, Decimal("0")) + allocated.get(
                entry_id, Decimal("0")
            )
            remaining = entry.amount - already_taken
            if amount > remaining:
                raise ValueError(
                    f"selection amount {amount} for source entry {entry_id} exceeds "
                    f"remaining availability {remaining}"
                )
            allocated[entry_id] = allocated.get(entry_id, Decimal("0")) + amount

        # origin_payment_id propagation — see this module's own docstring.
        # A single-entry (or single-payment) settlement inherits that
        # payment's id; a batch settlement spanning several payments'
        # pending entries leaves it NULL.
        origin_ids = {locked[entry_id].origin_payment_id for entry_id, _ in selections}
        bank_origin_payment_id = next(iter(origin_ids)) if len(origin_ids) == 1 else None

        settlement_id = uuid4()
        group_id = uuid4()
        settled_at = datetime.now(UTC)

        settlement = CardSettlement(
            id=settlement_id,
            clinic_id=clinic_id,
            card_clearing_account_id=card_clearing_account_id,
            bank_account_id=bank_account_id,
            currency=currency,
            gross_amount=gross_amount,
            fee_amount=fee_amount,
            net_amount=net_amount,
            idempotency_key=idempotency_key,
            settled_at=settled_at,
            confirmed_by=confirmed_by,
            status="confirmed",
        )
        # TreasuryEntry.amount is CHECK amount > 0 (ck_treasury_entries_
        # amount_positive) — a zero-fee settlement (fee_amount == 0, legal
        # on CardSettlement itself) or an all-fee one (net_amount == 0)
        # must not attempt to insert the matching zero-amount leg at all;
        # it is simply omitted rather than posted as a no-op row.
        legs: list[TreasuryEntry] = []
        if net_amount > 0:
            legs.append(
                TreasuryEntry(
                    clinic_id=clinic_id,
                    account_id=card_clearing_account_id,
                    group_id=group_id,
                    kind="settlement_out",
                    amount=net_amount,
                    at=settled_at,
                    status="confirmed",
                    source_type="settlement",
                    source_id=settlement_id,
                    idempotency_key=f"{idempotency_key}:clearing_net",
                )
            )
        if fee_amount > 0:
            legs.append(
                TreasuryEntry(
                    clinic_id=clinic_id,
                    account_id=card_clearing_account_id,
                    group_id=group_id,
                    kind="settlement_out",
                    amount=fee_amount,
                    at=settled_at,
                    status="confirmed",
                    source_type="settlement",
                    source_id=settlement_id,
                    idempotency_key=f"{idempotency_key}:clearing_fee",
                )
            )
        if net_amount > 0:
            legs.append(
                TreasuryEntry(
                    clinic_id=clinic_id,
                    account_id=bank_account_id,
                    group_id=group_id,
                    kind="settlement_in",
                    amount=net_amount,
                    at=settled_at,
                    status="confirmed",
                    source_type="settlement",
                    source_id=settlement_id,
                    origin_payment_id=bank_origin_payment_id,
                    idempotency_key=f"{idempotency_key}:bank_net",
                )
            )
        # Derived from the already-deduplicated `allocated` dict, not raw
        # `selections` — a selections list naming the same source_entry_id
        # twice (two valid sub-amounts, each individually within remaining
        # availability) must collapse into one FundConsumption row of the
        # summed total, not two rows that collide on
        # uq_fund_consumptions_source_consumer.
        consumptions = [
            FundConsumption(
                clinic_id=clinic_id,
                source_entry_id=entry_id,
                consumer_type="settlement",
                consumer_id=settlement_id,
                amount=amount,
                consumed_at=settled_at,
            )
            for entry_id, amount in allocated.items()
        ]

        try:
            async with db.begin_nested():
                db.add(settlement)
                db.add_all(legs)
                db.add_all(consumptions)
                await db.flush()
                await event_bus.publish(
                    EventType.TREASURY_FEE_RECORDED,
                    {
                        "clinic_id": str(clinic_id),
                        "settlement_id": str(settlement_id),
                        "fee_amount": str(fee_amount),
                        "currency": currency,
                        "settled_at": settled_at.isoformat(),
                    },
                    db=db,
                )
        except IntegrityError as exc:
            winner = (
                await db.execute(
                    select(CardSettlement).where(CardSettlement.idempotency_key == idempotency_key)
                )
            ).scalar_one()
            if _settlement_matches(
                winner,
                clinic_id=clinic_id,
                card_clearing_account_id=card_clearing_account_id,
                bank_account_id=bank_account_id,
                gross_amount=gross_amount,
                fee_amount=fee_amount,
                net_amount=net_amount,
                currency=currency,
            ):
                return winner
            raise TreasuryIdempotencyConflictError(
                f"idempotency_key {idempotency_key!r} already used for a settlement "
                "with different content"
            ) from exc

        return settlement
