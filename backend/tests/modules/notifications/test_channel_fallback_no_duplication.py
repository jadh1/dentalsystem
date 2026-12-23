"""Channel-fallback duplicate-send guard (GitHub #389 engineering item 7).

``enqueue`` resolves the channel exactly once, picking the first viable
channel from the clinic's ordered list (``_clinic_channels`` /
``_resolve_channel``) and persisting exactly one ``CommunicationMessage``
row. ``dispatch_outbox``/``_dispatch_one`` always sends on ``msg.channel`` —
the channel frozen at enqueue time — and never re-resolves or switches
channel on a later attempt (see ``recover_stuck_sending``'s own docstring:
"never a channel switch either -- an ambiguous send might have gone out on
its original channel, so retrying over a *different* one is a second,
independent risk of duplicate delivery, not a mitigation of the first").
This file proves both halves of that design hold: a WhatsApp-unavailable
clinic falling back to email produces exactly one row, and a failed send
retried by ``dispatch_outbox`` never spawns a second row on another
channel.
"""

from __future__ import annotations

import pytest
import pytest_asyncio
from sqlalchemy import func, select

from app.modules.notifications.channels import AdapterResult, Channel, SendStatus, channel_registry
from app.modules.notifications.gateway import NotificationGateway
from app.modules.notifications.models import CommunicationMessage, NotificationTemplate
from app.modules.notifications.service import NotificationService


async def _channel_settings(db, clinic_id, preferred="whatsapp", fallback=True):
    settings = await NotificationService.get_or_create_clinic_settings(db, clinic_id)
    settings.preferred_channel = preferred
    settings.fallback_enabled = fallback
    settings.manual_channels = [preferred]
    await db.commit()
    return settings


async def _approved_hsm(db, clinic_id, key="appointment_confirmation"):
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


async def _message_count(db, clinic_id, patient_id) -> int:
    return (
        await db.execute(
            select(func.count())
            .select_from(CommunicationMessage)
            .where(
                CommunicationMessage.clinic_id == clinic_id,
                CommunicationMessage.patient_id == patient_id,
            )
        )
    ).scalar_one()


@pytest_asyncio.fixture
async def unavailable_whatsapp_adapter():
    """A WhatsApp adapter registered but never viable (no connected number) —
    the realistic shape of a clinic with WhatsApp preferred but not actually
    connected yet, as opposed to simply having no adapter registered at all.
    """

    class UnavailableWhatsApp:
        channel = Channel.WHATSAPP
        adapter_name = "unavailable_whatsapp_test"

        async def supports(self, db, clinic_id):  # noqa: ARG002
            return False

        async def send(self, db, msg):  # noqa: ARG002
            raise AssertionError("send() must never be called when supports() is False")

    adapter = UnavailableWhatsApp()
    channel_registry.register(adapter)
    yield adapter
    channel_registry.unregister("unavailable_whatsapp_test")


@pytest.mark.asyncio
async def test_whatsapp_unavailable_falls_back_to_email_exactly_once(
    db_session, test_patient, unavailable_whatsapp_adapter
):
    """Preferred=whatsapp + fallback_enabled, but WhatsApp isn't actually
    connected: exactly one CommunicationMessage is created, on email — never
    two rows (one per channel)."""
    clinic_id = test_patient.clinic_id
    patient_id = test_patient.id
    await _channel_settings(db_session, clinic_id, preferred="whatsapp", fallback=True)
    await _approved_hsm(db_session, clinic_id)

    msg = await NotificationGateway.enqueue(
        db_session,
        clinic_id,
        "appointment_confirmation",
        context={"patient_name": "Test Patient", "clinic_name": "Test Clinic"},
        patient_id=patient_id,
    )

    assert msg.status == "queued"
    assert msg.channel == Channel.EMAIL.value
    assert await _message_count(db_session, clinic_id, patient_id) == 1


@pytest.mark.asyncio
async def test_failed_dispatch_retry_never_switches_channel_or_duplicates(
    db_session, test_patient, unavailable_whatsapp_adapter
):
    """A message that resolved to email (WhatsApp unavailable at enqueue)
    and then fails at send time must retry on email again — never switch to
    WhatsApp, and never spawn a second row — even after WhatsApp becomes
    viable in between."""
    clinic_id = test_patient.clinic_id
    patient_id = test_patient.id
    await _channel_settings(db_session, clinic_id, preferred="whatsapp", fallback=True)
    await _approved_hsm(db_session, clinic_id)

    msg = await NotificationGateway.enqueue(
        db_session,
        clinic_id,
        "appointment_confirmation",
        context={"patient_name": "Test Patient", "clinic_name": "Test Clinic"},
        patient_id=patient_id,
    )
    assert msg.channel == Channel.EMAIL.value

    # Force the queued email send to fail once, as dispatch_outbox would see
    # it on a real transient provider error.
    email_adapter = channel_registry.get_for_channel(Channel.EMAIL)
    original_send = email_adapter.send

    async def _failing_send(db, outbound):  # noqa: ARG001
        return AdapterResult(status=SendStatus.FAILED, provider="test", error_message="boom")

    email_adapter.send = _failing_send
    try:
        await NotificationGateway.dispatch_outbox(db_session)
    finally:
        email_adapter.send = original_send

    await db_session.refresh(msg)
    assert msg.status in ("failed", "queued")
    assert msg.channel == Channel.EMAIL.value, "a retry must never switch channel"
    assert await _message_count(db_session, clinic_id, patient_id) == 1, (
        "a failed send must never spawn a second row on a different channel"
    )

    # WhatsApp becomes viable in between — the already-failed row must still
    # retry on email, not be picked up as a candidate for WhatsApp.
    unavailable_whatsapp_adapter_supports = channel_registry.get_for_channel(
        Channel.WHATSAPP
    ).supports

    async def _now_viable(db, clinic_id):  # noqa: ARG001
        return True

    channel_registry.get_for_channel(Channel.WHATSAPP).supports = _now_viable
    try:
        await NotificationGateway.dispatch_outbox(db_session)
    finally:
        channel_registry.get_for_channel(
            Channel.WHATSAPP
        ).supports = unavailable_whatsapp_adapter_supports

    await db_session.refresh(msg)
    assert msg.channel == Channel.EMAIL.value
    assert await _message_count(db_session, clinic_id, patient_id) == 1
