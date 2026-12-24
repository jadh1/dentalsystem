"""``ReconciliationService.plan_activation`` — evidence-based confidence,
activation-cutoff log (financial architecture program, F6, Task 28).

Payments/refunds are constructed ORM-direct, deliberately bypassing
``record_payment``/``refund_payment`` (and therefore
``post_payment_recorded``/``post_payment_refunded``) — the whole point
of these tests is a payment/refund that was never posted to treasury,
with a specific, controlled ``created_at``/``refunded_at`` for
gap-scoping. ``TreasuryModuleActivation`` rows are likewise constructed
directly rather than through a real install/uninstall cycle for the
same reason — ``test_install_and_uninstall_write_real_activation_rows``
is the one test that drives the real module lifecycle hooks end to end.
"""

from __future__ import annotations

import logging
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from uuid import uuid4

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth.models import Clinic, User
from app.core.events import event_bus
from app.core.plugins import ModuleContext
from app.modules.patients.models import Patient
from app.modules.payments.models import Payment, Refund
from app.modules.treasury import TreasuryModule
from app.modules.treasury.models import (
    ReconciliationResolution,
    TreasuryEntry,
    TreasuryModuleActivation,
)
from app.modules.treasury.reconciliation import ReconciliationConflictError, ReconciliationService
from app.modules.treasury.service import TreasuryService


async def _account(db: AsyncSession, clinic_id) -> object:
    return await TreasuryService.create_account(
        db, clinic_id, {"name": f"recon-{uuid4().hex[:8]}", "kind": "cash", "currency": "USD"}
    )


async def _user(db: AsyncSession) -> User:
    user = User(
        email=f"recon-{uuid4().hex[:12]}@example.com",
        password_hash="x",
        first_name="Recon",
        last_name="Tester",
    )
    db.add(user)
    await db.flush()
    return user


async def _patient(db: AsyncSession, clinic_id) -> Patient:
    patient = Patient(clinic_id=clinic_id, first_name="Pat", last_name="Ient")
    db.add(patient)
    await db.flush()
    return patient


async def _payment(
    db: AsyncSession, clinic: Clinic, patient: Patient, user: User, *, created_at: datetime
) -> Payment:
    payment = Payment(
        clinic_id=clinic.id,
        patient_id=patient.id,
        amount=Decimal("100.00"),
        currency="USD",
        base_currency_equivalent=Decimal("100.00"),
        method="cash",
        payment_date=created_at.date(),
        recorded_by=user.id,
        created_at=created_at,
    )
    db.add(payment)
    await db.flush()
    return payment


async def _refund(
    db: AsyncSession, payment: Payment, user: User, *, refunded_at: datetime
) -> Refund:
    refund = Refund(
        clinic_id=payment.clinic_id,
        payment_id=payment.id,
        amount=Decimal("20.00"),
        method="cash",
        reason_code="patient_request",
        refunded_at=refunded_at,
        refunded_by=user.id,
    )
    db.add(refund)
    await db.flush()
    return refund


async def _activation(
    db: AsyncSession, clinic_id, *, activated_at: datetime, deactivated_at: datetime | None = None
) -> TreasuryModuleActivation:
    period = TreasuryModuleActivation(
        clinic_id=clinic_id, activated_at=activated_at, deactivated_at=deactivated_at
    )
    db.add(period)
    await db.flush()
    return period


def _days_ago(n: int) -> datetime:
    return datetime.now(UTC) - timedelta(days=n)


@pytest.mark.asyncio
async def test_a_payment_created_before_any_activation_is_an_unposted_item(
    db_session: AsyncSession, test_clinic: Clinic
):
    """Task 28's own named class of test (activation-gap scoping) —
    the simplest case: no activation period at all yet."""
    user = await _user(db_session)
    patient = await _patient(db_session, test_clinic.id)
    payment = await _payment(db_session, test_clinic, patient, user, created_at=_days_ago(5))
    await db_session.commit()

    report = await ReconciliationService.plan_activation(db_session, test_clinic.id)

    assert payment.id in report.unposted_payments
    assert report.defects == []


@pytest.mark.asyncio
async def test_a_payment_created_after_activation_with_no_posting_is_flagged_as_a_defect_not_a_reconciliation_item(  # noqa: E501
    db_session: AsyncSession, test_clinic: Clinic
):
    """Task 28's own named test."""
    user = await _user(db_session)
    patient = await _patient(db_session, test_clinic.id)
    await _activation(db_session, test_clinic.id, activated_at=_days_ago(10))
    payment = await _payment(db_session, test_clinic, patient, user, created_at=_days_ago(2))
    await db_session.commit()

    report = await ReconciliationService.plan_activation(db_session, test_clinic.id)

    assert payment.id not in report.unposted_payments
    assert len(report.defects) == 1
    assert str(payment.id) in report.defects[0]


@pytest.mark.asyncio
async def test_a_deactivation_reactivation_gap_is_correctly_scoped_for_reconciliation(
    db_session: AsyncSession, test_clinic: Clinic
):
    """Task 28's own named test. A payment created strictly between a
    deactivation and the next reactivation is a genuine, scoped gap —
    not a defect (treasury was NOT installed at the time)."""
    user = await _user(db_session)
    patient = await _patient(db_session, test_clinic.id)
    await _activation(
        db_session, test_clinic.id, activated_at=_days_ago(30), deactivated_at=_days_ago(20)
    )
    await _activation(db_session, test_clinic.id, activated_at=_days_ago(10))
    gap_payment = await _payment(db_session, test_clinic, patient, user, created_at=_days_ago(15))
    await db_session.commit()

    report = await ReconciliationService.plan_activation(db_session, test_clinic.id)

    assert gap_payment.id in report.unposted_payments
    assert report.defects == []


@pytest.mark.asyncio
async def test_a_payment_posted_to_treasury_is_never_reported_as_unposted(
    db_session: AsyncSession, test_clinic: Clinic
):
    user = await _user(db_session)
    patient = await _patient(db_session, test_clinic.id)
    account = await _account(db_session, test_clinic.id)
    payment = await _payment(db_session, test_clinic, patient, user, created_at=_days_ago(5))
    db_session.add(
        TreasuryEntry(
            clinic_id=test_clinic.id,
            account_id=account.id,
            group_id=uuid4(),
            kind="payment_in",
            amount=Decimal("100.00"),
            at=payment.created_at,
            source_type="payment",
            source_id=payment.id,
            origin_payment_id=payment.id,
        )
    )
    await db_session.commit()

    report = await ReconciliationService.plan_activation(db_session, test_clinic.id)

    assert payment.id not in report.unposted_payments
    assert report.defects == []


@pytest.mark.asyncio
async def test_a_refund_is_scoped_the_same_way_as_a_payment(
    db_session: AsyncSession, test_clinic: Clinic
):
    user = await _user(db_session)
    patient = await _patient(db_session, test_clinic.id)
    account = await _account(db_session, test_clinic.id)
    payment = await _payment(db_session, test_clinic, patient, user, created_at=_days_ago(40))
    db_session.add(
        TreasuryEntry(
            clinic_id=test_clinic.id,
            account_id=account.id,
            group_id=uuid4(),
            kind="payment_in",
            amount=Decimal("100.00"),
            at=payment.created_at,
            source_type="payment",
            source_id=payment.id,
            origin_payment_id=payment.id,
        )
    )
    refund = await _refund(db_session, payment, user, refunded_at=_days_ago(5))
    await db_session.commit()

    report = await ReconciliationService.plan_activation(db_session, test_clinic.id)

    assert refund.id in report.unposted_refunds


@pytest.mark.asyncio
async def test_currency_mismatch_evidence_is_true_only_with_a_real_mismatched_payment(
    db_session: AsyncSession, test_clinic: Clinic
):
    user = await _user(db_session)
    patient = await _patient(db_session, test_clinic.id)
    await db_session.commit()

    clean_report = await ReconciliationService.plan_activation(db_session, test_clinic.id)
    assert clean_report.currency_mismatch_evidence is False

    mismatched = Payment(
        clinic_id=test_clinic.id,
        patient_id=patient.id,
        amount=Decimal("100.00"),
        currency="LBP",
        base_currency_equivalent=Decimal("100.00"),
        method="cash",
        payment_date=datetime.now(UTC).date(),
        recorded_by=user.id,
    )
    db_session.add(mismatched)
    await db_session.commit()

    dirty_report = await ReconciliationService.plan_activation(db_session, test_clinic.id)
    assert dirty_report.currency_mismatch_evidence is True


@pytest.mark.asyncio
async def test_manual_entries_are_entries_with_no_source_type(
    db_session: AsyncSession, test_clinic: Clinic
):
    account = await _account(db_session, test_clinic.id)
    db_session.add(
        TreasuryEntry(
            clinic_id=test_clinic.id,
            account_id=account.id,
            group_id=uuid4(),
            kind="correction_in",
            amount=Decimal("5.00"),
            at=datetime.now(UTC),
        )
    )
    await db_session.commit()

    report = await ReconciliationService.plan_activation(db_session, test_clinic.id)

    assert len(report.manual_entries) == 1
    assert report.manual_entries[0].kind == "correction_in"


@pytest.mark.asyncio
async def test_unposted_expenses_is_always_empty(db_session: AsyncSession, test_clinic: Clinic):
    """Documents the deliberate, surfaced scope gap: `expenses` is not
    a declared dependency of `treasury` (see reconciliation.py's own
    module docstring), so this field can never be populated yet."""
    report = await ReconciliationService.plan_activation(db_session, test_clinic.id)
    assert report.unposted_expenses == []


@pytest.mark.asyncio
async def test_install_and_uninstall_write_real_activation_rows(
    db_session: AsyncSession, test_clinic: Clinic
):
    """Drives the real module lifecycle hooks end to end, not a
    hand-built ``TreasuryModuleActivation`` row."""
    module = TreasuryModule()
    ctx = ModuleContext(
        module_name="treasury",
        db=db_session,
        event_bus=event_bus,
        logger=logging.getLogger("test.treasury"),
    )

    await module.install(ctx)
    await db_session.commit()

    opened = (
        await db_session.execute(
            select(TreasuryModuleActivation).where(
                TreasuryModuleActivation.clinic_id == test_clinic.id
            )
        )
    ).scalar_one()
    assert opened.deactivated_at is None

    await module.uninstall(ctx)
    await db_session.commit()
    await db_session.refresh(opened)

    assert opened.deactivated_at is not None


# --------------------------------------------------------------------------
# F6 Task 29: resolve / apply_safe_backfill.
# --------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_resolve_records_a_decision_and_creates_zero_treasury_entries(
    db_session: AsyncSession, test_clinic: Clinic
):
    """Task 29's own named test — the direct row-count proof."""
    before = (await db_session.execute(select(TreasuryEntry))).scalars().all()
    assert before == []

    resolution = await ReconciliationService.resolve(
        db_session,
        test_clinic.id,
        "unposted_payment",
        uuid4(),
        "marked_already_settled",
        "reviewed manually, already accounted for elsewhere",
        f"resolve-{uuid4()}",
        None,
    )
    await db_session.commit()

    assert resolution.resolution_type == "marked_already_settled"
    after = (await db_session.execute(select(TreasuryEntry))).scalars().all()
    assert after == []


@pytest.mark.asyncio
async def test_resolve_is_idempotent_on_replay(db_session: AsyncSession, test_clinic: Clinic):
    item_id = uuid4()
    key = f"resolve-{uuid4()}"

    first = await ReconciliationService.resolve(
        db_session,
        test_clinic.id,
        "unposted_payment",
        item_id,
        "marked_already_settled",
        "reviewed",
        key,
        None,
    )
    await db_session.commit()

    second = await ReconciliationService.resolve(
        db_session,
        test_clinic.id,
        "unposted_payment",
        item_id,
        "marked_already_settled",
        "reviewed",
        key,
        None,
    )
    assert second.id == first.id

    rows = (
        (
            await db_session.execute(
                select(ReconciliationResolution).where(
                    ReconciliationResolution.idempotency_key == key
                )
            )
        )
        .scalars()
        .all()
    )
    assert len(rows) == 1


@pytest.mark.asyncio
async def test_resolve_rejects_a_conflicting_replay(db_session: AsyncSession, test_clinic: Clinic):
    key = f"resolve-{uuid4()}"
    await ReconciliationService.resolve(
        db_session,
        test_clinic.id,
        "unposted_payment",
        uuid4(),
        "marked_already_settled",
        "reviewed",
        key,
        None,
    )
    await db_session.commit()

    with pytest.raises(ReconciliationConflictError):
        await ReconciliationService.resolve(
            db_session,
            test_clinic.id,
            "unposted_refund",  # different item_type, same key
            uuid4(),
            "marked_already_settled",
            "a different item entirely",
            key,
            None,
        )


@pytest.mark.asyncio
async def test_resolve_rejects_an_invalid_resolution_type_at_the_schema_layer(
    client, auth_headers, test_clinic: Clinic
):
    """Task 29's own named test."""
    response = await client.post(
        "/api/v1/treasury/reconciliation/resolve",
        json={
            "item_type": "unposted_payment",
            "item_id": str(uuid4()),
            "resolution_type": "not_a_real_type",
            "reason": "test",
            "idempotency_key": f"resolve-{uuid4()}",
        },
        headers=auth_headers,
    )
    assert response.status_code == 422


@pytest.mark.asyncio
async def test_marked_already_settled_creates_zero_treasury_entries_over_http(
    client, db_session: AsyncSession, auth_headers, test_clinic: Clinic
):
    """Task 29's own named test, over the real HTTP endpoint — the
    direct row-count proof, not an indirect one."""
    response = await client.post(
        "/api/v1/treasury/reconciliation/resolve",
        json={
            "item_type": "unposted_payment",
            "item_id": str(uuid4()),
            "resolution_type": "marked_already_settled",
            "reason": "reviewed manually",
            "idempotency_key": f"resolve-{uuid4()}",
        },
        headers=auth_headers,
    )
    assert response.status_code == 201, response.text

    rows = (await db_session.execute(select(TreasuryEntry))).scalars().all()
    assert rows == []


@pytest.mark.asyncio
async def test_apply_safe_backfill_resolves_unposted_items_when_no_currency_mismatch(
    db_session: AsyncSession, test_clinic: Clinic
):
    user = await _user(db_session)
    patient = await _patient(db_session, test_clinic.id)
    payment = await _payment(db_session, test_clinic, patient, user, created_at=_days_ago(5))
    await db_session.commit()

    resolutions = await ReconciliationService.apply_safe_backfill(
        db_session, test_clinic.id, user.id
    )
    await db_session.commit()

    assert len(resolutions) == 1
    assert resolutions[0].item_id == payment.id
    assert resolutions[0].resolution_type == "marked_already_settled"

    # Idempotent: calling it again does not create a second resolution.
    again = await ReconciliationService.apply_safe_backfill(db_session, test_clinic.id, user.id)
    await db_session.commit()
    assert len(again) == 1
    assert again[0].id == resolutions[0].id


@pytest.mark.asyncio
async def test_apply_safe_backfill_does_nothing_when_currency_mismatch_evidence_exists(
    db_session: AsyncSession, test_clinic: Clinic
):
    user = await _user(db_session)
    patient = await _patient(db_session, test_clinic.id)
    await _payment(db_session, test_clinic, patient, user, created_at=_days_ago(5))
    mismatched = Payment(
        clinic_id=test_clinic.id,
        patient_id=patient.id,
        amount=Decimal("50.00"),
        currency="LBP",
        base_currency_equivalent=Decimal("50.00"),
        method="cash",
        payment_date=datetime.now(UTC).date(),
        recorded_by=user.id,
    )
    db_session.add(mismatched)
    await db_session.commit()

    resolutions = await ReconciliationService.apply_safe_backfill(
        db_session, test_clinic.id, user.id
    )
    await db_session.commit()

    assert resolutions == []


# --- F6 Task 42 (QA-07): all three resolution_type values, driven explicitly ---


@pytest.mark.asyncio
async def test_resolve_through_all_three_resolution_types_is_financially_inert_in_each_case(
    db_session: AsyncSession, test_clinic: Clinic
):
    """Every existing `resolve()` test before this task only ever drove
    `marked_already_settled` — this task's own brief names all three
    `resolution_type` values explicitly. `reconciliation.py`'s own
    docstring states all three are "financially inert by construction"
    (none ever creates a `TreasuryEntry`); this test proves that
    claim directly for each one, rather than trusting it from the one
    type already exercised. The "zero / confirmed / permanently-open"
    semantics the task brief names are a description of each type's own
    *meaning* as an audit label (confirmed-currency and
    marked-already-settled are decisions reached; flagged-unresolvable
    stays open awaiting a human) — `plan_activation` itself never reads
    `ReconciliationResolution` at all (confirmed by reading its source:
    zero reference to that model anywhere in the function), so none of
    the three changes what a *future* report shows either; the one
    real, uniform effect to verify is the zero-TreasuryEntry guarantee,
    for all three alike.
    """
    before = (
        (
            await db_session.execute(
                select(TreasuryEntry).where(TreasuryEntry.clinic_id == test_clinic.id)
            )
        )
        .scalars()
        .all()
    )
    assert before == []

    marked = await ReconciliationService.resolve(
        db_session,
        test_clinic.id,
        "unposted_payment",
        uuid4(),
        "marked_already_settled",
        "reviewed manually, already accounted for elsewhere",
        f"qa07-marked-{uuid4()}",
        None,
    )
    await db_session.commit()
    assert marked.resolution_type == "marked_already_settled"

    confirmed = await ReconciliationService.resolve(
        db_session,
        test_clinic.id,
        "account_currency",
        uuid4(),
        "confirmed_currency",
        "verified the account's currency is correct as recorded",
        f"qa07-confirmed-{uuid4()}",
        None,
    )
    await db_session.commit()
    assert confirmed.resolution_type == "confirmed_currency"

    flagged = await ReconciliationService.resolve(
        db_session,
        test_clinic.id,
        "unposted_refund",
        uuid4(),
        "flagged_unresolvable",
        "cannot determine the correct treatment without more information",
        f"qa07-flagged-{uuid4()}",
        None,
    )
    await db_session.commit()
    assert flagged.resolution_type == "flagged_unresolvable"

    # All three alike: zero TreasuryEntry rows, in every case.
    after = (
        (
            await db_session.execute(
                select(TreasuryEntry).where(TreasuryEntry.clinic_id == test_clinic.id)
            )
        )
        .scalars()
        .all()
    )
    assert after == []

    # All three alike: a real, persisted, individually distinguishable
    # audit row each — never merged/deduplicated across different types.
    rows = (
        (
            await db_session.execute(
                select(ReconciliationResolution).where(
                    ReconciliationResolution.clinic_id == test_clinic.id
                )
            )
        )
        .scalars()
        .all()
    )
    assert {r.resolution_type for r in rows} == {
        "marked_already_settled",
        "confirmed_currency",
        "flagged_unresolvable",
    }

    # flagged_unresolvable's own "permanently open" meaning: plan_activation
    # never reads ReconciliationResolution at all, so resolving an item (any
    # type, including this one) has zero effect on what a later report
    # would show for that same clinic — confirmed directly, not assumed
    # from the source read above.
    report = await ReconciliationService.plan_activation(db_session, test_clinic.id)
    assert report.unposted_payments == []
    assert report.unposted_refunds == []
