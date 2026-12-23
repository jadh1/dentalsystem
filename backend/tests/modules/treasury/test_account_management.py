"""GET /treasury/accounts/eligible, PATCH /accounts/{id}/set-default, and the
card_clearing deactivation guard (financial architecture program, F6, Task 11).

``test_concurrent_set_default_yields_exactly_one_default`` is the real
two-connection proof that ``set_default_account``'s advisory lock (same
key shape as ``routing.py``'s ``_create_default_account``, Task 9) closes
the window where two concurrent callers could each clear-then-set and
leave two (or zero) accounts flagged ``is_default`` — same pattern as
``tests/modules/treasury/test_routing.py::
test_concurrent_default_creation_yields_exactly_one_account``: one
session's write is deliberately left uncommitted while a second session's
call is started on its own connection, so the second genuinely blocks on
``pg_advisory_xact_lock`` rather than merely racing the first.

The deactivation-guard tests insert a ``TreasuryEntry``/``FundConsumption``
directly (no public endpoint writes either yet — see ``models.py``'s own
docstrings) to exercise ``update_account``'s new inline balance check. That
check is a deliberate, documented duplication of what a later task's
``SettlementService.outstanding_clearing_balance`` will formalize (see
``TreasuryService.update_account``'s own comment) — not the final shape.
"""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime
from decimal import Decimal
from uuid import uuid4

import pytest
from fastapi import HTTPException
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth.models import Clinic
from app.database import async_session_maker
from app.modules.treasury.models import FundConsumption, TreasuryEntry
from app.modules.treasury.service import TreasuryService

# --- GET /accounts/eligible -------------------------------------------------


@pytest.mark.asyncio
async def test_eligible_excludes_inactive_and_cross_clinic_accounts(
    client, auth_headers, db_session: AsyncSession, test_clinic: Clinic
):
    active = await TreasuryService.create_account(
        db_session,
        test_clinic.id,
        {"name": "Caja activa", "kind": "cash", "currency": "USD"},
    )
    await TreasuryService.create_account(
        db_session,
        test_clinic.id,
        {"name": "Caja inactiva", "kind": "cash", "currency": "USD", "is_active": False},
    )
    other_clinic = Clinic(id=uuid4(), name="Other", tax_id="B9", address={}, settings={})
    db_session.add(other_clinic)
    await db_session.flush()
    await TreasuryService.create_account(
        db_session,
        other_clinic.id,
        {"name": "Caja ajena", "kind": "cash", "currency": "USD"},
    )
    # A different kind/currency in the same clinic must not leak in either.
    await TreasuryService.create_account(
        db_session,
        test_clinic.id,
        {"name": "Banco", "kind": "bank", "currency": "USD"},
    )
    await db_session.commit()

    res = await client.get(
        "/api/v1/treasury/accounts/eligible",
        params={"method": "cash", "currency": "USD"},
        headers=auth_headers,
    )
    assert res.status_code == 200
    names = {row["name"] for row in res.json()["data"]}
    assert names == {"Caja activa"}
    assert res.json()["data"][0]["id"] == str(active.id)


@pytest.mark.asyncio
async def test_eligible_unknown_method_is_422(client, auth_headers, test_clinic: Clinic):
    res = await client.get(
        "/api/v1/treasury/accounts/eligible",
        params={"method": "bitcoin", "currency": "USD"},
        headers=auth_headers,
    )
    assert res.status_code == 422


# --- PATCH /accounts/{id}/set-default --------------------------------------


@pytest.mark.asyncio
async def test_set_default_over_http_flips_the_flag(
    client, auth_headers, db_session: AsyncSession, test_clinic: Clinic
):
    first = await TreasuryService.create_account(
        db_session,
        test_clinic.id,
        {"name": "Caja 1", "kind": "cash", "currency": "USD", "is_default": True},
    )
    second = await TreasuryService.create_account(
        db_session,
        test_clinic.id,
        {"name": "Caja 2", "kind": "cash", "currency": "USD"},
    )
    await db_session.commit()

    res = await client.patch(
        f"/api/v1/treasury/accounts/{second.id}/set-default",
        headers=auth_headers,
    )
    assert res.status_code == 200
    assert res.json()["data"]["id"] == str(second.id)

    await db_session.refresh(first)
    await db_session.refresh(second)
    assert first.is_default is False
    assert second.is_default is True


@pytest.mark.asyncio
async def test_set_default_with_no_currency_is_rejected(
    db_session: AsyncSession, test_clinic: Clinic
):
    account = await TreasuryService.create_account(
        db_session, test_clinic.id, {"name": "Caja sin moneda", "kind": "cash"}
    )
    await db_session.commit()

    with pytest.raises(HTTPException) as exc:
        await TreasuryService.set_default_account(db_session, test_clinic.id, account.id)
    assert exc.value.status_code == 422


@pytest.mark.asyncio
async def test_concurrent_set_default_yields_exactly_one_default(
    db_session: AsyncSession, test_clinic: Clinic
):
    """Two concurrent ``set_default_account`` calls, each targeting a
    *different* account of the same (clinic, kind, currency), must leave
    exactly one of them ``is_default=True`` — never both, never neither.
    """
    clinic_id = test_clinic.id
    account_a = await TreasuryService.create_account(
        db_session,
        clinic_id,
        {"name": "Caja A", "kind": "cash", "currency": "USD", "is_default": True},
    )
    account_b = await TreasuryService.create_account(
        db_session,
        clinic_id,
        {"name": "Caja B", "kind": "cash", "currency": "USD"},
    )
    # Visible to the two independent connections below (they don't share
    # db_session's transaction).
    await db_session.commit()

    async with async_session_maker() as first, async_session_maker() as second:
        await TreasuryService.set_default_account(first, clinic_id, account_a.id)
        second_task = asyncio.create_task(
            TreasuryService.set_default_account(second, clinic_id, account_b.id)
        )
        await asyncio.sleep(0.3)  # second reaches the advisory lock and blocks
        await first.commit()  # releases the lock; second proceeds and sees it
        await second_task
        await second.commit()

    async with async_session_maker() as fresh:
        rows = await TreasuryService.list_accounts(fresh, clinic_id)
        defaults = [r for r in rows if r.kind == "cash" and r.currency == "USD" and r.is_default]
        assert len(defaults) == 1
        assert defaults[0].id == account_b.id


# --- Deactivation guard (card_clearing outstanding balance) ----------------


@pytest.mark.asyncio
async def test_deactivating_card_clearing_with_outstanding_balance_is_409(
    db_session: AsyncSession, test_clinic: Clinic
):
    account = await TreasuryService.create_account(
        db_session,
        test_clinic.id,
        {"name": "Clearing", "kind": "card_clearing", "currency": "USD"},
    )
    await db_session.flush()
    pending = TreasuryEntry(
        clinic_id=test_clinic.id,
        account_id=account.id,
        group_id=uuid4(),
        kind="transfer_in",
        amount=Decimal("50.000"),
        at=datetime.now(UTC),
        status="pending",
    )
    db_session.add(pending)
    await db_session.commit()

    with pytest.raises(HTTPException) as exc:
        await TreasuryService.update_account(db_session, account, {"is_active": False})
    assert exc.value.status_code == 409


@pytest.mark.asyncio
async def test_deactivating_card_clearing_with_zero_pending_entries_succeeds(
    db_session: AsyncSession, test_clinic: Clinic
):
    account = await TreasuryService.create_account(
        db_session,
        test_clinic.id,
        {"name": "Clearing limpia", "kind": "card_clearing", "currency": "USD"},
    )
    await db_session.commit()

    updated = await TreasuryService.update_account(db_session, account, {"is_active": False})
    await db_session.commit()
    assert updated.is_active is False


@pytest.mark.asyncio
async def test_deactivating_card_clearing_fully_consumed_succeeds(
    db_session: AsyncSession, test_clinic: Clinic
):
    account = await TreasuryService.create_account(
        db_session,
        test_clinic.id,
        {"name": "Clearing consumida", "kind": "card_clearing", "currency": "USD"},
    )
    await db_session.flush()
    pending = TreasuryEntry(
        clinic_id=test_clinic.id,
        account_id=account.id,
        group_id=uuid4(),
        kind="transfer_in",
        amount=Decimal("75.000"),
        at=datetime.now(UTC),
        status="pending",
    )
    db_session.add(pending)
    await db_session.flush()
    consumption = FundConsumption(
        clinic_id=test_clinic.id,
        source_entry_id=pending.id,
        consumer_type="settlement",
        consumer_id=uuid4(),
        amount=Decimal("75.000"),
        consumed_at=datetime.now(UTC),
    )
    db_session.add(consumption)
    await db_session.commit()

    updated = await TreasuryService.update_account(db_session, account, {"is_active": False})
    await db_session.commit()
    assert updated.is_active is False


@pytest.mark.asyncio
async def test_deactivating_non_card_clearing_account_is_unaffected_by_the_guard(
    db_session: AsyncSession, test_clinic: Clinic
):
    """A bank account's balance is irrelevant to this guard — only
    ``kind == 'card_clearing'`` triggers the outstanding-balance check.
    Existing deactivation behavior (always allowed) is preserved.
    """
    account = await TreasuryService.create_account(
        db_session, test_clinic.id, {"name": "Banco", "kind": "bank", "currency": "USD"}
    )
    await db_session.flush()
    # Even with a "pending" entry sitting against it, a non-card_clearing
    # account must not be blocked from deactivating.
    pending = TreasuryEntry(
        clinic_id=test_clinic.id,
        account_id=account.id,
        group_id=uuid4(),
        kind="transfer_in",
        amount=Decimal("999.000"),
        at=datetime.now(UTC),
        status="pending",
    )
    db_session.add(pending)
    await db_session.commit()

    updated = await TreasuryService.update_account(db_session, account, {"is_active": False})
    await db_session.commit()
    assert updated.is_active is False
