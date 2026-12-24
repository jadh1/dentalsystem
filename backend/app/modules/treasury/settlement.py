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

``reverse_settlement`` (F6 Task 18) is the counterpart: it undoes a
settlement's ``bank_net`` deposit (a confirmed ``reversal_out`` outflow
from ``bank_account_id``) and reopens the money the settlement drew down
(a *new*, pending ``reversal_in`` inflow into ``card_clearing_account_id``
— the one and only place reopened money is ever represented; never a
sign-flipped mirror of the original consumption).

**The sign that matters most in this module.** Restoring availability
and consuming it are different operations with different signs on
``FundConsumption.amount``. A reversal inserts a **positive** row
(``consumer_type="settlement_reversal"``) against the settlement's own
``bank_net`` leg — the same direction a settlement/refund draw-down
uses — because "this leg is now fully spoken for by the reversal" is
itself a consuming event: it is what drives that leg's own remaining
availability to exactly zero, which is what makes a *second* reversal
attempt against the same settlement correctly compute zero remaining
and be rejected. A negative row here would do the opposite — increase
remaining availability without bound on repeated calls, letting an
unbounded number of "reversals" each believe there was still money
left. Restoring availability is a **separate, distinct fact**: the new
``reversal_in`` pending entry, never a second ``FundConsumption`` row
and never a sign flip on the first one. See ``reverse_settlement``'s own
docstring for the full worked derivation.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal
from typing import Literal
from uuid import UUID, uuid4

from sqlalchemy import func, select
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


class SettlementFullyConsumedError(ValueError):
    """Raised by :func:`SettlementService.reverse_settlement` when the
    settlement's own ``bank_net`` leg has zero remaining availability —
    nothing left to reopen. Carries ``blocking_refund_ids`` (every
    ``consumer_type='refund'`` row that drew from it) so a caller/UI can
    show exactly why, rather than a bare "can't reverse this"."""

    def __init__(
        self, *, settlement_id: UUID, blocking_refund_ids: list[UUID], message: str
    ) -> None:
        super().__init__(message)
        self.settlement_id = settlement_id
        self.blocking_refund_ids = blocking_refund_ids


@dataclass(frozen=True)
class SettlementReversalResult:
    """Return value of :func:`SettlementService.reverse_settlement` —
    both for a genuinely new reversal and for an idempotent replay of one
    already applied under this same ``reversal_idempotency_key``.

    ``reopened_amount`` is ``B_remaining`` — the portion of the
    settlement's own ``net_amount`` this call actually reopened (never
    including ``fee_reversed``, which is tracked separately so a caller
    can report the two halves distinctly, exactly as
    ``CardSettlement.reversed_amount``/``fee_reversed_amount`` do).
    ``partial`` mirrors ``settlement.status == 'partially_reversed'`` —
    true whenever some of the settlement's ``net_amount`` had already
    been drawn down by a refund (or a prior reversal) before this call,
    so less than the full ``net_amount`` could be reopened.
    ``blocking_refund_ids`` names every refund that already consumed part
    of the settlement's ``bank_net`` leg — populated on a successful
    *partial* reversal (which refund(s) are why it wasn't a full one),
    not only on the rejected fully-consumed case.
    """

    settlement: CardSettlement
    reopened_amount: Decimal
    fee_reversed: Decimal
    partial: bool
    blocking_refund_ids: list[UUID]


def _fee_to_reverse(
    *,
    reversal_type: Literal["correction", "processor_reversal"],
    fee_was_incurred: bool | None,
    fee_waived_amount: Decimal,
    fee_amount: Decimal,
) -> Decimal:
    """The exact fee-reversibility-by-type table this task's brief names,
    re-derived here rather than inlined at the call site so the rule
    reads as one decision, not two branches split across the function.

    ``correction`` (the settlement record itself was wrong — an operator
    error): if the fee was never genuinely incurred, nothing real
    happened and the fee is fully undone (``fee_amount``); if it *was*
    genuinely incurred despite the record being wrong, the fee is a real,
    sunk charge that correcting the record doesn't undo (``0``).
    ``processor_reversal`` (the processor genuinely clawed the payout
    back): the fee is sunk cost by default (``0``) unless staff confirm
    an actual waiver via ``fee_waived_amount``, capped at ``fee_amount``
    so a caller can never claim back more fee than was ever charged.
    """
    if reversal_type == "correction":
        if fee_was_incurred is None:
            raise ValueError("fee_was_incurred is required when reversal_type='correction'")
        return Decimal("0") if fee_was_incurred else fee_amount
    # reversal_type == "processor_reversal" — validated by the caller
    # before this helper is reached.
    return min(fee_waived_amount, fee_amount)


async def _lock_settlement(
    db: AsyncSession, clinic_id: UUID, settlement_id: UUID
) -> CardSettlement | None:
    stmt = (
        select(CardSettlement)
        .where(CardSettlement.clinic_id == clinic_id, CardSettlement.id == settlement_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    return (await db.execute(stmt)).scalar_one_or_none()


async def _lock_entry_by_key(
    db: AsyncSession, clinic_id: UUID, idempotency_key: str
) -> TreasuryEntry | None:
    stmt = (
        select(TreasuryEntry)
        .where(
            TreasuryEntry.clinic_id == clinic_id, TreasuryEntry.idempotency_key == idempotency_key
        )
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    return (await db.execute(stmt)).scalar_one_or_none()


async def _find_entry_by_key(
    db: AsyncSession, clinic_id: UUID, idempotency_key: str
) -> TreasuryEntry | None:
    """Same lookup as :func:`_lock_entry_by_key`, without the lock — used
    to read back a past reversal's own legs on an idempotent replay,
    where nothing new is being written."""
    stmt = select(TreasuryEntry).where(
        TreasuryEntry.clinic_id == clinic_id, TreasuryEntry.idempotency_key == idempotency_key
    )
    return (await db.execute(stmt)).scalar_one_or_none()


async def _blocking_refund_ids(
    db: AsyncSession, clinic_id: UUID, source_entry_id: UUID
) -> list[UUID]:
    """Every refund (``consumer_type='refund'``) that has drawn down this
    source entry, oldest first — named in a reversal's own result/error
    so staff can see exactly why a settlement couldn't be (fully)
    reversed, rather than a bare "can't reverse this"."""
    stmt = (
        select(FundConsumption.consumer_id)
        .where(
            FundConsumption.clinic_id == clinic_id,
            FundConsumption.source_entry_id == source_entry_id,
            FundConsumption.consumer_type == "refund",
        )
        .order_by(FundConsumption.consumed_at)
    )
    return list((await db.execute(stmt)).scalars().all())


async def _all_consumers(
    db: AsyncSession, clinic_id: UUID, source_entry_id: UUID
) -> list[FundConsumption]:
    """Every consumption row against this source entry, of any
    ``consumer_type`` — used only to build a human-readable "blocked by"
    message when a reversal finds zero remaining availability; the
    blocker may be a refund (the common case) or a prior reversal of the
    same settlement (the sign-regression case this task's own named test
    exists to catch)."""
    stmt = (
        select(FundConsumption)
        .where(
            FundConsumption.clinic_id == clinic_id,
            FundConsumption.source_entry_id == source_entry_id,
        )
        .order_by(FundConsumption.consumed_at)
    )
    return list((await db.execute(stmt)).scalars().all())


async def _reversal_origin_payment_id(
    db: AsyncSession, clinic_id: UUID, settlement_id: UUID
) -> UUID | None:
    """Single-vs-NULL ``origin_payment_id`` propagation for the new
    ``reversal_in`` leg, mirroring ``confirm_settlement``'s own rule but
    looking at the *original* entries (E1...En) this settlement drew
    from — found via its own ``consumer_type='settlement'`` consumption
    rows, not the settlement's ``bank_net`` leg (which already carries
    one clinic-wide-resolved value that answers a different question).
    If every one of those original entries shared one ``origin_payment_id``,
    the reopened money inherits it; if they spanned more than one payment
    (a batch settlement), it's ``NULL`` — same batch-settlement case
    ``confirm_settlement`` itself already handles for its own ``bank_net``
    leg.
    """
    stmt = (
        select(TreasuryEntry.origin_payment_id)
        .join(FundConsumption, FundConsumption.source_entry_id == TreasuryEntry.id)
        .where(
            FundConsumption.clinic_id == clinic_id,
            FundConsumption.consumer_type == "settlement",
            FundConsumption.consumer_id == settlement_id,
        )
    )
    origin_ids = set((await db.execute(stmt)).scalars().all())
    return next(iter(origin_ids)) if len(origin_ids) == 1 else None


class SettlementService:
    @staticmethod
    async def list_settlements(
        db: AsyncSession, clinic_id: UUID, limit: int = 100
    ) -> list[CardSettlement]:
        """Most-recent-first list of this clinic's settlements (F6
        Task 19) — no cursor pagination (unlike ``TreasuryService
        .statement``'s own account-entry pages): settlements are a much
        lower-volume table than treasury entries, so a simple bounded
        list is proportionate rather than building a second pagination
        mechanism this endpoint doesn't need yet.
        """
        stmt = (
            select(CardSettlement)
            .where(CardSettlement.clinic_id == clinic_id)
            .order_by(CardSettlement.settled_at.desc())
            .limit(limit)
        )
        return list((await db.execute(stmt)).scalars().all())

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

    @staticmethod
    async def outstanding_clearing_balance(db: AsyncSession, account: TreasuryAccount) -> Decimal:
        """How much of ``account`` (a ``card_clearing`` account) is still
        unsettled: every *pending* entry on it, minus every
        ``FundConsumption`` drawn against any of those entries.

        Formalizes the exact formula ``TreasuryService.update_account``'s
        deactivation guard inlined as a deliberate, temporary duplicate
        back in Task 11 (that task's own comment named this method,
        not-yet-built, as the eventual canonical home — see
        ``update_account`` for the consolidation). **Deliberately carries
        no special-cased term for a reversal's reopened money** — a
        ``reverse_settlement`` call posts that reopened amount as an
        ordinary new *pending* ``TreasuryEntry`` on this same account
        (``reversal_in``, see that method's own docstring), which this
        query already sums correctly like any other pending entry. Adding
        a second term here for "plus reversed settlements" would double-
        count it — the double-counting defect this task's brief names
        explicitly and requires deleted, not patched.
        """
        pending_in = select(func.coalesce(func.sum(TreasuryEntry.amount), 0)).where(
            TreasuryEntry.account_id == account.id,
            TreasuryEntry.status == "pending",
        )
        consumed = (
            select(func.coalesce(func.sum(FundConsumption.amount), 0))
            .select_from(FundConsumption)
            .join(TreasuryEntry, FundConsumption.source_entry_id == TreasuryEntry.id)
            .where(TreasuryEntry.account_id == account.id)
        )
        return (await db.execute(pending_in)).scalar_one() - (
            await db.execute(consumed)
        ).scalar_one()

    @staticmethod
    async def reverse_settlement(
        db: AsyncSession,
        clinic_id: UUID,
        settlement_id: UUID,
        reversal_idempotency_key: str,
        reversal_type: Literal["correction", "processor_reversal"],
        reason: str,
        reversed_by: UUID,
        fee_was_incurred: bool | None = None,
        fee_waived_amount: Decimal = Decimal(0),
    ) -> SettlementReversalResult:
        """Undo (fully or partially) a confirmed settlement's ``bank_net``
        deposit, type-distinguished and fee-reversibility-aware (financial
        architecture program, F6, Task 18).

        **The equation, every leg, signed — re-derive this before
        changing anything.** ``B_remaining = net_amount - Σ(fund_
        consumptions against the bank_net leg)``. If ``B_remaining == 0``
        the leg is fully spoken for (by refunds, or by an earlier
        reversal of this same settlement) and there is nothing left to
        reopen — :class:`SettlementFullyConsumedError`, naming every
        blocking consumer. Otherwise:

        1. Insert a **positive** ``FundConsumption`` of ``+B_remaining``
           against the ``bank_net`` leg (``consumer_type=
           "settlement_reversal"``, a fresh ``consumer_id`` per call).
           **Why positive, not negative — the exact contradiction a
           second design review caught**: ``remaining = net_amount -
           Σ(signed consumptions)``, so a *positive* entry here is what
           drives this leg's own remaining availability to exactly zero
           — which is what makes a second, independent reversal attempt
           against the same settlement correctly compute zero remaining
           and be rejected (``test_a_second_independent_reversal_
           attempt_after_the_first_succeeded_computes_zero_remaining_
           and_is_rejected`` exists specifically to catch a regression of
           this). A *negative* entry here would do the opposite —
           increase remaining availability without bound on repeated
           calls, letting an unlimited number of further "reversals"
           each believe there was still money to reopen.
        2. Post a confirmed ``reversal_out`` outflow of ``B_remaining``
           from the settlement's own ``bank_account_id`` — real money
           leaving the bank account, undoing the original deposit.
        3. **Restore availability — a separate, distinct fact, never a
           second ``FundConsumption`` row and never a sign-flipped
           mirror of step 1's entry.** Post a new, *pending*
           ``reversal_in`` inflow of ``B_remaining + fee_to_reverse``
           into the settlement's own ``card_clearing_account_id``. This
           is the one and only place reopened money is ever represented;
           the original entries (E1...En) this settlement first drew
           from are never touched — their own consumption-by-this-
           settlement stays an accurate historical fact, and the
           *current* availability of that value lives entirely in this
           one new entry instead. ``outstanding_clearing_balance`` needs
           no special-cased term for it: it is summed by the exact same
           base query as every other pending entry on the account.

        ``fee_to_reverse`` (see :func:`_fee_to_reverse` for the full
        per-type table): ``correction`` + fee never incurred → the whole
        ``fee_amount`` (nothing real happened); ``correction`` + fee
        genuinely incurred → ``0`` (a record correction doesn't undo a
        real charge); ``processor_reversal`` → ``fee_waived_amount``
        (``0`` by default — sunk cost unless staff confirm an actual
        waiver), capped at ``fee_amount``.

        ``CardSettlement`` is updated with ``status`` (``'reversed'`` iff
        ``B_remaining == net_amount`` — nothing was ever drawn down by a
        refund or a prior reversal before this call; ``'partially_
        reversed'`` otherwise), ``reversed_amount = B_remaining`` (this
        call's own reopened amount, not a running total — see the task
        brief's own wording), ``fee_reversed_amount += fee_to_reverse``
        (additive — a settlement could in principle be partially reversed
        more than once across its lifetime, though under this design a
        reversal always drains the leg's remaining availability to
        exactly zero, so a *further* reversal of the same settlement is
        only ever reachable if a new refund first draws down the newly
        reopened ``reversal_in`` entry), plus ``reversal_type``,
        ``reversal_reason``, ``reversed_at``, ``reversed_by``,
        ``reversal_idempotency_key``.

        Publishes ``EventType.TREASURY_FEE_REVERSED`` (``fee_to_reverse``
        equals the settlement's full ``fee_amount`` — the whole fee was
        undone by this call) or ``EventType.TREASURY_FEE_ADJUSTED``
        (anything less — a partial waiver) whenever ``fee_to_reverse >
        0``, in the same transaction, payload-only
        (``clinic_id``, ``settlement_id``, ``fee_amount`` — the reversed/
        adjusted amount, deliberately the same key ``TREASURY_FEE_
        RECORDED`` uses rather than a new one, so a future subscriber can
        handle all three fee events generically — ``currency``,
        ``settled_at``): zero import of, or call into, ``expenses``.

        **``Payment``/``Refund`` are never touched** — this module has no
        import of ``payments`` at all (``treasury.manifest.depends``
        stays ``[]``); confirmed by a dedicated test
        (``test_reversal_never_changes_payment_amount_or_refund_
        totals``) that creates real rows and re-reads them after a real
        reversal, not merely by absence of code.

        **Idempotency, same shape as ``confirm_settlement``.** The
        settlement row (and its ``bank_net`` leg) are locked ``FOR
        UPDATE`` first; if ``settlement.reversal_idempotency_key``
        already equals this call's key, this is a replay of an already-
        applied reversal — its content (``reversal_type``, ``reason``,
        and the recomputed ``fee_to_reverse``) is checked against what
        was actually applied, and the original result is returned
        without writing anything new. This check runs **before**
        ``B_remaining`` is computed, for the same reason
        ``confirm_settlement``'s own existing-settlement check runs
        before its availability validation: the first successful call
        already drove this leg's remaining availability to zero, so an
        ordinary sequential retry would otherwise spuriously see "fully
        consumed" instead of being recognized as the same request. A key
        reused with different content, or reused for a different
        settlement, raises :class:`TreasuryIdempotencyConflictError` —
        including via the ``begin_nested()``/``IntegrityError`` catch
        below, for the genuinely concurrent case.
        """
        if reversal_type not in ("correction", "processor_reversal"):
            raise ValueError(
                f"reversal_type must be 'correction' or 'processor_reversal', got {reversal_type!r}"
            )
        if fee_waived_amount < 0:
            raise ValueError(f"fee_waived_amount must not be negative, got {fee_waived_amount}")

        settlement = await _lock_settlement(db, clinic_id, settlement_id)
        if settlement is None:
            raise ValueError(f"settlement {settlement_id} does not exist for clinic {clinic_id}")

        bank_leg = await _lock_entry_by_key(db, clinic_id, f"{settlement.idempotency_key}:bank_net")
        if bank_leg is None:
            # Only possible for an all-fee settlement (net_amount == 0,
            # confirm_settlement omits the bank_net leg entirely) — there
            # was never a deposit to undo.
            raise ValueError(
                f"settlement {settlement_id} has no bank_net leg to reverse "
                "(net_amount was 0 at confirmation)"
            )

        fee_to_reverse = _fee_to_reverse(
            reversal_type=reversal_type,
            fee_was_incurred=fee_was_incurred,
            fee_waived_amount=fee_waived_amount,
            fee_amount=settlement.fee_amount,
        )

        # Idempotent replay check — before computing B_remaining, see the
        # docstring above for why the order matters.
        if settlement.reversal_idempotency_key == reversal_idempotency_key:
            if settlement.reversal_type != reversal_type or settlement.reversal_reason != reason:
                raise TreasuryIdempotencyConflictError(
                    f"reversal_idempotency_key {reversal_idempotency_key!r} already used for "
                    f"settlement {settlement_id} with different content"
                )
            return await _replay_reversal_result(
                db, clinic_id, settlement, reversal_idempotency_key, fee_to_reverse
            )

        consumed = await _consumed_by_source(db, clinic_id, [bank_leg.id])
        b_remaining = bank_leg.amount - consumed.get(bank_leg.id, Decimal("0"))

        if b_remaining == 0:
            rows = await _all_consumers(db, clinic_id, bank_leg.id)
            refund_ids = [row.consumer_id for row in rows if row.consumer_type == "refund"]
            blockers = [f"refund {rid}" for rid in refund_ids] + [
                f"{row.consumer_type} {row.consumer_id}"
                for row in rows
                if row.consumer_type != "refund"
            ]
            raise SettlementFullyConsumedError(
                settlement_id=settlement_id,
                blocking_refund_ids=refund_ids,
                message=(
                    f"settlement {settlement_id}'s bank_net leg is fully consumed "
                    f"(0 of {bank_leg.amount} remaining) — blocked by: "
                    f"{'; '.join(blockers) or 'nothing recorded'}"
                ),
            )

        status = "reversed" if b_remaining == settlement.net_amount else "partially_reversed"
        reversed_at = datetime.now(UTC)
        reversal_consumer_id = uuid4()
        reversal_in_origin_payment_id = await _reversal_origin_payment_id(
            db, clinic_id, settlement_id
        )

        consumption = FundConsumption(
            clinic_id=clinic_id,
            source_entry_id=bank_leg.id,
            consumer_type="settlement_reversal",
            consumer_id=reversal_consumer_id,
            amount=b_remaining,
            consumed_at=reversed_at,
        )
        reversal_out = TreasuryEntry(
            clinic_id=clinic_id,
            account_id=settlement.bank_account_id,
            group_id=uuid4(),
            kind="reversal_out",
            amount=b_remaining,
            at=reversed_at,
            status="confirmed",
            source_type="settlement_reversal",
            source_id=settlement_id,
            origin_payment_id=bank_leg.origin_payment_id,
            idempotency_key=f"{reversal_idempotency_key}:reversal_out",
        )
        reversal_in = TreasuryEntry(
            clinic_id=clinic_id,
            account_id=settlement.card_clearing_account_id,
            group_id=reversal_out.group_id,
            kind="reversal_in",
            amount=b_remaining + fee_to_reverse,
            at=reversed_at,
            status="pending",
            source_type="settlement_reversal",
            source_id=settlement_id,
            origin_payment_id=reversal_in_origin_payment_id,
            idempotency_key=f"{reversal_idempotency_key}:reversal_in",
        )

        # Every mutation below — including the settlement's own attribute
        # updates, not just the new rows — happens *inside*
        # begin_nested(), never before it. settlement is already a
        # persistent object; dirtying it via plain attribute assignment
        # makes it a pending change the same as a newly add()-ed object,
        # and begin_nested() auto-flushes any pending change while
        # establishing its SAVEPOINT, before the SAVEPOINT SQL is even
        # sent (root CLAUDE.md's own documented trap) — mutating it
        # earlier would risk the exact same "no SAVEPOINT ever existed to
        # roll back to" failure mode that rule exists to prevent, just
        # triggered by a dirty UPDATE instead of a new INSERT.
        try:
            async with db.begin_nested():
                settlement.status = status
                settlement.reversed_amount = b_remaining
                settlement.fee_reversed_amount = settlement.fee_reversed_amount + fee_to_reverse
                settlement.reversal_type = reversal_type
                settlement.reversal_reason = reason
                settlement.reversed_at = reversed_at
                settlement.reversed_by = reversed_by
                settlement.reversal_idempotency_key = reversal_idempotency_key
                db.add(consumption)
                db.add(reversal_out)
                db.add(reversal_in)
                await db.flush()
                if fee_to_reverse > 0:
                    is_full = fee_to_reverse == settlement.fee_amount
                    await event_bus.publish(
                        EventType.TREASURY_FEE_REVERSED
                        if is_full
                        else EventType.TREASURY_FEE_ADJUSTED,
                        {
                            "clinic_id": str(clinic_id),
                            "settlement_id": str(settlement_id),
                            "fee_amount": str(fee_to_reverse),
                            "currency": settlement.currency,
                            "settled_at": reversed_at.isoformat(),
                        },
                        db=db,
                    )
        except IntegrityError as exc:
            winner = (
                await db.execute(
                    select(CardSettlement).where(
                        CardSettlement.reversal_idempotency_key == reversal_idempotency_key
                    )
                )
            ).scalar_one_or_none()
            if (
                winner is not None
                and winner.id == settlement_id
                and winner.reversal_type == reversal_type
                and winner.reversal_reason == reason
            ):
                return await _replay_reversal_result(
                    db, clinic_id, winner, reversal_idempotency_key, fee_to_reverse
                )
            raise TreasuryIdempotencyConflictError(
                f"reversal_idempotency_key {reversal_idempotency_key!r} already used for a "
                "settlement reversal with different content"
            ) from exc

        blocking_refund_ids = await _blocking_refund_ids(db, clinic_id, bank_leg.id)
        return SettlementReversalResult(
            settlement=settlement,
            reopened_amount=b_remaining,
            fee_reversed=fee_to_reverse,
            partial=(status == "partially_reversed"),
            blocking_refund_ids=blocking_refund_ids,
        )


async def _replay_reversal_result(
    db: AsyncSession,
    clinic_id: UUID,
    settlement: CardSettlement,
    reversal_idempotency_key: str,
    expected_fee_to_reverse: Decimal,
) -> SettlementReversalResult:
    """Reconstruct the result of an already-applied reversal from its own
    two legs (found by their derived idempotency keys), rather than
    re-deriving it from the settlement's own possibly-cumulative
    ``reversed_amount``/``fee_reversed_amount`` columns — robust even if
    this settlement has since been reversed more than once.
    """
    reversal_out = await _find_entry_by_key(
        db, clinic_id, f"{reversal_idempotency_key}:reversal_out"
    )
    reversal_in = await _find_entry_by_key(db, clinic_id, f"{reversal_idempotency_key}:reversal_in")
    if reversal_out is None or reversal_in is None:
        # Unreachable in practice: reversal_idempotency_key is only ever
        # set on CardSettlement in the exact same transaction that posts
        # both legs under derived keys sharing that same key.
        raise TreasuryIdempotencyConflictError(
            f"settlement {settlement.id} records reversal_idempotency_key "
            f"{reversal_idempotency_key!r} but its reversal legs are missing"
        )

    fee_reversed = reversal_in.amount - reversal_out.amount
    if fee_reversed != expected_fee_to_reverse:
        raise TreasuryIdempotencyConflictError(
            f"reversal_idempotency_key {reversal_idempotency_key!r} was already used for "
            f"settlement {settlement.id} with a different fee_to_reverse ({fee_reversed} "
            f"then, {expected_fee_to_reverse} now)"
        )

    bank_leg = await _find_entry_by_key(db, clinic_id, f"{settlement.idempotency_key}:bank_net")
    blocking_refund_ids = (
        await _blocking_refund_ids(db, clinic_id, bank_leg.id) if bank_leg is not None else []
    )
    return SettlementReversalResult(
        settlement=settlement,
        reopened_amount=reversal_out.amount,
        fee_reversed=fee_reversed,
        partial=(settlement.status == "partially_reversed"),
        blocking_refund_ids=blocking_refund_ids,
    )
