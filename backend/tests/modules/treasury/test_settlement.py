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
from datetime import UTC, date, datetime
from decimal import Decimal
from uuid import UUID, uuid4

import pytest
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from app.core.auth.models import Clinic, User
from app.core.events import EventType, event_bus
from app.modules.patients.models import Patient
from app.modules.payments.models import Payment, Refund
from app.modules.treasury.models import (
    CardSettlement,
    FundConsumption,
    TreasuryAccount,
    TreasuryEntry,
)
from app.modules.treasury.posting import post_payment_recorded, post_payment_refunded
from app.modules.treasury.service import TreasuryIdempotencyConflictError, TreasuryService
from app.modules.treasury.settlement import (
    SettlementFullyConsumedError,
    SettlementService,
)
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


# --------------------------------------------------------------------------
# SettlementService.reverse_settlement (F6, Task 18) — highest-risk task in
# the financial architecture program's F6 phase. Every test below is one of
# the 11 worked examples named explicitly in that task's own brief; several
# exist specifically to catch the sign-error regression a second design
# review caught in an earlier revision (a NEGATIVE FundConsumption marking
# a reversed leg "fully spoken for" — which would let repeated reversal
# requests increase apparent availability without bound instead of being
# correctly rejected).
# --------------------------------------------------------------------------


async def _confirmed_settlement(
    db: AsyncSession,
    clinic: Clinic,
    user: User,
    *,
    gross: str,
    fee: str,
    bank_name: str = "Settlement Bank",
) -> tuple[CardSettlement, TreasuryEntry, TreasuryEntry, UUID]:
    """Post one card payment of ``gross`` and settle it in full, keeping
    ``fee``. Returns ``(settlement, pending_clearing_entry, bank_net_leg,
    payment_id)`` — the fixture every reversal test below builds on;
    ``payment_id`` is returned so a test can fund a refund against this
    same payment's lineage (tier 2 of ``post_payment_refunded``'s
    cascade) rather than an unrelated one."""
    payment_id = uuid4()
    pending = await post_payment_recorded(
        db, _payment_payload(clinic.id, payment_id=payment_id, amount=gross)
    )
    bank = await _bank_account(db, clinic, bank_name)
    await db.commit()

    settlement = await SettlementService.confirm_settlement(
        db,
        clinic.id,
        idempotency_key=f"settle-{uuid4()}",
        card_clearing_account_id=pending.account_id,
        bank_account_id=bank.id,
        selections=[(pending.id, Decimal(gross))],
        fee_amount=Decimal(fee),
        confirmed_by=user.id,
    )
    await db.commit()
    bank_net = await _entry_by_key(db, f"{settlement.idempotency_key}:bank_net")
    return settlement, pending, bank_net, payment_id


@pytest.mark.asyncio
async def test_correction_with_fee_not_incurred_reverses_everything(
    db_session: AsyncSession, test_clinic: Clinic
):
    """A $200.000 settlement (gross), fee 5.000, net 195.000. A
    ``correction`` reversal with ``fee_was_incurred=False`` means nothing
    real ever happened — the whole fee is undone too, so the new
    ``reversal_in`` clearing entry is the full original gross:
    ``195.000 (B_remaining) + 5.000 (fee_to_reverse) = 200.000``.
    """
    user = await _make_user(db_session)
    settlement, pending, bank_net, payment_id = await _confirmed_settlement(
        db_session, test_clinic, user, gross="200.000", fee="5.000"
    )

    result = await SettlementService.reverse_settlement(
        db_session,
        test_clinic.id,
        settlement.id,
        reversal_idempotency_key=f"rev-{uuid4()}",
        reversal_type="correction",
        reason="recorded against the wrong processor batch",
        reversed_by=user.id,
        fee_was_incurred=False,
    )
    await db_session.commit()

    assert result.reopened_amount == Decimal("195.000")
    assert result.fee_reversed == Decimal("5.000")
    assert result.partial is False
    assert result.blocking_refund_ids == []
    assert result.settlement.status == "reversed"
    assert result.settlement.reversed_amount == Decimal("195.000")
    assert result.settlement.fee_reversed_amount == Decimal("5.000")
    assert result.settlement.reversal_type == "correction"

    reversal_out = await _entry_by_key(
        db_session, f"{result.settlement.reversal_idempotency_key}:reversal_out"
    )
    assert reversal_out.amount == Decimal("195.000")
    assert reversal_out.account_id == settlement.bank_account_id
    assert reversal_out.status == "confirmed"
    assert reversal_out.kind == "reversal_out"

    reversal_in = await _entry_by_key(
        db_session, f"{result.settlement.reversal_idempotency_key}:reversal_in"
    )
    assert reversal_in.amount == Decimal("200.000")
    assert reversal_in.account_id == pending.account_id
    assert reversal_in.status == "pending"
    assert reversal_in.kind == "reversal_in"

    balances = await TreasuryService.balances(db_session, test_clinic.id)
    # Bank: +195.000 (settlement's bank_net) - 195.000 (reversal_out) = 0.
    assert balances[settlement.bank_account_id] == Decimal("0.000")


@pytest.mark.asyncio
async def test_correction_with_fee_incurred_reverses_only_the_net_not_the_fee(
    db_session: AsyncSession, test_clinic: Clinic, monkeypatch: pytest.MonkeyPatch
):
    """Same $200.000/5.000/195.000 settlement, but the fee *was* genuinely
    charged even though the settlement record itself was wrong. Correcting
    the record doesn't undo a real charge: only the 195.000 net is
    reopened, the 5.000 fee stays a sunk cost — ``fee_reversed_amount``
    stays 0 and no ``TREASURY_FEE_*`` event fires.
    """
    user = await _make_user(db_session)
    settlement, pending, bank_net, payment_id = await _confirmed_settlement(
        db_session, test_clinic, user, gross="200.000", fee="5.000"
    )
    calls = _record_published(monkeypatch)

    result = await SettlementService.reverse_settlement(
        db_session,
        test_clinic.id,
        settlement.id,
        reversal_idempotency_key=f"rev-{uuid4()}",
        reversal_type="correction",
        reason="recorded against the wrong processor batch, but the processor really did "
        "charge the fee",
        reversed_by=user.id,
        fee_was_incurred=True,
    )
    await db_session.commit()

    assert result.reopened_amount == Decimal("195.000")
    assert result.fee_reversed == Decimal("0")
    assert result.partial is False
    assert result.settlement.status == "reversed"
    assert result.settlement.fee_reversed_amount == Decimal("0")

    reversal_in = await _entry_by_key(
        db_session, f"{result.settlement.reversal_idempotency_key}:reversal_in"
    )
    assert reversal_in.amount == Decimal("195.000")

    fee_events = [
        (t, d)
        for t, d in calls
        if t in (EventType.TREASURY_FEE_REVERSED, EventType.TREASURY_FEE_ADJUSTED)
    ]
    assert fee_events == [], "a 0 fee_to_reverse must never publish a fee event"


@pytest.mark.asyncio
async def test_processor_reversal_default_retains_the_fee(
    db_session: AsyncSession, test_clinic: Clinic
):
    """Same settlement. A genuine ``processor_reversal`` with no explicit
    ``fee_waived_amount`` (default 0) treats the fee as sunk cost — the
    processor really kept it. Reopens exactly the 195.000 net; the fee is
    untouched.
    """
    user = await _make_user(db_session)
    settlement, pending, bank_net, payment_id = await _confirmed_settlement(
        db_session, test_clinic, user, gross="200.000", fee="5.000"
    )

    result = await SettlementService.reverse_settlement(
        db_session,
        test_clinic.id,
        settlement.id,
        reversal_idempotency_key=f"rev-{uuid4()}",
        reversal_type="processor_reversal",
        reason="processor clawed back the payout",
        reversed_by=user.id,
    )
    await db_session.commit()

    assert result.reopened_amount == Decimal("195.000")
    assert result.fee_reversed == Decimal("0")
    assert result.settlement.fee_reversed_amount == Decimal("0")

    reversal_in = await _entry_by_key(
        db_session, f"{result.settlement.reversal_idempotency_key}:reversal_in"
    )
    assert reversal_in.amount == Decimal("195.000")


@pytest.mark.asyncio
async def test_processor_reversal_with_full_fee_waiver(
    db_session: AsyncSession, test_clinic: Clinic
):
    """Same settlement. ``fee_waived_amount=5.000`` (the whole fee) makes
    this a full fee reversal: reopens 195.000 + 5.000 = 200.000.
    """
    user = await _make_user(db_session)
    settlement, pending, bank_net, payment_id = await _confirmed_settlement(
        db_session, test_clinic, user, gross="200.000", fee="5.000"
    )

    result = await SettlementService.reverse_settlement(
        db_session,
        test_clinic.id,
        settlement.id,
        reversal_idempotency_key=f"rev-{uuid4()}",
        reversal_type="processor_reversal",
        reason="processor clawed back the payout and waived its own fee",
        reversed_by=user.id,
        fee_waived_amount=Decimal("5.000"),
    )
    await db_session.commit()

    assert result.reopened_amount == Decimal("195.000")
    assert result.fee_reversed == Decimal("5.000")
    assert result.settlement.fee_reversed_amount == Decimal("5.000")

    reversal_in = await _entry_by_key(
        db_session, f"{result.settlement.reversal_idempotency_key}:reversal_in"
    )
    assert reversal_in.amount == Decimal("200.000")


@pytest.mark.asyncio
async def test_processor_reversal_with_partial_fee_waiver(
    db_session: AsyncSession, test_clinic: Clinic
):
    """Same settlement. ``fee_waived_amount=2.000`` (less than the full
    5.000 fee) reopens 195.000 + 2.000 = 197.000 — the remaining 3.000 of
    the fee stays a sunk cost.
    """
    user = await _make_user(db_session)
    settlement, pending, bank_net, payment_id = await _confirmed_settlement(
        db_session, test_clinic, user, gross="200.000", fee="5.000"
    )

    result = await SettlementService.reverse_settlement(
        db_session,
        test_clinic.id,
        settlement.id,
        reversal_idempotency_key=f"rev-{uuid4()}",
        reversal_type="processor_reversal",
        reason="processor clawed back the payout and waived part of its fee",
        reversed_by=user.id,
        fee_waived_amount=Decimal("2.000"),
    )
    await db_session.commit()

    assert result.reopened_amount == Decimal("195.000")
    assert result.fee_reversed == Decimal("2.000")
    assert result.settlement.fee_reversed_amount == Decimal("2.000")

    reversal_in = await _entry_by_key(
        db_session, f"{result.settlement.reversal_idempotency_key}:reversal_in"
    )
    assert reversal_in.amount == Decimal("197.000")


@pytest.mark.asyncio
async def test_partial_reversal_after_a_refund_reopens_only_the_remainder_and_names_the_blocking_refund(  # noqa: E501
    db_session: AsyncSession, test_clinic: Clinic
):
    """Same $200.000/5.000/195.000 settlement, but 50.000 was already
    refunded from its ``bank_net`` leg (tier 2 of the refund-funding
    cascade — tier 1 is exhausted by the full settlement). A reversal can
    only reopen what's left: ``B_remaining = 195.000 - 50.000 = 145.000``,
    plus whatever fee portion this call's own params apply (here, a full
    ``correction``/``fee_was_incurred=False`` reversal: +5.000). The
    settlement is ``partially_reversed``, and the result names the
    refund that blocked the full reopening.
    """
    user = await _make_user(db_session)
    settlement, pending, bank_net, payment_id = await _confirmed_settlement(
        db_session, test_clinic, user, gross="200.000", fee="5.000"
    )

    refund_id = uuid4()
    await post_payment_refunded(
        db_session,
        _refund_payload(
            test_clinic.id,
            payment_id=payment_id,
            refund_id=refund_id,
            amount="50.000",
        ),
    )
    await db_session.commit()

    result = await SettlementService.reverse_settlement(
        db_session,
        test_clinic.id,
        settlement.id,
        reversal_idempotency_key=f"rev-{uuid4()}",
        reversal_type="correction",
        reason="recorded against the wrong processor batch",
        reversed_by=user.id,
        fee_was_incurred=False,
    )
    await db_session.commit()

    assert result.reopened_amount == Decimal("145.000")
    assert result.fee_reversed == Decimal("5.000")
    assert result.partial is True
    assert result.settlement.status == "partially_reversed"
    assert result.blocking_refund_ids == [refund_id]

    reversal_in = await _entry_by_key(
        db_session, f"{result.settlement.reversal_idempotency_key}:reversal_in"
    )
    assert reversal_in.amount == Decimal("150.000")


@pytest.mark.asyncio
async def test_fully_consumed_settlement_reversal_is_rejected(
    db_session: AsyncSession, test_clinic: Clinic
):
    """A $100.000 settlement (no fee), fully refunded before any
    reversal is attempted: ``B_remaining = 100.000 - 100.000 = 0``. There
    is nothing left to reopen — rejected outright, naming the refund that
    consumed it. Nothing is written: the settlement, read fresh, is
    untouched and no reversal legs exist.
    """
    user = await _make_user(db_session)
    settlement, pending, bank_net, payment_id = await _confirmed_settlement(
        db_session, test_clinic, user, gross="100.000", fee="0.000"
    )

    refund_id = uuid4()
    await post_payment_refunded(
        db_session,
        _refund_payload(
            test_clinic.id, payment_id=payment_id, refund_id=refund_id, amount="100.000"
        ),
    )
    await db_session.commit()

    with pytest.raises(SettlementFullyConsumedError) as exc_info:
        await SettlementService.reverse_settlement(
            db_session,
            test_clinic.id,
            settlement.id,
            reversal_idempotency_key=f"rev-{uuid4()}",
            reversal_type="processor_reversal",
            reason="processor clawed back the payout",
            reversed_by=user.id,
        )

    assert exc_info.value.settlement_id == settlement.id
    assert exc_info.value.blocking_refund_ids == [refund_id]
    assert "fully consumed" in str(exc_info.value)

    # Capture the plain id first: expire_all() also expires settlement's
    # own id attribute, and an async session can't lazy-load it inline.
    settlement_id = settlement.id
    db_session.expire_all()
    fresh = await db_session.get(CardSettlement, settlement_id)
    assert fresh.status == "confirmed"
    assert fresh.reversed_amount == Decimal("0")
    assert fresh.reversal_idempotency_key is None
    reversal_legs = (
        await db_session.execute(
            select(func.count())
            .select_from(TreasuryEntry)
            .where(TreasuryEntry.source_type == "settlement_reversal")
        )
    ).scalar_one()
    assert reversal_legs == 0


@pytest.mark.asyncio
async def test_repeated_reversal_request_with_the_same_idempotency_key_returns_the_original_result_not_a_second_reversal(  # noqa: E501
    db_session: AsyncSession, test_clinic: Clinic, monkeypatch: pytest.MonkeyPatch
):
    """Same $200.000/5.000/195.000 settlement. Calling
    ``reverse_settlement`` twice with the *exact same*
    ``reversal_idempotency_key`` and the exact same content must return
    the original result both times — no second ``FundConsumption`` row,
    no second pair of legs, and the ``TREASURY_FEE_REVERSED`` event fires
    exactly once, not twice.
    """
    calls = _record_published(monkeypatch)
    user = await _make_user(db_session)
    settlement, pending, bank_net, payment_id = await _confirmed_settlement(
        db_session, test_clinic, user, gross="200.000", fee="5.000"
    )

    key = f"rev-{uuid4()}"
    kwargs = dict(
        clinic_id=test_clinic.id,
        settlement_id=settlement.id,
        reversal_idempotency_key=key,
        reversal_type="correction",
        reason="recorded against the wrong processor batch",
        reversed_by=user.id,
        fee_was_incurred=False,
    )

    first = await SettlementService.reverse_settlement(db_session, **kwargs)
    await db_session.commit()
    second = await SettlementService.reverse_settlement(db_session, **kwargs)
    await db_session.commit()

    assert first.reopened_amount == second.reopened_amount == Decimal("195.000")
    assert first.fee_reversed == second.fee_reversed == Decimal("5.000")
    assert first.settlement.id == second.settlement.id == settlement.id

    consumption_count = (
        await db_session.execute(
            select(func.count())
            .select_from(FundConsumption)
            .where(
                FundConsumption.source_entry_id == bank_net.id,
                FundConsumption.consumer_type == "settlement_reversal",
            )
        )
    ).scalar_one()
    assert consumption_count == 1, "a replay must never write a second consumption row"

    leg_count = (
        await db_session.execute(
            select(func.count())
            .select_from(TreasuryEntry)
            .where(TreasuryEntry.source_type == "settlement_reversal")
        )
    ).scalar_one()
    assert leg_count == 2, "a replay must never post a second pair of reversal legs"

    fee_reversed_events = [(t, d) for t, d in calls if t == EventType.TREASURY_FEE_REVERSED]
    assert len(fee_reversed_events) == 1, "a replay must never re-publish the fee event"


@pytest.mark.asyncio
async def test_a_second_independent_reversal_attempt_after_the_first_succeeded_computes_zero_remaining_and_is_rejected(  # noqa: E501
    db_session: AsyncSession, test_clinic: Clinic
):
    """The direct proof the consumption sign is correct — this is the
    exact scenario a second design review caught a sign error in: marking
    a reversed leg "fully spoken for" with a NEGATIVE ``FundConsumption``
    instead of a positive one, which would let an unbounded number of
    further "reversal" attempts against the same settlement each compute
    a nonzero (growing) ``B_remaining`` and wrongly succeed again.

    A $100.000 settlement (no fee) is reversed once, in full (no refund
    ever touched it — ``B_remaining`` on the first call is the whole
    100.000). A **second**, genuinely independent reversal attempt (a
    different ``reversal_idempotency_key`` — not a replay of the first)
    must compute ``B_remaining = 100.000 - 100.000 = 0`` and be rejected.

    This test asserts the *mechanism*, not just the outcome: it reads the
    first reversal's own ``FundConsumption`` row directly and confirms
    its ``amount`` is **positive** 100.000 — the exact fact that drives
    the second call's own recomputation to zero. If that sign had
    regressed to negative, the persisted amount would read -100.000 and
    the second call below would succeed (reopening *more* money, not
    correctly being rejected) — this assertion would catch that before
    the second call even runs.
    """
    user = await _make_user(db_session)
    settlement, pending, bank_net, payment_id = await _confirmed_settlement(
        db_session, test_clinic, user, gross="100.000", fee="0.000"
    )

    first = await SettlementService.reverse_settlement(
        db_session,
        test_clinic.id,
        settlement.id,
        reversal_idempotency_key=f"rev-a-{uuid4()}",
        reversal_type="correction",
        reason="recorded against the wrong processor batch",
        reversed_by=user.id,
        fee_was_incurred=True,
    )
    await db_session.commit()
    assert first.reopened_amount == Decimal("100.000")
    assert first.settlement.status == "reversed"

    # The mechanism: the first reversal's own consumption row must be
    # positive, not negative.
    consumption = (
        await db_session.execute(
            select(FundConsumption).where(
                FundConsumption.source_entry_id == bank_net.id,
                FundConsumption.consumer_type == "settlement_reversal",
            )
        )
    ).scalar_one()
    assert consumption.amount == Decimal("100.000"), (
        "the first reversal's own consumption must be recorded as +100.000 (positive, "
        "consuming availability) — a negative value here is exactly the sign regression "
        "this test exists to catch, and would let the second, independent reversal "
        "attempt below wrongly succeed instead of being rejected"
    )

    # The outcome: a second, independent attempt correctly computes zero
    # remaining and is rejected.
    with pytest.raises(SettlementFullyConsumedError) as exc_info:
        await SettlementService.reverse_settlement(
            db_session,
            test_clinic.id,
            settlement.id,
            reversal_idempotency_key=f"rev-b-{uuid4()}",
            reversal_type="correction",
            reason="a second, unrelated attempt",
            reversed_by=user.id,
            fee_was_incurred=True,
        )
    assert "fully consumed" in str(exc_info.value)
    # The blocker this time is the prior reversal's own consumption, not
    # a refund — blocking_refund_ids is correctly empty, but the
    # rejection itself is what matters here.
    assert exc_info.value.blocking_refund_ids == []


@pytest.mark.asyncio
async def test_reversal_never_changes_payment_amount_or_refund_totals(
    db_session: AsyncSession, test_clinic: Clinic
):
    """Review Focus #2: a settlement reversal must never touch
    ``payments.Payment``/``payments.Refund`` rows — confirmed here by a
    dedicated, live test that creates real rows and re-reads them fresh
    after a real reversal, not merely by the absence of an import.

    The payment/refund created here are deliberately **unrelated** to
    the settlement being reversed — this proves the general claim
    (``treasury`` touches no such table at all, ever), not merely "this
    one reversal happened not to touch this one unrelated payment."
    """
    user = await _make_user(db_session)
    patient = Patient(
        id=uuid4(), clinic_id=test_clinic.id, first_name="Untouched", last_name="Patient"
    )
    db_session.add(patient)
    await db_session.flush()
    payment = Payment(
        id=uuid4(),
        clinic_id=test_clinic.id,
        patient_id=patient.id,
        amount=Decimal("500.000"),
        currency="USD",
        base_currency_equivalent=Decimal("500.000"),
        method="cash",
        payment_date=date.today(),
        recorded_by=user.id,
    )
    db_session.add(payment)
    await db_session.flush()
    refund = Refund(
        id=uuid4(),
        clinic_id=test_clinic.id,
        payment_id=payment.id,
        amount=Decimal("50.000"),
        method="cash",
        reason_code="patient_request",
        refunded_at=datetime.now(UTC),
        refunded_by=user.id,
    )
    db_session.add(refund)
    await db_session.commit()

    settlement, pending, bank_net, settlement_payment_id = await _confirmed_settlement(
        db_session, test_clinic, user, gross="150.000", fee="4.000"
    )
    await SettlementService.reverse_settlement(
        db_session,
        test_clinic.id,
        settlement.id,
        reversal_idempotency_key=f"rev-{uuid4()}",
        reversal_type="processor_reversal",
        reason="processor clawed back the payout",
        reversed_by=user.id,
        fee_waived_amount=Decimal("4.000"),
    )
    await db_session.commit()

    # Capture plain ids first: expire_all() also expires the fixtures'
    # own id attributes, and an async session can't lazy-load inline.
    payment_pk, refund_pk = payment.id, refund.id
    db_session.expire_all()
    fresh_payment = await db_session.get(Payment, payment_pk)
    fresh_refund = await db_session.get(Refund, refund_pk)
    assert fresh_payment.amount == Decimal("500.000")
    assert fresh_payment.base_currency_equivalent == Decimal("500.000")
    assert fresh_refund.amount == Decimal("50.000")


@pytest.mark.asyncio
async def test_outstanding_clearing_balance_after_reversal_equals_the_simple_sum_with_no_special_case_term(  # noqa: E501
    db_session: AsyncSession, test_clinic: Clinic
):
    """The direct proof the double-counting formula defect is gone.

    A $200.000/5.000/195.000 settlement, fully reversed (correction,
    fee never incurred): the new ``reversal_in`` pending entry on the
    clearing account is 195.000 + 5.000 = 200.000, with zero consumption
    against it yet. The *original* pending clearing entry is still fully
    consumed (0 remaining, unchanged by the reversal — it is never
    touched). ``outstanding_clearing_balance`` sums every pending entry
    on the account minus every consumption against them — no special
    term for "plus reversed settlements" — so the answer is exactly
    ``0`` (the original entry, fully consumed) ``+ 200.000`` (the new
    entry, fully available) ``= 200.000``. If a special-cased "+
    reversed settlements gross" term existed on top of this (the
    Revision 2 defect this task's brief requires deleted, not patched),
    the same settlement's 200.000 gross would be counted a second time,
    reading 400.000 instead of the correct 200.000.
    """
    user = await _make_user(db_session)
    settlement, pending, bank_net, payment_id = await _confirmed_settlement(
        db_session, test_clinic, user, gross="200.000", fee="5.000"
    )

    result = await SettlementService.reverse_settlement(
        db_session,
        test_clinic.id,
        settlement.id,
        reversal_idempotency_key=f"rev-{uuid4()}",
        reversal_type="correction",
        reason="recorded against the wrong processor batch",
        reversed_by=user.id,
        fee_was_incurred=False,
    )
    await db_session.commit()
    assert result.reopened_amount == Decimal("195.000")

    clearing_account = await db_session.get(TreasuryAccount, pending.account_id)
    outstanding = await SettlementService.outstanding_clearing_balance(db_session, clearing_account)
    assert outstanding == Decimal("200.000")


@pytest.mark.asyncio
async def test_reversal_publishes_treasury_fee_adjusted_or_reversed_with_a_payload_only_design(
    db_session: AsyncSession, test_clinic: Clinic, monkeypatch: pytest.MonkeyPatch
):
    """Same shape as ``test_confirm_settlement_publishes_treasury_fee_
    recorded_with_a_payload_only_design`` (Task 15) — asserts the event
    and its exact payload, nothing about ``expenses``.

    Two independent settlements: a full fee waiver publishes
    ``TREASURY_FEE_REVERSED``; a partial waiver publishes
    ``TREASURY_FEE_ADJUSTED``. Both payloads carry the same keys
    ``TREASURY_FEE_RECORDED`` uses (``fee_amount`` is the reversed/
    adjusted amount, deliberately the same key — a future subscriber can
    handle all three fee events generically).
    """
    calls = _record_published(monkeypatch)
    user = await _make_user(db_session)

    full_settlement, _, _, _ = await _confirmed_settlement(
        db_session, test_clinic, user, gross="200.000", fee="5.000", bank_name="Bank Full"
    )
    full_result = await SettlementService.reverse_settlement(
        db_session,
        test_clinic.id,
        full_settlement.id,
        reversal_idempotency_key=f"rev-full-{uuid4()}",
        reversal_type="processor_reversal",
        reason="processor clawed back the payout and waived its fee in full",
        reversed_by=user.id,
        fee_waived_amount=Decimal("5.000"),
    )
    await db_session.commit()

    partial_settlement, _, _, _ = await _confirmed_settlement(
        db_session, test_clinic, user, gross="200.000", fee="5.000", bank_name="Bank Partial"
    )
    partial_result = await SettlementService.reverse_settlement(
        db_session,
        test_clinic.id,
        partial_settlement.id,
        reversal_idempotency_key=f"rev-partial-{uuid4()}",
        reversal_type="processor_reversal",
        reason="processor clawed back the payout and waived part of its fee",
        reversed_by=user.id,
        fee_waived_amount=Decimal("2.000"),
    )
    await db_session.commit()

    reversed_events = [(t, d) for t, d in calls if t == EventType.TREASURY_FEE_REVERSED]
    adjusted_events = [(t, d) for t, d in calls if t == EventType.TREASURY_FEE_ADJUSTED]
    assert len(reversed_events) == 1
    assert len(adjusted_events) == 1

    _, reversed_payload = reversed_events[0]
    assert reversed_payload == {
        "clinic_id": str(test_clinic.id),
        "settlement_id": str(full_settlement.id),
        "fee_amount": "5.000",
        "currency": "USD",
        "settled_at": full_result.settlement.reversed_at.isoformat(),
    }

    _, adjusted_payload = adjusted_events[0]
    assert adjusted_payload == {
        "clinic_id": str(test_clinic.id),
        "settlement_id": str(partial_settlement.id),
        "fee_amount": "2.000",
        "currency": "USD",
        "settled_at": partial_result.settlement.reversed_at.isoformat(),
    }


# --- F6 Task 38 (QA-03): database integrity and transactional failure injection ---


@pytest.mark.asyncio
async def test_confirm_settlement_failure_after_legs_are_written_rolls_back_everything(
    test_clinic: Clinic, monkeypatch: pytest.MonkeyPatch
):
    """A forced failure inside ``confirm_settlement``'s own
    ``begin_nested()`` block, triggered right after ``db.flush()`` has
    already sent the three legs' INSERT statements to Postgres within
    the open SAVEPOINT — not before them. Confirmed by reading the
    source first, not assumed: ``clearing_net``/``clearing_fee``/
    ``bank_net`` are all ``db.add_all()``-ed together and flushed by one
    shared ``await db.flush()`` call (settlement.py:586-590), so there is
    no code-level seam *between* the clearing and bank legs for a forced
    exception to land on — Postgres flushes that one call's INSERTs
    atomically. The equivalent, and strictly stronger, guarantee this
    test actually proves instead: a failure occurring *after* all three
    legs are already visible within the open transaction, but before the
    operation as a whole completes, must still roll back every one of
    them, plus the settlement row and every ``FundConsumption`` — none
    partially survive. ``event_bus.publish`` (the statement immediately
    following the flush, still inside the same ``begin_nested()`` block)
    is the forced failure point.

    Verified via a second, independent connection (``async_session_
    maker``, not the shared ``db_session`` fixture) — not merely absent
    from one session's identity map.
    """
    from app.database import async_session_maker

    async def _boom(*_args: object, **_kwargs: object) -> None:
        raise RuntimeError("simulated post-flush failure inside confirm_settlement")

    monkeypatch.setattr("app.modules.treasury.settlement.event_bus.publish", _boom)

    async with async_session_maker() as db:
        user = await _make_user(db)
        payment_id = uuid4()
        pending = await post_payment_recorded(
            db, _payment_payload(test_clinic.id, payment_id=payment_id, amount="100.000")
        )
        bank = await _bank_account(db, test_clinic, "QA-03 confirm bank")
        await db.commit()
        # Captured before the rollback below — an expired attribute
        # accessed via bare (non-awaited) attribute syntax raises
        # MissingGreenlet, not a silent stale read (same gotcha Task 37
        # hit in test_treasury.py).
        pending_id, bank_id = pending.id, bank.id

        with pytest.raises(RuntimeError, match="simulated post-flush failure"):
            await SettlementService.confirm_settlement(
                db,
                test_clinic.id,
                idempotency_key=f"qa03-confirm-{uuid4()}",
                card_clearing_account_id=pending.account_id,
                bank_account_id=bank.id,
                selections=[(pending.id, Decimal("100.000"))],
                fee_amount=Decimal("5.000"),
                confirmed_by=user.id,
            )
        await db.rollback()

    async with async_session_maker() as verify_db:
        settlement_count = (
            await verify_db.execute(
                select(func.count())
                .select_from(CardSettlement)
                .where(CardSettlement.bank_account_id == bank_id)
            )
        ).scalar_one()
        legs_count = (
            await verify_db.execute(
                select(func.count())
                .select_from(TreasuryEntry)
                .where(
                    TreasuryEntry.clinic_id == test_clinic.id,
                    TreasuryEntry.kind.in_(["settlement_out", "settlement_in"]),
                )
            )
        ).scalar_one()
        consumption_count = (
            await verify_db.execute(
                select(func.count())
                .select_from(FundConsumption)
                .where(FundConsumption.source_entry_id == pending_id)
            )
        ).scalar_one()
        assert settlement_count == 0
        # Zero settlement_out/settlement_in legs posted anywhere for this
        # clinic — the original pending entry itself (payment_in) is
        # untouched and deliberately not part of this count.
        assert legs_count == 0
        assert consumption_count == 0


@pytest.mark.asyncio
async def test_reverse_settlement_failure_after_rows_are_written_rolls_back_everything(
    test_clinic: Clinic, monkeypatch: pytest.MonkeyPatch
):
    """Same shape as the ``confirm_settlement`` test above, for
    ``reverse_settlement``. Read the source first: the new
    ``FundConsumption``, ``reversal_out``, and ``reversal_in`` rows are
    all ``db.add()``-ed together and flushed by one shared ``await
    db.flush()`` call (settlement.py:901-904) — no code-level seam
    between "the FundConsumption insert" and "the TreasuryEntry insert"
    either, for the identical reason. This proves the strictly stronger
    atomicity guarantee: a failure immediately after that shared flush
    (``event_bus.publish``, reached only when ``fee_to_reverse > 0`` —
    this reversal uses ``reversal_type="correction"``,
    ``fee_was_incurred=False``, which always reverses the full fee) rolls
    back the ``FundConsumption``, both new ``TreasuryEntry`` rows, and
    the settlement's own dirtied attributes (status/reversed_amount/...)
    together — the settlement row must still read exactly as it did
    before this call was ever attempted.
    """
    from app.database import async_session_maker

    async with async_session_maker() as db:
        user = await _make_user(db)
        settlement, _pending, _bank_net, _payment_id = await _confirmed_settlement(
            db, test_clinic, user, gross="200.000", fee="5.000", bank_name="QA-03 reverse bank"
        )
        settlement_id = settlement.id
        pre_status = settlement.status
        pre_reversed_amount = settlement.reversed_amount
        pre_fee_reversed = settlement.fee_reversed_amount

    async def _boom(*_args: object, **_kwargs: object) -> None:
        raise RuntimeError("simulated post-flush failure inside reverse_settlement")

    monkeypatch.setattr("app.modules.treasury.settlement.event_bus.publish", _boom)

    async with async_session_maker() as db:
        user2 = await _make_user(db)
        with pytest.raises(RuntimeError, match="simulated post-flush failure"):
            await SettlementService.reverse_settlement(
                db,
                test_clinic.id,
                settlement_id,
                reversal_idempotency_key=f"qa03-reverse-{uuid4()}",
                reversal_type="correction",
                reason="forced-failure rollback proof",
                reversed_by=user2.id,
                fee_was_incurred=False,
            )
        await db.rollback()

    async with async_session_maker() as verify_db:
        fresh = (
            await verify_db.execute(
                select(CardSettlement).where(CardSettlement.id == settlement_id)
            )
        ).scalar_one()
        assert fresh.status == pre_status
        assert fresh.reversed_amount == pre_reversed_amount
        assert fresh.fee_reversed_amount == pre_fee_reversed
        assert fresh.reversal_type is None
        assert fresh.reversed_at is None

        consumption_count = (
            await verify_db.execute(
                select(func.count())
                .select_from(FundConsumption)
                .where(FundConsumption.consumer_type == "settlement_reversal")
            )
        ).scalar_one()
        assert consumption_count == 0

        reversal_leg_count = (
            await verify_db.execute(
                select(func.count())
                .select_from(TreasuryEntry)
                .where(TreasuryEntry.kind.in_(["reversal_out", "reversal_in"]))
            )
        ).scalar_one()
        assert reversal_leg_count == 0
