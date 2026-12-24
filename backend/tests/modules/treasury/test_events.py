"""Treasury's real event-bus wiring to ``payments``' lifecycle
(financial architecture program, F6, Task 14).

Unlike ``test_posting.py``/``test_refund_posting.py`` (which call
``post_payment_recorded``/``post_payment_refunded`` directly with a
hand-built payload), these tests go through the real
``payments.workflow.record_payment``/``refund_payment`` and the real,
process-global ``event_bus`` — proving the *wiring* itself, not the
posting cascade's arithmetic (already covered exhaustively by those
two files).

The shared test app (``tests/conftest.py``) mounts every module once,
so ``treasury``'s handlers are already subscribed to ``event_bus`` for
the whole test session before any test here runs — no manual
``event_bus.subscribe`` is needed for tests 1-3. Test 4 is the one
exception: it deliberately unsubscribes treasury's own handlers for
its duration and restores them in a ``finally`` block, the same
unsubscribe/restore shape already used elsewhere in this suite (e.g.
``tests/test_module_activation.py``). No project-wide ``event_bus``
isolation fixture exists between tests (confirmed by grep before
writing this file) — this file relies entirely on its own
``finally``-restore rather than any such mechanism.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from uuid import UUID

import pytest
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth.models import Clinic, ClinicMembership
from app.core.events import EventType, event_bus
from app.modules.notifications.models import CommunicationMessage
from app.modules.patients.models import Patient
from app.modules.payments.models import Payment
from app.modules.payments.workflow import record_payment, refund_payment
from app.modules.treasury.events import on_payment_recorded, on_payment_refunded
from app.modules.treasury.models import TreasuryEntry


async def _acting_user_id(db: AsyncSession, clinic_id: UUID) -> UUID:
    membership = (
        await db.execute(select(ClinicMembership).where(ClinicMembership.clinic_id == clinic_id))
    ).scalar_one()
    return membership.user_id


async def _treasury_entries_for(db: AsyncSession, source_id: UUID) -> list[TreasuryEntry]:
    return list(
        (await db.execute(select(TreasuryEntry).where(TreasuryEntry.source_id == source_id)))
        .scalars()
        .all()
    )


@pytest.mark.asyncio
async def test_cash_payment_creates_exactly_one_confirmed_treasury_entry(
    db_session: AsyncSession, test_clinic: Clinic, test_patient: Patient
) -> None:
    """Recording a cash payment through the real workflow must reach
    treasury's real event subscription and post one confirmed entry —
    proving ``PAYMENT_RECORDED``'s new ``db=db`` actually makes the
    transactional handler fire, not just that it's registered."""
    user_id = await _acting_user_id(db_session, test_clinic.id)

    payment = await record_payment(
        db_session,
        clinic_id=test_clinic.id,
        currency="USD",
        patient_id=test_patient.id,
        amount=Decimal("120.00"),
        method="cash",
        payment_date=date.today(),
        recorded_by=user_id,
        allocations=[{"target_type": "on_account", "amount": "120.00"}],
    )
    await db_session.commit()

    entries = await _treasury_entries_for(db_session, payment.id)
    assert len(entries) == 1
    entry = entries[0]
    assert entry.status == "confirmed"
    assert entry.kind == "payment_in"
    assert entry.source_type == "payment"
    assert entry.amount == Decimal("120.000")
    assert entry.origin_payment_id == payment.id


@pytest.mark.asyncio
async def test_card_payment_creates_exactly_one_pending_treasury_entry(
    db_session: AsyncSession, test_clinic: Clinic, test_patient: Patient
) -> None:
    user_id = await _acting_user_id(db_session, test_clinic.id)

    payment = await record_payment(
        db_session,
        clinic_id=test_clinic.id,
        currency="USD",
        patient_id=test_patient.id,
        amount=Decimal("75.00"),
        method="card",
        payment_date=date.today(),
        recorded_by=user_id,
        allocations=[{"target_type": "on_account", "amount": "75.00"}],
    )
    await db_session.commit()

    entries = await _treasury_entries_for(db_session, payment.id)
    assert len(entries) == 1
    assert entries[0].status == "pending"
    assert entries[0].kind == "payment_in"


@pytest.mark.asyncio
async def test_refund_creates_a_treasury_outflow_leg(
    db_session: AsyncSession, test_clinic: Clinic, test_patient: Patient
) -> None:
    """Proves the ``PAYMENT_REFUNDED`` wiring only — the cascade's own
    tiering/arithmetic is exhaustively covered by
    ``test_refund_posting.py``; this just confirms a real
    ``refund_payment`` call reaches it and posts the outflow leg
    against the same account the cash payment landed in."""
    user_id = await _acting_user_id(db_session, test_clinic.id)

    payment = await record_payment(
        db_session,
        clinic_id=test_clinic.id,
        currency="USD",
        patient_id=test_patient.id,
        amount=Decimal("100.00"),
        method="cash",
        payment_date=date.today(),
        recorded_by=user_id,
        allocations=[{"target_type": "on_account", "amount": "100.00"}],
    )
    await db_session.commit()

    refund = await refund_payment(
        db_session,
        clinic_id=test_clinic.id,
        payment=payment,
        amount=Decimal("40.00"),
        method="cash",
        reason_code="patient_request",
        reason_note=None,
        refunded_by=user_id,
    )
    await db_session.commit()

    legs = list(
        (
            await db_session.execute(
                select(TreasuryEntry).where(
                    TreasuryEntry.source_type == "refund",
                    TreasuryEntry.source_id == refund.id,
                )
            )
        )
        .scalars()
        .all()
    )
    assert len(legs) == 1
    leg = legs[0]
    assert leg.kind == "payment_out"
    assert leg.amount == Decimal("40.000")
    assert leg.origin_payment_id == payment.id

    # It must have come from the SAME account the cash payment landed
    # in (tier 1, the payment's own entry) — not the clinic's generic
    # bank account.
    original_entries = await _treasury_entries_for(db_session, payment.id)
    assert leg.account_id == original_entries[0].account_id


@pytest.mark.asyncio
async def test_posting_failure_rolls_back_the_whole_payment(
    test_clinic: Clinic, test_patient: Patient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The concrete proof that ``db=db`` on the ``PAYMENT_RECORDED``
    publish call does what it claims: a posting failure inside the
    transactional treasury handler must abort the *whole* transaction,
    not just skip the treasury side. Uses a genuinely independent
    connection (``async_session_maker``, not the shared ``db_session``
    fixture) so commit/rollback behave exactly like production, and a
    second, separate connection to verify the Payment row is really
    gone from the database — not merely absent from one session's
    identity map.
    """
    from app.database import async_session_maker

    async def _boom(*_args: object, **_kwargs: object) -> None:
        raise RuntimeError("simulated treasury posting failure")

    monkeypatch.setattr("app.modules.treasury.events.post_payment_recorded", _boom)

    async with async_session_maker() as db:
        user_id = await _acting_user_id(db, test_clinic.id)
        with pytest.raises(RuntimeError, match="simulated treasury posting failure"):
            await record_payment(
                db,
                clinic_id=test_clinic.id,
                currency="USD",
                patient_id=test_patient.id,
                amount=Decimal("55.00"),
                method="cash",
                payment_date=date.today(),
                recorded_by=user_id,
                allocations=[{"target_type": "on_account", "amount": "55.00"}],
            )
        await db.rollback()

    async with async_session_maker() as verify_db:
        count = (
            await verify_db.execute(
                select(func.count()).select_from(Payment).where(Payment.clinic_id == test_clinic.id)
            )
        ).scalar_one()
        assert count == 0, "the Payment row must not survive a rolled-back posting failure"

        treasury_count = (
            await verify_db.execute(
                select(func.count())
                .select_from(TreasuryEntry)
                .where(TreasuryEntry.clinic_id == test_clinic.id)
            )
        ).scalar_one()
        assert treasury_count == 0


@pytest.mark.asyncio
async def test_posting_failure_rolls_back_the_whole_payment_including_the_notification(
    test_clinic: Clinic, test_patient: Patient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The second B34-TX-class fix (GitHub #29's sibling, 2026-12-23):
    ``notifications.on_payment_recorded`` is registered to run BEFORE
    ``treasury.events.on_payment_recorded`` (module-mount order — see
    ``test_e4_handler_dedup.py``'s module docstring for the general
    shape of this kind of ordering-dependent regression). Before the
    fix, notifications queued and independently committed a "payment
    received" message on its OWN connection, durably, before treasury's
    transactional handler ever got a chance to fail — so the exact same
    forced posting failure ``test_posting_failure_rolls_back_the_whole_
    payment`` above exercises left a real, deliverable notification
    behind for a payment that the rest of this same test proves never
    existed. That sibling test only ever checked ``Payment``/
    ``TreasuryEntry`` counts — never ``communication_messages`` — which
    is exactly why this gap shipped unnoticed. ``test_patient`` (not a
    locally-built one) is used deliberately: it already has both
    ``email`` and ``phone`` set, so ``_has_contact`` passes and the
    notification path is actually exercised rather than short-circuited.
    """
    from app.database import async_session_maker

    async def _boom(*_args: object, **_kwargs: object) -> None:
        raise RuntimeError("simulated treasury posting failure")

    monkeypatch.setattr("app.modules.treasury.events.post_payment_recorded", _boom)

    async with async_session_maker() as db:
        user_id = await _acting_user_id(db, test_clinic.id)
        with pytest.raises(RuntimeError, match="simulated treasury posting failure"):
            await record_payment(
                db,
                clinic_id=test_clinic.id,
                currency="USD",
                patient_id=test_patient.id,
                amount=Decimal("65.00"),
                method="cash",
                payment_date=date.today(),
                recorded_by=user_id,
                allocations=[{"target_type": "on_account", "amount": "65.00"}],
            )
        await db.rollback()

    async with async_session_maker() as verify_db:
        payment_count = (
            await verify_db.execute(
                select(func.count()).select_from(Payment).where(Payment.clinic_id == test_clinic.id)
            )
        ).scalar_one()
        assert payment_count == 0, "the Payment row must not survive a rolled-back posting failure"

        message_count = (
            await verify_db.execute(
                select(func.count())
                .select_from(CommunicationMessage)
                .where(
                    CommunicationMessage.clinic_id == test_clinic.id,
                    CommunicationMessage.template_key == "payment_recorded",
                )
            )
        ).scalar_one()
        assert message_count == 0, (
            "a 'payment received' notification must not survive a rolled-back payment — "
            "it must never have been independently committed in the first place"
        )


@pytest.mark.asyncio
async def test_payment_recording_is_unaffected_when_treasury_handlers_are_not_subscribed(
    db_session: AsyncSession, test_clinic: Clinic, test_patient: Patient
) -> None:
    """Treasury's presence is additive; its absence must break nothing.
    Unsubscribes treasury's own handlers for the duration of this test
    only, restoring them in ``finally`` so no other test in the suite
    (which relies on them being registered, e.g. the three tests above)
    is affected."""
    event_bus.unsubscribe(EventType.PAYMENT_RECORDED, on_payment_recorded)
    event_bus.unsubscribe(EventType.PAYMENT_REFUNDED, on_payment_refunded)
    try:
        user_id = await _acting_user_id(db_session, test_clinic.id)
        payment = await record_payment(
            db_session,
            clinic_id=test_clinic.id,
            currency="USD",
            patient_id=test_patient.id,
            amount=Decimal("30.00"),
            method="cash",
            payment_date=date.today(),
            recorded_by=user_id,
            allocations=[{"target_type": "on_account", "amount": "30.00"}],
        )
        await db_session.commit()
    finally:
        event_bus.subscribe(EventType.PAYMENT_RECORDED, on_payment_recorded)
        event_bus.subscribe(EventType.PAYMENT_REFUNDED, on_payment_refunded)

    fresh = (await db_session.execute(select(Payment).where(Payment.id == payment.id))).scalar_one()
    assert fresh.amount == Decimal("30.00")

    # No treasury entry was created either — confirming the absence is
    # a genuine no-op, not that something else silently posted it.
    entries = await _treasury_entries_for(db_session, payment.id)
    assert entries == []


# --------------------------------------------------------------------------
# Expense events (financial architecture program, F6, Task 23) — through
# the real ExpenseService, proving the wiring rather than the posting
# cascade (already covered exhaustively by test_posting.py).
# --------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_creating_a_paid_expense_through_the_real_service_posts_a_confirmed_entry(
    db_session: AsyncSession, test_clinic: Clinic
) -> None:
    from decimal import Decimal as _Decimal

    from app.modules.expenses.schemas import ExpenseCreate
    from app.modules.expenses.service import ExpenseService

    expense = await ExpenseService.create_expense(
        db_session,
        test_clinic.id,
        ExpenseCreate(category="rent", amount=_Decimal("500.00"), expense_date=date.today()),
        None,
    )
    await db_session.commit()

    entries = await _treasury_entries_for(db_session, expense.id)
    assert len(entries) == 1
    assert entries[0].kind == "expense_out"
    assert entries[0].status == "confirmed"
    assert entries[0].amount == Decimal("500.00")


@pytest.mark.asyncio
async def test_deleting_a_paid_expense_through_the_real_service_posts_a_reversal(
    db_session: AsyncSession, test_clinic: Clinic
) -> None:
    from decimal import Decimal as _Decimal

    from app.modules.expenses.schemas import ExpenseCreate
    from app.modules.expenses.service import ExpenseService

    expense = await ExpenseService.create_expense(
        db_session,
        test_clinic.id,
        ExpenseCreate(category="rent", amount=_Decimal("500.00"), expense_date=date.today()),
        None,
    )
    await db_session.commit()

    await ExpenseService.delete_expense(db_session, test_clinic.id, expense.id)
    await db_session.commit()

    entries = await _treasury_entries_for(db_session, expense.id)
    assert len(entries) == 2
    kinds = sorted(entry.kind for entry in entries)
    assert kinds == ["expense_in", "expense_out"]
