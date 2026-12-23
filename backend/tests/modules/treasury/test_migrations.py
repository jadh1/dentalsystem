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
import pytest_asyncio
from sqlalchemy import func, select, text
from sqlalchemy.exc import DBAPIError, IntegrityError, StatementError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth.models import Clinic, User
from app.modules.treasury.models import (
    CardSettlement,
    FundConsumption,
    TreasuryAccount,
    TreasuryEntry,
)
from app.modules.treasury.service import TreasuryService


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


# --- tre_0008: CardSettlement + the general fund_consumptions ledger ---
#
# **Why the ``fund_consumptions`` bounds trigger is installed by a fixture
# here instead of being assumed present**: ``db_session`` builds its schema
# via ``Base.metadata.create_all()`` (ORM reflection), which has no notion
# of a raw-SQL Postgres function/trigger created inside an Alembic
# migration's ``op.execute(...)`` — exactly the trap documented at length
# in ``tests/test_organization_currency_concurrency.py`` (its first version
# "passed" while the trigger never fired at all). Rather than pay the
# ``alembic_roundtrip`` subprocess cost for every one of these, the
# ``fund_consumption_trigger`` fixture below executes the **migration's own
# DDL strings, imported from the migration module itself** — one source of
# truth, no re-typed copy that could drift from what actually ships. The
# real migrated schema is still covered by the ``alembic_roundtrip``-marked
# ``test_alembic_model_parity.py`` / ``test_uninstall_roundtrip.py``.


@pytest_asyncio.fixture
async def fund_consumption_trigger(db_session: AsyncSession):
    """Install ``fn_check_fund_consumption_bounds()`` + its BEFORE INSERT
    trigger on this test's own ``create_all()``-built database, using the
    exact DDL ``tre_0008`` ships."""
    from app.modules.treasury.migrations.versions.tre_0008_settlements import (
        FUND_CONSUMPTION_BOUNDS_FUNCTION_SQL,
        FUND_CONSUMPTION_BOUNDS_TRIGGER_SQL,
    )

    await db_session.execute(text(FUND_CONSUMPTION_BOUNDS_FUNCTION_SQL))
    await db_session.execute(
        text("DROP TRIGGER IF EXISTS trg_check_fund_consumption_bounds ON fund_consumptions")
    )
    await db_session.execute(text(FUND_CONSUMPTION_BOUNDS_TRIGGER_SQL))
    await db_session.commit()


async def _make_user(db_session: AsyncSession) -> User:
    user = User(
        email=f"settlement-{uuid4().hex[:12]}@example.com",
        password_hash="x",
        first_name="Set",
        last_name="Tler",
    )
    db_session.add(user)
    await db_session.flush()
    return user


async def _make_clinic(db_session: AsyncSession, name: str) -> Clinic:
    clinic = Clinic(
        name=name,
        tax_id=f"B{uuid4().int % 10**8:08d}",
        address={"street": "Test St", "city": "Beirut"},
        settings={},
        timezone="Asia/Beirut",
    )
    db_session.add(clinic)
    await db_session.flush()
    return clinic


async def _make_settlement(
    db_session: AsyncSession,
    clinic: Clinic,
    *,
    gross: str,
    fee: str,
    net: str,
    fee_reversed: str = "0",
) -> CardSettlement:
    clearing = TreasuryAccount(
        clinic_id=clinic.id, name=f"Clearing {uuid4()}", kind="card_clearing", currency="USD"
    )
    bank = TreasuryAccount(clinic_id=clinic.id, name=f"Bank {uuid4()}", kind="bank", currency="USD")
    db_session.add_all([clearing, bank])
    user = await _make_user(db_session)
    await db_session.flush()
    return CardSettlement(
        clinic_id=clinic.id,
        card_clearing_account_id=clearing.id,
        bank_account_id=bank.id,
        currency="USD",
        gross_amount=Decimal(gross),
        fee_amount=Decimal(fee),
        net_amount=Decimal(net),
        fee_reversed_amount=Decimal(fee_reversed),
        idempotency_key=f"settle-{uuid4().hex[:16]}",
        settled_at=datetime.now(UTC),
        confirmed_by=user.id,
        status="confirmed",
    )


async def _make_entry(
    db_session: AsyncSession,
    clinic: Clinic,
    *,
    amount: str,
    status: str = "pending",
    source_type: str | None = "payment",
    kind: str = "transfer_in",
) -> TreasuryEntry:
    account = await _make_account(db_session, clinic)
    entry = TreasuryEntry(
        clinic_id=clinic.id,
        account_id=account.id,
        group_id=uuid4(),
        kind=kind,
        amount=Decimal(amount),
        at=datetime.now(UTC),
        status=status,
        source_type=source_type,
        source_id=uuid4() if source_type else None,
    )
    db_session.add(entry)
    await db_session.flush()
    return entry


@pytest.mark.asyncio
async def test_card_settlement_totals_check_rejects_mismatched_triple(
    db_session: AsyncSession, test_clinic: Clinic
):
    """``gross_amount = fee_amount + net_amount`` is the settlement's own
    conservation rule — 100 = 3 + 95 is arithmetically wrong (97 ≠ 100) and
    must be rejected by ``ck_card_settlements_totals``, not silently
    stored."""
    settlement = await _make_settlement(
        db_session, test_clinic, gross="100.000", fee="3.000", net="95.000"
    )
    db_session.add(settlement)
    with pytest.raises(IntegrityError):
        await db_session.commit()


@pytest.mark.asyncio
async def test_card_settlement_totals_check_accepts_an_exact_triple(
    db_session: AsyncSession, test_clinic: Clinic
):
    """The same CHECK must not over-reject: 100.000 = 2.750 + 97.250 is
    exact at the real ``Numeric(13, 3)`` precision boundary."""
    settlement = await _make_settlement(
        db_session, test_clinic, gross="100.000", fee="2.750", net="97.250"
    )
    db_session.add(settlement)
    await db_session.commit()
    settlement_id = settlement.id
    db_session.expire_all()

    reloaded = (
        await db_session.execute(select(CardSettlement).where(CardSettlement.id == settlement_id))
    ).scalar_one()
    assert reloaded.gross_amount == Decimal("100.000")
    assert reloaded.fee_amount == Decimal("2.750")
    assert reloaded.net_amount == Decimal("97.250")
    assert reloaded.reversed_amount == Decimal("0")
    assert reloaded.fee_reversed_amount == Decimal("0")
    assert reloaded.reversal_type is None


@pytest.mark.asyncio
async def test_card_settlement_fee_reversed_cannot_exceed_fee_amount(
    db_session: AsyncSession, test_clinic: Clinic
):
    """A processor can hand back at most the fee it actually charged —
    ``fee_reversed_amount <= fee_amount``."""
    settlement = await _make_settlement(
        db_session,
        test_clinic,
        gross="100.000",
        fee="2.750",
        net="97.250",
        fee_reversed="2.751",
    )
    db_session.add(settlement)
    with pytest.raises(IntegrityError):
        await db_session.commit()


@pytest.mark.asyncio
async def test_card_settlement_reversal_idempotency_key_is_unique(
    db_session: AsyncSession, test_clinic: Clinic
):
    """What makes a *repeated reversal request* idempotent — a second
    settlement reusing the same ``reversal_idempotency_key`` must be
    rejected outright."""
    key = f"reverse-{uuid4().hex[:16]}"
    first = await _make_settlement(
        db_session, test_clinic, gross="10.000", fee="0.000", net="10.000"
    )
    first.reversal_idempotency_key = key
    db_session.add(first)
    await db_session.commit()

    second = await _make_settlement(
        db_session, test_clinic, gross="10.000", fee="0.000", net="10.000"
    )
    second.reversal_idempotency_key = key
    db_session.add(second)
    with pytest.raises(IntegrityError):
        await db_session.commit()


@pytest.mark.asyncio
async def test_settlement_with_two_fund_consumptions_summing_to_gross_round_trips(
    db_session: AsyncSession, test_clinic: Clinic, fund_consumption_trigger
):
    """The real shape a settlement takes: one settlement drawing down two
    separate pending card entries whose amounts sum exactly to its
    ``gross_amount`` (60.000 + 40.000 = 100.000)."""
    settlement = await _make_settlement(
        db_session, test_clinic, gross="100.000", fee="2.750", net="97.250"
    )
    db_session.add(settlement)
    first = await _make_entry(db_session, test_clinic, amount="60.000")
    second = await _make_entry(db_session, test_clinic, amount="40.000")
    await db_session.commit()

    db_session.add_all(
        [
            FundConsumption(
                clinic_id=test_clinic.id,
                source_entry_id=first.id,
                consumer_type="settlement",
                consumer_id=settlement.id,
                amount=Decimal("60.000"),
                consumed_at=datetime.now(UTC),
            ),
            FundConsumption(
                clinic_id=test_clinic.id,
                source_entry_id=second.id,
                consumer_type="settlement",
                consumer_id=settlement.id,
                amount=Decimal("40.000"),
                consumed_at=datetime.now(UTC),
            ),
        ]
    )
    await db_session.commit()
    settlement_id = settlement.id
    db_session.expire_all()

    rows = (
        (
            await db_session.execute(
                select(FundConsumption).where(FundConsumption.consumer_id == settlement_id)
            )
        )
        .scalars()
        .all()
    )
    assert len(rows) == 2
    assert sum(row.amount for row in rows) == Decimal("100.000")


@pytest.mark.asyncio
async def test_fund_consumption_cannot_exceed_source_entry_amount(
    db_session: AsyncSession, test_clinic: Clinic, fund_consumption_trigger
):
    """The core financial invariant: a 100.000 source entry can fund 60.000
    plus 40.000 exactly, but never a further 0.001 — the trigger must
    refuse the over-consumption rather than let the ledger go negative."""
    entry = await _make_entry(db_session, test_clinic, amount="100.000")
    await db_session.commit()

    db_session.add(
        FundConsumption(
            clinic_id=test_clinic.id,
            source_entry_id=entry.id,
            consumer_type="settlement",
            consumer_id=uuid4(),
            amount=Decimal("60.000"),
            consumed_at=datetime.now(UTC),
        )
    )
    await db_session.commit()
    db_session.add(
        FundConsumption(
            clinic_id=test_clinic.id,
            source_entry_id=entry.id,
            consumer_type="settlement",
            consumer_id=uuid4(),
            amount=Decimal("40.000"),
            consumed_at=datetime.now(UTC),
        )
    )
    await db_session.commit()

    db_session.add(
        FundConsumption(
            clinic_id=test_clinic.id,
            source_entry_id=entry.id,
            consumer_type="refund",
            consumer_id=uuid4(),
            amount=Decimal("0.001"),
            consumed_at=datetime.now(UTC),
        )
    )
    with pytest.raises(DBAPIError, match="over-consumption"):
        await db_session.commit()


@pytest.mark.asyncio
async def test_negative_consumption_restores_availability_exactly(
    db_session: AsyncSession, test_clinic: Clinic, fund_consumption_trigger
):
    """A +145.000 consumption followed by a -145.000 reversal must leave the
    source entry's remaining availability exactly 145.000 again — proven by
    the signed sum being exactly ``Decimal("0")`` and by a fresh 145.000
    consumption (the full original amount) then being accepted, which is
    only possible if nothing was lost to rounding."""
    entry = await _make_entry(db_session, test_clinic, amount="145.000")
    await db_session.commit()
    settlement_id = uuid4()

    db_session.add(
        FundConsumption(
            clinic_id=test_clinic.id,
            source_entry_id=entry.id,
            consumer_type="settlement",
            consumer_id=settlement_id,
            amount=Decimal("145.000"),
            consumed_at=datetime.now(UTC),
        )
    )
    await db_session.commit()

    db_session.add(
        FundConsumption(
            clinic_id=test_clinic.id,
            source_entry_id=entry.id,
            consumer_type="settlement_reversal",
            consumer_id=settlement_id,
            amount=Decimal("-145.000"),
            consumed_at=datetime.now(UTC),
        )
    )
    await db_session.commit()

    consumed = (
        await db_session.execute(
            select(func.coalesce(func.sum(FundConsumption.amount), 0)).where(
                FundConsumption.source_entry_id == entry.id
            )
        )
    ).scalar_one()
    assert consumed == Decimal("0")

    # Independently computed expectation: original 145.000 - net consumed
    # 0.000 = 145.000 available, so a full 145.000 draw must be accepted.
    db_session.add(
        FundConsumption(
            clinic_id=test_clinic.id,
            source_entry_id=entry.id,
            consumer_type="refund",
            consumer_id=uuid4(),
            amount=Decimal("145.000"),
            consumed_at=datetime.now(UTC),
        )
    )
    await db_session.commit()


@pytest.mark.asyncio
async def test_restoring_more_than_was_consumed_is_rejected(
    db_session: AsyncSession, test_clinic: Clinic, fund_consumption_trigger
):
    """The trigger's upper bound: a lone negative consumption would make
    remaining availability *exceed* the source entry's own amount — money
    conjured from nothing."""
    entry = await _make_entry(db_session, test_clinic, amount="145.000")
    await db_session.commit()

    db_session.add(
        FundConsumption(
            clinic_id=test_clinic.id,
            source_entry_id=entry.id,
            consumer_type="settlement_reversal",
            consumer_id=uuid4(),
            amount=Decimal("-0.001"),
            consumed_at=datetime.now(UTC),
        )
    )
    with pytest.raises(DBAPIError, match="over-restoration"):
        await db_session.commit()


@pytest.mark.asyncio
async def test_consumption_against_a_fee_outflow_entry_is_rejected(
    db_session: AsyncSession, test_clinic: Clinic, fund_consumption_trigger
):
    """An entry that is neither ``status='pending'`` nor
    ``source_type='settlement'`` is not a fund anything may draw down — a
    confirmed fee outflow / plain correction is money already spent, not
    money waiting to be settled."""
    entry = await _make_entry(
        db_session,
        test_clinic,
        amount="2.750",
        status="confirmed",
        source_type="expense",
        kind="correction_out",
    )
    await db_session.commit()

    db_session.add(
        FundConsumption(
            clinic_id=test_clinic.id,
            source_entry_id=entry.id,
            consumer_type="refund",
            consumer_id=uuid4(),
            amount=Decimal("1.000"),
            consumed_at=datetime.now(UTC),
        )
    )
    with pytest.raises(DBAPIError, match="not consumable"):
        await db_session.commit()


@pytest.mark.asyncio
async def test_consumption_against_a_confirmed_entry_with_no_source_type_is_rejected(
    db_session: AsyncSession, test_clinic: Clinic, fund_consumption_trigger
):
    """The NULL half of the same rule — ``source_type IS NULL`` must fail
    the direction check too, not slip through on SQL three-valued logic
    (``NOT (false OR NULL)`` is ``NULL``, which an ``IF`` would silently
    treat as "don't raise")."""
    entry = await _make_entry(
        db_session,
        test_clinic,
        amount="10.000",
        status="confirmed",
        source_type=None,
        kind="opening",
    )
    await db_session.commit()

    db_session.add(
        FundConsumption(
            clinic_id=test_clinic.id,
            source_entry_id=entry.id,
            consumer_type="refund",
            consumer_id=uuid4(),
            amount=Decimal("1.000"),
            consumed_at=datetime.now(UTC),
        )
    )
    with pytest.raises(DBAPIError, match="not consumable"):
        await db_session.commit()


@pytest.mark.asyncio
async def test_consumption_against_a_settlements_own_bank_leg_is_accepted(
    db_session: AsyncSession, test_clinic: Clinic, fund_consumption_trigger
):
    """The one case the OR-condition exists for: a settlement's own
    bank-inflow leg is real, settled money (``status='confirmed'`` forever,
    never ``'pending'``) and is still a fund a later refund may draw
    against — identified by ``source_type='settlement'``."""
    entry = await _make_entry(
        db_session,
        test_clinic,
        amount="97.250",
        status="confirmed",
        source_type="settlement",
        kind="transfer_in",
    )
    await db_session.commit()

    db_session.add(
        FundConsumption(
            clinic_id=test_clinic.id,
            source_entry_id=entry.id,
            consumer_type="refund",
            consumer_id=uuid4(),
            amount=Decimal("97.250"),
            consumed_at=datetime.now(UTC),
        )
    )
    await db_session.commit()

    consumed = (
        await db_session.execute(
            select(func.coalesce(func.sum(FundConsumption.amount), 0)).where(
                FundConsumption.source_entry_id == entry.id
            )
        )
    ).scalar_one()
    assert consumed == Decimal("97.250")


@pytest.mark.asyncio
async def test_cross_clinic_consumption_is_rejected(
    db_session: AsyncSession, test_clinic: Clinic, fund_consumption_trigger
):
    """Tenant isolation, enforced in the database itself: a consumption row
    stamped with clinic B cannot draw down a source entry belonging to
    clinic A."""
    other_clinic = await _make_clinic(db_session, f"Other Clinic {uuid4().hex[:8]}")
    entry = await _make_entry(db_session, test_clinic, amount="100.000")
    await db_session.commit()

    db_session.add(
        FundConsumption(
            clinic_id=other_clinic.id,
            source_entry_id=entry.id,
            consumer_type="settlement",
            consumer_id=uuid4(),
            amount=Decimal("10.000"),
            consumed_at=datetime.now(UTC),
        )
    )
    with pytest.raises(DBAPIError, match="does not match"):
        await db_session.commit()


@pytest.mark.asyncio
async def test_duplicate_consumer_for_the_same_source_is_rejected_by_the_unique_constraint(
    db_session: AsyncSession, test_clinic: Clinic, fund_consumption_trigger
):
    """What stops a duplicate event delivery from double-consuming the same
    source for the same consumer: ``UNIQUE(source_entry_id, consumer_type,
    consumer_id)``."""
    entry = await _make_entry(db_session, test_clinic, amount="100.000")
    await db_session.commit()
    consumer_id = uuid4()

    db_session.add(
        FundConsumption(
            clinic_id=test_clinic.id,
            source_entry_id=entry.id,
            consumer_type="settlement",
            consumer_id=consumer_id,
            amount=Decimal("10.000"),
            consumed_at=datetime.now(UTC),
        )
    )
    await db_session.commit()

    db_session.add(
        FundConsumption(
            clinic_id=test_clinic.id,
            source_entry_id=entry.id,
            consumer_type="settlement",
            consumer_id=consumer_id,
            amount=Decimal("10.000"),
            consumed_at=datetime.now(UTC),
        )
    )
    with pytest.raises(IntegrityError):
        await db_session.commit()


@pytest.mark.asyncio
async def test_invalid_consumer_type_is_rejected_by_check_constraint(
    db_session: AsyncSession, test_clinic: Clinic, fund_consumption_trigger
):
    entry = await _make_entry(db_session, test_clinic, amount="100.000")
    await db_session.commit()

    db_session.add(
        FundConsumption(
            clinic_id=test_clinic.id,
            source_entry_id=entry.id,
            consumer_type="bogus",
            consumer_id=uuid4(),
            amount=Decimal("10.000"),
            consumed_at=datetime.now(UTC),
        )
    )
    with pytest.raises(IntegrityError):
        await db_session.commit()


# --- tre_0009: cross-currency transfer fields (fx_rate/counter_amount/counter_currency) ---


@pytest.mark.asyncio
async def test_cross_currency_transfer_fields_round_trip_on_both_legs(
    db_session: AsyncSession, test_clinic: Clinic
):
    """A cross-currency transfer's two legs (``transfer_out`` on the USD
    account, ``transfer_in`` on the LBP account) each record the *other*
    currency's own rate/amount on themselves. ``fx_rate`` is asserted at a
    genuine 6-decimal value (``89.750000``) to prove the real
    ``Numeric(18, 6)`` width, not just that the column exists and accepts a
    round number; ``counter_amount`` is the other leg's own money amount at
    this table's existing ``Numeric(13, 3)`` precision; ``counter_currency``
    is a bare ISO 4217 code."""
    account_usd = await _make_account(db_session, test_clinic)
    account_lbp = await _make_account(db_session, test_clinic)
    group_id = uuid4()

    leg_out = TreasuryEntry(
        clinic_id=test_clinic.id,
        account_id=account_usd.id,
        group_id=group_id,
        kind="transfer_out",
        amount=Decimal("100.000"),
        at=datetime.now(UTC),
        fx_rate=Decimal("89.750000"),
        counter_amount=Decimal("8975.000"),
        counter_currency="LBP",
    )
    leg_in = TreasuryEntry(
        clinic_id=test_clinic.id,
        account_id=account_lbp.id,
        group_id=group_id,
        kind="transfer_in",
        amount=Decimal("8975.000"),
        at=datetime.now(UTC),
        fx_rate=Decimal("89.750000"),
        counter_amount=Decimal("100.000"),
        counter_currency="USD",
    )
    db_session.add_all([leg_out, leg_in])
    await db_session.commit()
    leg_out_id, leg_in_id = leg_out.id, leg_in.id
    db_session.expire_all()

    reloaded_out = await _reload_entry(db_session, leg_out_id)
    reloaded_in = await _reload_entry(db_session, leg_in_id)

    assert reloaded_out.fx_rate == Decimal("89.750000")
    assert reloaded_out.counter_amount == Decimal("8975.000")
    assert reloaded_out.counter_currency == "LBP"

    assert reloaded_in.fx_rate == Decimal("89.750000")
    assert reloaded_in.counter_amount == Decimal("100.000")
    assert reloaded_in.counter_currency == "USD"


@pytest.mark.asyncio
async def test_cross_currency_transfer_fields_default_to_none(
    db_session: AsyncSession, test_clinic: Clinic
):
    """An ordinary same-currency entry — every pre-``tre_0009`` insert path,
    which never mentions these columns — must read back ``NULL`` on all
    three, not some non-nullable default."""
    entry = await _make_entry(db_session, test_clinic, amount="50.000", source_type=None)
    await db_session.commit()
    entry_id = entry.id
    db_session.expire_all()

    reloaded = await _reload_entry(db_session, entry_id)
    assert reloaded.fx_rate is None
    assert reloaded.counter_amount is None
    assert reloaded.counter_currency is None


# --- tre_0010: widen ck_treasury_entries_kind to add 'payment_in' ----------


@pytest.mark.asyncio
async def test_payment_in_kind_is_accepted_by_the_widened_check_constraint(
    db_session: AsyncSession, test_clinic: Clinic
):
    """Found while implementing F6 Task 12's ``post_payment_recorded``
    (``treasury/posting.py``): ``ck_treasury_entries_kind`` only allowed
    the five pre-existing values before ``tre_0010`` — inserting a
    payment-posting entry with any of them would have been semantically
    wrong (a payment is not a manual correction or an opening balance).
    This asserts the new value round-trips through the real CHECK
    constraint, independent of ``posting.py``'s own test coverage."""
    account = await _make_account(db_session, test_clinic)
    entry = TreasuryEntry(
        clinic_id=test_clinic.id,
        account_id=account.id,
        group_id=uuid4(),
        kind="payment_in",
        amount=Decimal("25.000"),
        at=datetime.now(UTC),
        status="confirmed",
        source_type="payment",
        source_id=uuid4(),
    )
    db_session.add(entry)
    await db_session.commit()
    entry_id = entry.id
    db_session.expire_all()

    reloaded = await _reload_entry(db_session, entry_id)
    assert reloaded.kind == "payment_in"


@pytest.mark.asyncio
async def test_bogus_kind_is_still_rejected_after_the_tre_0010_widening(
    db_session: AsyncSession, test_clinic: Clinic
):
    """Companion to the acceptance test above — widening the CHECK to add
    one real value must not have accidentally loosened it into accepting
    anything. Deliberately independent of the pre-existing
    ``test_invalid_kind_is_rejected_by_check_constraint`` (same fixture
    shape, re-asserted here so this migration's own test block stands on
    its own)."""
    account = await _make_account(db_session, test_clinic)
    entry = TreasuryEntry(
        clinic_id=test_clinic.id,
        account_id=account.id,
        group_id=uuid4(),
        kind="not_a_real_kind",
        amount=Decimal("10.000"),
        at=datetime.now(UTC),
    )
    db_session.add(entry)
    with pytest.raises(IntegrityError):
        await db_session.commit()


# --- tre_0011: widen ck_treasury_entries_kind to add 'payment_out' ---------


@pytest.mark.asyncio
async def test_payment_out_kind_is_accepted_by_the_widened_check_constraint(
    db_session: AsyncSession, test_clinic: Clinic
):
    """``tre_0010`` added ``payment_in`` and explicitly deferred its
    symmetric outflow to F6 Task 13 (``post_payment_refunded``'s refund
    funding legs). ``tre_0011`` is that value: a refund outflow is
    neither half of a ``transfer`` pair (no matching inflow leg exists —
    the money leaves the clinic) nor a ``correction_out`` (which means
    "the ledger was recorded wrongly"). Asserts the new value
    round-trips through the real CHECK constraint, independent of
    ``posting.py``'s own test coverage."""
    account = await _make_account(db_session, test_clinic)
    entry = TreasuryEntry(
        clinic_id=test_clinic.id,
        account_id=account.id,
        group_id=uuid4(),
        kind="payment_out",
        amount=Decimal("25.000"),
        at=datetime.now(UTC),
        status="confirmed",
        source_type="refund",
        source_id=uuid4(),
    )
    db_session.add(entry)
    await db_session.commit()
    entry_id = entry.id
    db_session.expire_all()

    reloaded = await _reload_entry(db_session, entry_id)
    assert reloaded.kind == "payment_out"


@pytest.mark.asyncio
async def test_payment_out_counts_as_an_outflow_in_the_derived_balance(
    db_session: AsyncSession, test_clinic: Clinic
):
    """The half of ``tre_0011`` that a CHECK-constraint test alone would
    miss. ``TreasuryService.balances()`` derives its negative-kind list
    from ``_SIGN``, so a ``payment_out`` missing from that dict would be
    summed as a **positive** inflow — a refund would silently *increase*
    the account's balance. Worked example, computed by hand: a 100.000
    ``payment_in`` followed by a 25.000 ``payment_out`` on the same
    zero-opening-balance account must leave ``100.000 - 25.000 =
    75.000``, never 125.000."""
    account = await _make_account(db_session, test_clinic)
    for kind, amount in (("payment_in", "100.000"), ("payment_out", "25.000")):
        db_session.add(
            TreasuryEntry(
                clinic_id=test_clinic.id,
                account_id=account.id,
                group_id=uuid4(),
                kind=kind,
                amount=Decimal(amount),
                at=datetime.now(UTC),
                status="confirmed",
            )
        )
    await db_session.commit()

    balances = await TreasuryService.balances(db_session, test_clinic.id)
    assert balances[account.id] == Decimal("75.000")
