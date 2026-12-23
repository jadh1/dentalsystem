"""AccountRoutingService — deterministic locking, complete method-routing
table (financial architecture program, F6, Task 9).

``resolve_account`` picks the ``TreasuryAccount`` a confirmed movement
should post against: a caller-authorized explicit override, or automatic
routing by (clinic_id, kind, currency) that creates a default account
just-in-time when none exists yet. ``test_concurrent_default_creation_
yields_exactly_one_account`` is the real two-connection proof that the
``_create_default_account`` advisory lock actually prevents two
concurrent callers from creating two competing defaults — same pattern
as ``tests/test_budget_number_lock.py``: a session's write is left
*uncommitted* while a second session's write is started, so the second
genuinely has to block on the first's held lock rather than merely
racing it.
"""

from __future__ import annotations

import asyncio
from uuid import uuid4

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth.models import Clinic
from app.database import async_session_maker
from app.modules.payments.models import PAYMENT_METHODS
from app.modules.treasury.routing import METHOD_TO_KIND, list_eligible_accounts, resolve_account
from app.modules.treasury.service import TreasuryService


@pytest.mark.asyncio
async def test_zero_accounts_creates_one_default_and_flags_it(
    db_session: AsyncSession, test_clinic: Clinic
):
    account = await resolve_account(db_session, test_clinic.id, "cash", "USD")
    await db_session.commit()

    assert account.clinic_id == test_clinic.id
    assert account.kind == "cash"
    assert account.currency == "USD"
    assert account.is_default is True
    assert account.is_active is True

    eligible = await list_eligible_accounts(db_session, test_clinic.id, "cash", "USD")
    assert [a.id for a in eligible] == [account.id]


@pytest.mark.asyncio
async def test_one_eligible_account_is_auto_selected(db_session: AsyncSession, test_clinic: Clinic):
    created = await TreasuryService.create_account(
        db_session,
        test_clinic.id,
        {"name": "Banco principal", "kind": "bank", "currency": "EUR"},
    )
    await db_session.commit()

    resolved = await resolve_account(db_session, test_clinic.id, "bank", "EUR")

    assert resolved.id == created.id
    eligible = await list_eligible_accounts(db_session, test_clinic.id, "bank", "EUR")
    assert len(eligible) == 1


@pytest.mark.asyncio
async def test_multiple_eligible_accounts_returns_the_flagged_default(
    db_session: AsyncSession, test_clinic: Clinic
):
    non_default = await TreasuryService.create_account(
        db_session,
        test_clinic.id,
        {"name": "Caja secundaria", "kind": "cash", "currency": "USD"},
    )
    default = await TreasuryService.create_account(
        db_session,
        test_clinic.id,
        {
            "name": "Caja principal",
            "kind": "cash",
            "currency": "USD",
            "is_default": True,
        },
    )
    await db_session.commit()

    resolved = await resolve_account(db_session, test_clinic.id, "cash", "USD")

    assert resolved.id == default.id
    assert resolved.id != non_default.id


@pytest.mark.asyncio
async def test_override_by_authorized_caller_is_honored(
    db_session: AsyncSession, test_clinic: Clinic
):
    default = await TreasuryService.create_account(
        db_session,
        test_clinic.id,
        {
            "name": "Caja principal",
            "kind": "cash",
            "currency": "USD",
            "is_default": True,
        },
    )
    target = await TreasuryService.create_account(
        db_session,
        test_clinic.id,
        {"name": "Caja de evento", "kind": "cash", "currency": "USD"},
    )
    await db_session.commit()

    resolved = await resolve_account(
        db_session,
        test_clinic.id,
        "cash",
        "USD",
        override_account_id=target.id,
        caller_can_override=True,
    )

    assert resolved.id == target.id
    assert resolved.id != default.id


@pytest.mark.asyncio
async def test_override_by_unauthorized_caller_is_rejected(
    db_session: AsyncSession, test_clinic: Clinic
):
    account = await TreasuryService.create_account(
        db_session, test_clinic.id, {"name": "Caja", "kind": "cash", "currency": "USD"}
    )
    await db_session.commit()

    with pytest.raises(ValueError):
        await resolve_account(
            db_session,
            test_clinic.id,
            "cash",
            "USD",
            override_account_id=account.id,
            caller_can_override=False,
        )


@pytest.mark.asyncio
async def test_override_of_inactive_account_is_rejected(
    db_session: AsyncSession, test_clinic: Clinic
):
    account = await TreasuryService.create_account(
        db_session,
        test_clinic.id,
        {"name": "Caja cerrada", "kind": "cash", "currency": "USD", "is_active": False},
    )
    await db_session.commit()

    with pytest.raises(ValueError):
        await resolve_account(
            db_session,
            test_clinic.id,
            "cash",
            "USD",
            override_account_id=account.id,
            caller_can_override=True,
        )


@pytest.mark.asyncio
async def test_override_of_another_clinics_account_is_rejected(
    db_session: AsyncSession, test_clinic: Clinic
):
    other_clinic = Clinic(id=uuid4(), name="Other Clinic", tax_id="B99999999")
    db_session.add(other_clinic)
    await db_session.flush()
    other_account = await TreasuryService.create_account(
        db_session,
        other_clinic.id,
        {"name": "Caja ajena", "kind": "cash", "currency": "USD"},
    )
    await db_session.commit()

    with pytest.raises(ValueError):
        await resolve_account(
            db_session,
            test_clinic.id,
            "cash",
            "USD",
            override_account_id=other_account.id,
            caller_can_override=True,
        )


@pytest.mark.asyncio
async def test_override_of_wrong_kind_or_currency_is_rejected(
    db_session: AsyncSession, test_clinic: Clinic
):
    account = await TreasuryService.create_account(
        db_session,
        test_clinic.id,
        {"name": "Caja USD", "kind": "cash", "currency": "USD"},
    )
    await db_session.commit()

    with pytest.raises(ValueError):
        await resolve_account(
            db_session,
            test_clinic.id,
            "bank",  # wrong kind
            "USD",
            override_account_id=account.id,
            caller_can_override=True,
        )

    with pytest.raises(ValueError):
        await resolve_account(
            db_session,
            test_clinic.id,
            "cash",
            "EUR",  # wrong currency
            override_account_id=account.id,
            caller_can_override=True,
        )


@pytest.mark.asyncio
async def test_concurrent_default_creation_yields_exactly_one_account(
    db_session: AsyncSession, test_clinic: Clinic
):
    """Two concurrent ``resolve_account`` calls for a clinic with zero
    eligible accounts must yield exactly one created-and-flagged-default
    account, never two.

    Real two-connection race, same shape as ``test_budget_number_lock
    .py::test_concurrent_creates_get_distinct_numbers``: the first
    session's write is deliberately left uncommitted (so its advisory
    lock is still held) while the second session's call is started on
    its own connection — the second genuinely blocks on
    ``pg_advisory_xact_lock`` until the first commits, rather than the
    two merely happening to run close together.
    """
    clinic_id = test_clinic.id
    # The clinic row itself must be visible to the two independent
    # connections below (they don't share db_session's transaction).
    await db_session.commit()

    async with async_session_maker() as first, async_session_maker() as second:
        one = await resolve_account(first, clinic_id, "cash", "USD")
        other = asyncio.create_task(resolve_account(second, clinic_id, "cash", "USD"))
        await asyncio.sleep(0.3)  # second reaches the advisory lock and blocks
        await first.commit()  # releases the lock; second's re-check now sees "one"
        two = await other
        await second.commit()

    assert one.id == two.id

    eligible = await list_eligible_accounts(db_session, clinic_id, "cash", "USD")
    assert len(eligible) == 1
    assert eligible[0].id == one.id
    assert eligible[0].is_default is True


def test_method_routing_table_covers_every_payment_method():
    missing = [method for method in PAYMENT_METHODS if method not in METHOD_TO_KIND]
    assert not missing, (
        f"payments.PAYMENT_METHODS has methods with no explicit treasury routing entry: "
        f"{missing} — every payment method must resolve to a TreasuryAccount.kind via "
        "METHOD_TO_KIND, documented per-method in routing.py's module docstring"
    )
    valid_kinds = {"cash", "bank", "card_clearing"}
    invalid = {m: k for m, k in METHOD_TO_KIND.items() if k not in valid_kinds}
    assert not invalid, f"METHOD_TO_KIND maps to a kind outside {valid_kinds}: {invalid}"
