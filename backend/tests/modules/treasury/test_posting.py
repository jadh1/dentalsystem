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

from datetime import UTC, datetime
from decimal import Decimal
from uuid import uuid4

import pytest
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth.models import Clinic
from app.modules.treasury.models import TreasuryEntry
from app.modules.treasury.posting import post_payment_recorded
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
