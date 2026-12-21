"""GitHub #163: budget acceptance-rate denominator mismatch and the
disappearing-``sent``-estimate bug.

``BudgetReportService.get_summary`` and ``get_by_professional`` both
expose a field named ``acceptance_rate`` — before this fix, the summary
divided accepted / (accepted + rejected) while the professional
breakdown divided accepted / total_created, so the identical cohort
read as two different percentages under the same label. Separately,
``sent`` (a real, distinct workflow state between ``draft`` and a
decision) counted in neither ``pending_count`` nor anywhere else, so a
sent estimate simply vanished from the summary.
"""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal
from uuid import uuid4

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth.models import Clinic, User
from app.modules.budget.models import Budget
from app.modules.patients.models import Patient
from app.modules.reports.services.budget import BudgetReportService


async def _user(db: AsyncSession, *, first_name: str) -> User:
    user = User(
        email=f"{first_name.lower()}-{uuid4().hex[:8]}@test.clinic",
        password_hash="not-a-real-hash",
        first_name=first_name,
        last_name="Staff",
    )
    db.add(user)
    await db.flush()
    return user


async def _budget(
    db: AsyncSession,
    clinic_id,
    patient_id,
    created_by,
    *,
    status: str,
    assigned_professional_id=None,
) -> Budget:
    budget = Budget(
        clinic_id=clinic_id,
        patient_id=patient_id,
        budget_number=f"PRES-{uuid4().hex[:8]}",
        valid_from=date.today(),
        created_by=created_by,
        assigned_professional_id=assigned_professional_id,
        status=status,
        total=Decimal("100.00"),
    )
    db.add(budget)
    return budget


@pytest.mark.asyncio
async def test_acceptance_rate_matches_between_summary_and_professional_breakdown(
    db_session: AsyncSession, test_clinic: Clinic, test_patient: Patient
):
    """1 accepted + 1 rejected + 8 sent, one creator: the ticket's own
    worked example. Before the fix, the summary read 50% while the
    per-professional breakdown read 10% under the same field name.
    """
    creator = await _user(db_session, first_name="Receptionist")
    await _budget(db_session, test_clinic.id, test_patient.id, creator.id, status="accepted")
    await _budget(db_session, test_clinic.id, test_patient.id, creator.id, status="rejected")
    for _ in range(8):
        await _budget(db_session, test_clinic.id, test_patient.id, creator.id, status="sent")
    await db_session.commit()

    date_from = date.today() - timedelta(days=1)
    date_to = date.today() + timedelta(days=1)

    summary = await BudgetReportService.get_summary(db_session, test_clinic.id, date_from, date_to)
    by_professional = await BudgetReportService.get_by_professional(
        db_session, test_clinic.id, date_from, date_to
    )
    row = next(r for r in by_professional if r["professional_id"] == creator.id)

    # Same field, same meaning, same value everywhere now.
    assert summary["acceptance_rate"] == 50.0
    assert row["acceptance_rate"] == 50.0

    # The created-to-accepted conversion (1 of 10) is its own, separately
    # named metric — never confused with acceptance_rate above.
    assert summary["conversion_rate"] == 10.0
    assert row["conversion_rate"] == 10.0

    # The 8 "sent" estimates no longer disappear.
    assert summary["pending_count"] == 8
    assert summary["sent_count"] == 8
    assert summary["draft_count"] == 0
    assert summary["total_created"] == 10


@pytest.mark.asyncio
async def test_draft_and_sent_both_count_as_pending(
    db_session: AsyncSession, test_clinic: Clinic, test_patient: Patient
):
    creator = await _user(db_session, first_name="Receptionist")
    await _budget(db_session, test_clinic.id, test_patient.id, creator.id, status="draft")
    await _budget(db_session, test_clinic.id, test_patient.id, creator.id, status="sent")
    await db_session.commit()

    date_from = date.today() - timedelta(days=1)
    date_to = date.today() + timedelta(days=1)
    summary = await BudgetReportService.get_summary(db_session, test_clinic.id, date_from, date_to)

    assert summary["pending_count"] == 2
    assert summary["draft_count"] == 1
    assert summary["sent_count"] == 1
    # No decisions yet — decided-only acceptance_rate is 0, not undefined/blown up.
    assert summary["acceptance_rate"] == 0.0


@pytest.mark.asyncio
async def test_by_professional_attributes_to_the_treating_professional_not_the_creator(
    db_session: AsyncSession, test_clinic: Clinic, test_patient: Patient
):
    """A receptionist creates an estimate for a dentist: the breakdown
    must attribute it to the dentist (``assigned_professional_id``), not
    to whoever happened to click "create" (``created_by``).
    """
    receptionist = await _user(db_session, first_name="Receptionist")
    dentist = await _user(db_session, first_name="Dentist")
    await _budget(
        db_session,
        test_clinic.id,
        test_patient.id,
        receptionist.id,
        status="accepted",
        assigned_professional_id=dentist.id,
    )
    await db_session.commit()

    date_from = date.today() - timedelta(days=1)
    date_to = date.today() + timedelta(days=1)
    by_professional = await BudgetReportService.get_by_professional(
        db_session, test_clinic.id, date_from, date_to
    )

    assert len(by_professional) == 1
    assert by_professional[0]["professional_id"] == dentist.id
    assert by_professional[0]["professional_name"] == f"{dentist.first_name} {dentist.last_name}"


@pytest.mark.asyncio
async def test_by_professional_falls_back_to_creator_when_no_professional_assigned(
    db_session: AsyncSession, test_clinic: Clinic, test_patient: Patient
):
    creator = await _user(db_session, first_name="Receptionist")
    await _budget(db_session, test_clinic.id, test_patient.id, creator.id, status="draft")
    await db_session.commit()

    date_from = date.today() - timedelta(days=1)
    date_to = date.today() + timedelta(days=1)
    by_professional = await BudgetReportService.get_by_professional(
        db_session, test_clinic.id, date_from, date_to
    )

    assert len(by_professional) == 1
    assert by_professional[0]["professional_id"] == creator.id
