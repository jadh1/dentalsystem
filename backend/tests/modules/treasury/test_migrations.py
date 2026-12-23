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
from sqlalchemy import select, text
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


# --- tre_0007: currency/is_default/card_clearing kind, NULL-safe uniqueness ---


@pytest.mark.asyncio
async def test_default_account_unique_index_is_actually_nulls_not_distinct(
    db_session: AsyncSession,
):
    """Proves ``postgresql_nulls_not_distinct=True`` actually reached the
    real DDL, via Postgres's own catalog (``pg_index.indnullsnotdistinct``,
    PG15+) — not by re-deriving the model's own definition.

    A data-level "two is_default=true rows, both currency=NULL" collision
    test (as originally planned) turns out to be structurally impossible
    to use as proof here: ``ck_treasury_accounts_default_requires_currency``
    (``NOT is_default OR currency IS NOT NULL``) already rejects a single
    such row — the very first insert fails on that CHECK before a second
    row could ever reach the unique index's NULL-handling branch. Confirmed
    directly: see
    ``test_is_default_without_currency_rejected_by_check_constraint``
    below, and the attempt that led here (first insert itself raised
    ``IntegrityError`` on the CHECK, never reaching a second insert).
    ``NULLS NOT DISTINCT`` is still correctly kept on the index — it keeps
    the index correct on its own terms even if the CHECK constraint were
    ever relaxed later — so this test verifies the flag landed in the real
    schema instead of silently no-op'ing.
    """
    row = (
        await db_session.execute(
            text(
                "SELECT indnullsnotdistinct FROM pg_index "
                "JOIN pg_class ON pg_class.oid = pg_index.indexrelid "
                "WHERE pg_class.relname = "
                "'uq_treasury_accounts_clinic_kind_currency_default'"
            )
        )
    ).scalar_one()
    assert row is True


@pytest.mark.asyncio
async def test_is_default_without_currency_rejected_by_check_constraint(
    db_session: AsyncSession, test_clinic: Clinic
):
    """An account can only become the routing default once its currency is
    resolved — ``is_default=True`` with ``currency=NULL`` must be rejected
    by ``ck_treasury_accounts_default_requires_currency``, independent of
    the unique-index test above (this fires even for a lone account with
    no sibling default at all)."""
    account = TreasuryAccount(
        clinic_id=test_clinic.id,
        name=f"Caja {uuid4()}",
        kind="cash",
        currency=None,
        is_default=True,
    )
    db_session.add(account)
    with pytest.raises(IntegrityError):
        await db_session.commit()


@pytest.mark.asyncio
async def test_second_default_same_clinic_kind_currency_rejected_by_unique_index(
    db_session: AsyncSession, test_clinic: Clinic
):
    """The one genuinely reachable case ``uq_treasury_accounts_clinic_kind_
    currency_default`` exists to enforce: two accounts, same ``clinic_id``/
    ``kind='cash'``/``currency='USD'``, both ``is_default=True`` — a real
    duplicate default, not a NULL-currency edge case. Unlike the NULL
    scenario (blocked upstream by
    ``ck_treasury_accounts_default_requires_currency`` before the index
    ever gets a chance to fire), both rows here pass that CHECK cleanly,
    so this is the test that actually proves the index *catches* the
    business rule it exists for ("at most one default account per
    clinic/kind/currency"), distinct from
    ``test_two_defaults_same_clinic_kind_different_currency_succeeds``
    (which only proves the index doesn't *over*-reject)."""
    first = TreasuryAccount(
        clinic_id=test_clinic.id,
        name=f"Caja USD {uuid4()}",
        kind="cash",
        currency="USD",
        is_default=True,
    )
    db_session.add(first)
    await db_session.commit()

    second = TreasuryAccount(
        clinic_id=test_clinic.id,
        name=f"Caja USD {uuid4()}",
        kind="cash",
        currency="USD",
        is_default=True,
    )
    db_session.add(second)
    with pytest.raises(IntegrityError):
        await db_session.commit()


@pytest.mark.asyncio
async def test_two_defaults_same_clinic_kind_different_currency_succeeds(
    db_session: AsyncSession, test_clinic: Clinic
):
    """A USD default and an LBP default can coexist for the same
    clinic/kind — proves the index is scoped by currency too, not just
    ``(clinic_id, kind)``."""
    usd_account = TreasuryAccount(
        clinic_id=test_clinic.id,
        name=f"Caja USD {uuid4()}",
        kind="cash",
        currency="USD",
        is_default=True,
    )
    db_session.add(usd_account)
    await db_session.commit()

    lbp_account = TreasuryAccount(
        clinic_id=test_clinic.id,
        name=f"Caja LBP {uuid4()}",
        kind="cash",
        currency="LBP",
        is_default=True,
    )
    db_session.add(lbp_account)
    await db_session.commit()
    lbp_account_id = lbp_account.id
    db_session.expire_all()

    reloaded = await _reload_account(db_session, lbp_account_id)
    assert reloaded.currency == "LBP"
    assert reloaded.is_default is True


@pytest.mark.asyncio
async def test_card_clearing_kind_is_accepted(db_session: AsyncSession, test_clinic: Clinic):
    """``card_clearing`` is the new third allowed value for ``kind``."""
    account = TreasuryAccount(
        clinic_id=test_clinic.id,
        name=f"Card clearing {uuid4()}",
        kind="card_clearing",
    )
    db_session.add(account)
    await db_session.commit()
    account_id = account.id
    db_session.expire_all()

    reloaded = await _reload_account(db_session, account_id)
    assert reloaded.kind == "card_clearing"


@pytest.mark.asyncio
async def test_invalid_kind_is_rejected_by_check_constraint(
    db_session: AsyncSession, test_clinic: Clinic
):
    account = TreasuryAccount(
        clinic_id=test_clinic.id,
        name=f"Bogus {uuid4()}",
        kind="bogus",
    )
    db_session.add(account)
    with pytest.raises(IntegrityError):
        await db_session.commit()
