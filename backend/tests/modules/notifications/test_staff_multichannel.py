"""B35a-dep.multichannel (Phase 1 reconciliation, Phase 3): a staff
recipient (``patient_id=None``) can now reach WhatsApp/SMS, not only
email. ``_resolve_channel`` used to hard-require ``patient.phone`` for
both — the only identity a staff send carries is the caller-supplied
``to_address``, mirroring the fallback email already had
(``patient.email if patient else None) or to_address``).

PUSH is NOT covered here — deliberately out of scope for this pass:
``notification_push_subscriptions.patient_id`` is NOT NULL with no
staff/user equivalent at all (no registration endpoint, no frontend
opt-in flow for a staff browser) — closing that requires genuinely new
subscription infrastructure, not just a channel-resolution fallback
like WhatsApp/SMS got. Recorded as a real, separate follow-up, not
silently dropped.
"""

from __future__ import annotations

from uuid import uuid4

import pytest
import pytest_asyncio

from app.modules.notifications.channels import AdapterResult, Channel, SendStatus, channel_registry
from app.modules.notifications.gateway import NotificationGateway
from app.modules.notifications.models import NotificationTemplate


@pytest_asyncio.fixture
async def sms_adapter():
    class FakeSms:
        channel = Channel.SMS
        adapter_name = "fake_sms_staff_test"

        async def supports(self, db, clinic_id):  # noqa: ARG002
            return True

        async def send(self, db, msg):  # noqa: ARG002
            return AdapterResult(status=SendStatus.SENT, provider="fake_sms")

    adapter = FakeSms()
    channel_registry.register(adapter)
    yield adapter
    channel_registry.unregister("fake_sms_staff_test")


@pytest_asyncio.fixture
async def whatsapp_adapter():
    class FakeWhatsApp:
        channel = Channel.WHATSAPP
        adapter_name = "fake_whatsapp_staff_test"

        async def supports(self, db, clinic_id):  # noqa: ARG002
            return True

        async def send(self, db, msg):  # noqa: ARG002
            return AdapterResult(
                status=SendStatus.SENT, provider="fake_whatsapp", provider_message_id="wamid.x"
            )

    adapter = FakeWhatsApp()
    channel_registry.register(adapter)
    yield adapter
    channel_registry.unregister("fake_whatsapp_staff_test")


@pytest.mark.asyncio
async def test_staff_recipient_resolves_sms_via_to_address(db_session, test_clinic, sms_adapter):
    """No Patient at all — patient_id stays None, same shape as
    on_copilot_digest_requested's email-only staff send, now also
    reachable over SMS using the caller's to_address."""
    msg = await NotificationGateway.enqueue(
        db_session,
        test_clinic.id,
        "staff_task_created",
        context={"task_title": "Call back"},
        to_address="+34600111222",
        channels=["sms"],
        force_send=True,
    )
    assert msg is not None
    assert msg.status == "queued"
    assert msg.channel == "sms"
    assert msg.to_address == "+34600111222"
    assert msg.patient_id is None


@pytest.mark.asyncio
async def test_staff_recipient_resolves_whatsapp_via_to_address(
    db_session, test_clinic, whatsapp_adapter
):
    """Same shape as the SMS case, over WhatsApp — still requires an
    approved Meta template (never a free-form fallback), exactly like a
    patient proactive send does; only the address source changed."""
    db_session.add(
        NotificationTemplate(
            clinic_id=None,
            channel="whatsapp",
            template_key="staff_task_created",
            locale="es",
            body_text="Nueva tarea: {{task_title}}",
            is_system=True,
            provider_template_name="staff_task_created_es",
            provider_template_status="approved",
        )
    )
    await db_session.commit()

    msg = await NotificationGateway.enqueue(
        db_session,
        test_clinic.id,
        "staff_task_created",
        context={"task_title": "Call back"},
        to_address="+34600111222",
        channels=["whatsapp"],
        force_send=True,
    )
    assert msg is not None
    assert msg.status == "queued"
    assert msg.channel == "whatsapp"
    assert msg.to_address == "+34600111222"
    assert msg.patient_id is None


@pytest.mark.asyncio
async def test_staff_whatsapp_without_approved_template_skips(
    db_session, test_clinic, whatsapp_adapter
):
    """The approved-template gate still applies to a staff send — it is
    not a free-form-text bypass, same restriction a patient proactive
    send already has."""
    msg = await NotificationGateway.enqueue(
        db_session,
        test_clinic.id,
        "staff_task_created",
        context={"task_title": "Call back"},
        to_address="+34600111222",
        channels=["whatsapp"],
        force_send=True,
    )
    assert msg is not None
    assert msg.status == "skipped"
    assert msg.error_message == "no_viable_channel"
