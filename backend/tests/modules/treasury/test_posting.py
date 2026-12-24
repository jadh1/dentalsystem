"""TreasuryPostingService — ``post_payment_recorded`` (financial
architecture program, F6, Task 12).

``post_payment_recorded(db, payload)`` is a plain, directly-testable
service function — every test here calls it directly with a hand-built
payload dict shaped exactly like the real ``PAYMENT_RECORDED`` event
(``backend/app/modules/payments/workflow.py:336-346``, confirmed by
direct read): every value is a string, even ``amount``. A later task
(14) wires this function to the real event-bus subscription; this file
never touches the event bus.

Found and fixed as part of this task, not a separate follow-up:
``TreasuryEntry.kind``'s CHECK constraint (``ck_treasury_entries_kind``)
only allowed ``transfer_out``/``transfer_in``/``correction_in``/
``correction_out``/``opening`` before this task — none of which
correctly describes a payment inflow. Migration ``tre_0010`` adds
``payment_in``; see that migration's own docstring.
"""

from __future__ import annotations

import asyncio
from datetime import UTC, date, datetime
from decimal import Decimal
from uuid import uuid4

import pytest
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth.models import Clinic
from app.modules.treasury.models import TreasuryEntry
from app.modules.treasury.posting import (
    post_expense_corrected,
    post_expense_recorded,
    post_expense_reversed,
    post_payment_recorded,
)
from app.modules.treasury.service import TreasuryIdempotencyConflictError, TreasuryService


def _payload(
    clinic_id,
    *,
    payment_id=None,
    patient_id=None,
    amount: str = "100.00",
    currency: str = "USD",
    method: str = "cash",
) -> dict:
    now = datetime.now(UTC)
    return {
        "clinic_id": str(clinic_id),
        "payment_id": str(payment_id or uuid4()),
        "patient_id": str(patient_id or uuid4()),
        "amount": amount,
        "currency": currency,
        "method": method,
        "payment_date": now.date().isoformat(),
        "occurred_at": now.isoformat(),
    }


async def _count_entries(db_session: AsyncSession, idempotency_key: str) -> int:
    return (
        await db_session.execute(
            select(func.count())
            .select_from(TreasuryEntry)
            .where(TreasuryEntry.idempotency_key == idempotency_key)
        )
    ).scalar_one()


@pytest.mark.asyncio
async def test_cash_payment_posts_one_confirmed_entry(
    db_session: AsyncSession, test_clinic: Clinic
):
    payment_id = uuid4()
    payload = _payload(test_clinic.id, payment_id=payment_id, method="cash", amount="42.500")

    entry = await post_payment_recorded(db_session, payload)
    await db_session.commit()

    assert entry.status == "confirmed"
    assert entry.kind == "payment_in"
    assert entry.amount == Decimal("42.500")
    assert entry.source_type == "payment"
    assert entry.source_id == payment_id
    assert entry.origin_payment_id == payment_id
    assert entry.idempotency_key == f"payment:{payment_id}"

    account = await TreasuryService.get_account(db_session, test_clinic.id, entry.account_id)
    assert account.kind == "cash"
    assert account.currency == "USD"


@pytest.mark.asyncio
async def test_card_payment_posts_one_pending_entry(db_session: AsyncSession, test_clinic: Clinic):
    payment_id = uuid4()
    payload = _payload(test_clinic.id, payment_id=payment_id, method="card", amount="75.00")

    entry = await post_payment_recorded(db_session, payload)
    await db_session.commit()

    assert entry.status == "pending"
    assert entry.kind == "payment_in"

    account = await TreasuryService.get_account(db_session, test_clinic.id, entry.account_id)
    assert account.kind == "card_clearing"
    assert account.currency == "USD"


@pytest.mark.asyncio
async def test_duplicate_delivery_posts_once_via_the_real_unique_constraint_inside_begin_nested(
    db_session: AsyncSession, test_clinic: Clinic
):
    """Calls ``post_payment_recorded`` twice with the IDENTICAL payload.

    Chosen deliberately over a two-real-connection concurrency test:
    reading ``posting.py``'s implementation confirms it never runs a
    pre-check SELECT before attempting the insert — every call
    unconditionally tries the INSERT inside ``begin_nested()``. Postgres
    enforces a (non-deferred) unique partial index immediately at
    statement/flush time, not only at COMMIT, so the second call's
    flush collides with the first call's already-flushed row within the
    very same transaction — genuinely exercising the real
    ``IntegrityError`` branch, not a short-circuiting guard. This is
    confirmed structurally (no SELECT precedes the INSERT in the
    function under test) rather than merely hoped for.
    """
    payment_id = uuid4()
    payload = _payload(test_clinic.id, payment_id=payment_id, method="cash", amount="10.000")

    first = await post_payment_recorded(db_session, payload)
    second = await post_payment_recorded(db_session, payload)
    await db_session.commit()

    assert first.id == second.id
    assert await _count_entries(db_session, f"payment:{payment_id}") == 1


@pytest.mark.asyncio
async def test_same_payment_id_different_amount_raises_conflict_not_silent_success(
    db_session: AsyncSession, test_clinic: Clinic
):
    payment_id = uuid4()
    first_payload = _payload(test_clinic.id, payment_id=payment_id, method="cash", amount="10.00")
    await post_payment_recorded(db_session, first_payload)
    await db_session.commit()

    conflicting_payload = _payload(
        test_clinic.id, payment_id=payment_id, method="cash", amount="99.00"
    )
    with pytest.raises(TreasuryIdempotencyConflictError):
        await post_payment_recorded(db_session, conflicting_payload)

    # The conflict must not have silently created a second row either.
    assert await _count_entries(db_session, f"payment:{payment_id}") == 1


@pytest.mark.asyncio
async def test_unresolvable_currency_raises_and_is_not_swallowed(
    db_session: AsyncSession, test_clinic: Clinic
):
    """``AccountRoutingService.resolve_account`` (Task 9) always
    auto-creates a default account when zero are eligible — by that
    design, a brand-new (clinic, kind, currency) triple is never
    genuinely "unresolvable." The one real, reachable failure mode
    ``resolve_account`` itself defines is the data-integrity case it
    explicitly guards against: more than one eligible account for the
    same (clinic, kind, currency) with none flagged ``is_default`` — it
    raises ``ValueError`` rather than guessing. This test constructs
    that exact state directly (two active USD cash accounts, neither
    default) and asserts the error propagates out of
    ``post_payment_recorded`` uncaught — proving the "raise, never
    swallow" contract on the one real failure path this design exposes,
    since a literally-unresolvable currency isn't constructible given
    Task 9's auto-create-default behavior.
    """
    await TreasuryService.create_account(
        db_session,
        test_clinic.id,
        {"name": "Caja 1", "kind": "cash", "currency": "USD"},
    )
    await TreasuryService.create_account(
        db_session,
        test_clinic.id,
        {"name": "Caja 2", "kind": "cash", "currency": "USD"},
    )
    await db_session.commit()

    payload = _payload(test_clinic.id, method="cash", currency="USD", amount="10.00")

    with pytest.raises(ValueError):
        await post_payment_recorded(db_session, payload)

    # Nothing should have been posted — the failure must abort cleanly,
    # not leave a partial/incorrect entry behind.
    count = (await db_session.execute(select(func.count()).select_from(TreasuryEntry))).scalar_one()
    assert count == 0


# --------------------------------------------------------------------------
# post_expense_recorded / post_expense_reversed / post_expense_corrected
# (financial architecture program, F6, Task 23)
# --------------------------------------------------------------------------


def _expense_payload(
    clinic_id,
    *,
    expense_id=None,
    amount: str = "50.00",
    currency: str = "USD",
    method: str = "cash",
    occurred_at: str | None = None,
) -> dict:
    now = occurred_at or datetime.now(UTC).isoformat()
    return {
        "clinic_id": str(clinic_id),
        "expense_id": str(expense_id or uuid4()),
        "amount": amount,
        "currency": currency,
        "category": "rent",
        "method": method,
        "expense_date": date.today().isoformat(),
        "occurred_at": now,
    }


def _expense_reversed_payload(
    clinic_id, *, expense_id, amount: str, currency: str = "USD", method: str = "cash"
) -> dict:
    return {
        "clinic_id": str(clinic_id),
        "expense_id": str(expense_id),
        "amount": amount,
        "currency": currency,
        "method": method,
        "occurred_at": datetime.now(UTC).isoformat(),
    }


@pytest.mark.asyncio
async def test_cash_expense_posts_one_confirmed_outflow_entry(
    db_session: AsyncSession, test_clinic: Clinic
):
    expense_id = uuid4()
    payload = _expense_payload(
        test_clinic.id, expense_id=expense_id, method="cash", amount="75.500"
    )

    entry = await post_expense_recorded(db_session, payload)
    await db_session.commit()

    assert entry.status == "confirmed"
    assert entry.kind == "expense_out"
    assert entry.amount == Decimal("75.500")
    assert entry.source_type == "expense"
    assert entry.source_id == expense_id

    account = await TreasuryService.get_account(db_session, test_clinic.id, entry.account_id)
    assert account.kind == "cash"


@pytest.mark.asyncio
async def test_bank_routed_expense_method_posts_to_bank_account(
    db_session: AsyncSession, test_clinic: Clinic
):
    for method in ("bank_transfer", "card", "check", "other"):
        payload = _expense_payload(test_clinic.id, method=method, amount="10.00")
        entry = await post_expense_recorded(db_session, payload)
        await db_session.commit()
        account = await TreasuryService.get_account(db_session, test_clinic.id, entry.account_id)
        assert account.kind == "bank", f"method {method!r} should route to bank"


@pytest.mark.asyncio
async def test_expense_posting_is_idempotent_on_replay(
    db_session: AsyncSession, test_clinic: Clinic
):
    payload = _expense_payload(test_clinic.id, amount="20.00")

    first = await post_expense_recorded(db_session, payload)
    await db_session.commit()
    second = await post_expense_recorded(db_session, payload)
    await db_session.commit()

    assert first.id == second.id
    count = (
        await db_session.execute(
            select(func.count())
            .select_from(TreasuryEntry)
            .where(TreasuryEntry.idempotency_key == first.idempotency_key)
        )
    ).scalar_one()
    assert count == 1


@pytest.mark.asyncio
async def test_expense_posting_replay_with_different_content_raises_conflict(
    db_session: AsyncSession, test_clinic: Clinic
):
    occurred_at = datetime.now(UTC).isoformat()
    expense_id = uuid4()
    first_payload = _expense_payload(
        test_clinic.id, expense_id=expense_id, amount="20.00", occurred_at=occurred_at
    )
    await post_expense_recorded(db_session, first_payload)
    await db_session.commit()

    conflicting = _expense_payload(
        test_clinic.id, expense_id=expense_id, amount="30.00", occurred_at=occurred_at
    )
    with pytest.raises(TreasuryIdempotencyConflictError):
        await post_expense_recorded(db_session, conflicting)


@pytest.mark.asyncio
async def test_expense_reversal_posts_a_confirmed_inflow_to_the_same_account(
    db_session: AsyncSession, test_clinic: Clinic
):
    expense_id = uuid4()
    recorded = await post_expense_recorded(
        db_session, _expense_payload(test_clinic.id, expense_id=expense_id, amount="40.00")
    )
    await db_session.commit()

    reversed_entry = await post_expense_reversed(
        db_session,
        _expense_reversed_payload(test_clinic.id, expense_id=expense_id, amount="40.00"),
    )
    await db_session.commit()

    assert reversed_entry.kind == "expense_in"
    assert reversed_entry.amount == Decimal("40.00")
    assert reversed_entry.account_id == recorded.account_id

    account = await TreasuryService.get_account(db_session, test_clinic.id, recorded.account_id)
    assert await TreasuryService.balance(db_session, account) == Decimal("0.00")


@pytest.mark.asyncio
async def test_expense_can_be_recorded_and_reversed_multiple_times_without_key_collision(
    db_session: AsyncSession, test_clinic: Clinic
):
    """An expense toggled paid -> unpaid -> paid -> unpaid fires
    EXPENSE_RECORDED/_REVERSED twice each for the same expense_id — the
    occurred_at component in each posting's own idempotency key is what
    keeps these from colliding (see post_expense_recorded's own
    docstring)."""
    expense_id = uuid4()

    await post_expense_recorded(
        db_session, _expense_payload(test_clinic.id, expense_id=expense_id, amount="10.00")
    )
    await db_session.commit()
    await post_expense_reversed(
        db_session,
        _expense_reversed_payload(test_clinic.id, expense_id=expense_id, amount="10.00"),
    )
    await db_session.commit()
    await post_expense_recorded(
        db_session, _expense_payload(test_clinic.id, expense_id=expense_id, amount="10.00")
    )
    await db_session.commit()
    await post_expense_reversed(
        db_session,
        _expense_reversed_payload(test_clinic.id, expense_id=expense_id, amount="10.00"),
    )
    await db_session.commit()

    entries = (
        (
            await db_session.execute(
                select(TreasuryEntry).where(TreasuryEntry.source_id == expense_id)
            )
        )
        .scalars()
        .all()
    )
    assert len(entries) == 4
    assert len({e.idempotency_key for e in entries}) == 4


@pytest.mark.asyncio
async def test_correcting_an_expenses_currency_reverses_the_original_account_and_posts_the_new_amount_to_a_different_one(  # noqa: E501
    db_session: AsyncSession, test_clinic: Clinic
):
    expense_id = uuid4()
    recorded = await post_expense_recorded(
        db_session,
        _expense_payload(test_clinic.id, expense_id=expense_id, method="cash", amount="100.00"),
    )
    await db_session.commit()

    correction_payload = {
        "clinic_id": str(test_clinic.id),
        "expense_id": str(expense_id),
        "correction_id": str(uuid4()),
        "reason": "wrong method and amount",
        "occurred_at": datetime.now(UTC).isoformat(),
        "payment_status": "paid",
        "previous_amount": "100.00",
        "previous_currency": "USD",
        "previous_method": "cash",
        "amount": "150.00",
        "currency": "USD",
        "method": "bank_transfer",
    }
    reversal, repost = await post_expense_corrected(db_session, correction_payload)
    await db_session.commit()

    assert reversal.kind == "expense_in"
    assert reversal.amount == Decimal("100.00")
    assert reversal.account_id == recorded.account_id

    assert repost.kind == "expense_out"
    assert repost.amount == Decimal("150.00")
    assert repost.account_id != recorded.account_id

    cash_account = await TreasuryService.get_account(
        db_session, test_clinic.id, recorded.account_id
    )
    assert await TreasuryService.balance(db_session, cash_account) == Decimal("0.00")
    bank_account = await TreasuryService.get_account(db_session, test_clinic.id, repost.account_id)
    assert await TreasuryService.balance(db_session, bank_account) == Decimal("-150.00")


@pytest.mark.asyncio
async def test_correcting_an_unpaid_expense_posts_nothing(
    db_session: AsyncSession, test_clinic: Clinic
):
    """payment_status == 'unpaid' means the expense was never posted in
    the first place (correct_expense forbids changing payment_status) —
    a correction on it must post nothing, not a spurious reversal of a
    posting that never happened."""
    correction_payload = {
        "clinic_id": str(test_clinic.id),
        "expense_id": str(uuid4()),
        "correction_id": str(uuid4()),
        "reason": "typo",
        "occurred_at": datetime.now(UTC).isoformat(),
        "payment_status": "unpaid",
        "previous_amount": "100.00",
        "previous_currency": "USD",
        "previous_method": "cash",
        "amount": "150.00",
        "currency": "USD",
        "method": "cash",
    }
    legs = await post_expense_corrected(db_session, correction_payload)
    assert legs == []

    count = (await db_session.execute(select(func.count()).select_from(TreasuryEntry))).scalar_one()
    assert count == 0


# --- F6 Task 38 (QA-03): two workers genuinely receiving the same event delivery ---


@pytest.mark.asyncio
async def test_two_workers_posting_the_same_payment_concurrently_post_exactly_once(
    test_clinic: Clinic,
):
    """The existing ``test_duplicate_delivery_posts_once_via_the_real_
    unique_constraint_inside_begin_nested`` (above) deliberately calls
    ``post_payment_recorded`` twice, sequentially, on *one* session —
    its own docstring explains why that still exercises the real
    ``IntegrityError`` branch (Postgres's unique index fires at
    flush/statement time, not only at commit). This test instead
    proves the scenario QA-03 names literally: two independent workers
    (each its own connection, each its own transaction) receiving a
    genuinely duplicated delivery of the *same* ``payment.recorded``
    event, running concurrently, neither one ever waiting its turn.

    Mechanically different from the sequential case: Postgres makes
    the second INSERT with a colliding unique key *block* until the
    first transaction resolves, rather than raising immediately — only
    once the first commits does the second see the conflict and raise.
    ``post_payment_recorded``'s own ``except IntegrityError`` handler
    must correctly recover in that genuinely-concurrent shape too, not
    merely in the already-proven same-session one.
    """
    from app.database import async_session_maker

    # Pre-create the destination account on its own connection so this
    # test exercises only the payment-posting race, not also racing
    # resolve_account's own just-in-time default-account creation
    # (already covered by test_routing.py's own concurrency test).
    async with async_session_maker() as db:
        await TreasuryService.create_account(
            db, test_clinic.id, {"name": "QA-03 cash", "kind": "cash", "currency": "USD"}
        )
        await db.commit()

    payment_id = uuid4()
    payload = _payload(test_clinic.id, payment_id=payment_id, method="cash", amount="88.000")
    idempotency_key = f"payment:{payment_id}"

    async def _post_on_its_own_connection(label: str, results: dict) -> None:
        async with async_session_maker() as db:
            try:
                entry = await post_payment_recorded(db, payload)
            except Exception as exc:  # noqa: BLE001 — recorded, asserted on below
                results[label] = {"outcome": "error", "error": repr(exc)}
                await db.rollback()
                return
            await db.commit()
            results[label] = {"outcome": "committed", "entry_id": entry.id}

    results: dict[str, dict] = {}
    await asyncio.gather(
        _post_on_its_own_connection("worker_1", results),
        _post_on_its_own_connection("worker_2", results),
    )

    assert set(results) == {"worker_1", "worker_2"}
    assert results["worker_1"]["outcome"] == "committed", results
    assert results["worker_2"]["outcome"] == "committed", results
    # Both workers must resolve to the *same* entry — one genuinely
    # inserted it, the other recovered it via the IntegrityError path.
    assert results["worker_1"]["entry_id"] == results["worker_2"]["entry_id"]

    async with async_session_maker() as verify_db:
        count = await _count_entries(verify_db, idempotency_key)
    assert count == 1
