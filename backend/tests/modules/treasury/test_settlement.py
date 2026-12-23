"""``SettlementService.confirm_settlement`` — post a card-processor
settlement, correctly wired for refund funding (financial architecture
program, F6, Task 15).

**Why this file exists.** ``tre_0008`` (F6 Task 6) defined ``CardSettlement``/
``FundConsumption`` schema-only; every settlement fixture used elsewhere in
this module's tests (``test_refund_posting.py``, ``test_migrations.py``) was
built ORM-direct because nothing could actually *write* one. This is that
writer. The accounting model is derived from ``CardSettlement``'s own
``ck_card_settlements_totals`` CHECK (``gross_amount = fee_amount +
net_amount``): a settlement draws ``gross_amount`` out of the clinic's
``card_clearing`` account (the sum of whatever pending entries were
selected) and deposits ``net_amount`` into its ``bank`` account, producing
three legs — ``clearing_net``/``clearing_fee`` (outflows from clearing) and
``bank_net`` (the inflow into bank). ``bank_net`` is the critical leg:
``posting._lock_funding_sources`` (refund funding's tier 2) finds it via
``source_type == "settlement" AND status == "confirmed" AND
origin_payment_id == <payment_id>`` — get any of those three fields wrong
and a refund silently falls through to tier 3 every time, with no error.
"""

from __future__ import annotations

import asyncio
import time
from datetime import UTC, datetime
from decimal import Decimal
from uuid import UUID, uuid4

import pytest
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from app.core.auth.models import Clinic, User
from app.core.events import EventType, event_bus
from app.modules.treasury.models import (
    CardSettlement,
    FundConsumption,
    TreasuryAccount,
    TreasuryEntry,
)
from app.modules.treasury.posting import post_payment_recorded, post_payment_refunded
from app.modules.treasury.service import TreasuryIdempotencyConflictError, TreasuryService
from app.modules.treasury.settlement import SettlementService
from tests.conftest import TEST_DATABASE_URL

# --------------------------------------------------------------------------
# helpers
# --------------------------------------------------------------------------


async def _make_user(db: AsyncSession) -> User:
    user = User(
        email=f"settle-{uuid4().hex[:12]}@example.com",
        password_hash="x",
        first_name="Set",
        last_name="Tler",
    )
    db.add(user)
    await db.flush()
    return user


async def _clearing_account(
    db: AsyncSession, clinic: Clinic, name: str = "Clearing"
) -> TreasuryAccount:
    return await TreasuryService.create_account(
        db, clinic.id, {"name": name, "kind": "card_clearing", "currency": "USD"}
    )


async def _bank_account(
    db: AsyncSession, clinic: Clinic, name: str, *, is_default: bool = False, currency: str = "USD"
) -> TreasuryAccount:
    return await TreasuryService.create_account(
        db,
        clinic.id,
        {"name": name, "kind": "bank", "currency": currency, "is_default": is_default},
    )


def _payment_payload(
    clinic_id: UUID,
    *,
    payment_id: UUID,
    amount: str,
    method: str = "card",
    currency: str = "USD",
) -> dict:
    now = datetime.now(UTC)
    return {
        "clinic_id": str(clinic_id),
        "payment_id": str(payment_id),
        "patient_id": str(uuid4()),
        "amount": amount,
        "currency": currency,
        "method": method,
        "payment_date": now.date().isoformat(),
        "occurred_at": now.isoformat(),
    }


def _refund_payload(
    clinic_id: UUID,
    *,
    payment_id: UUID,
    refund_id: UUID,
    amount: str,
    currency: str = "USD",
) -> dict:
    return {
        "clinic_id": str(clinic_id),
        "payment_id": str(payment_id),
        "refund_id": str(refund_id),
        "amount": amount,
        "currency": currency,
        "reason_code": "patient_request",
        "refunded_by": str(uuid4()),
        "occurred_at": datetime.now(UTC).isoformat(),
    }


async def _consumed(db: AsyncSession, entry_id: UUID) -> Decimal:
    return (
        await db.execute(
            select(func.coalesce(func.sum(FundConsumption.amount), 0)).where(
                FundConsumption.source_entry_id == entry_id
            )
        )
    ).scalar_one()


async def _entry_by_key(db: AsyncSession, idempotency_key: str) -> TreasuryEntry:
    return (
        await db.execute(
            select(TreasuryEntry).where(TreasuryEntry.idempotency_key == idempotency_key)
        )
    ).scalar_one()


# --------------------------------------------------------------------------
# Full / partial settlement — correct resulting balances
# --------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_full_settlement_draws_the_whole_pending_entry_and_posts_correct_balances(
    db_session: AsyncSession, test_clinic: Clinic
):
    """Worked example, computed by hand:

    A $150.000 card payment posts one pending clearing entry of 150.000.
    A full settlement selects all 150.000 of it, keeps a 3.000 fee, and
    deposits 147.000 net. After confirmation: the clearing entry's own
    remaining availability is ``150.000 - 150.000 = 0`` (fully drawn —
    "full settlement, no leftover"). Derived balances: clearing account
    ``150.000 (payment_in) - 147.000 (clearing_net) - 3.000 (clearing_fee)
    = 0.000``; bank account ``147.000 (bank_net)``.
    """
    payment_id = uuid4()
    pending = await post_payment_recorded(
        db_session, _payment_payload(test_clinic.id, payment_id=payment_id, amount="150.000")
    )
    bank = await _bank_account(db_session, test_clinic, "Settlement Bank")
    user = await _make_user(db_session)
    await db_session.commit()

    settlement = await SettlementService.confirm_settlement(
        db_session,
        test_clinic.id,
        idempotency_key=f"settle-{uuid4()}",
        card_clearing_account_id=pending.account_id,
        bank_account_id=bank.id,
        selections=[(pending.id, Decimal("150.000"))],
        fee_amount=Decimal("3.000"),
        confirmed_by=user.id,
    )
    await db_session.commit()

    assert settlement.gross_amount == Decimal("150.000")
    assert settlement.fee_amount == Decimal("3.000")
    assert settlement.net_amount == Decimal("147.000")
    assert settlement.currency == "USD"
    assert settlement.status == "confirmed"

    # Fully drawn: remaining availability on the pending entry is zero.
    assert pending.amount - await _consumed(db_session, pending.id) == Decimal("0")

    balances = await TreasuryService.balances(db_session, test_clinic.id)
    assert balances[pending.account_id] == Decimal("0")
    assert balances[bank.id] == Decimal("147.000")


@pytest.mark.asyncio
async def test_partial_settlement_leaves_the_right_remaining_availability(
    db_session: AsyncSession, test_clinic: Clinic
):
    """Worked example: a $300.000 card payment posts a 300.000 pending
    entry. A partial settlement draws only 100.000 of it, keeps a 2.000
    fee, deposits 98.000 net. Remaining availability on the pending entry
    afterwards: ``300.000 - 100.000 = 200.000`` — still open for a later
    settlement to draw the rest. Derived balances: clearing
    ``300.000 - 98.000 - 2.000 = 200.000``; bank ``98.000``.
    """
    payment_id = uuid4()
    pending = await post_payment_recorded(
        db_session, _payment_payload(test_clinic.id, payment_id=payment_id, amount="300.000")
    )
    bank = await _bank_account(db_session, test_clinic, "Settlement Bank")
    user = await _make_user(db_session)
    await db_session.commit()

    settlement = await SettlementService.confirm_settlement(
        db_session,
        test_clinic.id,
        idempotency_key=f"settle-{uuid4()}",
        card_clearing_account_id=pending.account_id,
        bank_account_id=bank.id,
        selections=[(pending.id, Decimal("100.000"))],
        fee_amount=Decimal("2.000"),
        confirmed_by=user.id,
    )
    await db_session.commit()

    assert settlement.gross_amount == Decimal("100.000")
    assert settlement.net_amount == Decimal("98.000")
    assert pending.amount - await _consumed(db_session, pending.id) == Decimal("200.000")

    balances = await TreasuryService.balances(db_session, test_clinic.id)
    assert balances[pending.account_id] == Decimal("200.000")
    assert balances[bank.id] == Decimal("98.000")


# --------------------------------------------------------------------------
# Three legs, three distinct, individually verifiable keys
# --------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_three_legs_have_three_distinct_keys_all_individually_verifiable(
    db_session: AsyncSession, test_clinic: Clinic
):
    """Reads back each leg by its own derived key and checks its own
    account/amount/kind — not merely that three rows exist."""
    payment_id = uuid4()
    pending = await post_payment_recorded(
        db_session, _payment_payload(test_clinic.id, payment_id=payment_id, amount="200.000")
    )
    bank = await _bank_account(db_session, test_clinic, "Settlement Bank")
    user = await _make_user(db_session)
    await db_session.commit()

    key = f"settle-{uuid4()}"
    settlement = await SettlementService.confirm_settlement(
        db_session,
        test_clinic.id,
        idempotency_key=key,
        card_clearing_account_id=pending.account_id,
        bank_account_id=bank.id,
        selections=[(pending.id, Decimal("200.000"))],
        fee_amount=Decimal("8.000"),
        confirmed_by=user.id,
    )
    await db_session.commit()

    clearing_net = await _entry_by_key(db_session, f"{key}:clearing_net")
    clearing_fee = await _entry_by_key(db_session, f"{key}:clearing_fee")
    bank_net = await _entry_by_key(db_session, f"{key}:bank_net")

    assert {
        clearing_net.idempotency_key,
        clearing_fee.idempotency_key,
        bank_net.idempotency_key,
    } == {
        f"{key}:clearing_net",
        f"{key}:clearing_fee",
        f"{key}:bank_net",
    }

    assert clearing_net.kind == "settlement_out"
    assert clearing_net.amount == Decimal("192.000")
    assert clearing_net.account_id == pending.account_id
    assert clearing_net.source_type == "settlement"
    assert clearing_net.source_id == settlement.id
    assert clearing_net.status == "confirmed"

    assert clearing_fee.kind == "settlement_out"
    assert clearing_fee.amount == Decimal("8.000")
    assert clearing_fee.account_id == pending.account_id
    assert clearing_fee.source_id == settlement.id

    assert bank_net.kind == "settlement_in"
    assert bank_net.amount == Decimal("192.000")
    assert bank_net.account_id == bank.id
    assert bank_net.source_type == "settlement"
    assert bank_net.status == "confirmed"
    assert bank_net.source_id == settlement.id
    assert bank_net.origin_payment_id == payment_id
    assert clearing_net.group_id == clearing_fee.group_id == bank_net.group_id


# --------------------------------------------------------------------------
# Single-payment settlement → real tier-2 interop with post_payment_refunded
# --------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_single_payment_settlement_then_refund_draws_from_the_bank_net_leg_via_tier_two(
    db_session: AsyncSession, test_clinic: Clinic
):
    """The concrete proof that ``bank_net``'s ``source_type``/``status``/
    ``origin_payment_id`` are wired correctly for the one consumer that
    actually needs them.

    Worked example: a $200.000 card payment → 200.000 pending clearing
    entry. A full settlement draws all 200.000, keeps a 5.000 fee,
    deposits 195.000 net — single payment, so ``bank_net.origin_payment_id
    == payment_id`` (not NULL). A full 200.000 refund must then find tier
    1 exhausted (``min(200, 200-200=0) = 0``), draw
    ``min(200.000, 195.000) = 195.000`` from the settled ``bank_net`` leg
    (tier 2), and the remaining ``5.000`` from the clinic's ordinary bank
    balance (tier 3 — the fee shortfall). If this fails, something about
    the leg's shape is wrong even though every settlement-only test above
    passes.
    """
    payment_id, refund_id = uuid4(), uuid4()
    pending = await post_payment_recorded(
        db_session, _payment_payload(test_clinic.id, payment_id=payment_id, amount="200.000")
    )
    settlement_bank = await _bank_account(db_session, test_clinic, "Settlement Bank")
    main_bank = await _bank_account(db_session, test_clinic, "Main Bank", is_default=True)
    user = await _make_user(db_session)
    await db_session.commit()

    settlement = await SettlementService.confirm_settlement(
        db_session,
        test_clinic.id,
        idempotency_key=f"settle-{uuid4()}",
        card_clearing_account_id=pending.account_id,
        bank_account_id=settlement_bank.id,
        selections=[(pending.id, Decimal("200.000"))],
        fee_amount=Decimal("5.000"),
        confirmed_by=user.id,
    )
    await db_session.commit()
    bank_net = await _entry_by_key(db_session, f"{settlement.idempotency_key}:bank_net")
    assert bank_net.origin_payment_id == payment_id, "premise: single-payment settlement"

    legs = await post_payment_refunded(
        db_session,
        _refund_payload(
            test_clinic.id, payment_id=payment_id, refund_id=refund_id, amount="200.000"
        ),
    )
    await db_session.commit()

    keyed = {leg.idempotency_key: leg for leg in legs}
    assert set(keyed) == {
        f"refund:{refund_id}:bank:{bank_net.id}",
        f"refund:{refund_id}:bank:general",
    }
    tier2_leg = keyed[f"refund:{refund_id}:bank:{bank_net.id}"]
    assert tier2_leg.amount == Decimal("195.000")
    assert tier2_leg.account_id == settlement_bank.id
    tier3_leg = keyed[f"refund:{refund_id}:bank:general"]
    assert tier3_leg.amount == Decimal("5.000")
    assert tier3_leg.account_id == main_bank.id

    assert sum(leg.amount for leg in legs) == Decimal("200.000")
    assert await _consumed(db_session, bank_net.id) == Decimal("195.000")
    # Tier 1 contributed nothing new — the pending entry was already
    # fully drawn by the settlement (200.000, unchanged by the refund).
    assert await _consumed(db_session, pending.id) == Decimal("200.000")


# --------------------------------------------------------------------------
# Batch settlement (two different payments) → origin_payment_id is NULL
# --------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_batch_settlement_across_two_payments_leaves_origin_payment_id_null_and_refund_funding_stays_safe(  # noqa: E501
    db_session: AsyncSession, test_clinic: Clinic
):
    """Worked example: two separate $100.000 card payments (A, B) each
    post their own pending clearing entry. One batch settlement draws
    60.000 from A's and 40.000 from B's (a single payout spanning both),
    fee 0, net 100.000 to the bank. Since the selections span two
    different payments' ``origin_payment_id``, the ``bank_net`` leg's own
    ``origin_payment_id`` is NULL — the batch case this task must leave
    correct and safe, not resolve with a new mechanism (that lookup is
    explicitly deferred to whatever later task actually needs it).

    Calling ``post_payment_refunded`` for payment A afterwards proves the
    NULL case is safe: tier 2's ``origin_payment_id`` shortcut finds
    nothing (NULL never equals A's id, so the NULL ``bank_net`` leg isn't
    even a *candidate* — not "exhausted", simply invisible to that
    query). But tier 1 finds A's own original pending entry regardless,
    and computes its remaining availability via a genuine, direct
    ``fund_consumptions`` sum (``posting._consumed_by_source``) against
    that entry — the batch settlement's own 60.000 consumption row is
    right there, scoped to ``source_entry_id`` only, never
    ``origin_payment_id``. So a full 100.000 refund of A draws
    ``min(100.000, 100.000 - 60.000) = 40.000`` from tier 1 directly
    (the real, no-shortcut lookup), then the remaining 60.000 from tier 3
    — never touching the NULL ``bank_net`` leg at all, and never
    over/under-funding.
    """
    payment_a, payment_b, refund_id = uuid4(), uuid4(), uuid4()
    pending_a = await post_payment_recorded(
        db_session, _payment_payload(test_clinic.id, payment_id=payment_a, amount="100.000")
    )
    pending_b = await post_payment_recorded(
        db_session, _payment_payload(test_clinic.id, payment_id=payment_b, amount="100.000")
    )
    assert pending_a.account_id == pending_b.account_id, "premise: one shared clearing account"
    bank = await _bank_account(db_session, test_clinic, "Settlement Bank")
    main_bank = await _bank_account(db_session, test_clinic, "Main Bank", is_default=True)
    user = await _make_user(db_session)
    await db_session.commit()

    settlement = await SettlementService.confirm_settlement(
        db_session,
        test_clinic.id,
        idempotency_key=f"settle-{uuid4()}",
        card_clearing_account_id=pending_a.account_id,
        bank_account_id=bank.id,
        selections=[(pending_a.id, Decimal("60.000")), (pending_b.id, Decimal("40.000"))],
        fee_amount=Decimal("0"),
        confirmed_by=user.id,
    )
    await db_session.commit()

    assert settlement.gross_amount == Decimal("100.000")
    bank_net = await _entry_by_key(db_session, f"{settlement.idempotency_key}:bank_net")
    assert bank_net.origin_payment_id is None, "spans two payments — must be NULL, not either one"

    legs = await post_payment_refunded(
        db_session,
        _refund_payload(
            test_clinic.id, payment_id=payment_a, refund_id=refund_id, amount="100.000"
        ),
    )
    await db_session.commit()

    keyed = {leg.idempotency_key: leg for leg in legs}
    assert set(keyed) == {
        f"refund:{refund_id}:clearing",
        f"refund:{refund_id}:bank:general",
    }
    assert keyed[f"refund:{refund_id}:clearing"].amount == Decimal("40.000")
    assert keyed[f"refund:{refund_id}:clearing"].account_id == pending_a.account_id
    assert keyed[f"refund:{refund_id}:bank:general"].amount == Decimal("60.000")
    assert keyed[f"refund:{refund_id}:bank:general"].account_id == main_bank.id
    assert sum(leg.amount for leg in legs) == Decimal("100.000")

    # A's own pending entry ends fully drawn: 60.000 (settlement) +
    # 40.000 (refund) = 100.000 — never more, never less.
    assert await _consumed(db_session, pending_a.id) == Decimal("100.000")
    # The NULL bank_net leg was never touched by this refund at all.
    assert await _consumed(db_session, bank_net.id) == Decimal("0")


# --------------------------------------------------------------------------
# Idempotency
# --------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_retrying_the_same_idempotency_key_returns_the_existing_settlement(
    db_session: AsyncSession, test_clinic: Clinic
):
    payment_id = uuid4()
    pending = await post_payment_recorded(
        db_session, _payment_payload(test_clinic.id, payment_id=payment_id, amount="100.000")
    )
    bank = await _bank_account(db_session, test_clinic, "Settlement Bank")
    user = await _make_user(db_session)
    await db_session.commit()

    key = f"settle-{uuid4()}"
    kwargs = dict(
        clinic_id=test_clinic.id,
        idempotency_key=key,
        card_clearing_account_id=pending.account_id,
        bank_account_id=bank.id,
        selections=[(pending.id, Decimal("100.000"))],
        fee_amount=Decimal("1.000"),
        confirmed_by=user.id,
    )

    first = await SettlementService.confirm_settlement(db_session, **kwargs)
    await db_session.commit()
    second = await SettlementService.confirm_settlement(db_session, **kwargs)
    await db_session.commit()

    assert first.id == second.id
    settlements = (
        await db_session.execute(select(func.count()).select_from(CardSettlement))
    ).scalar_one()
    assert settlements == 1
    legs = (
        await db_session.execute(
            select(func.count())
            .select_from(TreasuryEntry)
            .where(TreasuryEntry.source_type == "settlement", TreasuryEntry.source_id == first.id)
        )
    ).scalar_one()
    assert legs == 3
    consumptions = (
        await db_session.execute(
            select(func.count())
            .select_from(FundConsumption)
            .where(
                FundConsumption.consumer_type == "settlement",
                FundConsumption.consumer_id == first.id,
            )
        )
    ).scalar_one()
    assert consumptions == 1
    # Never double-drawn: still exactly 100.000 consumed, not 200.000.
    assert await _consumed(db_session, pending.id) == Decimal("100.000")


@pytest.mark.asyncio
async def test_same_key_different_selection_raises_conflict(
    db_session: AsyncSession, test_clinic: Clinic
):
    payment_id = uuid4()
    pending = await post_payment_recorded(
        db_session, _payment_payload(test_clinic.id, payment_id=payment_id, amount="200.000")
    )
    bank = await _bank_account(db_session, test_clinic, "Settlement Bank")
    user = await _make_user(db_session)
    await db_session.commit()

    key = f"settle-{uuid4()}"
    await SettlementService.confirm_settlement(
        db_session,
        test_clinic.id,
        idempotency_key=key,
        card_clearing_account_id=pending.account_id,
        bank_account_id=bank.id,
        selections=[(pending.id, Decimal("50.000"))],
        fee_amount=Decimal("1.000"),
        confirmed_by=user.id,
    )
    await db_session.commit()

    with pytest.raises(TreasuryIdempotencyConflictError):
        await SettlementService.confirm_settlement(
            db_session,
            test_clinic.id,
            idempotency_key=key,
            card_clearing_account_id=pending.account_id,
            bank_account_id=bank.id,
            selections=[(pending.id, Decimal("75.000"))],
            fee_amount=Decimal("1.000"),
            confirmed_by=user.id,
        )


# --------------------------------------------------------------------------
# Event publish — payload-only, no expenses import
# --------------------------------------------------------------------------


def _record_published(monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, dict]]:
    calls: list[tuple[str, dict]] = []
    original_publish = event_bus.publish

    async def recording_publish(event_type, data, **kwargs):
        calls.append((event_type, data))
        return await original_publish(event_type, data, **kwargs)

    monkeypatch.setattr(event_bus, "publish", recording_publish)
    return calls


@pytest.mark.asyncio
async def test_confirm_settlement_publishes_treasury_fee_recorded_with_a_payload_only_design(
    db_session: AsyncSession, test_clinic: Clinic, monkeypatch: pytest.MonkeyPatch
):
    calls = _record_published(monkeypatch)
    payment_id = uuid4()
    pending = await post_payment_recorded(
        db_session, _payment_payload(test_clinic.id, payment_id=payment_id, amount="100.000")
    )
    bank = await _bank_account(db_session, test_clinic, "Settlement Bank")
    user = await _make_user(db_session)
    await db_session.commit()

    settlement = await SettlementService.confirm_settlement(
        db_session,
        test_clinic.id,
        idempotency_key=f"settle-{uuid4()}",
        card_clearing_account_id=pending.account_id,
        bank_account_id=bank.id,
        selections=[(pending.id, Decimal("100.000"))],
        fee_amount=Decimal("4.000"),
        confirmed_by=user.id,
    )
    await db_session.commit()

    fee_events = [(t, d) for t, d in calls if t == EventType.TREASURY_FEE_RECORDED]
    assert len(fee_events) == 1
    _, payload = fee_events[0]
    assert payload == {
        "clinic_id": str(test_clinic.id),
        "settlement_id": str(settlement.id),
        "fee_amount": "4.000",
        "currency": "USD",
        "settled_at": settlement.settled_at.isoformat(),
    }


# --------------------------------------------------------------------------
# Validation failures
# --------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_selection_naming_a_nonexistent_entry_raises_value_error(
    db_session: AsyncSession, test_clinic: Clinic
):
    clearing = await _clearing_account(db_session, test_clinic)
    bank = await _bank_account(db_session, test_clinic, "Settlement Bank")
    user = await _make_user(db_session)
    await db_session.commit()

    with pytest.raises(ValueError):
        await SettlementService.confirm_settlement(
            db_session,
            test_clinic.id,
            idempotency_key=f"settle-{uuid4()}",
            card_clearing_account_id=clearing.id,
            bank_account_id=bank.id,
            selections=[(uuid4(), Decimal("10.000"))],
            fee_amount=Decimal("0"),
            confirmed_by=user.id,
        )


@pytest.mark.asyncio
async def test_selection_naming_an_entry_from_another_clinic_raises_value_error(
    db_session: AsyncSession, test_clinic: Clinic
):
    other_clinic = Clinic(name="Other Clinic", tax_id="B88888888", timezone="UTC", settings={})
    db_session.add(other_clinic)
    await db_session.flush()
    foreign_pending = await post_payment_recorded(
        db_session, _payment_payload(other_clinic.id, payment_id=uuid4(), amount="50.000")
    )
    clearing = await _clearing_account(db_session, test_clinic)
    bank = await _bank_account(db_session, test_clinic, "Settlement Bank")
    user = await _make_user(db_session)
    await db_session.commit()

    with pytest.raises(ValueError):
        await SettlementService.confirm_settlement(
            db_session,
            test_clinic.id,
            idempotency_key=f"settle-{uuid4()}",
            card_clearing_account_id=clearing.id,
            bank_account_id=bank.id,
            selections=[(foreign_pending.id, Decimal("10.000"))],
            fee_amount=Decimal("0"),
            confirmed_by=user.id,
        )


@pytest.mark.asyncio
async def test_selection_naming_a_non_consumable_entry_raises_value_error(
    db_session: AsyncSession, test_clinic: Clinic
):
    """A confirmed cash payment entry is not a consumable fund —
    ``_is_consumable_fund`` returns ``False`` for it, same rule the real
    DB trigger enforces (``fn_check_fund_consumption_bounds()``)."""
    cash_payment = await post_payment_recorded(
        db_session,
        _payment_payload(test_clinic.id, payment_id=uuid4(), amount="50.000", method="cash"),
    )
    assert cash_payment.status == "confirmed", "premise: cash posts confirmed, not pending"
    clearing = await _clearing_account(db_session, test_clinic)
    bank = await _bank_account(db_session, test_clinic, "Settlement Bank")
    user = await _make_user(db_session)
    await db_session.commit()

    with pytest.raises(ValueError, match="not a consumable fund"):
        await SettlementService.confirm_settlement(
            db_session,
            test_clinic.id,
            idempotency_key=f"settle-{uuid4()}",
            card_clearing_account_id=clearing.id,
            bank_account_id=bank.id,
            selections=[(cash_payment.id, Decimal("10.000"))],
            fee_amount=Decimal("0"),
            confirmed_by=user.id,
        )


@pytest.mark.asyncio
async def test_selection_amount_exceeding_remaining_availability_raises_value_error(
    db_session: AsyncSession, test_clinic: Clinic
):
    pending = await post_payment_recorded(
        db_session, _payment_payload(test_clinic.id, payment_id=uuid4(), amount="50.000")
    )
    bank = await _bank_account(db_session, test_clinic, "Settlement Bank")
    user = await _make_user(db_session)
    await db_session.commit()

    with pytest.raises(ValueError, match="exceeds remaining availability"):
        await SettlementService.confirm_settlement(
            db_session,
            test_clinic.id,
            idempotency_key=f"settle-{uuid4()}",
            card_clearing_account_id=pending.account_id,
            bank_account_id=bank.id,
            selections=[(pending.id, Decimal("60.000"))],
            fee_amount=Decimal("0"),
            confirmed_by=user.id,
        )


@pytest.mark.asyncio
async def test_fee_amount_producing_a_negative_net_raises_value_error(
    db_session: AsyncSession, test_clinic: Clinic
):
    pending = await post_payment_recorded(
        db_session, _payment_payload(test_clinic.id, payment_id=uuid4(), amount="50.000")
    )
    bank = await _bank_account(db_session, test_clinic, "Settlement Bank")
    user = await _make_user(db_session)
    await db_session.commit()

    with pytest.raises(ValueError, match="negative"):
        await SettlementService.confirm_settlement(
            db_session,
            test_clinic.id,
            idempotency_key=f"settle-{uuid4()}",
            card_clearing_account_id=pending.account_id,
            bank_account_id=bank.id,
            selections=[(pending.id, Decimal("50.000"))],
            fee_amount=Decimal("60.000"),
            confirmed_by=user.id,
        )


@pytest.mark.asyncio
async def test_negative_fee_amount_raises_value_error(
    db_session: AsyncSession, test_clinic: Clinic
):
    pending = await post_payment_recorded(
        db_session, _payment_payload(test_clinic.id, payment_id=uuid4(), amount="50.000")
    )
    bank = await _bank_account(db_session, test_clinic, "Settlement Bank")
    user = await _make_user(db_session)
    await db_session.commit()

    with pytest.raises(ValueError, match="must not be negative"):
        await SettlementService.confirm_settlement(
            db_session,
            test_clinic.id,
            idempotency_key=f"settle-{uuid4()}",
            card_clearing_account_id=pending.account_id,
            bank_account_id=bank.id,
            selections=[(pending.id, Decimal("50.000"))],
            fee_amount=Decimal("-1.000"),
            confirmed_by=user.id,
        )


@pytest.mark.asyncio
async def test_selection_naming_an_entry_from_a_different_clearing_account_raises_value_error(
    db_session: AsyncSession, test_clinic: Clinic
):
    """Review-confirmed repro (Bug 1, Critical): two ``card_clearing``
    accounts A and C in the same clinic. A $100.000 card payment posts its
    pending entry into A. Calling ``confirm_settlement`` with
    ``card_clearing_account_id=C.id`` but a selection naming the entry that
    actually lives in A must be rejected outright — not silently accepted.

    Before the fix this succeeded with no error: account C (which never
    received any money) went to -50.000 while account A (which actually
    holds the 100.000) stayed at 100.000 even though ``fund_consumptions``
    recorded 50.000 of it as drawn down — an unbacked negative balance on
    one account and a silently-understated-but-unreflected availability on
    the other, breaking the ledger's conservation invariant with zero
    error raised anywhere.
    """
    payment_id = uuid4()
    pending_in_a = await post_payment_recorded(
        db_session, _payment_payload(test_clinic.id, payment_id=payment_id, amount="100.000")
    )
    account_a_id = pending_in_a.account_id
    account_c = await _clearing_account(db_session, test_clinic, "Clearing C")
    bank = await _bank_account(db_session, test_clinic, "Settlement Bank")
    user = await _make_user(db_session)
    await db_session.commit()

    assert account_c.id != account_a_id, "premise: two distinct card_clearing accounts"

    with pytest.raises(ValueError, match="does not belong|not.*account|account.*not"):
        await SettlementService.confirm_settlement(
            db_session,
            test_clinic.id,
            idempotency_key=f"settle-{uuid4()}",
            card_clearing_account_id=account_c.id,
            bank_account_id=bank.id,
            selections=[(pending_in_a.id, Decimal("50.000"))],
            fee_amount=Decimal("0"),
            confirmed_by=user.id,
        )

    # Nothing must have been created as a side effect of the rejected
    # attempt — the whole thing is cleanly rejected, never partially
    # applied.
    settlement_count = (
        await db_session.execute(select(func.count()).select_from(CardSettlement))
    ).scalar_one()
    assert settlement_count == 0
    entry_count = (
        await db_session.execute(
            select(func.count())
            .select_from(TreasuryEntry)
            .where(TreasuryEntry.source_type == "settlement")
        )
    ).scalar_one()
    assert entry_count == 0
    consumption_count = (
        await db_session.execute(select(func.count()).select_from(FundConsumption))
    ).scalar_one()
    assert consumption_count == 0

    # Both accounts' balances are untouched — no unbacked negative, no
    # silent draw-down.
    balances = await TreasuryService.balances(db_session, test_clinic.id)
    assert balances[account_a_id] == Decimal("100.000")
    assert balances[account_c.id] == Decimal("0")


@pytest.mark.asyncio
async def test_card_clearing_account_id_of_wrong_kind_raises_value_error(
    db_session: AsyncSession, test_clinic: Clinic
):
    """Secondary finding: ``card_clearing_account_id`` must actually have
    ``kind='card_clearing'`` — passing a ``bank`` account there (even one
    that happens to share the right currency) must be rejected."""
    pending = await post_payment_recorded(
        db_session, _payment_payload(test_clinic.id, payment_id=uuid4(), amount="50.000")
    )
    wrong_kind_account = await _bank_account(db_session, test_clinic, "Not Clearing")
    bank = await _bank_account(db_session, test_clinic, "Settlement Bank")
    user = await _make_user(db_session)
    await db_session.commit()

    with pytest.raises(ValueError, match="kind"):
        await SettlementService.confirm_settlement(
            db_session,
            test_clinic.id,
            idempotency_key=f"settle-{uuid4()}",
            card_clearing_account_id=wrong_kind_account.id,
            bank_account_id=bank.id,
            selections=[(pending.id, Decimal("50.000"))],
            fee_amount=Decimal("0"),
            confirmed_by=user.id,
        )


@pytest.mark.asyncio
async def test_bank_account_id_of_wrong_kind_raises_value_error(
    db_session: AsyncSession, test_clinic: Clinic
):
    """Secondary finding, the symmetric case: ``bank_account_id`` must
    have ``kind='bank'`` — a ``card_clearing`` account there must be
    rejected too."""
    pending = await post_payment_recorded(
        db_session, _payment_payload(test_clinic.id, payment_id=uuid4(), amount="50.000")
    )
    other_clearing = await _clearing_account(db_session, test_clinic, "Other Clearing")
    user = await _make_user(db_session)
    await db_session.commit()

    with pytest.raises(ValueError, match="kind"):
        await SettlementService.confirm_settlement(
            db_session,
            test_clinic.id,
            idempotency_key=f"settle-{uuid4()}",
            card_clearing_account_id=pending.account_id,
            bank_account_id=other_clearing.id,
            selections=[(pending.id, Decimal("50.000"))],
            fee_amount=Decimal("0"),
            confirmed_by=user.id,
        )


@pytest.mark.asyncio
async def test_mismatched_account_currencies_raise_value_error(
    db_session: AsyncSession, test_clinic: Clinic
):
    pending = await post_payment_recorded(
        db_session, _payment_payload(test_clinic.id, payment_id=uuid4(), amount="50.000")
    )
    kwd_bank = await _bank_account(db_session, test_clinic, "KWD Bank", currency="KWD")
    user = await _make_user(db_session)
    await db_session.commit()

    with pytest.raises(ValueError, match="currency"):
        await SettlementService.confirm_settlement(
            db_session,
            test_clinic.id,
            idempotency_key=f"settle-{uuid4()}",
            card_clearing_account_id=pending.account_id,
            bank_account_id=kwd_bank.id,
            selections=[(pending.id, Decimal("50.000"))],
            fee_amount=Decimal("0"),
            confirmed_by=user.id,
        )


# --------------------------------------------------------------------------
# Duplicate source_entry_id within one selections list (Bug 2)
# --------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_duplicate_source_entry_id_in_selections_collapses_to_one_fund_consumption(
    db_session: AsyncSession, test_clinic: Clinic
):
    """Review-confirmed repro (Bug 2, Important): a ``selections`` list
    naming the same valid ``source_entry_id`` twice, with two different
    sub-amounts each individually within remaining availability, must
    settle cleanly — collapsing into exactly ONE ``FundConsumption`` row
    for that entry, carrying the summed total, not two rows that collide
    on ``uq_fund_consumptions_source_consumer``.

    Worked example: a $300.000 card payment posts one 300.000 pending
    entry. ``selections=[(entry, 40.000), (entry, 60.000)]`` — individually
    40 and 60 are each well within the 300.000 remaining availability, so
    the per-selection validation loop (which accumulates into ``allocated``
    keyed by entry id) correctly passes both. The settlement's
    ``gross_amount`` must be the combined 100.000, ``net_amount`` 95.000
    (after a 5.000 fee), and exactly one ``FundConsumption`` row of 100.000
    against the entry — not two rows of 40.000/60.000 that would violate
    the unique constraint and (pre-fix) crash the whole call with an
    unhandled ``NoResultFound`` instead of a clean ``ValueError``.
    """
    payment_id = uuid4()
    pending = await post_payment_recorded(
        db_session, _payment_payload(test_clinic.id, payment_id=payment_id, amount="300.000")
    )
    bank = await _bank_account(db_session, test_clinic, "Settlement Bank")
    user = await _make_user(db_session)
    await db_session.commit()

    settlement = await SettlementService.confirm_settlement(
        db_session,
        test_clinic.id,
        idempotency_key=f"settle-{uuid4()}",
        card_clearing_account_id=pending.account_id,
        bank_account_id=bank.id,
        selections=[(pending.id, Decimal("40.000")), (pending.id, Decimal("60.000"))],
        fee_amount=Decimal("5.000"),
        confirmed_by=user.id,
    )
    await db_session.commit()

    assert settlement.gross_amount == Decimal("100.000")
    assert settlement.fee_amount == Decimal("5.000")
    assert settlement.net_amount == Decimal("95.000")

    consumptions = (
        (
            await db_session.execute(
                select(FundConsumption).where(
                    FundConsumption.source_entry_id == pending.id,
                    FundConsumption.consumer_type == "settlement",
                    FundConsumption.consumer_id == settlement.id,
                )
            )
        )
        .scalars()
        .all()
    )
    assert len(consumptions) == 1, (
        f"expected exactly one collapsed FundConsumption row for the repeated entry, "
        f"got {len(consumptions)}: {consumptions}"
    )
    assert consumptions[0].amount == Decimal("100.000")

    # Remaining availability on the pending entry reflects the combined
    # draw, not a double-count and not a partial one.
    assert pending.amount - await _consumed(db_session, pending.id) == Decimal("200.000")

    legs = (
        (
            await db_session.execute(
                select(TreasuryEntry).where(
                    TreasuryEntry.source_type == "settlement",
                    TreasuryEntry.source_id == settlement.id,
                )
            )
        )
        .scalars()
        .all()
    )
    assert len(legs) == 3
    assert sum(leg.amount for leg in legs if leg.kind == "settlement_out") == Decimal("100.000")
    bank_leg = next(leg for leg in legs if leg.kind == "settlement_in")
    assert bank_leg.amount == Decimal("95.000")


# --------------------------------------------------------------------------
# Concurrency — real, independent connections
# --------------------------------------------------------------------------

_HOLD_SECONDS = 1.0
_HEAD_START_SECONDS = 0.3


async def _confirm_on_its_own_connection(
    engine,
    *,
    clinic_id: UUID,
    idempotency_key: str,
    card_clearing_account_id: UUID,
    bank_account_id: UUID,
    selections: list[tuple[UUID, Decimal]],
    fee_amount: Decimal,
    confirmed_by: UUID,
    delay_before_start: float,
    hold_after_post: float,
    label: str,
    results: dict[str, dict],
) -> None:
    if delay_before_start:
        await asyncio.sleep(delay_before_start)
    maker = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    async with maker() as db:
        started_at = time.monotonic()
        try:
            settlement = await SettlementService.confirm_settlement(
                db,
                clinic_id,
                idempotency_key,
                card_clearing_account_id,
                bank_account_id,
                selections,
                fee_amount,
                confirmed_by,
            )
        except Exception as exc:  # noqa: BLE001 — recorded, asserted on below
            results[label] = {
                "outcome": "rejected",
                "error": repr(exc),
                "started_at": started_at,
                "resolved_at": time.monotonic(),
            }
            await db.rollback()
            return
        resolved_at = time.monotonic()
        if hold_after_post:
            await asyncio.sleep(hold_after_post)
        await db.commit()
        results[label] = {
            "outcome": "committed",
            "gross_amount": settlement.gross_amount,
            "started_at": started_at,
            "resolved_at": resolved_at,
        }


@pytest.mark.asyncio
async def test_concurrent_settlements_cannot_jointly_over_consume_the_same_pending_entry(
    db_session: AsyncSession, test_clinic: Clinic
):
    """Two genuinely concurrent settlements, each on its own connection
    and transaction, both drawing from the *same* 100.000 pending
    clearing entry.

    Worked example: a $100.000 card payment leaves one pending entry of
    100.000. Two independent settlements each try to draw 60.000 from it
    — jointly 120.000, more than the entry actually holds. The ``FOR
    UPDATE`` lock taken over the selected source entries forces whichever
    settlement goes second to re-read availability *after* the first
    commits: it then sees ``100.000 - 60.000 = 40.000`` remaining, which
    is less than the 60.000 it asked for, and correctly raises
    ``ValueError`` rather than committing a second, jointly-impossible
    draw. Total consumption against the pending entry ends at exactly
    60.000 — never 120.000.

    Without the lock, both would read ``SUM(fund_consumptions) = 0`` from
    their own snapshot, both compute ``remaining = 100.000``, and both
    would commit — 120.000 consumed against a 100.000 entry. The timing
    assertion is the third, independent piece of evidence: the second
    settlement must have genuinely *blocked* for roughly the first one's
    hold time, not merely resolved after it by luck.
    """
    payment_id = uuid4()
    pending = await post_payment_recorded(
        db_session, _payment_payload(test_clinic.id, payment_id=payment_id, amount="100.000")
    )
    bank_a = await _bank_account(db_session, test_clinic, "Bank A")
    bank_b = await _bank_account(db_session, test_clinic, "Bank B")
    user = await _make_user(db_session)
    pending_id, clearing_account_id = pending.id, pending.account_id
    bank_a_id, bank_b_id, user_id = bank_a.id, bank_b.id, user.id
    # Visible to the two independent connections below.
    await db_session.commit()

    engine_a = create_async_engine(TEST_DATABASE_URL, poolclass=NullPool)
    engine_b = create_async_engine(TEST_DATABASE_URL, poolclass=NullPool)
    results: dict[str, dict] = {}
    try:
        await asyncio.gather(
            _confirm_on_its_own_connection(
                engine_a,
                clinic_id=test_clinic.id,
                idempotency_key=f"settle-a-{uuid4()}",
                card_clearing_account_id=clearing_account_id,
                bank_account_id=bank_a_id,
                selections=[(pending_id, Decimal("60.000"))],
                fee_amount=Decimal("0"),
                confirmed_by=user_id,
                delay_before_start=0.0,
                hold_after_post=_HOLD_SECONDS,
                label="a",
                results=results,
            ),
            _confirm_on_its_own_connection(
                engine_b,
                clinic_id=test_clinic.id,
                idempotency_key=f"settle-b-{uuid4()}",
                card_clearing_account_id=clearing_account_id,
                bank_account_id=bank_b_id,
                selections=[(pending_id, Decimal("60.000"))],
                fee_amount=Decimal("0"),
                confirmed_by=user_id,
                delay_before_start=_HEAD_START_SECONDS,
                hold_after_post=0.0,
                label="b",
                results=results,
            ),
        )
    finally:
        await engine_a.dispose()
        await engine_b.dispose()

    assert set(results) == {"a", "b"}
    outcomes = {label: r["outcome"] for label, r in results.items()}
    assert sorted(outcomes.values()) == ["committed", "rejected"], (
        f"exactly one of the two jointly-impossible 60.000 draws must succeed, the other "
        f"must be rejected: {results}"
    )
    winner = next(label for label, o in outcomes.items() if o == "committed")
    loser = next(label for label, o in outcomes.items() if o == "rejected")

    assert results[winner]["gross_amount"] == Decimal("60.000")
    assert "exceeds remaining availability" in results[loser]["error"]

    # The invariant: never more than the pending entry's own 100.000,
    # read on a fresh transaction after both connections committed.
    assert await _consumed(db_session, pending_id) == Decimal("60.000"), (
        "the two concurrent settlements jointly consumed more than the 100.000 the "
        "pending entry actually held"
    )

    # The loser must have genuinely blocked on the winner's row lock.
    blocked_for = results[loser]["resolved_at"] - results[loser]["started_at"]
    assert blocked_for >= _HOLD_SECONDS - _HEAD_START_SECONDS - 0.15, (
        f"the losing settlement resolved {blocked_for:.3f}s after it started — expected "
        f"it to block for ~{_HOLD_SECONDS - _HEAD_START_SECONDS:.1f}s on the winner's "
        "FOR UPDATE row lock. Resolving immediately means the two were never actually "
        "serialized and only happened not to collide"
    )
