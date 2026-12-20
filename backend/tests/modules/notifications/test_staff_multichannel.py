"""B35a-dep.multichannel (Phase 1 reconciliation, Phase 3): a staff
recipient (``patient_id=None``) can now reach WhatsApp/SMS/Push, not
only email. ``_resolve_channel`` used to hard-require ``patient.phone``/
a ``Patient`` row for all three — the identity a staff send carries is
either the caller-supplied ``to_address`` (WhatsApp/SMS, same fallback
shape email already had) or ``recipient_user_id`` (Push, which needs
the actual subscriber to fan out to — an address string alone isn't
enough).

Push's own subscription infrastructure (notif_0010: a nullable
``user_id`` on ``notification_push_subscriptions``, the
``patient_id``-xor-``user_id`` CHECK, ``subscribe_staff``/
``/push/staff-subscriptions``) was genuinely new state, not just a
resolver change — unlike WhatsApp/SMS, which only needed the fallback
shape. See ``test_push_channel.py`` for the subscription-registry and
adapter-level tests; this file covers the resolver + end-to-end enqueue
shape for all three staff-reachable non-email channels.
"""

from __future__ import annotations

from uuid import uuid4

import pytest
import pytest_asyncio

from app.core.auth.models import ClinicMembership, User
from app.modules.notifications.channels import AdapterResult, Channel, SendStatus, channel_registry
from app.modules.notifications.gateway import NotificationGateway
from app.modules.notifications.models import NotificationTemplate
from app.modules.notifications.push import PushSubscriptionService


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
            # Matches notifications.service.DEFAULT_COMMUNICATION_LOCALE
            # ("en", corrected 2026-12-19) — test_clinic sets no explicit
            # communication_language, so the gateway resolves to that
            # default when looking up which locale's HSM to use.
            locale="en",
            body_text="New task: {{task_title}}",
            is_system=True,
            provider_template_name="staff_task_created_en",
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


@pytest_asyncio.fixture
async def push_adapter_staff():
    class FakePush:
        channel = Channel.PUSH
        adapter_name = "fake_push_staff_test"

        async def supports(self, db, clinic_id):  # noqa: ARG002
            return True

        async def send(self, db, msg):  # noqa: ARG002
            return AdapterResult(status=SendStatus.SENT, provider="fake_push")

    adapter = FakePush()
    channel_registry.register(adapter)
    yield adapter
    channel_registry.unregister("fake_push_staff_test")


async def _staff_member(db_session, test_clinic) -> User:
    user = User(
        id=uuid4(),
        email=f"staff-{uuid4().hex[:8]}@example.com",
        password_hash="x",
        first_name="Staff",
        last_name="Member",
    )
    db_session.add(user)
    await db_session.flush()
    db_session.add(
        ClinicMembership(id=uuid4(), user_id=user.id, clinic_id=test_clinic.id, role="assistant")
    )
    await db_session.commit()
    return user


@pytest.mark.asyncio
async def test_staff_recipient_resolves_push_via_user_subscription(
    db_session, test_clinic, push_adapter_staff
):
    """A staff member with a registered browser subscription
    (``subscribe_staff``, notif_0010) can now reach Push — the genuinely
    new half of B35a-dep.multichannel, unlike WhatsApp/SMS's pure
    resolver fallback."""
    staff = await _staff_member(db_session, test_clinic)
    await PushSubscriptionService.subscribe_staff(
        db_session,
        test_clinic.id,
        staff.id,
        "https://push.example/staff-sub-1",
        {"p256dh": "p256dh-key", "auth": "auth-secret"},
    )
    await db_session.commit()

    msg = await NotificationGateway.enqueue(
        db_session,
        test_clinic.id,
        "staff_task_created",
        context={"task_title": "Call back"},
        to_address=staff.email,
        channels=["push"],
        force_send=True,
        recipient_user_id=staff.id,
    )
    assert msg is not None
    assert msg.status == "queued"
    assert msg.channel == "push"
    assert msg.patient_id is None
    assert msg.recipient_user_id == staff.id


@pytest.mark.asyncio
async def test_staff_push_without_subscription_skips(db_session, test_clinic, push_adapter_staff):
    """No registered subscription for this staff member — push is not a
    viable channel, same "no_viable_channel" shape as the WhatsApp
    no-template case above, not a 500 or a silent send."""
    staff = await _staff_member(db_session, test_clinic)

    msg = await NotificationGateway.enqueue(
        db_session,
        test_clinic.id,
        "staff_task_created",
        context={"task_title": "Call back"},
        to_address=staff.email,
        channels=["push"],
        force_send=True,
        recipient_user_id=staff.id,
    )
    assert msg is not None
    assert msg.status == "skipped"
    assert msg.error_message == "no_viable_channel"
