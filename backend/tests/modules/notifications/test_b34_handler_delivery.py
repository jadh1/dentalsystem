"""GitHub #47 (DF-46 · B34-T): B34's six event handlers only ever had
their ``NotificationGateway.enqueue`` call mocked (``test_b34_handlers.py``),
pinning the enqueue-call *shape* but never proving a row actually
persisted, and never proving a channel adapter was ever asked to send
anything. Two of the six (``payment_recorded``,
``treatment_plan_treatment_completed``) later gained real persistence
assertions as a side effect of other tickets (#29/DF-28,
``test_e4_handler_dedup.py``'s E4 sweep) — the remaining four
(``prescription_issued``, ``credit_note_issued``, ``staff_task_created``,
``lab_order_status_changed``) had none, and *none* of the six had a
controlled-delivery assertion.

This file closes both gaps for all six, in one place:

1. Persistence — exercises the real ``NotificationGateway.enqueue`` (no
   monkeypatch) and queries the real ``CommunicationMessage`` row,
   asserting its channel/recipient/context content, not just a count.
2. Controlled delivery — registers ``_TrackingEmailAdapter`` (same shape
   as ``test_dispatch_revalidation.py``'s ``_TrackingWhatsApp``: a real
   ``ChannelAdapter`` the registry picks over the built-in
   ``EmailAdapter`` for the duration of the test) and drives the real
   ``NotificationGateway.dispatch_outbox``, asserting the adapter was
   actually invoked with the right ``OutboundMessage`` and that the row
   transitioned to ``sent`` — proving a channel was asked to deliver,
   not just that an outbox row exists.
"""

from __future__ import annotations

from datetime import date
from uuid import UUID, uuid4

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth.models import Clinic, ClinicMembership, User
from app.modules.contacts.models import Contact
from app.modules.lab_orders.models import LabOrder
from app.modules.notifications.channels import AdapterResult, Channel, SendStatus, channel_registry
from app.modules.notifications.gateway import NotificationGateway
from app.modules.notifications.handlers import NotificationHandlers
from app.modules.notifications.models import CommunicationMessage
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
    return (
        await db.execute(
            select(ClinicMembership.user_id).where(ClinicMembership.clinic_id == clinic.id)
        )
    ).scalar_one()


async def _message_for(
    db: AsyncSession, clinic_id: UUID, template_key: str
) -> CommunicationMessage:
    rows = (
        (
            await db.execute(
                select(CommunicationMessage).where(
                    CommunicationMessage.clinic_id == clinic_id,
                    CommunicationMessage.template_key == template_key,
                )
            )
        )
        .scalars()
        .all()
    )
    assert len(rows) == 1, (
        f"expected exactly one real CommunicationMessage row for {template_key!r}, "
        f"found {len(rows)}"
    )
    return rows[0]


class _TrackingEmailAdapter:
    """Real ``ChannelAdapter`` the registry picks over the built-in
    ``EmailAdapter`` (last-registered-wins, see ``registry.py``) — proves
    a channel actually attempted delivery, without a real SMTP hop."""

    channel = Channel.EMAIL
    adapter_name = "tracking_email_b34_delivery_test"

    def __init__(self) -> None:
        self.calls: list = []

    async def supports(self, db, clinic_id):  # noqa: ARG002
        return True

    async def send(self, db, msg):  # noqa: ARG002
        self.calls.append(msg)
        return AdapterResult(status=SendStatus.SENT, provider="fake_email_b34_delivery")


@pytest.fixture
def tracking_email_adapter():
    adapter = _TrackingEmailAdapter()
    channel_registry.register(adapter)
    yield adapter
    channel_registry.unregister(adapter.adapter_name)


async def _deliver(
    db: AsyncSession, msg: CommunicationMessage, adapter: _TrackingEmailAdapter
) -> None:
    """Runs the real dispatch loop for exactly this one message and
    asserts the controlled adapter was actually invoked and the row
    transitioned to ``sent`` — the "controlled delivery" half #47 asks
    for, proven the same way ``test_dispatch_revalidation.py`` already
    proves dispatch-time behaviour elsewhere in this module."""
    attempted = await NotificationGateway.dispatch_outbox(db, limit=50)
    assert attempted >= 1
    assert len(adapter.calls) == 1, "the controlled adapter must be the one asked to send"
    sent = adapter.calls[0]
    assert sent.to_address == msg.to_address
    assert sent.template_key == msg.template_key
    await db.refresh(msg)
    assert msg.status == "sent"
    assert msg.provider == "fake_email_b34_delivery"


@pytest.mark.asyncio
async def test_prescription_issued_persists_and_delivers(
    db_session: AsyncSession, test_clinic: Clinic, tracking_email_adapter: _TrackingEmailAdapter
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

    await NotificationHandlers.on_prescription_issued(
        {"clinic_id": str(test_clinic.id), "prescription_id": str(prescription.id)},
        db=db_session,
    )

    msg = await _message_for(db_session, test_clinic.id, "prescription_issued")
    assert msg.channel == "email"
    assert msg.patient_id == patient.id
    assert msg.to_address == patient.email
    assert msg.context_data["medications"][0]["medication_name"] == "Amoxicillin"

    await _deliver(db_session, msg, tracking_email_adapter)


@pytest.mark.asyncio
async def test_credit_note_issued_persists_and_delivers(
    db_session: AsyncSession, test_clinic: Clinic, tracking_email_adapter: _TrackingEmailAdapter
) -> None:
    patient = await _patient(db_session, test_clinic)
    await db_session.commit()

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

    msg = await _message_for(db_session, test_clinic.id, "credit_note_issued")
    assert msg.channel == "email"
    assert msg.patient_id == patient.id
    assert msg.to_address == patient.email
    assert msg.context_data["credit_note_number"] == "RECT-0001"

    await _deliver(db_session, msg, tracking_email_adapter)


@pytest.mark.asyncio
async def test_payment_recorded_persists_and_delivers(
    db_session: AsyncSession, test_clinic: Clinic, tracking_email_adapter: _TrackingEmailAdapter
) -> None:
    """Transactional handler (B34-TX, 2026-12-23): runs inside the
    test's own ``db_session`` via ``begin_nested()``, so the row is
    visible on the same session immediately — no separate connection
    or commit involved, unlike before this fix."""
    patient = await _patient(db_session, test_clinic)
    await db_session.commit()

    await NotificationHandlers.on_payment_recorded(
        {
            "clinic_id": str(test_clinic.id),
            "patient_id": str(patient.id),
            "payment_id": str(uuid4()),
            "amount": "100.00",
            "currency": "EUR",
            "method": "card",
            "payment_date": "2026-11-29",
        },
        db=db_session,
    )

    msg = await _message_for(db_session, test_clinic.id, "payment_recorded")
    assert msg.channel == "email"
    assert msg.patient_id == patient.id
    assert msg.context_data["amount"] == "100.00"

    await _deliver(db_session, msg, tracking_email_adapter)


@pytest.mark.asyncio
async def test_treatment_plan_treatment_completed_persists_and_delivers(
    db_session: AsyncSession, test_clinic: Clinic, tracking_email_adapter: _TrackingEmailAdapter
) -> None:
    patient = await _patient(db_session, test_clinic)
    await db_session.commit()

    await NotificationHandlers.on_treatment_plan_treatment_completed(
        {
            "clinic_id": str(test_clinic.id),
            "patient_id": str(patient.id),
            "item_id": str(uuid4()),
            "item_name": "Root canal",
        },
        db=db_session,
    )

    msg = await _message_for(db_session, test_clinic.id, "treatment_completed")
    assert msg.channel == "email"
    assert msg.patient_id == patient.id
    assert msg.context_data["treatment_name"] == "Root canal"

    await _deliver(db_session, msg, tracking_email_adapter)


@pytest.mark.asyncio
async def test_staff_task_created_persists_and_delivers(
    db_session: AsyncSession, test_clinic: Clinic, tracking_email_adapter: _TrackingEmailAdapter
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

    assignee = (await db_session.execute(select(User).where(User.id == assignee_id))).scalar_one()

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

    msg = await _message_for(db_session, test_clinic.id, "staff_task_created")
    assert msg.channel == "email"
    # Staff recipient: patient_id stays None so the patient consent path
    # never runs (notifications/CLAUDE.md's "staff recipient" shape).
    assert msg.patient_id is None
    assert msg.to_address == assignee.email
    assert msg.context_data["task_title"] == "Call patient back"

    await _deliver(db_session, msg, tracking_email_adapter)


@pytest.mark.asyncio
async def test_lab_order_status_changed_persists_and_delivers(
    db_session: AsyncSession, test_clinic: Clinic, tracking_email_adapter: _TrackingEmailAdapter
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

    creator = (await db_session.execute(select(User).where(User.id == creator_id))).scalar_one()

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

    msg = await _message_for(db_session, test_clinic.id, "lab_order_status_changed")
    assert msg.channel == "email"
    # Staff recipient, same shape as staff_task_created above.
    assert msg.patient_id is None
    assert msg.to_address == creator.email
    assert msg.context_data["work_type"] == "crown"

    await _deliver(db_session, msg, tracking_email_adapter)
