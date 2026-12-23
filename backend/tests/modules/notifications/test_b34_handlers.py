"""B34 (Phase 1 reconciliation D.2) — the six new event subscriptions.

Same pattern as ``test_handler_tenant_scope.py``: monkeypatch
``NotificationGateway.enqueue`` to a recorder instead of exercising the
full consent/preference path (already covered by other tests), and pin
the specific contract each new handler adds — which type it enqueues,
and the staff-recipient shape for the two internal types.
"""

from __future__ import annotations

from datetime import date
from uuid import UUID, uuid4

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth.models import Clinic, ClinicMembership
from app.modules.contacts.models import Contact
from app.modules.lab_orders.models import LabOrder
from app.modules.notifications.gateway import NotificationGateway
from app.modules.notifications.handlers import NotificationHandlers
from app.modules.patients.models import Patient
from app.modules.prescriptions.models import Prescription, PrescriptionItem
from app.modules.staff_tasks.models import StaffTask


async def _patient(db: AsyncSession, clinic: Clinic) -> Patient:
    patient = Patient(
        id=uuid4(),
        clinic_id=clinic.id,
        first_name="Ana",
        last_name="Test",
        email="ana@example.com",
        status="active",
    )
    db.add(patient)
    await db.flush()
    return patient


async def _member_user_id(db: AsyncSession, clinic: Clinic) -> UUID:
    from sqlalchemy import select

    return (
        await db.execute(
            select(ClinicMembership.user_id).where(ClinicMembership.clinic_id == clinic.id)
        )
    ).scalar_one()


def _record_enqueues(monkeypatch: pytest.MonkeyPatch) -> list[dict]:
    calls: list[dict] = []

    async def fake_enqueue(**kwargs: object) -> None:
        calls.append(kwargs)

    monkeypatch.setattr(NotificationGateway, "enqueue", staticmethod(fake_enqueue))
    return calls


@pytest.mark.asyncio
async def test_prescription_issued_enqueues_with_medications(
    db_session: AsyncSession, test_clinic: Clinic, monkeypatch: pytest.MonkeyPatch
) -> None:
    patient = await _patient(db_session, test_clinic)
    prescriber_id = await _member_user_id(db_session, test_clinic)
    prescription = Prescription(
        id=uuid4(),
        clinic_id=test_clinic.id,
        patient_id=patient.id,
        prescriber_id=prescriber_id,
        status="issued",
        prescriber_name="Dr. Test",
    )
    db_session.add(prescription)
    await db_session.flush()
    db_session.add(
        PrescriptionItem(
            id=uuid4(),
            clinic_id=test_clinic.id,
            prescription_id=prescription.id,
            medication_name="Amoxicillin",
            dosage="500mg",
        )
    )
    await db_session.commit()
    calls = _record_enqueues(monkeypatch)

    await NotificationHandlers.on_prescription_issued(
        {"clinic_id": str(test_clinic.id), "prescription_id": str(prescription.id)},
        db=db_session,
    )

    assert len(calls) == 1
    assert calls[0]["notification_type"] == "prescription_issued"
    assert calls[0]["context"]["medications"][0]["medication_name"] == "Amoxicillin"


@pytest.mark.asyncio
async def test_prescription_issued_ignores_a_foreign_clinic(
    db_session: AsyncSession, test_clinic: Clinic, monkeypatch: pytest.MonkeyPatch
) -> None:
    patient = await _patient(db_session, test_clinic)
    prescriber_id = await _member_user_id(db_session, test_clinic)
    prescription = Prescription(
        id=uuid4(),
        clinic_id=test_clinic.id,
        patient_id=patient.id,
        prescriber_id=prescriber_id,
        status="issued",
    )
    db_session.add(prescription)
    await db_session.commit()
    calls = _record_enqueues(monkeypatch)

    await NotificationHandlers.on_prescription_issued(
        {"clinic_id": str(uuid4()), "prescription_id": str(prescription.id)}, db=db_session
    )

    assert calls == []


@pytest.mark.asyncio
async def test_payment_recorded_enqueues(
    db_session: AsyncSession, test_clinic: Clinic, monkeypatch: pytest.MonkeyPatch
) -> None:
    patient = await _patient(db_session, test_clinic)
    await db_session.commit()
    calls = _record_enqueues(monkeypatch)

    await NotificationHandlers.on_payment_recorded(
        {
            "clinic_id": str(test_clinic.id),
            "patient_id": str(patient.id),
            # E4: real payload always carries this (payments/workflow.py) —
            # also the dedup_key source now, so a well-formed payload is
            # required to exercise the handler at all.
            "payment_id": str(uuid4()),
            "amount": "100.00",
            "currency": "EUR",
            "method": "card",
            "payment_date": "2026-11-29",
        },
        db=db_session,
    )

    assert len(calls) == 1
    assert calls[0]["notification_type"] == "payment_recorded"
    assert calls[0]["context"]["amount"] == "100.00"


@pytest.mark.asyncio
async def test_credit_note_issued_enqueues(
    db_session: AsyncSession, test_clinic: Clinic, monkeypatch: pytest.MonkeyPatch
) -> None:
    patient = await _patient(db_session, test_clinic)
    await db_session.commit()
    calls = _record_enqueues(monkeypatch)

    await NotificationHandlers.on_credit_note_issued(
        {
            "clinic_id": str(test_clinic.id),
            "patient_id": str(patient.id),
            "credit_note_number": "RECT-0001",
            "original_invoice_number": "FAC-0001",
            "total": "-50.00",
        },
        db=db_session,
    )

    assert len(calls) == 1
    assert calls[0]["notification_type"] == "credit_note_issued"
    assert calls[0]["context"]["credit_note_number"] == "RECT-0001"


@pytest.mark.asyncio
async def test_credit_note_issued_uses_the_events_own_currency_not_the_clinics_current_one(
    db_session: AsyncSession, test_clinic: Clinic, monkeypatch: pytest.MonkeyPatch
) -> None:
    """GitHub #380: the event now carries the issued document's own
    currency (CUR-08 snapshot, set by billing/workflow.py). The handler
    must put that value straight into the email context rather than
    letting core/email/service.py's clinic-current fallback run — that
    fallback is exactly what silently relabeled a real EUR amount as the
    clinic's current currency in the original bug."""
    patient = await _patient(db_session, test_clinic)
    await db_session.commit()
    calls = _record_enqueues(monkeypatch)

    await NotificationHandlers.on_credit_note_issued(
        {
            "clinic_id": str(test_clinic.id),
            "patient_id": str(patient.id),
            "credit_note_number": "RECT-0002",
            "original_invoice_number": "FAC-0002",
            "total": "-25.00",
            "currency": "EUR",
        },
        db=db_session,
    )

    assert len(calls) == 1
    assert calls[0]["context"]["currency"] == "EUR"


@pytest.mark.asyncio
async def test_credit_note_issued_falls_back_to_the_live_invoice_currency_when_payload_omits_it(
    db_session: AsyncSession, test_clinic: Clinic, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A pre-#380 event (already queued before this fix shipped, or
    replayed from an old outbox row) carries no `currency` key at all —
    the handler must resolve it from the live credit note's own
    `currency` column rather than silently falling through to whatever
    the clinic's current setting happens to be."""
    from decimal import Decimal

    from app.modules.billing.models import Invoice

    patient = await _patient(db_session, test_clinic)
    credit_note = Invoice(
        id=uuid4(),
        clinic_id=test_clinic.id,
        patient_id=patient.id,
        status="issued",
        billing_name="Cliente Test",
        billing_tax_id="B12345678",
        subtotal=Decimal("-25.00"),
        total=Decimal("-25.00"),
        currency="EUR",
        created_by=await _member_user_id(db_session, test_clinic),
    )
    db_session.add(credit_note)
    await db_session.commit()
    calls = _record_enqueues(monkeypatch)

    await NotificationHandlers.on_credit_note_issued(
        {
            "clinic_id": str(test_clinic.id),
            "patient_id": str(patient.id),
            "credit_note_id": str(credit_note.id),
            "credit_note_number": "RECT-0003",
            "original_invoice_number": "FAC-0003",
            "total": "-25.00",
            # "currency" deliberately omitted.
        },
        db=db_session,
    )

    assert len(calls) == 1
    assert calls[0]["context"]["currency"] == "EUR"


@pytest.mark.asyncio
async def test_treatment_plan_treatment_completed_enqueues(
    db_session: AsyncSession, test_clinic: Clinic, monkeypatch: pytest.MonkeyPatch
) -> None:
    patient = await _patient(db_session, test_clinic)
    await db_session.commit()
    calls = _record_enqueues(monkeypatch)

    await NotificationHandlers.on_treatment_plan_treatment_completed(
        {
            "clinic_id": str(test_clinic.id),
            "patient_id": str(patient.id),
            # E4: real payload always carries this (treatment_plan's
            # publishers) — also the dedup_key source now.
            "item_id": str(uuid4()),
            "item_name": "Root canal",
        },
        db=db_session,
    )

    assert len(calls) == 1
    assert calls[0]["notification_type"] == "treatment_completed"
    assert calls[0]["context"]["treatment_name"] == "Root canal"


@pytest.mark.asyncio
async def test_treatment_plan_treatment_completed_skips_without_patient(
    db_session: AsyncSession, test_clinic: Clinic, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls = _record_enqueues(monkeypatch)

    await NotificationHandlers.on_treatment_plan_treatment_completed(
        {"clinic_id": str(test_clinic.id), "patient_id": None, "item_name": "Root canal"},
        db=db_session,
    )

    assert calls == []


@pytest.mark.asyncio
async def test_treatment_plan_treatment_completed_notification_never_survives_a_rollback(
    db_session: AsyncSession, test_clinic: Clinic
) -> None:
    """GitHub #29, DF-28 (B34-TX): the previous own-session version opened
    its own connection and committed the queued message immediately,
    independent of whatever transaction the publisher (treatment_plan)
    was still running — so a later failure in that same request (e.g. the
    plan's own auto-complete check, or the route's final commit) rolled
    the clinical completion back while the "your treatment is complete"
    notification had already durably landed. Exercises the real
    `NotificationGateway.enqueue` (no monkeypatch) so a real
    `CommunicationMessage` row would really be committed if this
    regressed back to own-session.
    """
    from sqlalchemy import select

    from app.modules.notifications.models import CommunicationMessage

    patient = await _patient(db_session, test_clinic)
    await db_session.commit()

    item_id = str(uuid4())
    await NotificationHandlers.on_treatment_plan_treatment_completed(
        {
            "clinic_id": str(test_clinic.id),
            "patient_id": str(patient.id),
            "item_id": item_id,
            "item_name": "Root canal",
        },
        db=db_session,
    )

    # Simulates a later step in the same request failing after this
    # handler ran — e.g. treatment_plan's own `_check_and_complete_plan`,
    # or the route's final commit.
    await db_session.rollback()

    surviving = (
        await db_session.execute(
            select(CommunicationMessage).where(
                CommunicationMessage.dedup_key == f"treatment_completed:{item_id}"
            )
        )
    ).scalar_one_or_none()
    assert surviving is None, (
        "the queued completion notification must never independently survive a "
        "rollback of the clinical completion it describes"
    )


@pytest.mark.asyncio
async def test_staff_task_created_notifies_the_assignee(
    db_session: AsyncSession, test_clinic: Clinic, monkeypatch: pytest.MonkeyPatch
) -> None:
    assignee_id = await _member_user_id(db_session, test_clinic)
    task = StaffTask(
        id=uuid4(),
        clinic_id=test_clinic.id,
        title="Call patient back",
        details="Re: lab results",
        priority="high",
        assignee_id=assignee_id,
        status="open",
    )
    db_session.add(task)
    await db_session.commit()
    calls = _record_enqueues(monkeypatch)

    await NotificationHandlers.on_staff_task_created(
        {
            "clinic_id": str(test_clinic.id),
            "task_id": str(task.id),
            "assignee_id": str(assignee_id),
            "status": "open",
            "priority": "high",
        },
        db=db_session,
    )

    assert len(calls) == 1
    assert calls[0]["notification_type"] == "staff_task_created"
    assert calls[0]["force_send"] is True
    assert calls[0]["channels"] == ["email"]
    assert calls[0].get("patient_id") is None
    assert calls[0]["context"]["task_title"] == "Call patient back"


@pytest.mark.asyncio
async def test_staff_task_created_skips_when_unassigned(
    db_session: AsyncSession, test_clinic: Clinic, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls = _record_enqueues(monkeypatch)

    await NotificationHandlers.on_staff_task_created(
        {
            "clinic_id": str(test_clinic.id),
            "task_id": str(uuid4()),
            "assignee_id": None,
            "status": "open",
            "priority": "normal",
        },
        db=db_session,
    )

    assert calls == []


@pytest.mark.asyncio
async def test_lab_order_status_changed_notifies_the_creator(
    db_session: AsyncSession, test_clinic: Clinic, monkeypatch: pytest.MonkeyPatch
) -> None:
    patient = await _patient(db_session, test_clinic)
    creator_id = await _member_user_id(db_session, test_clinic)
    contact = Contact(id=uuid4(), clinic_id=test_clinic.id, name="Acme Lab", contact_type="lab")
    db_session.add(contact)
    await db_session.flush()
    order = LabOrder(
        id=uuid4(),
        clinic_id=test_clinic.id,
        patient_id=patient.id,
        lab_contact_id=contact.id,
        work_type="crown",
        status="received",
        sent_date=date(2026, 11, 1),
        created_by=creator_id,
    )
    db_session.add(order)
    await db_session.commit()
    calls = _record_enqueues(monkeypatch)

    await NotificationHandlers.on_lab_order_status_changed(
        {
            "clinic_id": str(test_clinic.id),
            "order_id": str(order.id),
            "patient_id": str(patient.id),
            "status": "received",
            "work_type": "crown",
        },
        db=db_session,
    )

    assert len(calls) == 1
    assert calls[0]["notification_type"] == "lab_order_status_changed"
    assert calls[0]["force_send"] is True
    assert calls[0].get("patient_id") is None


@pytest.mark.asyncio
async def test_lab_order_status_changed_skips_without_creator(
    db_session: AsyncSession, test_clinic: Clinic, monkeypatch: pytest.MonkeyPatch
) -> None:
    patient = await _patient(db_session, test_clinic)
    contact = Contact(id=uuid4(), clinic_id=test_clinic.id, name="Acme Lab", contact_type="lab")
    db_session.add(contact)
    await db_session.flush()
    order = LabOrder(
        id=uuid4(),
        clinic_id=test_clinic.id,
        patient_id=patient.id,
        lab_contact_id=contact.id,
        work_type="crown",
        status="received",
        sent_date=date(2026, 11, 1),
        created_by=None,
    )
    db_session.add(order)
    await db_session.commit()
    calls = _record_enqueues(monkeypatch)

    await NotificationHandlers.on_lab_order_status_changed(
        {
            "clinic_id": str(test_clinic.id),
            "order_id": str(order.id),
            "patient_id": str(patient.id),
            "status": "received",
            "work_type": "crown",
        },
        db=db_session,
    )

    assert calls == []


@pytest.mark.asyncio
async def test_on_patient_created_enqueues_welcome_message(
    db_session: AsyncSession, test_clinic: Clinic, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Patient.created event should enqueue a welcome message."""
    patient = await _patient(db_session, test_clinic)
    await db_session.commit()
    calls = _record_enqueues(monkeypatch)

    await NotificationHandlers.on_patient_created(
        {"clinic_id": str(test_clinic.id), "patient_id": str(patient.id)},
        db=db_session,
    )

    assert len(calls) == 1
    assert calls[0]["notification_type"] == "welcome"
    assert calls[0]["patient_id"] == patient.id


@pytest.mark.asyncio
async def test_on_patient_created_skips_when_suppressed(
    db_session: AsyncSession, test_clinic: Clinic, monkeypatch: pytest.MonkeyPatch
) -> None:
    """When suppress_triggered_notifications is True, no message should be queued."""
    patient = await _patient(db_session, test_clinic)
    await db_session.commit()
    calls = _record_enqueues(monkeypatch)

    await NotificationHandlers.on_patient_created(
        {
            "clinic_id": str(test_clinic.id),
            "patient_id": str(patient.id),
            "suppress_triggered_notifications": True,
        },
        db=db_session,
    )

    assert calls == []
