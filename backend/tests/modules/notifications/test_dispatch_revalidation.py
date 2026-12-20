"""Dispatch-time revalidation (GitHub #86/#114/#117/#123/#124/#126).

``enqueue`` resolves consent/channel/address/template eligibility exactly
once, at enqueue time. A ``queued``/``failed`` row can then sit for hours
(retry backoff, an outbox outage) before ``dispatch_outbox`` ever reaches
it — during which the patient can be erased, opt out, change contact info,
lose WhatsApp session eligibility, lose an approved WhatsApp template, or
(for a reminder) the appointment itself can simply pass. Before this fix,
``NotificationGateway._dispatch_one`` built the outbound send entirely from
fields frozen at enqueue time, with zero revalidation. All six issues share
the same root cause and the same fix: ``NotificationGateway
._revalidate_before_dispatch``, called at the top of ``_dispatch_one``.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth.models import Clinic, ClinicMembership
from app.modules.agenda.models import Appointment
from app.modules.notifications.channels import AdapterResult, Channel, SendStatus, channel_registry
from app.modules.notifications.erasure import ERASED_PLACEHOLDER
from app.modules.notifications.gateway import NotificationGateway
from app.modules.notifications.models import NotificationTemplate
from app.modules.notifications.service import NotificationService


async def _member_user_id(db: AsyncSession, clinic: Clinic) -> UUID:
    return (
        await db.execute(
            select(ClinicMembership.user_id).where(ClinicMembership.clinic_id == clinic.id)
        )
    ).scalar_one()


async def _approved_hsm(db: AsyncSession, clinic_id, key: str = "appointment_confirmation"):
    tmpl = NotificationTemplate(
        clinic_id=clinic_id,
        channel="whatsapp",
        template_key=key,
        locale="en",
        provider_template_name="hsm_test",
        provider_template_status="approved",
        is_system=False,
    )
    db.add(tmpl)
    await db.commit()
    return tmpl


async def _channel_settings(db: AsyncSession, clinic_id, preferred: str = "whatsapp"):
    settings = await NotificationService.get_or_create_clinic_settings(db, clinic_id)
    settings.preferred_channel = preferred
    settings.fallback_enabled = False
    settings.manual_channels = [preferred]
    await db.commit()
    return settings


class _TrackingWhatsApp:
    channel = Channel.WHATSAPP
    adapter_name = "tracking_whatsapp_revalidation_test"

    def __init__(self):
        self.sent = 0

    async def supports(self, db, clinic_id):  # noqa: ARG002
        return True

    async def send(self, db, msg):  # noqa: ARG002
        self.sent += 1
        return AdapterResult(status=SendStatus.SENT, provider="fake_whatsapp")


@pytest.fixture
def tracking_whatsapp_adapter():
    adapter = _TrackingWhatsApp()
    channel_registry.register(adapter)
    yield adapter
    channel_registry.unregister(adapter.adapter_name)


@pytest.mark.asyncio
async def test_recipient_erased_between_enqueue_and_dispatch_is_skipped_not_sent(
    db_session, test_patient
):
    """GitHub #126: a row redacted by erasure (to_address -> ERASED_PLACEHOLDER)
    while still queued must never be dispatched to that placeholder."""
    msg = await NotificationGateway.enqueue(
        db_session,
        test_patient.clinic_id,
        "appointment_confirmation",
        context={},
        patient_id=test_patient.id,
        to_address=test_patient.email,
    )
    assert msg.status == "queued"

    # Simulate the erasure contributor having already redacted this row
    # (it does this unconditionally, regardless of status).
    msg.to_address = ERASED_PLACEHOLDER
    await db_session.commit()

    attempted = await NotificationGateway.dispatch_outbox(db_session)
    assert attempted == 1
    await db_session.refresh(msg)
    assert msg.status == "skipped"
    assert msg.error_message == "recipient_erased"


@pytest.mark.asyncio
async def test_do_not_contact_recorded_after_enqueue_blocks_dispatch(db_session, test_patient):
    """GitHub #86: consent revoked while a message is still queued must
    block the send — not just future enqueues."""
    msg = await NotificationGateway.enqueue(
        db_session,
        test_patient.clinic_id,
        "appointment_confirmation",
        context={},
        patient_id=test_patient.id,
        to_address=test_patient.email,
    )
    assert msg.status == "queued"

    test_patient.do_not_contact = True
    await db_session.commit()

    attempted = await NotificationGateway.dispatch_outbox(db_session)
    assert attempted == 1
    await db_session.refresh(msg)
    assert msg.status == "skipped"
    assert msg.error_message == "do_not_contact"


@pytest.mark.asyncio
async def test_patient_contact_change_after_enqueue_sends_to_the_new_address(
    db_session, test_patient
):
    """GitHub #123: a patient updating their email/phone between enqueue
    and dispatch must have the message follow the new address, never the
    stale one captured at enqueue time."""
    old_address = test_patient.email
    msg = await NotificationGateway.enqueue(
        db_session,
        test_patient.clinic_id,
        "appointment_confirmation",
        context={},
        patient_id=test_patient.id,
        to_address=old_address,
    )
    assert msg.status == "queued"
    assert msg.to_address == old_address

    test_patient.email = "brand-new-address@example.com"
    await db_session.commit()

    attempted = await NotificationGateway.dispatch_outbox(db_session)
    assert attempted == 1
    await db_session.refresh(msg)
    assert msg.to_address == "brand-new-address@example.com"
    assert msg.status == "simulated"  # console provider never transmits for real in tests


@pytest.mark.asyncio
async def test_whatsapp_session_window_closing_after_enqueue_blocks_dispatch(
    db_session, test_patient, tracking_whatsapp_adapter
):
    """GitHub #114: the 24h free-form session window can close while a
    reply is still queued — dispatch must re-check it, not just enqueue."""
    await NotificationGateway.record_inbound_reply(
        db_session,
        test_patient.clinic_id,
        channel="whatsapp",
        from_address=test_patient.phone,
        body="hola",
        patient_id=test_patient.id,
        provider_message_id="wamid.in.revalidation",
    )
    msg = await NotificationGateway.enqueue(
        db_session,
        test_patient.clinic_id,
        "reply",
        context={},
        patient_id=test_patient.id,
        channels=["whatsapp"],
        message_kind="session",
        body_text="Le confirmo su cita",
        force_send=True,
    )
    assert msg.status == "queued"

    prefs = await NotificationService.get_patient_preferences(
        db_session, test_patient.clinic_id, test_patient.id
    )
    prefs.last_inbound_at = datetime.now(UTC) - timedelta(hours=25)
    await db_session.commit()

    attempted = await NotificationGateway.dispatch_outbox(db_session)
    assert attempted == 1
    await db_session.refresh(msg)
    assert msg.status == "skipped"
    assert msg.error_message == "no_longer_eligible"
    assert tracking_whatsapp_adapter.sent == 0


@pytest.mark.asyncio
async def test_whatsapp_template_disapproved_after_enqueue_blocks_dispatch(
    db_session, test_patient, tracking_whatsapp_adapter
):
    """GitHub #117: a Meta template losing its 'approved' status (or being
    withdrawn) while a proactive send is still queued must block it — a
    rejected/paused template must never reach the provider."""
    await _channel_settings(db_session, test_patient.clinic_id, preferred="whatsapp")
    tmpl = await _approved_hsm(db_session, test_patient.clinic_id)

    msg = await NotificationGateway.enqueue(
        db_session,
        test_patient.clinic_id,
        "appointment_confirmation",
        context={},
        patient_id=test_patient.id,
        channels=["whatsapp"],
        force_send=True,
    )
    assert msg.status == "queued"
    assert msg.channel == "whatsapp"

    tmpl.provider_template_status = "rejected"
    await db_session.commit()

    attempted = await NotificationGateway.dispatch_outbox(db_session)
    assert attempted == 1
    await db_session.refresh(msg)
    assert msg.status == "skipped"
    assert msg.error_message == "no_longer_eligible"
    assert tracking_whatsapp_adapter.sent == 0


@pytest.mark.asyncio
async def test_appointment_reminder_dispatch_after_appointment_started_is_skipped(
    db_session, test_clinic, test_patient
):
    """GitHub #124: a reminder that sat queued long enough for its own
    appointment to start (or pass) must never be sent — it would reach the
    patient with no actionable purpose, or after the fact."""
    appointment = Appointment(
        id=uuid4(),
        clinic_id=test_clinic.id,
        patient_id=test_patient.id,
        professional_id=await _member_user_id(db_session, test_clinic),
        start_time=datetime.now(UTC) + timedelta(hours=2),
        end_time=datetime.now(UTC) + timedelta(hours=3),
    )
    db_session.add(appointment)
    await db_session.commit()

    msg = await NotificationGateway.enqueue(
        db_session,
        test_patient.clinic_id,
        "appointment_reminder",
        context={"appointment_id": str(appointment.id)},
        patient_id=test_patient.id,
        to_address=test_patient.email,
    )
    assert msg.status == "queued"

    appointment.start_time = datetime.now(UTC) - timedelta(minutes=5)
    await db_session.commit()

    attempted = await NotificationGateway.dispatch_outbox(db_session)
    assert attempted == 1
    await db_session.refresh(msg)
    assert msg.status == "skipped"
    assert msg.error_message == "appointment_deadline_passed"


@pytest.mark.asyncio
async def test_appointment_cancelled_well_before_start_time_blocks_dispatch(
    db_session, test_clinic, test_patient
):
    """GitHub #122 (DF-119): the deadline check alone misses a
    cancellation that lands long before the visit's own start_time —
    this is the second line of defense (tasks.py's own pre-enqueue
    recheck is the first) for any reminder that reaches dispatch anyway."""
    appointment = Appointment(
        id=uuid4(),
        clinic_id=test_clinic.id,
        patient_id=test_patient.id,
        professional_id=await _member_user_id(db_session, test_clinic),
        start_time=datetime.now(UTC) + timedelta(hours=12),
        end_time=datetime.now(UTC) + timedelta(hours=13),
    )
    db_session.add(appointment)
    await db_session.commit()

    msg = await NotificationGateway.enqueue(
        db_session,
        test_patient.clinic_id,
        "appointment_reminder",
        context={"appointment_id": str(appointment.id)},
        patient_id=test_patient.id,
        to_address=test_patient.email,
    )
    assert msg.status == "queued"

    # Direct status mutation (same convention as the deadline-check test
    # above), not a full AppointmentService.transition() call: that path
    # already retracts a queued reminder synchronously via
    # on_appointment_cancelled, which would make this test pass for the
    # wrong reason. This exercises the gateway's OWN independent check —
    # the backstop for a reminder that reaches dispatch despite the
    # appointment no longer being scheduled, through any other path.
    appointment.status = "cancelled"
    await db_session.commit()

    attempted = await NotificationGateway.dispatch_outbox(db_session)
    assert attempted == 1
    await db_session.refresh(msg)
    assert msg.status == "skipped"
    assert msg.error_message == "appointment_no_longer_scheduled"


@pytest.mark.asyncio
async def test_appointment_confirmed_before_dispatch_still_sends_the_reminder(
    db_session, test_clinic, test_patient
):
    """ "confirmed" is a real, non-terminal transition a scheduled visit
    can take (patient confirmed attendance) — it must never be treated
    the same as a cancellation."""
    appointment = Appointment(
        id=uuid4(),
        clinic_id=test_clinic.id,
        patient_id=test_patient.id,
        professional_id=await _member_user_id(db_session, test_clinic),
        start_time=datetime.now(UTC) + timedelta(hours=12),
        end_time=datetime.now(UTC) + timedelta(hours=13),
    )
    db_session.add(appointment)
    await db_session.commit()

    msg = await NotificationGateway.enqueue(
        db_session,
        test_patient.clinic_id,
        "appointment_reminder",
        context={"appointment_id": str(appointment.id)},
        patient_id=test_patient.id,
        to_address=test_patient.email,
    )
    assert msg.status == "queued"

    from app.modules.agenda.service import AppointmentService

    await AppointmentService.transition(db_session, appointment, "confirmed", changed_by=None)
    await db_session.commit()

    attempted = await NotificationGateway.dispatch_outbox(db_session)
    assert attempted == 1
    await db_session.refresh(msg)
    assert msg.status != "skipped"
