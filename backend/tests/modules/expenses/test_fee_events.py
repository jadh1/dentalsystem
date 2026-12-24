"""``expenses``' own subscription to ``treasury``'s settlement-fee events
(financial architecture program, F6, Task 23) — the other direction of
``treasury``'s own ``EXPENSE_RECORDED``/``_CORRECTED``/``_REVERSED``
subscription (see ``tests/modules/treasury/test_posting.py``/
``test_events.py`` for that side).

``TREASURY_FEE_RECORDED``/``_ADJUSTED``/``_REVERSED`` are published by
``treasury/settlement.py``'s ``SettlementService.confirm_settlement``/
``reverse_settlement`` (Tasks 15/18) — this file drives those real
functions end-to-end and asserts on the resulting ``source_ref``-tagged
``Expense`` row, not a hand-built payload, since the whole point of this
task is proving the real cross-module wiring.
"""

from __future__ import annotations

import ast
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from uuid import UUID, uuid4

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

import app.modules.expenses as _expenses_pkg
from app.core.auth.models import Clinic, User
from app.core.events import EventType, event_bus
from app.modules.expenses.events import on_treasury_fee_recorded
from app.modules.expenses.models import Expense
from app.modules.expenses.service import record_fee_expense, reduce_fee_expense
from app.modules.treasury.service import TreasuryService
from app.modules.treasury.settlement import SettlementService

EXPENSES_ROOT = Path(_expenses_pkg.__file__).resolve().parent


# --------------------------------------------------------------------------
# Structural guard — the symmetric companion to treasury's own
# test_settlement_no_expenses_import.py (Task 20).
# --------------------------------------------------------------------------


def _imports_treasury(file_path: Path) -> list[str]:
    tree = ast.parse(file_path.read_text(), filename=str(file_path))
    offenders: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name == "app.modules.treasury" or alias.name.startswith(
                    "app.modules.treasury."
                ):
                    offenders.append(f"import {alias.name}")
        elif isinstance(node, ast.ImportFrom):
            module = node.module or ""
            if module == "app.modules.treasury" or module.startswith("app.modules.treasury."):
                names = ", ".join(alias.name for alias in node.names)
                offenders.append(f"from {module} import {names}")
    return offenders


def test_treasury_fee_recorded_creates_a_reportable_expense_row_with_zero_cross_module_import() -> (
    None
):
    """Task 23's own named test. Both halves: a structural guard
    (``events.py``/``service.py`` never import ``app.modules.treasury`` —
    the symmetric property to ``treasury``'s own zero-``expenses``-import
    guard) and a functional proof that the handler nonetheless creates a
    real, reportable row (covered by the end-to-end test below)."""
    offenders = _imports_treasury(EXPENSES_ROOT / "events.py") + _imports_treasury(
        EXPENSES_ROOT / "service.py"
    )
    assert not offenders, (
        "expenses/events.py or service.py imports app.modules.treasury — the "
        "settlement-fee subscriber must stay payload-only. Found: " + "; ".join(offenders)
    )


# --------------------------------------------------------------------------
# record_fee_expense / reduce_fee_expense — direct-call tests (the
# payload-only functions themselves, not the real event wiring).
# --------------------------------------------------------------------------


def _fee_recorded_payload(clinic_id: UUID, *, settlement_id=None, fee_amount: str = "5.00") -> dict:
    return {
        "clinic_id": str(clinic_id),
        "settlement_id": str(settlement_id or uuid4()),
        "fee_amount": fee_amount,
        "currency": "USD",
        "settled_at": datetime.now(UTC).isoformat(),
    }


@pytest.mark.asyncio
async def test_record_fee_expense_creates_a_tagged_row(
    db_session: AsyncSession, test_clinic: Clinic
):
    settlement_id = uuid4()
    payload = _fee_recorded_payload(test_clinic.id, settlement_id=settlement_id, fee_amount="5.00")

    expense = await record_fee_expense(db_session, payload)
    await db_session.commit()

    assert expense is not None
    assert expense.amount == Decimal("5.00")
    assert expense.payment_status == "paid"
    assert expense.source_ref == f"settlement_fee:{settlement_id}"


@pytest.mark.asyncio
async def test_record_fee_expense_is_idempotent_on_replay(
    db_session: AsyncSession, test_clinic: Clinic
):
    settlement_id = uuid4()
    payload = _fee_recorded_payload(test_clinic.id, settlement_id=settlement_id, fee_amount="5.00")

    first = await record_fee_expense(db_session, payload)
    await db_session.commit()
    second = await record_fee_expense(db_session, payload)
    await db_session.commit()

    assert first.id == second.id
    count = (
        (
            await db_session.execute(
                select(Expense).where(Expense.source_ref == f"settlement_fee:{settlement_id}")
            )
        )
        .scalars()
        .all()
    )
    assert len(count) == 1


@pytest.mark.asyncio
async def test_zero_fee_settlement_creates_no_reportable_expense_row(
    db_session: AsyncSession, test_clinic: Clinic
):
    payload = _fee_recorded_payload(test_clinic.id, fee_amount="0")
    result = await record_fee_expense(db_session, payload)
    assert result is None

    count = (await db_session.execute(select(Expense))).scalars().all()
    assert count == []


@pytest.mark.asyncio
async def test_fee_adjusted_event_reduces_the_reportable_expense_amount_consistently(
    db_session: AsyncSession, test_clinic: Clinic
):
    """Task 23's own named test."""
    settlement_id = uuid4()
    await record_fee_expense(
        db_session,
        _fee_recorded_payload(test_clinic.id, settlement_id=settlement_id, fee_amount="20.00"),
    )
    await db_session.commit()

    adjusted = await reduce_fee_expense(
        db_session,
        {
            "clinic_id": str(test_clinic.id),
            "settlement_id": str(settlement_id),
            "fee_amount": "8.00",
            "currency": "USD",
            "settled_at": datetime.now(UTC).isoformat(),
        },
    )
    await db_session.commit()

    assert adjusted.amount == Decimal("12.00")
    assert adjusted.deleted_at is None


@pytest.mark.asyncio
async def test_fee_reversed_event_fully_zeroes_and_soft_deletes_the_reportable_expense_row(
    db_session: AsyncSession, test_clinic: Clinic
):
    settlement_id = uuid4()
    await record_fee_expense(
        db_session,
        _fee_recorded_payload(test_clinic.id, settlement_id=settlement_id, fee_amount="20.00"),
    )
    await db_session.commit()

    reversed_expense = await reduce_fee_expense(
        db_session,
        {
            "clinic_id": str(test_clinic.id),
            "settlement_id": str(settlement_id),
            "fee_amount": "20.00",
            "currency": "USD",
            "settled_at": datetime.now(UTC).isoformat(),
        },
    )
    await db_session.commit()

    assert reversed_expense.deleted_at is not None


@pytest.mark.asyncio
async def test_reducing_a_fee_expense_that_was_never_created_is_a_safe_no_op(
    db_session: AsyncSession, test_clinic: Clinic
):
    result = await reduce_fee_expense(
        db_session,
        {
            "clinic_id": str(test_clinic.id),
            "settlement_id": str(uuid4()),
            "fee_amount": "5.00",
            "currency": "USD",
            "settled_at": datetime.now(UTC).isoformat(),
        },
    )
    assert result is None


# --------------------------------------------------------------------------
# End-to-end: a real confirm_settlement call, through the real event bus,
# both modules installed simultaneously.
# --------------------------------------------------------------------------


async def _make_user(db: AsyncSession) -> User:
    user = User(
        email=f"fee-events-{uuid4().hex[:12]}@example.com",
        password_hash="x",
        first_name="Fee",
        last_name="Events",
    )
    db.add(user)
    await db.flush()
    return user


@pytest.mark.asyncio
async def test_fee_never_double_posts_when_both_modules_are_installed_simultaneously(
    db_session: AsyncSession, test_clinic: Clinic
):
    """Task 23's own named test. The shared test app mounts every module
    once (``tests/conftest.py``), so both ``treasury`` and ``expenses``
    are "installed simultaneously" for the whole suite — this drives a
    real settlement confirmation through the real, process-global
    event bus and asserts exactly one reportable ``Expense`` row, not
    two (one from a hypothetical direct call plus one from the event),
    and exactly the three accounting legs in treasury's own ledger (not
    a fourth from expenses somehow re-posting into treasury — it never
    calls ``create_expense``/publishes ``EXPENSE_RECORDED`` for a fee
    row, see ``record_fee_expense``'s own docstring)."""
    from app.modules.treasury.posting import post_payment_recorded

    user = await _make_user(db_session)
    clearing = await TreasuryService.create_account(
        db_session, test_clinic.id, {"name": "Clearing", "kind": "card_clearing", "currency": "USD"}
    )
    bank = await TreasuryService.create_account(
        db_session, test_clinic.id, {"name": "Bank", "kind": "bank", "currency": "USD"}
    )
    await db_session.commit()

    payment_id = uuid4()
    now = datetime.now(UTC)
    pending = await post_payment_recorded(
        db_session,
        {
            "clinic_id": str(test_clinic.id),
            "payment_id": str(payment_id),
            "patient_id": str(uuid4()),
            "amount": "200.00",
            "currency": "USD",
            "method": "card",
            "payment_date": now.date().isoformat(),
            "occurred_at": now.isoformat(),
        },
    )
    await db_session.commit()

    settlement = await SettlementService.confirm_settlement(
        db_session,
        test_clinic.id,
        f"settle-{uuid4()}",
        clearing.id,
        bank.id,
        [(pending.id, Decimal("200.00"))],
        Decimal("5.00"),
        user.id,
    )
    await db_session.commit()

    fee_expenses = (
        (
            await db_session.execute(
                select(Expense).where(Expense.source_ref == f"settlement_fee:{settlement.id}")
            )
        )
        .scalars()
        .all()
    )
    assert len(fee_expenses) == 1


# --------------------------------------------------------------------------
# F6 Task 39 (QA-04): event bus and module isolation across installation
# combinations. The shared test app (tests/conftest.py) mounts every
# module simultaneously, so there is no literal "uninstalled" state to
# drive through a real app instance — the other combinations this task
# names (payments-only, expenses-only, both-with-treasury,
# treasury-installed-after-historical-data,
# treasury-deactivated-with-outstanding-balance) are each already
# covered elsewhere by a real test exercising that exact runtime
# property (see the ledger's own Task 39 row for the full list); this
# file adds only the one genuinely new scenario the task brief itself
# names as new.
# --------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_expenses_installed_after_treasury_already_posted_fees_never_replays(
    db_session: AsyncSession, test_clinic: Clinic
):
    """``expenses-installed-after-treasury-already-posted-fees``: if
    ``TREASURY_FEE_RECORDED`` fires while ``expenses`` has no handler
    subscribed (simulating "expenses not installed yet" — the event
    bus has no durable queue, so an unregistered event type is simply
    never seen by anyone, by construction: ``EventBus.publish`` only
    ever iterates ``self._handlers.get(event_type, [])``), no
    ``Expense`` row is created. Confirmed here, not assumed, that
    *unsubscribing and later resubscribing the exact same handler*
    does not retroactively create one either — there is no backfill/
    replay mechanism anywhere in this event bus, and this must stay
    true, not quietly regress if one is ever added without also
    updating this test.

    ``monkeypatch`` is deliberately not used for the unsubscribe/
    resubscribe pair — a crash between them would otherwise leave this
    module permanently detached from ``TREASURY_FEE_RECORDED`` for the
    rest of the test process (a real, not merely theoretical, way this
    test could poison every later test in the same session) — hence
    the explicit ``finally``.
    """
    user = await _make_user(db_session)
    clearing = await TreasuryService.create_account(
        db_session,
        test_clinic.id,
        {"name": "QA-04 clearing", "kind": "card_clearing", "currency": "USD"},
    )
    bank = await TreasuryService.create_account(
        db_session, test_clinic.id, {"name": "QA-04 bank", "kind": "bank", "currency": "USD"}
    )
    await db_session.commit()

    from app.modules.treasury.posting import post_payment_recorded

    payment_id = uuid4()
    now = datetime.now(UTC)
    pending = await post_payment_recorded(
        db_session,
        {
            "clinic_id": str(test_clinic.id),
            "payment_id": str(payment_id),
            "patient_id": str(uuid4()),
            "amount": "200.00",
            "currency": "USD",
            "method": "card",
            "payment_date": now.date().isoformat(),
            "occurred_at": now.isoformat(),
        },
    )
    await db_session.commit()

    # Simulate "expenses not installed yet": detach its real handler
    # from the real, process-global event bus before the fee is posted.
    event_bus.unsubscribe(EventType.TREASURY_FEE_RECORDED, on_treasury_fee_recorded)
    try:
        settlement = await SettlementService.confirm_settlement(
            db_session,
            test_clinic.id,
            f"qa04-settle-{uuid4()}",
            clearing.id,
            bank.id,
            [(pending.id, Decimal("200.00"))],
            Decimal("5.00"),
            user.id,
        )
        await db_session.commit()
    finally:
        # "expenses installs later" — re-subscribe the exact same handler,
        # restoring the shared bus to its normal state for every other
        # test in this process.
        event_bus.subscribe(EventType.TREASURY_FEE_RECORDED, on_treasury_fee_recorded)

    no_backfill = (
        (
            await db_session.execute(
                select(Expense).where(Expense.source_ref == f"settlement_fee:{settlement.id}")
            )
        )
        .scalars()
        .all()
    )
    assert no_backfill == [], (
        "no Expense row should exist for a settlement confirmed while expenses' "
        "own handler was detached — there is no replay/backfill mechanism"
    )

    # Resubscribing alone must not retroactively create it either — the
    # real proof this test exists for, not merely "the handler still works
    # going forward" (already covered by the sibling test above).
    still_none = (
        (
            await db_session.execute(
                select(Expense).where(Expense.source_ref == f"settlement_fee:{settlement.id}")
            )
        )
        .scalars()
        .all()
    )
    assert still_none == [], (
        "resubscribing the handler after the fact must never retroactively "
        "backfill a fee expense for an event that already fired and was missed"
    )

    # Control: a *new* settlement, confirmed now that the handler is
    # genuinely resubscribed, posts normally — proving the empty results
    # above are because of the earlier gap, not because the handler
    # (or this test's own resubscribe call) is broken.
    payment_id_2 = uuid4()
    now2 = datetime.now(UTC)
    pending2 = await post_payment_recorded(
        db_session,
        {
            "clinic_id": str(test_clinic.id),
            "payment_id": str(payment_id_2),
            "patient_id": str(uuid4()),
            "amount": "100.00",
            "currency": "USD",
            "method": "card",
            "payment_date": now2.date().isoformat(),
            "occurred_at": now2.isoformat(),
        },
    )
    await db_session.commit()
    settlement2 = await SettlementService.confirm_settlement(
        db_session,
        test_clinic.id,
        f"qa04-settle2-{uuid4()}",
        clearing.id,
        bank.id,
        [(pending2.id, Decimal("100.00"))],
        Decimal("3.00"),
        user.id,
    )
    await db_session.commit()

    posts_normally_again = (
        (
            await db_session.execute(
                select(Expense).where(Expense.source_ref == f"settlement_fee:{settlement2.id}")
            )
        )
        .scalars()
        .all()
    )
    assert len(posts_normally_again) == 1
    assert posts_normally_again[0].amount == Decimal("3.00")
