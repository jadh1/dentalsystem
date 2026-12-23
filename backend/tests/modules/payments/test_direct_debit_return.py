"""F6 Task 17 (financial architecture program) — verification-only.

Proves a `direct_debit` payment that was confirmed via Task 16's staged-
collection mechanism and later "returned" (bounced back by the patient's
bank) is reversible through the **existing** `payments.workflow
.refund_payment` function, using `reason_code="payment_returned"`
(added to `REFUND_REASON_CODES` in Task 3) — exactly like any other
refund, with zero method-specific branching anywhere in the refund path.

No production code is expected to change for this task. Goes through the
real lifecycle end-to-end, same shape as:

- `tests/modules/payments/test_staged_collection.py` for
  `staged_collection.claim()` → `workflow.record_payment(...,
  pending_collection_id=...)`;
- `tests/modules/treasury/test_events.py` for exercising the real,
  process-global `event_bus` (never calling `treasury.posting
  .post_payment_refunded` directly) — `record_payment`/`refund_payment`
  publish `PAYMENT_RECORDED`/`PAYMENT_REFUNDED` transactionally
  (`db=db`, ADR 0019), and treasury's real subscribers post the
  matching `TreasuryEntry` rows inside that same session.

A same-amount `cash` payment+refund is built alongside the direct-debit
one in each test as a concrete "control" — the "identical in shape"
claim is checked by comparing the two `Refund` rows' columns directly,
not just asserted in prose.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth.models import Clinic, ClinicMembership
from app.modules.patients.models import Patient
from app.modules.payments import staged_collection
from app.modules.payments.exceptions import PaymentWorkflowError
from app.modules.payments.models import Refund
from app.modules.payments.service import LedgerService
from app.modules.payments.workflow import record_payment, refund_payment
from app.modules.treasury.models import TreasuryEntry


async def _acting_user_id(db: AsyncSession, clinic_id) -> object:
    membership = (
        await db.execute(select(ClinicMembership).where(ClinicMembership.clinic_id == clinic_id))
    ).scalar_one()
    return membership.user_id


async def _treasury_entries_for(db: AsyncSession, source_id) -> list[TreasuryEntry]:
    return list(
        (await db.execute(select(TreasuryEntry).where(TreasuryEntry.source_id == source_id)))
        .scalars()
        .all()
    )


async def _refund_legs_for(db: AsyncSession, refund_id) -> list[TreasuryEntry]:
    return list(
        (
            await db.execute(
                select(TreasuryEntry).where(
                    TreasuryEntry.source_type == "refund",
                    TreasuryEntry.source_id == refund_id,
                )
            )
        )
        .scalars()
        .all()
    )


@pytest.mark.asyncio
async def test_a_returned_direct_debit_is_refunded_through_the_existing_mechanism_not_a_new_one(
    db_session: AsyncSession, test_clinic: Clinic, test_patient: Patient
) -> None:
    user_id = await _acting_user_id(db_session, test_clinic.id)

    # --- Step 1: claim + confirm a real direct_debit payment through the
    # actual Task 16 staged-collection lifecycle (not a hand-built Payment
    # row). ---
    staged = await staged_collection.claim(
        db_session,
        clinic_id=test_clinic.id,
        patient_id=test_patient.id,
        method="direct_debit",
        amount=Decimal("100.00"),
        currency="USD",
        allocations=[{"target_type": "on_account", "amount": "100.00"}],
        claimed_by=user_id,
    )
    await db_session.commit()

    dd_payment = await record_payment(
        db_session,
        clinic_id=test_clinic.id,
        currency="USD",
        patient_id=test_patient.id,
        amount=Decimal("100.00"),
        method="direct_debit",
        payment_date=date.today(),
        recorded_by=user_id,
        allocations=[{"target_type": "on_account", "amount": "100.00"}],
        pending_collection_id=staged.id,
    )
    await db_session.commit()

    # Control: an ordinary cash payment of the same amount, for the same
    # patient — used below to make the "identical in shape" claim
    # concrete rather than just asserted in prose.
    cash_payment = await record_payment(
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

    # Confirm the staged confirmation actually posted a *confirmed*
    # treasury entry (non-card methods post confirmed immediately,
    # per treasury/posting.py's own Task 12 behaviour) — this is what
    # tier 1 of the refund cascade below is expected to draw from.
    dd_original_entries = await _treasury_entries_for(db_session, dd_payment.id)
    assert len(dd_original_entries) == 1
    assert dd_original_entries[0].status == "confirmed"
    assert dd_original_entries[0].kind == "payment_in"

    ledger_before = await LedgerService.get_patient_ledger(
        db_session, test_clinic.id, test_patient.id, "USD"
    )
    assert ledger_before.total_paid == Decimal("200.00")
    assert ledger_before.on_account_balance == Decimal("200.00")

    # --- Step 2: refund the bounced direct-debit payment through the
    # existing, unmodified refund_payment() — reason_code="payment_returned". ---
    dd_refund = await refund_payment(
        db_session,
        clinic_id=test_clinic.id,
        payment=dd_payment,
        amount=Decimal("100.00"),
        method="direct_debit",
        reason_code="payment_returned",
        reason_note="Bank returned the direct debit (insufficient funds)",
        refunded_by=user_id,
    )
    await db_session.commit()

    # Control refund: same amount, ordinary cash payment, an everyday
    # reason code.
    cash_refund = await refund_payment(
        db_session,
        clinic_id=test_clinic.id,
        payment=cash_payment,
        amount=Decimal("100.00"),
        method="cash",
        reason_code="overpaid",
        reason_note=None,
        refunded_by=user_id,
    )
    await db_session.commit()

    # 1. The two Refund rows are identical in *shape* — same columns, no
    # direct-debit-only field anywhere on the model, same amount/clinic,
    # the only difference being the semantically-expected method/reason.
    assert set(dd_refund.__table__.columns.keys()) == set(cash_refund.__table__.columns.keys())
    assert dd_refund.amount == cash_refund.amount == Decimal("100.00")
    assert dd_refund.clinic_id == cash_refund.clinic_id == test_clinic.id
    assert dd_refund.method == "direct_debit"
    assert dd_refund.reason_code == "payment_returned"
    assert cash_refund.method == "cash"
    assert cash_refund.reason_code == "overpaid"

    # 2. Ledger state afterward: both payments fully refunded — net paid
    # back to 0 for the combined total, exactly what an ordinary
    # cash-only pair of refunds would also produce.
    ledger_after = await LedgerService.get_patient_ledger(
        db_session, test_clinic.id, test_patient.id, "USD"
    )
    assert ledger_after.total_paid == Decimal("0.00")

    # 3. Treasury side: the direct-debit refund's outflow leg exists (via
    # the real PAYMENT_REFUNDED event → treasury's real subscriber →
    # post_payment_refunded, reached through refund_payment's own
    # transactional publish — never called directly), and it drew from
    # tier 1 (the direct-debit payment's own confirmed entry), not tier 3
    # (the clinic's generic bank account).
    dd_refund_legs = await _refund_legs_for(db_session, dd_refund.id)
    assert len(dd_refund_legs) == 1
    dd_leg = dd_refund_legs[0]
    assert dd_leg.kind == "payment_out"
    assert dd_leg.amount == Decimal("100.000")
    assert dd_leg.origin_payment_id == dd_payment.id
    assert dd_leg.account_id == dd_original_entries[0].account_id, (
        "tier 1 must fund from the direct-debit payment's own original "
        "entry, not the clinic's generic bank account (tier 3)"
    )

    # And the cash refund's leg looks exactly the same shape, confirming
    # there is no special-cased direct-debit treasury path either.
    cash_original_entries = await _treasury_entries_for(db_session, cash_payment.id)
    cash_refund_legs = await _refund_legs_for(db_session, cash_refund.id)
    assert len(cash_refund_legs) == 1
    cash_leg = cash_refund_legs[0]
    assert cash_leg.kind == dd_leg.kind == "payment_out"
    assert cash_leg.amount == dd_leg.amount == Decimal("100.000")
    assert cash_leg.account_id == cash_original_entries[0].account_id


@pytest.mark.asyncio
async def test_a_partially_returned_direct_debit_respects_the_same_cap_as_any_other_method(
    db_session: AsyncSession, test_clinic: Clinic, test_patient: Patient
) -> None:
    """A bank doesn't always bounce the whole direct debit back at once —
    this covers the partial-refund half explicitly asked for in the
    task brief, and proves the per-payment refund cap
    (`Σ refund.amount ≤ payment.amount`, `workflow.py`'s own stated
    invariant) applies identically to a direct-debit-originated payment
    as to any other: a first partial `payment_returned` refund succeeds,
    an over-refund attempt beyond the remaining headroom is rejected
    with the exact same error ordinary refunds raise, and draining the
    exact remainder afterward succeeds — two legs, same tier-1 account,
    summing to the full original amount.
    """
    user_id = await _acting_user_id(db_session, test_clinic.id)

    staged = await staged_collection.claim(
        db_session,
        clinic_id=test_clinic.id,
        patient_id=test_patient.id,
        method="direct_debit",
        amount=Decimal("80.00"),
        currency="USD",
        allocations=[{"target_type": "on_account", "amount": "80.00"}],
        claimed_by=user_id,
    )
    await db_session.commit()

    dd_payment = await record_payment(
        db_session,
        clinic_id=test_clinic.id,
        currency="USD",
        patient_id=test_patient.id,
        amount=Decimal("80.00"),
        method="direct_debit",
        payment_date=date.today(),
        recorded_by=user_id,
        allocations=[{"target_type": "on_account", "amount": "80.00"}],
        pending_collection_id=staged.id,
    )
    await db_session.commit()

    # Partial bounce: the bank only returned 30 of the 80.
    partial_refund = await refund_payment(
        db_session,
        clinic_id=test_clinic.id,
        payment=dd_payment,
        amount=Decimal("30.00"),
        method="direct_debit",
        reason_code="payment_returned",
        reason_note="Partial bounce — bank returned 30.00 of 80.00",
        refunded_by=user_id,
    )
    await db_session.commit()
    assert partial_refund.amount == Decimal("30.00")

    # Remaining headroom is exactly 50.00 — the same cap check
    # refund_payment enforces for every method must reject 51.00 here too.
    with pytest.raises(PaymentWorkflowError, match="exceeds remaining cap"):
        await refund_payment(
            db_session,
            clinic_id=test_clinic.id,
            payment=dd_payment,
            amount=Decimal("51.00"),
            method="direct_debit",
            reason_code="payment_returned",
            reason_note=None,
            refunded_by=user_id,
        )

    # Draining the exact remainder succeeds.
    final_refund = await refund_payment(
        db_session,
        clinic_id=test_clinic.id,
        payment=dd_payment,
        amount=Decimal("50.00"),
        method="direct_debit",
        reason_code="payment_returned",
        reason_note="Remainder of the bounced direct debit",
        refunded_by=user_id,
    )
    await db_session.commit()

    ledger_after = await LedgerService.get_patient_ledger(
        db_session, test_clinic.id, test_patient.id, "USD"
    )
    assert ledger_after.total_paid == Decimal("0.00")

    # Both refund legs drew from the same tier-1 (original payment) account,
    # and together they sum to exactly the original payment amount.
    dd_original_entries = await _treasury_entries_for(db_session, dd_payment.id)
    assert len(dd_original_entries) == 1

    partial_legs = await _refund_legs_for(db_session, partial_refund.id)
    final_legs = await _refund_legs_for(db_session, final_refund.id)
    assert len(partial_legs) == 1
    assert len(final_legs) == 1
    assert partial_legs[0].account_id == final_legs[0].account_id == dd_original_entries[0].account_id
    assert partial_legs[0].amount + final_legs[0].amount == Decimal("80.000")

    # Exactly two Refund rows exist for this payment, both reason_code
    # "payment_returned" — no new reason code, no new row shape.
    refund_rows = list(
        (
            await db_session.execute(select(Refund).where(Refund.payment_id == dd_payment.id))
        )
        .scalars()
        .all()
    )
    assert len(refund_rows) == 2
    assert {r.reason_code for r in refund_rows} == {"payment_returned"}
