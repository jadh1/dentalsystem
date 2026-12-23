"""``post_payment_refunded`` — the three-tier refund funding cascade
(financial architecture program, F6, Task 13).

**Why this file exists separately from ``test_posting.py``.** Task 12's
``post_payment_recorded`` posts exactly one entry from one payload. A
refund posting is a *multi-leg* operation whose legs depend on how much
of the payment's money is still unsettled, how much has already reached
the bank, and how much a processor fee kept from ever arriving at all —
every scenario below is a different shape of that arithmetic, computed
by hand in each docstring and asserted against the real service.

**Settlement fixtures are built directly via the ORM, on purpose.**
``SettlementService.confirm_settlement`` is Task 15 and does **not exist
yet**; nothing here calls it. What a confirmed settlement leaves behind
in the schema is already fully defined and already built, though — a
``TreasuryEntry`` with ``status='confirmed'``/``source_type='settlement'``
carrying the same ``origin_payment_id`` as the payment it settled, plus
``FundConsumption`` row(s) recording how much of the original pending
entry it drew down (``tre_0008``, F6 Task 6). ``_settle`` below
constructs exactly that, so these tests exercise the real, already-built
schema rather than a sibling task's unwritten implementation. The
fixture entry's ``kind`` (``transfer_in``) is immaterial: tier-2
selection filters on ``source_type``/``status``/``origin_payment_id``
only — never on ``kind`` — so Task 15's eventual choice of kind cannot
invalidate these tests.

**Why the ordinary ``db_session`` fixture (``create_all``) rather than a
migrated database** for everything except the concurrency case: the
``fn_check_fund_consumption_bounds()`` trigger lives only in a real
migrated schema, so here the database will *not* catch an
over-consumption for us. That is deliberate — every "never over-consume"
assertion below is therefore testing this service's own arithmetic, not
borrowing the trigger's protection. (The trigger's own behaviour is
proven separately, against the migrated schema, in
``test_fund_consumption_concurrency.py``.)
"""

from __future__ import annotations

import asyncio
import logging
import subprocess
import sys
import time
import uuid as uuid_module
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from uuid import UUID, uuid4

import asyncpg
import pytest
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from app.config import settings
from app.core.auth.models import Clinic
from app.modules.treasury.models import FundConsumption, TreasuryAccount, TreasuryEntry
from app.modules.treasury.posting import post_payment_recorded, post_payment_refunded
from app.modules.treasury.service import TreasuryIdempotencyConflictError, TreasuryService
from tests.conftest import TEST_DATABASE_URL

# --------------------------------------------------------------------------
# helpers
# --------------------------------------------------------------------------


def _payment_payload(
    clinic_id: UUID,
    *,
    payment_id: UUID,
    amount: str,
    method: str = "card",
    currency: str = "USD",
) -> dict:
    """Shaped exactly like the real ``PAYMENT_RECORDED`` event payload
    (``payments/workflow.py``) — every value a string."""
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
    reason_code: str = "patient_request",
) -> dict:
    """Shaped exactly like the real ``PAYMENT_REFUNDED`` event payload
    (``payments/workflow.py:601-611``, confirmed by direct read)."""
    return {
        "clinic_id": str(clinic_id),
        "payment_id": str(payment_id),
        "refund_id": str(refund_id),
        "amount": amount,
        "currency": currency,
        "reason_code": reason_code,
        "refunded_by": str(uuid4()),
        "occurred_at": datetime.now(UTC).isoformat(),
    }


async def _bank_account(
    db: AsyncSession, clinic: Clinic, name: str, *, is_default: bool = False
) -> TreasuryAccount:
    return await TreasuryService.create_account(
        db,
        clinic.id,
        {"name": name, "kind": "bank", "currency": "USD", "is_default": is_default},
    )


async def _settle(
    db: AsyncSession,
    clinic: Clinic,
    *,
    payment_id: UUID,
    pending_entry: TreasuryEntry,
    consumed_from_pending: str,
    net_to_bank: str,
    bank_account: TreasuryAccount,
    at: datetime | None = None,
) -> tuple[TreasuryEntry, UUID]:
    """Construct what a confirmed settlement leaves behind, ORM-direct.

    ``consumed_from_pending`` is the *gross* drawn down from the original
    pending clearing entry; ``net_to_bank`` is what actually landed in
    the bank (the two differ by the processor's fee). Returns the bank
    leg entry and the settlement's own id.
    """
    settlement_id = uuid4()
    bank_leg = TreasuryEntry(
        clinic_id=clinic.id,
        account_id=bank_account.id,
        group_id=uuid4(),
        # Immaterial to tier-2 selection — see this module's docstring.
        kind="transfer_in",
        amount=Decimal(net_to_bank),
        at=at or datetime.now(UTC),
        status="confirmed",
        source_type="settlement",
        source_id=settlement_id,
        origin_payment_id=payment_id,
    )
    db.add(bank_leg)
    await db.flush()
    db.add(
        FundConsumption(
            clinic_id=clinic.id,
            source_entry_id=pending_entry.id,
            consumer_type="settlement",
            consumer_id=settlement_id,
            amount=Decimal(consumed_from_pending),
            consumed_at=at or datetime.now(UTC),
        )
    )
    await db.flush()
    return bank_leg, settlement_id


async def _consumed(db: AsyncSession, entry_id: UUID) -> Decimal:
    return (
        await db.execute(
            select(func.coalesce(func.sum(FundConsumption.amount), 0)).where(
                FundConsumption.source_entry_id == entry_id
            )
        )
    ).scalar_one()


async def _refund_consumptions(db: AsyncSession, refund_id: UUID) -> list[FundConsumption]:
    return list(
        (
            await db.execute(
                select(FundConsumption).where(
                    FundConsumption.consumer_type == "refund",
                    FundConsumption.consumer_id == refund_id,
                )
            )
        )
        .scalars()
        .all()
    )


async def _refund_entries(db: AsyncSession, refund_id: UUID) -> list[TreasuryEntry]:
    return list(
        (
            await db.execute(
                select(TreasuryEntry)
                .where(
                    TreasuryEntry.source_type == "refund",
                    TreasuryEntry.source_id == refund_id,
                )
                .order_by(TreasuryEntry.id)
            )
        )
        .scalars()
        .all()
    )


def _by_key(legs: list[TreasuryEntry]) -> dict[str, TreasuryEntry]:
    return {leg.idempotency_key: leg for leg in legs}


# --------------------------------------------------------------------------
# Tier 1 — unsettled clearing
# --------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_refund_before_any_settlement_draws_entirely_from_clearing(
    db_session: AsyncSession, test_clinic: Clinic
):
    """Worked example, computed by hand:

    A $200.000 card payment posts one *pending* clearing entry of
    200.000 (Task 12). Nothing has been settled, so its remaining
    availability is ``200.000 - 0 = 200.000``. A $50.000 refund draws
    ``min(50.000, 200.000) = 50.000`` from it — one leg, nothing else —
    and the clearing entry's remaining drops to
    ``200.000 - 50.000 = 150.000``.
    """
    payment_id, refund_id = uuid4(), uuid4()
    pending = await post_payment_recorded(
        db_session, _payment_payload(test_clinic.id, payment_id=payment_id, amount="200.000")
    )
    assert pending.status == "pending"

    legs = await post_payment_refunded(
        db_session,
        _refund_payload(
            test_clinic.id, payment_id=payment_id, refund_id=refund_id, amount="50.000"
        ),
    )
    await db_session.commit()

    assert len(legs) == 1
    leg = legs[0]
    assert leg.kind == "payment_out"
    assert leg.status == "confirmed"
    assert leg.amount == Decimal("50.000")
    assert leg.account_id == pending.account_id
    assert leg.source_type == "refund"
    assert leg.source_id == refund_id
    assert leg.origin_payment_id == payment_id
    assert leg.idempotency_key == f"refund:{refund_id}:clearing"

    consumptions = await _refund_consumptions(db_session, refund_id)
    assert len(consumptions) == 1
    assert consumptions[0].source_entry_id == pending.id
    assert consumptions[0].amount == Decimal("50.000")

    # 200.000 - 50.000 = 150.000 remaining on the clearing entry.
    assert pending.amount - await _consumed(db_session, pending.id) == Decimal("150.000")


@pytest.mark.asyncio
async def test_second_refund_after_first_sees_reduced_remaining_pending(
    db_session: AsyncSession, test_clinic: Clinic
):
    """Worked example, computed by hand:

    $200.000 payment → pending clearing entry of 200.000. First refund
    of 50.000 draws it down to ``200.000 - 50.000 = 150.000``.

    The second refund is deliberately **180.000**, not the 40.000 a
    naive version of this test would use: 40.000 fits under *every*
    candidate reading of "remaining" (200.000, 150.000) and would
    therefore discriminate nothing. 180.000 separates all three
    possibilities cleanly —

    * stale 200.000 read → 180.000 entirely from clearing (and the
      clearing entry over-consumed to 230.000 of its own 200.000);
    * correct 150.000 read → 150.000 from clearing + 30.000 from the
      clinic's ordinary bank balance (tier 3);
    * zero read → 180.000 entirely from tier 3.

    The middle one is the correct answer, and total consumption against
    the pending entry ends at exactly its own 200.000 — never more.
    """
    payment_id, first_refund, second_refund = uuid4(), uuid4(), uuid4()
    pending = await post_payment_recorded(
        db_session, _payment_payload(test_clinic.id, payment_id=payment_id, amount="200.000")
    )
    main_bank = await _bank_account(db_session, test_clinic, "Main Bank", is_default=True)

    await post_payment_refunded(
        db_session,
        _refund_payload(
            test_clinic.id, payment_id=payment_id, refund_id=first_refund, amount="50.000"
        ),
    )
    legs = await post_payment_refunded(
        db_session,
        _refund_payload(
            test_clinic.id, payment_id=payment_id, refund_id=second_refund, amount="180.000"
        ),
    )
    await db_session.commit()

    keyed = _by_key(legs)
    assert set(keyed) == {
        f"refund:{second_refund}:clearing",
        f"refund:{second_refund}:bank:general",
    }
    assert keyed[f"refund:{second_refund}:clearing"].amount == Decimal("150.000")
    assert keyed[f"refund:{second_refund}:clearing"].account_id == pending.account_id
    assert keyed[f"refund:{second_refund}:bank:general"].amount == Decimal("30.000")
    assert keyed[f"refund:{second_refund}:bank:general"].account_id == main_bank.id

    # 50.000 + 150.000 = 200.000 — the pending entry is now fully drawn.
    assert await _consumed(db_session, pending.id) == Decimal("200.000")
    # Tier 3 is an ordinary withdrawal, not a draw-down of a prior inflow:
    # the 30.000 leg gets no FundConsumption row of its own.
    assert [c.amount for c in await _refund_consumptions(db_session, second_refund)] == [
        Decimal("150.000")
    ]


# --------------------------------------------------------------------------
# Tier 2 — this payment's settled bank leg(s)
# --------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_refund_after_full_settlement_draws_entirely_from_bank(
    db_session: AsyncSession, test_clinic: Clinic
):
    """Worked example, computed by hand:

    $200.000 payment → pending clearing entry of 200.000. A settlement
    then moves the whole thing to the bank with no fee: it consumes
    200.000 of the pending entry (remaining ``200.000 - 200.000 = 0``)
    and deposits a 200.000 confirmed bank leg with nothing yet consumed
    from it (remaining 200.000).

    A full 200.000 refund therefore finds tier 1 exhausted (``min(200,
    0) = 0`` — skipped entirely, no clearing leg at all) and funds
    ``min(200.000, 200.000) = 200.000`` from the settled bank leg.
    """
    payment_id, refund_id = uuid4(), uuid4()
    pending = await post_payment_recorded(
        db_session, _payment_payload(test_clinic.id, payment_id=payment_id, amount="200.000")
    )
    settlement_bank = await _bank_account(db_session, test_clinic, "Settlement Bank")
    bank_leg, _ = await _settle(
        db_session,
        test_clinic,
        payment_id=payment_id,
        pending_entry=pending,
        consumed_from_pending="200.000",
        net_to_bank="200.000",
        bank_account=settlement_bank,
    )

    legs = await post_payment_refunded(
        db_session,
        _refund_payload(
            test_clinic.id, payment_id=payment_id, refund_id=refund_id, amount="200.000"
        ),
    )
    await db_session.commit()

    assert len(legs) == 1
    assert legs[0].idempotency_key == f"refund:{refund_id}:bank:{bank_leg.id}"
    assert legs[0].amount == Decimal("200.000")
    assert legs[0].account_id == settlement_bank.id
    assert legs[0].kind == "payment_out"

    consumptions = await _refund_consumptions(db_session, refund_id)
    assert len(consumptions) == 1
    assert consumptions[0].source_entry_id == bank_leg.id
    assert consumptions[0].amount == Decimal("200.000")
    # Nothing new drawn from the (already exhausted) clearing entry.
    assert await _consumed(db_session, pending.id) == Decimal("200.000")


@pytest.mark.asyncio
async def test_refund_after_partial_settlement_splits_by_unsettled_first_not_proportionally(
    db_session: AsyncSession, test_clinic: Clinic
):
    """The test that catches a "proportional split" implementation.

    Worked example, computed by hand: $200.000 payment → pending
    clearing entry of 200.000. A settlement consumes 120.000 of it and
    deposits 120.000 in the bank. State: clearing remaining
    ``200.000 - 120.000 = 80.000``; settled bank leg remaining 120.000.

    A 50.000 refund funds ``min(50.000, 80.000) = 50.000`` from the
    clearing remainder and stops — the settled bank leg is never
    touched. A proportional implementation (60% settled / 40% unsettled)
    would instead post 30.000 from the bank and 20.000 from clearing;
    this test fails loudly on that.
    """
    payment_id, refund_id = uuid4(), uuid4()
    pending = await post_payment_recorded(
        db_session, _payment_payload(test_clinic.id, payment_id=payment_id, amount="200.000")
    )
    settlement_bank = await _bank_account(db_session, test_clinic, "Settlement Bank")
    bank_leg, _ = await _settle(
        db_session,
        test_clinic,
        payment_id=payment_id,
        pending_entry=pending,
        consumed_from_pending="120.000",
        net_to_bank="120.000",
        bank_account=settlement_bank,
    )

    legs = await post_payment_refunded(
        db_session,
        _refund_payload(
            test_clinic.id, payment_id=payment_id, refund_id=refund_id, amount="50.000"
        ),
    )
    await db_session.commit()

    assert len(legs) == 1, f"expected one clearing-only leg, got {_by_key(legs).keys()}"
    assert legs[0].idempotency_key == f"refund:{refund_id}:clearing"
    assert legs[0].amount == Decimal("50.000")
    assert legs[0].account_id == pending.account_id

    # 120.000 (settlement) + 50.000 (refund) = 170.000 of the 200.000.
    assert await _consumed(db_session, pending.id) == Decimal("170.000")
    # The settled bank leg is untouched — zero consumed from it.
    assert await _consumed(db_session, bank_leg.id) == Decimal("0")


# --------------------------------------------------------------------------
# Tier 3 — ordinary bank balance (Review Focus #1)
# --------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_full_refund_despite_a_fee_shortfall_draws_the_difference_from_ordinary_bank_balance(
    db_session: AsyncSession, test_clinic: Clinic
):
    """Review Focus #1, the exact worked example — computed by hand:

    $200.000 card payment → pending clearing entry of 200.000. The
    processor settles it keeping a 5.000 fee: the settlement consumes
    the **full 200.000** gross from the pending entry (remaining 0) but
    only **195.000** ever reaches the bank.

    A full 200.000 refund must still succeed in full:
    tier 1 = ``min(200.000, 0) = 0``; tier 2 =
    ``min(200.000, 195.000) = 195.000`` from the settled bank leg;
    tier 3 = the remaining ``200.000 - 195.000 = 5.000`` from the
    clinic's *ordinary* bank balance — a plain confirmed outflow with
    **no** ``FundConsumption`` row, because it isn't drawing down any
    specific prior inflow.

    The two bank accounts are deliberately different accounts (the
    settlement deposited into "Settlement Bank"; the clinic's routing
    default for bank/USD is "Main Bank"), so "tier 3 resolved the
    ordinary account" is actually observable rather than coincidentally
    identical to the settled leg's own account.
    """
    payment_id, refund_id = uuid4(), uuid4()
    pending = await post_payment_recorded(
        db_session, _payment_payload(test_clinic.id, payment_id=payment_id, amount="200.000")
    )
    settlement_bank = await _bank_account(db_session, test_clinic, "Settlement Bank")
    main_bank = await _bank_account(db_session, test_clinic, "Main Bank", is_default=True)
    bank_leg, _ = await _settle(
        db_session,
        test_clinic,
        payment_id=payment_id,
        pending_entry=pending,
        consumed_from_pending="200.000",
        net_to_bank="195.000",
        bank_account=settlement_bank,
    )

    legs = await post_payment_refunded(
        db_session,
        _refund_payload(
            test_clinic.id, payment_id=payment_id, refund_id=refund_id, amount="200.000"
        ),
    )
    await db_session.commit()

    keyed = _by_key(legs)
    assert set(keyed) == {
        f"refund:{refund_id}:bank:{bank_leg.id}",
        f"refund:{refund_id}:bank:general",
    }
    assert keyed[f"refund:{refund_id}:bank:{bank_leg.id}"].amount == Decimal("195.000")
    assert keyed[f"refund:{refund_id}:bank:{bank_leg.id}"].account_id == settlement_bank.id
    assert keyed[f"refund:{refund_id}:bank:general"].amount == Decimal("5.000")
    assert keyed[f"refund:{refund_id}:bank:general"].account_id == main_bank.id
    # The refund is funded in full: 195.000 + 5.000 = 200.000.
    assert sum(leg.amount for leg in legs) == Decimal("200.000")

    # Exactly one consumption row for this refund (the 195.000 against
    # the settled bank leg) — the 5.000 tier-3 portion has none.
    consumptions = await _refund_consumptions(db_session, refund_id)
    assert len(consumptions) == 1
    assert consumptions[0].source_entry_id == bank_leg.id
    assert consumptions[0].amount == Decimal("195.000")


@pytest.mark.asyncio
async def test_refund_spanning_two_settlements_bank_legs_gets_two_distinct_keys(
    db_session: AsyncSession, test_clinic: Clinic
):
    """Worked example, computed by hand:

    $200.000 payment → pending clearing entry of 200.000, fully drawn
    down by **two** settlements (a batch split across two payouts):
    80.000 settled two hours ago, 120.000 settled one hour ago. Both
    bank legs are untouched, so their remainders are 80.000 and 120.000.

    A 150.000 refund finds tier 1 exhausted, then draws **oldest
    settlement first**: ``min(150.000, 80.000) = 80.000`` from the
    older leg, leaving 70.000 unfunded, then
    ``min(70.000, 120.000) = 70.000`` from the newer one. Two legs, two
    distinct ``refund:{id}:bank:{entry_id}`` keys — never one merged
    key — and nothing reaches tier 3 (80.000 + 70.000 = 150.000).

    The newer settlement is inserted **first**, so creation order
    disagrees with ``at`` order: this asserts FIFO is genuinely by
    settlement time, not by insertion/primary-key order.
    """
    payment_id, refund_id = uuid4(), uuid4()
    now = datetime.now(UTC)
    pending = await post_payment_recorded(
        db_session, _payment_payload(test_clinic.id, payment_id=payment_id, amount="200.000")
    )
    settlement_bank = await _bank_account(db_session, test_clinic, "Settlement Bank")
    newer_leg, _ = await _settle(
        db_session,
        test_clinic,
        payment_id=payment_id,
        pending_entry=pending,
        consumed_from_pending="120.000",
        net_to_bank="120.000",
        bank_account=settlement_bank,
        at=now - timedelta(hours=1),
    )
    older_leg, _ = await _settle(
        db_session,
        test_clinic,
        payment_id=payment_id,
        pending_entry=pending,
        consumed_from_pending="80.000",
        net_to_bank="80.000",
        bank_account=settlement_bank,
        at=now - timedelta(hours=2),
    )

    legs = await post_payment_refunded(
        db_session,
        _refund_payload(
            test_clinic.id, payment_id=payment_id, refund_id=refund_id, amount="150.000"
        ),
    )
    await db_session.commit()

    keyed = _by_key(legs)
    assert set(keyed) == {
        f"refund:{refund_id}:bank:{older_leg.id}",
        f"refund:{refund_id}:bank:{newer_leg.id}",
    }
    # Oldest settlement drained first, in full; the newer one covers the rest.
    assert keyed[f"refund:{refund_id}:bank:{older_leg.id}"].amount == Decimal("80.000")
    assert keyed[f"refund:{refund_id}:bank:{newer_leg.id}"].amount == Decimal("70.000")
    assert await _consumed(db_session, older_leg.id) == Decimal("80.000")
    assert await _consumed(db_session, newer_leg.id) == Decimal("70.000")


# --------------------------------------------------------------------------
# Explicit, real-account funding override
# --------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_explicit_funding_names_real_accounts_not_an_aggregate_dict(
    db_session: AsyncSession, test_clinic: Clinic
):
    """An authorized caller naming the real account the money leaves
    bypasses the cascade entirely.

    Worked example: a $200.000 card payment is sitting fully unsettled
    (the cascade would have funded a 50.000 refund entirely from
    clearing — asserted in the first test in this file). With
    ``explicit_funding=[(ops_bank.id, 50.000)]`` the refund instead
    posts one 50.000 outflow from Ops Bank, the clearing entry is left
    completely untouched (remaining still 200.000), and no
    ``FundConsumption`` row exists at all.
    """
    payment_id, refund_id = uuid4(), uuid4()
    pending = await post_payment_recorded(
        db_session, _payment_payload(test_clinic.id, payment_id=payment_id, amount="200.000")
    )
    ops_bank = await _bank_account(db_session, test_clinic, "Ops Bank", is_default=True)

    legs = await post_payment_refunded(
        db_session,
        _refund_payload(
            test_clinic.id, payment_id=payment_id, refund_id=refund_id, amount="50.000"
        ),
        explicit_funding=[(ops_bank.id, Decimal("50.000"))],
    )
    await db_session.commit()

    assert len(legs) == 1
    assert legs[0].account_id == ops_bank.id
    assert legs[0].amount == Decimal("50.000")
    assert legs[0].kind == "payment_out"
    assert legs[0].status == "confirmed"
    assert legs[0].idempotency_key == f"refund:{refund_id}:explicit:{ops_bank.id}"
    assert legs[0].origin_payment_id == payment_id

    # The cascade never ran: clearing untouched, no consumption anywhere.
    assert await _consumed(db_session, pending.id) == Decimal("0")
    assert await _refund_consumptions(db_session, refund_id) == []


@pytest.mark.asyncio
async def test_explicit_funding_amounts_must_sum_to_the_refund_amount(
    db_session: AsyncSession, test_clinic: Clinic
):
    """30.000 + 15.000 = 45.000 ≠ a 50.000 refund — rejected outright,
    never silently topped up from the cascade and never partially
    posted."""
    payment_id, refund_id = uuid4(), uuid4()
    await post_payment_recorded(
        db_session, _payment_payload(test_clinic.id, payment_id=payment_id, amount="200.000")
    )
    bank_a = await _bank_account(db_session, test_clinic, "Bank A", is_default=True)
    bank_b = await _bank_account(db_session, test_clinic, "Bank B")

    with pytest.raises(ValueError) as excinfo:
        await post_payment_refunded(
            db_session,
            _refund_payload(
                test_clinic.id, payment_id=payment_id, refund_id=refund_id, amount="50.000"
            ),
            explicit_funding=[(bank_a.id, Decimal("30.000")), (bank_b.id, Decimal("15.000"))],
        )
    assert "45.000" in str(excinfo.value) and "50.000" in str(excinfo.value)
    assert not isinstance(excinfo.value, TreasuryIdempotencyConflictError)
    assert await _refund_entries(db_session, refund_id) == []


@pytest.mark.asyncio
async def test_explicit_funding_rejects_an_account_from_another_clinic_or_currency(
    db_session: AsyncSession, test_clinic: Clinic
):
    """ "Real account" means real *for this clinic, in this currency* —
    an account belonging to a different clinic, or denominated in a
    different currency, is a ``ValueError``, never a silent fallback to
    automatic routing (same contract ``routing.resolve_account``'s own
    override path enforces)."""
    payment_id = uuid4()
    await post_payment_recorded(
        db_session, _payment_payload(test_clinic.id, payment_id=payment_id, amount="200.000")
    )
    other_clinic = Clinic(name="Other Clinic", tax_id="B99999999", timezone="UTC", settings={})
    db_session.add(other_clinic)
    await db_session.flush()
    foreign = await TreasuryService.create_account(
        db_session,
        other_clinic.id,
        {"name": "Foreign Bank", "kind": "bank", "currency": "USD"},
    )
    wrong_currency = await TreasuryService.create_account(
        db_session,
        test_clinic.id,
        {"name": "KWD Bank", "kind": "bank", "currency": "KWD"},
    )

    for account_id in (foreign.id, wrong_currency.id, uuid4()):
        refund_id = uuid4()
        with pytest.raises(ValueError):
            await post_payment_refunded(
                db_session,
                _refund_payload(
                    test_clinic.id, payment_id=payment_id, refund_id=refund_id, amount="50.000"
                ),
                explicit_funding=[(account_id, Decimal("50.000"))],
            )
        assert await _refund_entries(db_session, refund_id) == []


# --------------------------------------------------------------------------
# Idempotency as a whole unit
# --------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_repeated_refund_delivery_is_idempotent_as_a_whole_unit(
    db_session: AsyncSession, test_clinic: Clinic
):
    """A redelivered ``payment.refunded`` event must not re-fund anything.

    The scenario is deliberately the **multi-leg** one (the fee-shortfall
    case above: 195.000 from the settled bank leg + 5.000 from the
    ordinary bank balance), because a per-leg-only idempotency guard can
    look correct on a single-leg refund and still double-spend here: the
    first call drives the bank leg's remaining to 0, so a re-run of the
    cascade would skip tier 2 entirely and post the whole 200.000 from
    tier 3 — a *new* key, no collision, a second real refund. The second
    call must instead recognize the refund as already funded and return
    the very same two entries.
    """
    payment_id, refund_id = uuid4(), uuid4()
    pending = await post_payment_recorded(
        db_session, _payment_payload(test_clinic.id, payment_id=payment_id, amount="200.000")
    )
    settlement_bank = await _bank_account(db_session, test_clinic, "Settlement Bank")
    await _bank_account(db_session, test_clinic, "Main Bank", is_default=True)
    bank_leg, _ = await _settle(
        db_session,
        test_clinic,
        payment_id=payment_id,
        pending_entry=pending,
        consumed_from_pending="200.000",
        net_to_bank="195.000",
        bank_account=settlement_bank,
    )
    payload = _refund_payload(
        test_clinic.id, payment_id=payment_id, refund_id=refund_id, amount="200.000"
    )

    first = await post_payment_refunded(db_session, payload)
    await db_session.commit()
    second = await post_payment_refunded(db_session, payload)
    await db_session.commit()

    assert {leg.id for leg in first} == {leg.id for leg in second}
    assert len(await _refund_entries(db_session, refund_id)) == 2
    # Still exactly one consumption for this refund, still 195.000 —
    # not 390.000, and not a second row.
    consumptions = await _refund_consumptions(db_session, refund_id)
    assert len(consumptions) == 1
    assert consumptions[0].amount == Decimal("195.000")
    assert await _consumed(db_session, bank_leg.id) == Decimal("195.000")


@pytest.mark.asyncio
async def test_same_refund_id_different_amount_raises_conflict_not_a_second_refund(
    db_session: AsyncSession, test_clinic: Clinic
):
    """The other half of the idempotency contract: a replay whose content
    genuinely disagrees with what was already funded is a
    ``TreasuryIdempotencyConflictError``, never a silent return of the
    original legs and never a top-up."""
    payment_id, refund_id = uuid4(), uuid4()
    await post_payment_recorded(
        db_session, _payment_payload(test_clinic.id, payment_id=payment_id, amount="200.000")
    )
    await post_payment_refunded(
        db_session,
        _refund_payload(
            test_clinic.id, payment_id=payment_id, refund_id=refund_id, amount="50.000"
        ),
    )
    await db_session.commit()

    with pytest.raises(TreasuryIdempotencyConflictError):
        await post_payment_refunded(
            db_session,
            _refund_payload(
                test_clinic.id, payment_id=payment_id, refund_id=refund_id, amount="75.000"
            ),
        )
    assert len(await _refund_entries(db_session, refund_id)) == 1


# --------------------------------------------------------------------------
# Concurrency — real, independent connections
# --------------------------------------------------------------------------


_HOLD_SECONDS = 1.0
_HEAD_START_SECONDS = 0.3


async def _refund_on_its_own_connection(
    engine,
    payload: dict,
    *,
    delay_before_start: float,
    hold_after_post: float,
    label: str,
    results: dict[str, dict],
    explicit_funding: list[tuple[UUID, Decimal]] | None = None,
) -> None:
    """One half of the race, on its own real connection and transaction.
    Records what happened and when instead of raising — the assertions
    live in the test body. ``explicit_funding`` defaults to ``None`` (the
    plain cascade) — passed explicitly by the explicit-vs-cascade race
    test below to drive one side of that race through the explicit path
    instead."""
    if delay_before_start:
        await asyncio.sleep(delay_before_start)
    maker = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    async with maker() as db:
        started_at = time.monotonic()
        try:
            legs = await post_payment_refunded(db, payload, explicit_funding=explicit_funding)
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
            "legs": {leg.idempotency_key: leg.amount for leg in legs},
            "leg_ids": {leg.id for leg in legs},
            "started_at": started_at,
            "resolved_at": resolved_at,
        }


@pytest.mark.asyncio
async def test_concurrent_refunds_against_the_same_payment_lock_in_deterministic_order_and_cannot_jointly_overdraw(  # noqa: E501
    db_session: AsyncSession, test_clinic: Clinic
):
    """Two genuinely concurrent refunds against the same payment, each on
    its own connection and transaction.

    Worked example, computed by hand: a $200.000 card payment leaves one
    pending clearing entry of 200.000. Two *separate, independently
    authorized* refunds of 150.000 each arrive at the same instant —
    jointly 300.000, far more than the 200.000 of unsettled money that
    exists.

    The correct outcome is **not** that one of them fails: both refunds
    are real obligations to the patient and both must be funded in full.
    What must never happen is the two *jointly consuming more than the
    200.000* that clearing entry actually holds. The ``FOR UPDATE`` lock
    taken over the payment's lineage in a deterministic id order is what
    forces the second refund to re-read availability *after* the first
    commits: whichever one goes second sees ``200.000 - 150.000 =
    50.000`` remaining, takes that 50.000 from clearing, and draws the
    remaining ``150.000 - 50.000 = 100.000`` from the clinic's ordinary
    bank balance (tier 3). Total consumed against the pending entry ends
    at exactly 200.000.

    Without the lock, both would read ``SUM(fund_consumptions) = 0`` from
    their own READ COMMITTED snapshot, both compute
    ``remaining = 200.000`` and both post 150.000 from clearing —
    300.000 consumed against a 200.000 entry.

    **This runs against the ``create_all`` test schema, where
    ``fn_check_fund_consumption_bounds()`` does not exist** — so nothing
    in the database can mask an over-consumption here. The assertion
    below is therefore evidence about *this service's own locking*, not
    about the trigger (whose own serialization is proven separately in
    ``test_fund_consumption_concurrency.py``, against the real migrated
    schema). The timing assertion is the third, independent piece of
    evidence: the second refund must have genuinely *blocked* for roughly
    the first one's hold, which is only possible if it actually waited on
    the row lock rather than merely happening to be scheduled later.
    """
    payment_id = uuid4()
    refund_a, refund_b = uuid4(), uuid4()
    pending = await post_payment_recorded(
        db_session, _payment_payload(test_clinic.id, payment_id=payment_id, amount="200.000")
    )
    main_bank = await _bank_account(db_session, test_clinic, "Main Bank", is_default=True)
    pending_id, main_bank_id = pending.id, main_bank.id
    # Visible to the two independent connections below.
    await db_session.commit()

    engine_a = create_async_engine(TEST_DATABASE_URL, poolclass=NullPool)
    engine_b = create_async_engine(TEST_DATABASE_URL, poolclass=NullPool)
    results: dict[str, dict] = {}
    try:
        await asyncio.gather(
            _refund_on_its_own_connection(
                engine_a,
                _refund_payload(
                    test_clinic.id, payment_id=payment_id, refund_id=refund_a, amount="150.000"
                ),
                delay_before_start=0.0,
                hold_after_post=_HOLD_SECONDS,
                label="a",
                results=results,
            ),
            _refund_on_its_own_connection(
                engine_b,
                _refund_payload(
                    test_clinic.id, payment_id=payment_id, refund_id=refund_b, amount="150.000"
                ),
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
    assert [r["outcome"] for r in results.values()] == ["committed", "committed"], (
        f"both refunds are real obligations and must both be funded: {results}"
    )

    # Both refunds funded in full, 150.000 each.
    for label, result in results.items():
        assert sum(result["legs"].values()) == Decimal("150.000"), (
            f"refund {label} was not funded in full: {result['legs']}"
        )

    # The invariant: never more than the pending entry's own 200.000.
    # Read on a brand-new transaction of this session, after both
    # connections above have committed — the persisted ledger, not a
    # cached ORM view of it.
    assert await _consumed(db_session, pending_id) == Decimal("200.000"), (
        "the two concurrent refunds jointly consumed more (or less) than the "
        "200.000 the clearing entry actually held"
    )

    # Exactly one of the two fell through to tier 3, for exactly 100.000.
    general = {
        label: amount
        for label, result in results.items()
        for key, amount in result["legs"].items()
        if key.endswith(":bank:general")
    }
    assert len(general) == 1, f"expected exactly one tier-3 leg across the two refunds: {results}"
    second_label, general_amount = next(iter(general.items()))
    assert general_amount == Decimal("100.000")
    general_leg = (
        await db_session.execute(
            select(TreasuryEntry).where(
                TreasuryEntry.idempotency_key
                == f"refund:{refund_a if second_label == 'a' else refund_b}:bank:general"
            )
        )
    ).scalar_one()
    assert general_leg.account_id == main_bank_id

    # The timing half: the refund that went second must have been parked
    # on the winner's row lock for ~the hold duration.
    blocked_for = results[second_label]["resolved_at"] - results[second_label]["started_at"]
    assert blocked_for >= _HOLD_SECONDS - _HEAD_START_SECONDS - 0.15, (
        f"the second refund resolved {blocked_for:.3f}s after it started — expected it "
        f"to block for ~{_HOLD_SECONDS - _HEAD_START_SECONDS:.1f}s on the first refund's "
        "FOR UPDATE row lock. Resolving immediately means the lineage was never "
        "actually locked and the two only happened not to collide"
    )


# --------------------------------------------------------------------------
# Tier 1 is the payment's own original entry — whatever its status
# --------------------------------------------------------------------------
#
# Correction found after this task's first implementation (and confirmed by
# the coordinator as a defect in the task specification itself, not a product
# question). The original tier-1 filter was ``source_type='payment' AND
# status='pending'`` — but ``post_payment_recorded`` only posts ``pending``
# for ``card``; every other method (cash, insurance, upi, netbanking, other)
# posts ``confirmed``. So for all of those, tier 1 matched nothing, tier 2
# matched nothing (there is no settlement concept for them at all), and the
# refund fell through to tier 3 — paying a cash refund out of the clinic's
# generic routing-default *bank* account while leaving the cash drawer
# untouched. Real money misattribution, not a theoretical edge case.
#
# The tests below are written against the *correct* rule: tier 1 is the
# payment's own original entry regardless of status, so the refund leaves the
# same account the payment arrived in.


@pytest.mark.asyncio
async def test_cash_refund_draws_from_the_same_cash_account_the_payment_posted_into(
    db_session: AsyncSession, test_clinic: Clinic
):
    """Worked example, computed by hand:

    A $200.000 **cash** payment posts one *confirmed* entry into the
    clinic's cash account (``post_payment_recorded`` only marks ``card``
    as pending). A 50.000 refund must leave **that same cash account** —
    ``min(50.000, 200.000 - 0) = 50.000``, one leg, key
    ``refund:{id}:clearing``.

    Derived balances, computed independently of the service: the cash
    account ends at ``0 (opening) + 200.000 - 50.000 = 150.000`` and the
    clinic's routing-default bank account ends at exactly ``0`` — it was
    never involved. A pre-existing "Main Bank" default exists precisely
    so the pre-fix behaviour (the whole refund posted from tier 3's
    generic bank account) is observable as a wrong ``account_id`` rather
    than hidden behind a just-in-time auto-created account.
    """
    payment_id, refund_id = uuid4(), uuid4()
    original = await post_payment_recorded(
        db_session,
        _payment_payload(test_clinic.id, payment_id=payment_id, amount="200.000", method="cash"),
    )
    assert original.status == "confirmed", "cash is posted confirmed — the premise of this test"
    main_bank = await _bank_account(db_session, test_clinic, "Main Bank", is_default=True)

    legs = await post_payment_refunded(
        db_session,
        _refund_payload(
            test_clinic.id, payment_id=payment_id, refund_id=refund_id, amount="50.000"
        ),
    )
    await db_session.commit()

    assert len(legs) == 1, f"expected one leg from the cash account, got {_by_key(legs).keys()}"
    assert legs[0].account_id == original.account_id, (
        "the refund must leave the same account the payment arrived in, not a generic bank account"
    )
    assert legs[0].account_id != main_bank.id
    assert legs[0].idempotency_key == f"refund:{refund_id}:clearing"
    assert legs[0].amount == Decimal("50.000")
    assert legs[0].kind == "payment_out"

    balances = await TreasuryService.balances(db_session, test_clinic.id)
    assert balances[original.account_id] == Decimal("150.000")
    assert balances[main_bank.id] == Decimal("0")


@pytest.mark.asyncio
async def test_bank_routed_method_refund_draws_from_the_same_account_the_payment_posted_into(
    db_session: AsyncSession, test_clinic: Clinic
):
    """The same fix, on a different method — proving it generalizes rather
    than patching the cash case alone.

    ``other`` routes to a ``bank``-kind account (``METHOD_TO_KIND``) and,
    like cash, posts **confirmed**. To make tier 1 distinguishable from
    tier 3 at all — both resolve a ``bank``/USD account — the payment is
    recorded while "Insurance Receipts" is the clinic's *only* eligible
    bank account (``resolve_account`` returns a lone eligible account
    as-is), and the routing default "Main Bank" is created only
    afterwards. A clinic keeping a dedicated receipts account is the
    realistic shape of this.

    Worked example: 200.000 in, 80.000 refunded → one leg of 80.000 from
    Insurance Receipts; derived balances ``200.000 - 80.000 = 120.000``
    there and ``0`` on Main Bank.
    """
    payment_id, refund_id = uuid4(), uuid4()
    receipts = await _bank_account(db_session, test_clinic, "Insurance Receipts")
    original = await post_payment_recorded(
        db_session,
        _payment_payload(test_clinic.id, payment_id=payment_id, amount="200.000", method="other"),
    )
    assert original.account_id == receipts.id, "premise: the payment landed in the receipts account"
    assert original.status == "confirmed"
    main_bank = await _bank_account(db_session, test_clinic, "Main Bank", is_default=True)

    legs = await post_payment_refunded(
        db_session,
        _refund_payload(
            test_clinic.id, payment_id=payment_id, refund_id=refund_id, amount="80.000"
        ),
    )
    await db_session.commit()

    assert len(legs) == 1
    assert legs[0].account_id == receipts.id
    assert legs[0].account_id != main_bank.id
    assert legs[0].amount == Decimal("80.000")

    balances = await TreasuryService.balances(db_session, test_clinic.id)
    assert balances[receipts.id] == Decimal("120.000")
    assert balances[main_bank.id] == Decimal("0")


@pytest.mark.asyncio
async def test_a_confirmed_original_entry_funds_tier_one_without_a_fund_consumption_row(
    db_session: AsyncSession, test_clinic: Clinic
):
    """The second half of the correction, and the reason it isn't just
    "drop the status filter".

    ``fn_check_fund_consumption_bounds()`` (``tre_0008``, Task 6) refuses
    any consumption whose source entry is neither ``status='pending'``
    nor ``source_type='settlement'`` — read directly from the migration's
    own SQL: ``IF v_source_status <> 'pending' AND v_source_type IS
    DISTINCT FROM 'settlement' THEN RAISE EXCEPTION``. A **confirmed**
    payment entry is neither, so writing a ``FundConsumption`` against
    one would be rejected by the real database on every cash refund.

    That rule is also the semantically correct one: ``fund_consumptions``
    tracks the availability of money that is *not yet in its final
    place* (pending clearing funds, and settlement bank legs a refund may
    still draw against). A confirmed cash payment's money is already in
    its final account — its availability simply *is* that account's
    derived balance, and tracking it twice would be the drift-prone
    duplicate the fund ledger exists to avoid. The cap on "a payment can
    never be over-refunded" lives upstream, where it belongs:
    ``payments.refund_payment`` enforces ``already_refunded +
    other_reserved + amount <= payment.amount`` under a row lock on the
    payment itself.

    So: tier 1 funds from a confirmed original entry, against that
    entry's own account, and records **no** consumption row — the same
    reasoning tier 3 uses, but against the *correct* account. A card
    payment's own entry is ``pending`` and therefore still records one
    (asserted by the clearing tests earlier in this file).
    """
    payment_id, refund_id = uuid4(), uuid4()
    await post_payment_recorded(
        db_session,
        _payment_payload(test_clinic.id, payment_id=payment_id, amount="200.000", method="cash"),
    )

    await post_payment_refunded(
        db_session,
        _refund_payload(
            test_clinic.id, payment_id=payment_id, refund_id=refund_id, amount="50.000"
        ),
    )
    await db_session.commit()

    assert await _refund_consumptions(db_session, refund_id) == []


# --------------------------------------------------------------------------
# Task review finding (Important) — a zero-tier-1-candidate refund must
# log a warning, not fall through to tier 3 silently
# --------------------------------------------------------------------------
#
# post_payment_recorded guarantees exactly one source_type='payment' entry
# per payment (idempotency_key=f"payment:{payment_id}"). So after the tier-1
# correction above (tier 1 matches regardless of status), _lock_funding_
# sources returning zero rows for a real payment_id is itself an anomaly —
# out-of-order event delivery, a failed earlier posting, or a refund of a
# payment that predates treasury's installation in this clinic. Before this
# fix that case was handled completely silently: the tiered loop does
# nothing and the whole refund falls through to tier 3 with zero signal —
# exactly the misattribution class the tier-1 fix above exists to eliminate.
# The fix only adds observability (a logged warning); it never raises and
# never changes where the money actually comes from.


@pytest.mark.asyncio
async def test_a_payment_with_no_treasury_entry_at_all_logs_a_warning_and_still_refunds_from_tier_three(  # noqa: E501
    db_session: AsyncSession, test_clinic: Clinic, caplog: pytest.LogCaptureFixture
):
    """A payment_id with genuinely zero treasury entries (``post_payment_
    recorded`` was never called for it — simulating out-of-order delivery,
    a failed earlier posting, or a payment that predates treasury
    installation in this clinic) must still refund successfully, entirely
    from tier 3, but with a warning logged naming the anomaly — never
    silently."""
    payment_id, refund_id = uuid4(), uuid4()
    # Deliberately no post_payment_recorded call for this payment_id —
    # this is the whole premise: zero treasury entries exist for it.
    main_bank = await _bank_account(db_session, test_clinic, "Main Bank", is_default=True)
    await db_session.commit()

    with caplog.at_level(logging.WARNING, logger="app.modules.treasury.posting"):
        legs = await post_payment_refunded(
            db_session,
            _refund_payload(
                test_clinic.id, payment_id=payment_id, refund_id=refund_id, amount="40.000"
            ),
        )
    await db_session.commit()

    warnings = [r for r in caplog.records if r.levelno >= logging.WARNING]
    assert warnings, "expected a warning logged for a payment with no treasury entry at all"
    message = warnings[0].getMessage()
    assert str(payment_id) in message, f"warning should name the payment: {message!r}"
    assert str(refund_id) in message, f"warning should name the refund: {message!r}"

    # Behaviour is unchanged by the fix: the refund still completes in
    # full, entirely from tier 3 (the clinic's general bank account), with
    # no FundConsumption row — only observability was added.
    assert len(legs) == 1
    assert legs[0].idempotency_key == f"refund:{refund_id}:bank:general"
    assert legs[0].amount == Decimal("40.000")
    assert legs[0].account_id == main_bank.id
    assert legs[0].kind == "payment_out"
    assert legs[0].status == "confirmed"
    assert await _refund_consumptions(db_session, refund_id) == []


@pytest.mark.asyncio
async def test_a_payment_with_a_real_treasury_entry_logs_no_warning(
    db_session: AsyncSession, test_clinic: Clinic, caplog: pytest.LogCaptureFixture
):
    """Negative control: the ordinary case (a real tier-1 candidate
    exists) must log nothing at WARNING or above — the new log line is
    scoped exactly to the zero-candidate anomaly, not emitted on every
    refund."""
    payment_id, refund_id = uuid4(), uuid4()
    await post_payment_recorded(
        db_session,
        _payment_payload(test_clinic.id, payment_id=payment_id, amount="40.000", method="cash"),
    )
    await db_session.commit()

    with caplog.at_level(logging.WARNING, logger="app.modules.treasury.posting"):
        await post_payment_refunded(
            db_session,
            _refund_payload(
                test_clinic.id, payment_id=payment_id, refund_id=refund_id, amount="40.000"
            ),
        )
    await db_session.commit()

    assert not [r for r in caplog.records if r.levelno >= logging.WARNING]


# --------------------------------------------------------------------------
# Task review finding (Important) — the explicit-funding path has no
# serialization point against the automatic cascade for the same refund_id
# --------------------------------------------------------------------------
#
# The cascade-vs-cascade race is already protected: both calls take
# FOR UPDATE on the same payment lineage first (_lock_funding_sources), so
# a second cascade call for the same refund_id genuinely blocks and then
# sees the first one's committed replay. The explicit-funding branch took
# no lock at all, and its derived idempotency key
# (refund:{id}:explicit:{account_id}) never collides with the cascade's
# own (refund:{id}:clearing / :bank:...), so an explicit-funding call and a
# cascade call for the *same* refund_id could both commit without ever
# seeing each other — a real refund funded twice. The fix is a Postgres
# advisory transaction lock keyed on (clinic_id, refund_id), taken before
# either resolution path does anything.


@pytest.mark.asyncio
async def test_concurrent_explicit_and_cascade_refunds_for_the_same_refund_id_fund_exactly_once(
    db_session: AsyncSession, test_clinic: Clinic
):
    """Real two-connection race, same shape as ``test_concurrent_refunds_
    against_the_same_payment_lock_in_deterministic_order_and_cannot_
    jointly_overdraw`` above: one session's write is left *uncommitted*
    (holding the new advisory lock) while the other session's call is
    started on its own connection, so the second genuinely has to block
    rather than merely not colliding by luck.

    Worked example: a $100.000 cash payment posts one confirmed entry.
    Two calls for the *same* ``refund_id`` of 100.000 arrive at the same
    instant: one an authorized caller's
    ``explicit_funding=[(explicit_account, 100.000)]``, the other the
    plain automatic cascade (``explicit_funding=None``, which would fund
    the identical 100.000 from the cash account via tier 1). Without the
    new lock, neither call's uncommitted row is visible to the other's
    own ``_existing_refund_legs`` replay check (the two paths use
    different idempotency keys), so both would commit — refund ``R``
    funded twice for 200.000 against a 100.000 refund. With the lock,
    whichever call goes second blocks until the first commits, then finds
    the refund already fully funded and replays the same legs instead of
    posting a second, independent outflow.
    """
    payment_id, refund_id = uuid4(), uuid4()
    await post_payment_recorded(
        db_session,
        _payment_payload(test_clinic.id, payment_id=payment_id, amount="100.000", method="cash"),
    )
    explicit_account = await _bank_account(db_session, test_clinic, "Explicit Funding Bank")
    explicit_account_id = explicit_account.id
    # Visible to the two independent connections below.
    await db_session.commit()

    payload = _refund_payload(
        test_clinic.id, payment_id=payment_id, refund_id=refund_id, amount="100.000"
    )

    engine_explicit = create_async_engine(TEST_DATABASE_URL, poolclass=NullPool)
    engine_cascade = create_async_engine(TEST_DATABASE_URL, poolclass=NullPool)
    results: dict[str, dict] = {}
    try:
        await asyncio.gather(
            _refund_on_its_own_connection(
                engine_explicit,
                payload,
                delay_before_start=0.0,
                hold_after_post=_HOLD_SECONDS,
                label="explicit",
                results=results,
                explicit_funding=[(explicit_account_id, Decimal("100.000"))],
            ),
            _refund_on_its_own_connection(
                engine_cascade,
                payload,
                delay_before_start=_HEAD_START_SECONDS,
                hold_after_post=0.0,
                label="cascade",
                results=results,
            ),
        )
    finally:
        await engine_explicit.dispose()
        await engine_cascade.dispose()

    assert set(results) == {"explicit", "cascade"}
    assert [r["outcome"] for r in results.values()] == ["committed", "committed"], (
        f"both calls are a valid resolution of this refund — one funds it, the other "
        f"replays the same funding — neither should raise: {results}"
    )

    # The two calls must agree on exactly the same legs (ids), proving the
    # second one replayed the winner's work rather than posting a second,
    # independent 100.000 outflow under a different key.
    assert results["explicit"]["leg_ids"] == results["cascade"]["leg_ids"], (
        f"the two calls funded this refund with different legs — it was funded twice: {results}"
    )

    persisted = await _refund_entries(db_session, refund_id)
    assert sum(entry.amount for entry in persisted) == Decimal("100.000"), (
        f"refund {refund_id} must be funded exactly once for its own 100.000, not twice: "
        f"{[(e.idempotency_key, e.amount) for e in persisted]}"
    )

    # Timing: the call that went second (it started _HEAD_START_SECONDS
    # after the first, which then holds its transaction open for
    # _HOLD_SECONDS before committing) must have genuinely blocked on the
    # winner's advisory lock for roughly the remaining hold time, not
    # resolved immediately.
    blocked_for = results["cascade"]["resolved_at"] - results["cascade"]["started_at"]
    assert blocked_for >= _HOLD_SECONDS - _HEAD_START_SECONDS - 0.15, (
        f"the second call resolved {blocked_for:.3f}s after it started — expected it to "
        f"block for ~{_HOLD_SECONDS - _HEAD_START_SECONDS:.1f}s on the first call's "
        "(clinic_id, refund_id) advisory lock. Resolving immediately means the two were "
        "never actually serialized and only happened not to collide"
    )


# --------------------------------------------------------------------------
# Production fidelity: the same cash refund against the REAL migrated schema
# --------------------------------------------------------------------------

_BACKEND_ROOT = Path(__file__).resolve().parents[3]
_ALEMBIC_INI = _BACKEND_ROOT / "alembic.ini"


def _alembic(*args: str) -> None:
    subprocess.run(
        [sys.executable, "-m", "alembic", "-c", str(_ALEMBIC_INI), *args],
        cwd=_BACKEND_ROOT,
        check=True,
    )


def _dsn() -> str:
    return settings.DATABASE_URL.replace("postgresql+asyncpg://", "postgresql://")


async def _seed_migrated_clinic() -> dict[str, uuid_module.UUID]:
    """One organization → clinic on the real migrated schema, via raw
    asyncpg. ``organization_id`` is populated because the migrated schema
    has it NOT NULL (migration 0011) — unlike the ``create_all`` test
    schema, where it is deliberately nullable."""
    conn = await asyncpg.connect(_dsn())
    try:
        org_id = uuid_module.uuid4()
        clinic_id = uuid_module.uuid4()
        await conn.execute(
            "INSERT INTO organizations (id, name, base_currency, created_at, updated_at) "
            "VALUES ($1, $2, 'USD', now(), now())",
            org_id,
            f"Refund Posting Org {uuid_module.uuid4().hex[:8]}",
        )
        await conn.execute(
            "INSERT INTO clinics "
            "(id, organization_id, name, tax_id, timezone, address, settings, "
            "created_at, updated_at) "
            "VALUES ($1, $2, $3, $4, 'Asia/Beirut', '{}', '{}', now(), now())",
            clinic_id,
            org_id,
            "Refund Posting Clinic",
            f"B{uuid_module.uuid4().int % 10**8:08d}",
        )
        return {"organization_id": org_id, "clinic_id": clinic_id}
    finally:
        await conn.close()


async def _cleanup_migrated_clinic(ctx: dict[str, uuid_module.UUID]) -> None:
    """This test's own rows only. Deletion order matters: both
    ``fund_consumptions.source_entry_id`` and ``treasury_entries
    .account_id`` are ON DELETE RESTRICT, so children go first."""
    conn = await asyncpg.connect(_dsn())
    try:
        await conn.execute("DELETE FROM fund_consumptions WHERE clinic_id = $1", ctx["clinic_id"])
        await conn.execute("DELETE FROM treasury_entries WHERE clinic_id = $1", ctx["clinic_id"])
        await conn.execute("DELETE FROM treasury_accounts WHERE clinic_id = $1", ctx["clinic_id"])
        await conn.execute("DELETE FROM clinics WHERE id = $1", ctx["clinic_id"])
        await conn.execute("DELETE FROM organizations WHERE id = $1", ctx["organization_id"])
    finally:
        await conn.close()


@pytest.mark.alembic_roundtrip
def test_cash_refund_posts_cleanly_against_the_real_migrated_schema_with_its_bounds_trigger() -> (
    None
):
    """The production-fidelity half of the tier-1 correction.

    Every other test in this file runs against the shared ``db_session``
    fixture's ``create_all`` schema, which has **no** knowledge of
    ``fn_check_fund_consumption_bounds()`` — it is raw SQL inside
    ``tre_0008``'s ``op.execute(...)``. That is exactly the blind spot
    that let the original tier-1 bug ship in the first place: an
    implementation that writes a ``FundConsumption`` against a
    *confirmed* payment entry passes every ``create_all`` test and then
    raises ``fund_consumptions: source treasury entry ... is not
    consumable (status=confirmed, source_type=payment)`` on the first
    real cash refund in production.

    So this one drives a real ``alembic upgrade heads`` and runs the
    actual cash payment → cash refund sequence through real sessions on
    the migrated database, asserting the refund posts cleanly (no trigger
    rejection) and lands on the same account the payment did. Marked
    ``alembic_roundtrip`` and excluded from the default run, same policy
    as its siblings; it needs exactly one connection at a time, so this
    sandbox's documented ``db_test`` memory ceiling does not apply.
    """
    _alembic("upgrade", "heads")
    ctx = asyncio.run(_seed_migrated_clinic())

    async def _run() -> tuple[UUID, UUID, Decimal, int]:
        engine = create_async_engine(settings.DATABASE_URL, poolclass=NullPool)
        try:
            maker = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
            payment_id, refund_id = uuid4(), uuid4()
            async with maker() as db:
                original = await post_payment_recorded(
                    db,
                    _payment_payload(
                        ctx["clinic_id"], payment_id=payment_id, amount="200.000", method="cash"
                    ),
                )
                await db.commit()
                original_account_id, original_status = original.account_id, original.status
            async with maker() as db:
                legs = await post_payment_refunded(
                    db,
                    _refund_payload(
                        ctx["clinic_id"],
                        payment_id=payment_id,
                        refund_id=refund_id,
                        amount="50.000",
                    ),
                )
                await db.commit()
                assert original_status == "confirmed"
                assert len(legs) == 1, f"expected exactly one tier-1 leg, got {len(legs)}"
                leg_account_id, leg_amount = legs[0].account_id, legs[0].amount
            async with maker() as db:
                consumptions = (
                    await db.execute(
                        select(func.count())
                        .select_from(FundConsumption)
                        .where(FundConsumption.clinic_id == ctx["clinic_id"])
                    )
                ).scalar_one()
            return original_account_id, leg_account_id, leg_amount, consumptions
        finally:
            await engine.dispose()

    try:
        original_account_id, leg_account_id, leg_amount, consumptions = asyncio.run(_run())
        assert leg_account_id == original_account_id, (
            "on the real migrated schema too, a cash refund must leave the cash "
            "account the payment arrived in"
        )
        assert leg_amount == Decimal("50.000")
        assert consumptions == 0, (
            "a confirmed payment entry is not a consumable fund per "
            "fn_check_fund_consumption_bounds() — no row may be written against it"
        )
    finally:
        asyncio.run(_cleanup_migrated_clinic(ctx))
