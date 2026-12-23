"""treasury tre_0006: ``TreasuryEntry.status``/``source_type``/``source_id``/
``origin_payment_id``, and the ``amount``/``opening_balance`` precision
widening from ``Numeric(12, 2)`` to ``Numeric(13, 3)``.

Drives the ORM models directly (via the shared ``db_session`` fixture,
which builds schema through ``Base.metadata.create_all()``) rather than
a real Alembic upgrade — this migration only adds plain columns and a
CHECK constraint, both of which ``create_all()`` renders identically to
the migration's own DDL (no raw-SQL trigger/function involved, unlike
tre_0002/tre_0005's currency-lock triggers, which do need the
``alembic_roundtrip`` real-migration path). See
``test_organization_currency_concurrency.py`` for why that distinction
matters and when the heavier path is actually required.
"""

from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal
from uuid import uuid4

import pytest
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError, StatementError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth.models import Clinic
from app.modules.treasury.models import TreasuryAccount, TreasuryEntry


async def _make_account(db_session: AsyncSession, clinic: Clinic) -> TreasuryAccount:
    account = TreasuryAccount(clinic_id=clinic.id, name=f"Caja {uuid4()}", kind="cash")
    db_session.add(account)
    await db_session.flush()
    return account


async def _reload_entry(db_session: AsyncSession, entry_id) -> TreasuryEntry:
    return (
        await db_session.execute(select(TreasuryEntry).where(TreasuryEntry.id == entry_id))
    ).scalar_one()


async def _reload_account(db_session: AsyncSession, account_id) -> TreasuryAccount:
    return (
        await db_session.execute(select(TreasuryAccount).where(TreasuryAccount.id == account_id))
    ).scalar_one()


@pytest.mark.asyncio
async def test_old_style_insert_defaults_status_to_confirmed(
    db_session: AsyncSession, test_clinic: Clinic
):
    """An insert that never mentions ``status`` (every pre-tre_0006 caller)
    must read back ``"confirmed"`` — the server-side default, not an
    ORM-side Python default that only applies to brand-new sessions."""
    account = await _make_account(db_session, test_clinic)
    entry = TreasuryEntry(
        clinic_id=test_clinic.id,
        account_id=account.id,
        group_id=uuid4(),
        kind="opening",
        amount=Decimal("100.00"),
        at=datetime.now(UTC),
    )
    db_session.add(entry)
    await db_session.commit()
    entry_id = entry.id
    db_session.expire_all()

    reloaded = await _reload_entry(db_session, entry_id)
    assert reloaded.status == "confirmed"


@pytest.mark.asyncio
async def test_source_type_source_id_origin_payment_id_accept_none(
    db_session: AsyncSession, test_clinic: Clinic
):
    account = await _make_account(db_session, test_clinic)
    entry = TreasuryEntry(
        clinic_id=test_clinic.id,
        account_id=account.id,
        group_id=uuid4(),
        kind="opening",
        amount=Decimal("50.00"),
        at=datetime.now(UTC),
    )
    db_session.add(entry)
    await db_session.commit()
    entry_id = entry.id
    db_session.expire_all()

    reloaded = await _reload_entry(db_session, entry_id)
    assert reloaded.source_type is None
    assert reloaded.source_id is None
    assert reloaded.origin_payment_id is None


@pytest.mark.asyncio
async def test_source_type_source_id_origin_payment_id_are_queryable(
    db_session: AsyncSession, test_clinic: Clinic
):
    """Not just nullable — settable and readable back exactly, the shape
    ``origin_payment_id`` lineage lookups depend on."""
    account = await _make_account(db_session, test_clinic)
    payment_id = uuid4()
    source_id = uuid4()
    entry = TreasuryEntry(
        clinic_id=test_clinic.id,
        account_id=account.id,
        group_id=uuid4(),
        kind="opening",
        amount=Decimal("50.00"),
        at=datetime.now(UTC),
        source_type="payment",
        source_id=source_id,
        origin_payment_id=payment_id,
    )
    db_session.add(entry)
    await db_session.commit()
    entry_id = entry.id
    db_session.expire_all()

    reloaded = await _reload_entry(db_session, entry_id)
    assert reloaded.source_type == "payment"
    assert reloaded.source_id == source_id
    assert reloaded.origin_payment_id == payment_id


@pytest.mark.asyncio
async def test_amount_precision_widened_to_13_3(db_session: AsyncSession, test_clinic: Clinic):
    """``Numeric(12, 2)`` would silently round ``12.345`` to ``12.35`` (or
    reject it outright under strict backends) — this is the test that
    actually proves the widening to ``Numeric(13, 3)`` took effect, not
    just that the column exists."""
    account = await _make_account(db_session, test_clinic)
    entry = TreasuryEntry(
        clinic_id=test_clinic.id,
        account_id=account.id,
        group_id=uuid4(),
        kind="opening",
        amount=Decimal("12.345"),
        at=datetime.now(UTC),
    )
    db_session.add(entry)
    await db_session.commit()
    entry_id = entry.id
    db_session.expire_all()

    reloaded = await _reload_entry(db_session, entry_id)
    assert reloaded.amount == Decimal("12.345")


@pytest.mark.asyncio
async def test_opening_balance_precision_widened_to_13_3(
    db_session: AsyncSession, test_clinic: Clinic
):
    account = TreasuryAccount(
        clinic_id=test_clinic.id,
        name=f"Banco {uuid4()}",
        kind="bank",
        opening_balance=Decimal("999.345"),
    )
    db_session.add(account)
    await db_session.commit()
    account_id = account.id
    db_session.expire_all()

    reloaded = await _reload_account(db_session, account_id)
    assert reloaded.opening_balance == Decimal("999.345")


@pytest.mark.asyncio
async def test_invalid_status_is_rejected_by_check_constraint(
    db_session: AsyncSession, test_clinic: Clinic
):
    account = await _make_account(db_session, test_clinic)
    entry = TreasuryEntry(
        clinic_id=test_clinic.id,
        account_id=account.id,
        group_id=uuid4(),
        kind="opening",
        amount=Decimal("10.00"),
        at=datetime.now(UTC),
        status="bogus",
    )
    db_session.add(entry)
    with pytest.raises((IntegrityError, StatementError)):
        await db_session.commit()
