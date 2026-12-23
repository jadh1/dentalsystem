"""Tests for the multi-channel notification gateway + channel adapters."""

from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING
from uuid import uuid4

import pytest
import pytest_asyncio
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.email import EmailResult
from app.core.email.providers.base import EmailMessage, EmailStatus
from app.core.email.service import EmailAvailability, email_service
from app.modules.notifications.channels import (
    AdapterResult,
    Channel,
    ChannelAdapter,
    SendStatus,
    channel_registry,
)
from app.modules.notifications.channels.email_adapter import EmailAdapter
from app.modules.notifications.gateway import NotificationGateway, _backoff_seconds
from app.modules.notifications.models import (
    ClinicNotificationSettings,
    ClinicSmtpSettings,
    CommunicationMessage,
    NotificationPreference,
    NotificationTemplate,
)
from app.modules.notifications.service import NotificationService

if TYPE_CHECKING:
    from app.core.auth.models import User


@pytest_asyncio.fixture
async def whatsapp_adapter():
    """A fake WhatsApp adapter that always sends, registered for the test."""

    class FakeWhatsApp:
        channel = Channel.WHATSAPP
        adapter_name = "fake_whatsapp_test"

        async def supports(self, db, clinic_id):  # noqa: ARG002
            return True

        async def send(self, db, msg):  # noqa: ARG002
            return AdapterResult(
                status=SendStatus.SENT, provider="fake_whatsapp", provider_message_id="wamid.x"
            )

    adapter = FakeWhatsApp()
    channel_registry.register(adapter)
    yield adapter
    channel_registry.unregister("fake_whatsapp_test")


async def _email_template(db: AsyncSession, clinic_id, key: str = "appointment_confirmation"):
    tmpl = NotificationTemplate(
        clinic_id=clinic_id,
        channel="email",
        template_key=key,
        locale="es",
        subject="Hola",
        body_html="<p>{{patient_name}}</p>",
        is_system=False,
    )
    db.add(tmpl)
    await db.commit()
    return tmpl


async def _approved_hsm(db: AsyncSession, clinic_id, key: str = "appointment_confirmation"):
    """An approved WhatsApp HSM mapping so proactive WhatsApp is viable.

    Locale matches ``notifications.service.DEFAULT_COMMUNICATION_LOCALE``
    ("en", corrected 2026-12-19 — was "es") since every caller here
    leaves the clinic's own ``communication_language`` unset and relies
    on that default to resolve which locale's HSM template to look up.
    """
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


async def _channel_settings(
    db: AsyncSession, clinic_id, preferred: str = "whatsapp", fallback: bool = True
):
    settings = await NotificationService.get_or_create_clinic_settings(db, clinic_id)
    settings.preferred_channel = preferred
    settings.fallback_enabled = fallback
    settings.manual_channels = [preferred]
    await db.commit()
    return settings


# --------------------------------------------------------------------------- #
# Adapter contract + registry
# --------------------------------------------------------------------------- #
def test_email_adapter_satisfies_protocol():
    adapter = EmailAdapter()
    assert isinstance(adapter, ChannelAdapter)
    assert adapter.channel == Channel.EMAIL
    assert channel_registry.get_for_channel(Channel.EMAIL) is not None


def test_registry_register_is_idempotent_and_unregisterable():
    class FakeAdapter:
        channel = Channel.WHATSAPP
        adapter_name = "fake_test_adapter"

        async def supports(self, db, clinic_id):  # noqa: ARG002
            return True

        async def send(self, db, msg):  # noqa: ARG002
            return AdapterResult(status=SendStatus.SENT, provider="fake")

    a = FakeAdapter()
    channel_registry.register(a)
    channel_registry.register(a)  # idempotent — no duplicate, no raise
    # last registered for the channel wins
    assert channel_registry.get_for_channel(Channel.WHATSAPP) is a
    assert channel_registry.get_by_name("fake_test_adapter") is a
    channel_registry.unregister("fake_test_adapter")
    # by_name is gone; get_for_channel may still resolve another adapter
    # (e.g. whatsapp_kapso's, registered process-wide at import).
    assert channel_registry.get_by_name("fake_test_adapter") is None


def test_backoff_is_exponential_and_capped():
    assert _backoff_seconds(1) == 60
    assert _backoff_seconds(2) == 120
    assert _backoff_seconds(3) == 240
    assert _backoff_seconds(99) == 3600  # capped at 1h


# --------------------------------------------------------------------------- #
# Enqueue + dispatch (email round-trip through the console provider)
# --------------------------------------------------------------------------- #
@pytest.mark.asyncio
async def test_enqueue_then_dispatch_sends_email(db_session, test_patient):
    await _email_template(db_session, test_patient.clinic_id)

    msg = await NotificationGateway.enqueue(
        db_session,
        test_patient.clinic_id,
        "appointment_confirmation",
        context={},
        patient_id=test_patient.id,
        to_address=test_patient.email,
    )
    assert msg is not None
    assert msg.status == "queued"
    assert msg.channel == "email"
    assert msg.to_address == test_patient.email

    attempted = await NotificationGateway.dispatch_outbox(db_session)
    assert attempted == 1
    await db_session.refresh(msg)
    # GitHub #94 (DF-93): the test environment's console provider never
    # transmits for real — its EmailStatus.SUCCESS maps to
    # SendStatus.SIMULATED at the adapter boundary, not SENT, so the
    # outbox/audit trail can't represent this as a genuinely delivered
    # message (same distinction sms_gateway's own simulated backend
    # already gets).
    assert msg.status == "simulated"
    assert msg.sent_at is not None
    assert msg.attempts == 1


@pytest.mark.asyncio
async def test_enqueue_with_no_db_template_uses_the_real_localized_subject(
    db_session, test_patient
):
    """Communications Repair Program, Stage 1 regression guard.

    Before this fix, a notification type with no ``notification_templates``
    DB row (true for every email type in a fresh deployment -- no clinic
    has ever created an override) enqueued with ``subject=None``, and
    ``channels/email_adapter.py``'s own last-resort fallback papered over
    it with a hardcoded, unlocalized "Notificación: {key}" -- wrong
    language for anything but Spanish, and generic even then. No
    ``_email_template`` call here on purpose: this is exactly the
    "zero DB rows" state the real system is in today.
    """
    from sqlalchemy import text

    await db_session.execute(
        text('UPDATE clinics SET settings = \'{"communication_language": "fr"}\' WHERE id = :id'),
        {"id": test_patient.clinic_id},
    )
    await db_session.commit()

    msg = await NotificationGateway.enqueue(
        db_session,
        test_patient.clinic_id,
        "welcome",
        context={},
        patient_id=test_patient.id,
        to_address=test_patient.email,
    )
    assert msg is not None
    assert msg.subject == email_service.render_default_subject("welcome", "fr")
    assert msg.subject is not None
    assert "Notificación" not in msg.subject


@pytest.mark.asyncio
async def test_skipped_send_is_recorded_not_retried(monkeypatch, db_session, test_patient):
    """A skipped send (EMAIL_ENABLED=false) is not a failure (#614)."""
    from app.config import settings as app_settings

    monkeypatch.setattr(app_settings, "EMAIL_ENABLED", False)
    monkeypatch.setattr(app_settings, "TESTING", False)
    monkeypatch.setattr(app_settings, "ENVIRONMENT", "production")
    await _email_template(db_session, test_patient.clinic_id)

    msg = await NotificationGateway.enqueue(
        db_session,
        test_patient.clinic_id,
        "appointment_confirmation",
        context={},
        patient_id=test_patient.id,
        to_address=test_patient.email,
    )
    assert msg is not None
    assert msg.status == "queued"

    attempted = await NotificationGateway.dispatch_outbox(db_session)
    assert attempted == 1
    await db_session.refresh(msg)
    assert msg.status == "skipped"
    assert msg.next_attempt_at is None
    assert "EMAIL_ENABLED=false" in (msg.error_message or "")


@pytest.mark.asyncio
async def test_skip_labels_the_explicitly_requested_channel_not_the_clinic_preference(
    db_session, test_patient
):
    """GitHub #382: "It was labeled email, the clinic preference, despite
    the explicit WhatsApp selection." ``_skip`` used to always fall back
    to ``ClinicNotificationSettings.preferred_channel`` ("email" by
    default) regardless of what the caller actually asked for — a caller
    explicitly requesting WhatsApp (as a staff send does) got a skip row
    that misreported the attempt as an email one."""
    test_patient.do_not_contact = True
    await db_session.commit()

    msg = await NotificationGateway.enqueue(
        db_session,
        test_patient.clinic_id,
        "budget_sent",
        context={},
        patient_id=test_patient.id,
        channels=["whatsapp"],
        force_send=True,
    )
    assert msg is not None
    assert msg.status == "skipped"
    assert msg.error_message == "do_not_contact"
    # Not "email" — the clinic's default preferred_channel, and the old,
    # wrong label.
    assert msg.channel == "whatsapp"


@pytest.mark.asyncio
async def test_dedup_key_is_idempotent(db_session, test_patient):
    await _email_template(db_session, test_patient.clinic_id)
    key = f"appointment_reminder:{uuid4()}"
    first = await NotificationGateway.enqueue(
        db_session,
        test_patient.clinic_id,
        "appointment_confirmation",
        context={},
        patient_id=test_patient.id,
        to_address=test_patient.email,
        dedup_key=key,
    )
    second = await NotificationGateway.enqueue(
        db_session,
        test_patient.clinic_id,
        "appointment_confirmation",
        context={},
        patient_id=test_patient.id,
        to_address=test_patient.email,
        dedup_key=key,
    )
    assert first is not None
    assert second is None  # idempotent no-op


# --------------------------------------------------------------------------- #
# Consent
# --------------------------------------------------------------------------- #
@pytest.mark.asyncio
async def test_do_not_contact_hard_blocks_even_force(db_session, test_patient):
    test_patient.do_not_contact = True
    await db_session.commit()

    msg = await NotificationGateway.enqueue(
        db_session,
        test_patient.clinic_id,
        "appointment_confirmation",
        context={},
        patient_id=test_patient.id,
        to_address=test_patient.email,
        force_send=True,
    )
    assert msg is not None
    assert msg.status == "skipped"
    assert msg.error_message == "do_not_contact"


@pytest.mark.asyncio
async def test_email_opt_out_skips(db_session, test_patient):
    """An email-only clinic has nothing left once the patient turns email off."""
    from app.modules.notifications.models import NotificationPreference

    db_session.add(
        NotificationPreference(
            clinic_id=test_patient.clinic_id,
            patient_id=test_patient.id,
            email_enabled=False,
        )
    )
    await db_session.commit()

    msg = await NotificationGateway.enqueue(
        db_session,
        test_patient.clinic_id,
        "appointment_confirmation",
        context={},
        patient_id=test_patient.id,
        to_address=test_patient.email,
    )
    assert msg.status == "skipped"
    assert msg.error_message == "no_viable_channel"


# --------------------------------------------------------------------------- #
# Retry / backoff with a failing adapter
# --------------------------------------------------------------------------- #
@pytest_asyncio.fixture
async def failing_email_adapter():
    """Override the email channel with an adapter that always fails."""

    class FailingEmail:
        channel = Channel.EMAIL
        adapter_name = "failing_email_test"

        async def supports(self, db, clinic_id):  # noqa: ARG002
            return True

        async def send(self, db, msg):  # noqa: ARG002
            return AdapterResult(status=SendStatus.FAILED, provider="failing", error_message="boom")

    adapter = FailingEmail()
    channel_registry.register(adapter)
    yield adapter
    channel_registry.unregister("failing_email_test")


@pytest.mark.asyncio
async def test_failed_send_schedules_backoff(db_session, test_patient, failing_email_adapter):
    await _email_template(db_session, test_patient.clinic_id)
    msg = await NotificationGateway.enqueue(
        db_session,
        test_patient.clinic_id,
        "appointment_confirmation",
        context={},
        patient_id=test_patient.id,
        to_address=test_patient.email,
    )

    await NotificationGateway.dispatch_outbox(db_session)
    await db_session.refresh(msg)
    assert msg.status == "failed"
    assert msg.attempts == 1
    assert msg.error_message == "boom"
    assert msg.next_attempt_at is not None and msg.next_attempt_at > datetime.now(UTC)

    # A second tick before next_attempt_at must not re-pick the row.
    attempted = await NotificationGateway.dispatch_outbox(db_session)
    assert attempted == 0


@pytest.mark.asyncio
async def test_skipped_send_drops_the_previous_failure_text(db_session, test_patient):
    """A row that failed once, then skipped, must not keep the stale error (#614)."""

    class ControlledEmail:
        channel = Channel.EMAIL
        adapter_name = "controlled_email_test"
        result = AdapterResult(
            status=SendStatus.FAILED, provider="controlled", error_message="boom"
        )

        async def supports(self, db, clinic_id):  # noqa: ARG002
            return True

        async def send(self, db, msg):  # noqa: ARG002
            return self.result

    adapter = ControlledEmail()
    channel_registry.register(adapter)
    try:
        await _email_template(db_session, test_patient.clinic_id)
        msg = await NotificationGateway.enqueue(
            db_session,
            test_patient.clinic_id,
            "appointment_confirmation",
            context={},
            patient_id=test_patient.id,
            to_address=test_patient.email,
        )

        await NotificationGateway.dispatch_outbox(db_session)
        await db_session.refresh(msg)
        assert msg.status == "failed"
        assert msg.error_message == "boom"

        adapter.result = AdapterResult(status=SendStatus.SKIPPED, provider="console")
        msg.next_attempt_at = None
        await db_session.commit()

        await NotificationGateway.dispatch_outbox(db_session)
        await db_session.refresh(msg)
        assert msg.status == "skipped"
        assert msg.error_message is None
    finally:
        channel_registry.unregister("controlled_email_test")


# --------------------------------------------------------------------------- #
# Agent tool wrapper
# --------------------------------------------------------------------------- #
@pytest.mark.asyncio
async def test_send_notification_tool_enqueues(db_session, test_patient):
    from types import SimpleNamespace

    from app.modules.notifications.tools import SendNotificationArgs, _send_notification

    await _email_template(db_session, test_patient.clinic_id)
    ctx = SimpleNamespace(db=db_session, clinic_id=test_patient.clinic_id, supervisor_id=None)
    result = await _send_notification(
        ctx,
        SendNotificationArgs(
            patient_id=test_patient.id, notification_type="appointment_confirmation"
        ),
    )
    assert result["status"] == "queued"
    assert result["channel"] == "email"

    row = (
        await db_session.execute(
            select(CommunicationMessage).where(CommunicationMessage.id == result["message_id"])
        )
    ).scalar_one()
    # tool auto-injected patient_name into context
    assert row.context_data.get("patient_name") == "Test Patient"


# --------------------------------------------------------------------------- #
# 2A — inbound replies + 24h session window
# --------------------------------------------------------------------------- #
@pytest.mark.asyncio
async def test_record_inbound_reply_opens_window_and_dedups(db_session, test_patient):
    first = await NotificationGateway.record_inbound_reply(
        db_session,
        test_patient.clinic_id,
        channel="whatsapp",
        from_address=test_patient.phone,
        body="Hola, confirmo",
        patient_id=test_patient.id,
        provider_message_id="wamid.inbound.1",
    )
    assert first is not None
    assert first.direction == "inbound"
    assert first.status == "received"
    assert first.body_text == "Hola, confirmo"

    # window is now open
    from app.modules.notifications.service import NotificationService

    prefs = await NotificationService.get_patient_preferences(
        db_session, test_patient.clinic_id, test_patient.id
    )
    assert prefs.last_inbound_at is not None

    # same provider_message_id is idempotent
    dup = await NotificationGateway.record_inbound_reply(
        db_session,
        test_patient.clinic_id,
        channel="whatsapp",
        from_address=test_patient.phone,
        body="dup",
        patient_id=test_patient.id,
        provider_message_id="wamid.inbound.1",
    )
    assert dup is None


@pytest.mark.asyncio
@pytest.mark.parametrize("newer_arrives_first", [True, False])
async def test_out_of_order_inbound_never_shortens_the_session_window(
    db_session, test_patient, newer_arrives_first: bool
):
    """GitHub #115 (DF-114): a delayed delivery of an older, distinct
    message (different provider_message_id, so never caught by the
    dedup check) processed after a newer one must never shorten the
    session window back — staff must stay eligible to reply based on
    the most recent genuine contact, regardless of processing order."""
    from app.modules.notifications.gateway import _session_window_open
    from app.modules.notifications.service import NotificationService

    now = datetime.now(UTC)
    older = now - timedelta(hours=25)  # outside the 24h window on its own
    newer = now - timedelta(hours=1)  # inside the 24h window

    calls = [("older", older), ("newer", newer)]
    if newer_arrives_first:
        calls.reverse()

    for label, occurred_at in calls:
        result = await NotificationGateway.record_inbound_reply(
            db_session,
            test_patient.clinic_id,
            channel="whatsapp",
            from_address=test_patient.phone,
            body=label,
            patient_id=test_patient.id,
            provider_message_id=f"wamid.{label}",
            occurred_at=occurred_at,
        )
        assert result is not None

    prefs = await NotificationService.get_patient_preferences(
        db_session, test_patient.clinic_id, test_patient.id
    )
    assert prefs.last_inbound_at == newer
    assert _session_window_open(prefs) is True

    rows = (
        (
            await db_session.execute(
                select(CommunicationMessage).where(
                    CommunicationMessage.clinic_id == test_patient.clinic_id,
                    CommunicationMessage.direction == "inbound",
                )
            )
        )
        .scalars()
        .all()
    )
    assert len(rows) == 2
    # each message keeps its own original timestamp in history
    assert {row.sent_at for row in rows} == {older, newer}

    # Replaying either must not advance (or regress) the window further.
    replay = await NotificationGateway.record_inbound_reply(
        db_session,
        test_patient.clinic_id,
        channel="whatsapp",
        from_address=test_patient.phone,
        body="replay",
        patient_id=test_patient.id,
        provider_message_id="wamid.older",
        occurred_at=older,
    )
    assert replay is None
    await db_session.refresh(prefs)
    assert prefs.last_inbound_at == newer


@pytest.mark.asyncio
@pytest.mark.parametrize("keyword", ["STOP", "parar", "  Baja  ", "CANCELAR", "unsubscribe"])
async def test_inbound_opt_out_keyword_sets_do_not_contact(db_session, test_patient, keyword):
    assert test_patient.do_not_contact is False

    msg = await NotificationGateway.record_inbound_reply(
        db_session,
        test_patient.clinic_id,
        channel="whatsapp",
        from_address=test_patient.phone,
        body=keyword,
        patient_id=test_patient.id,
        provider_message_id=f"wamid.optout.{keyword.strip().lower()}",
    )
    assert msg is not None

    await db_session.refresh(test_patient)
    assert test_patient.do_not_contact is True


@pytest.mark.asyncio
async def test_inbound_message_merely_containing_keyword_does_not_opt_out(db_session, test_patient):
    await NotificationGateway.record_inbound_reply(
        db_session,
        test_patient.clinic_id,
        channel="whatsapp",
        from_address=test_patient.phone,
        body="no puedo parar de toser, ayuda",
        patient_id=test_patient.id,
        provider_message_id="wamid.notoptout.1",
    )
    await db_session.refresh(test_patient)
    assert test_patient.do_not_contact is False


@pytest.mark.asyncio
async def test_reply_within_window_enqueues_session(db_session, test_patient, whatsapp_adapter):
    # open the window
    await NotificationGateway.record_inbound_reply(
        db_session,
        test_patient.clinic_id,
        channel="whatsapp",
        from_address=test_patient.phone,
        body="hola",
        patient_id=test_patient.id,
        provider_message_id="wamid.in.2",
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
    assert msg is not None
    assert msg.status == "queued"
    assert msg.channel == "whatsapp"
    assert msg.message_kind == "session"
    assert msg.body_text == "Le confirmo su cita"


@pytest.mark.asyncio
async def test_reply_outside_window_is_blocked(db_session, test_patient, whatsapp_adapter):
    # window closed: last_inbound_at 25h ago
    db_session.add(
        NotificationPreference(
            clinic_id=test_patient.clinic_id,
            patient_id=test_patient.id,
            last_inbound_at=datetime.now(UTC) - timedelta(hours=25),
        )
    )
    await db_session.commit()
    msg = await NotificationGateway.enqueue(
        db_session,
        test_patient.clinic_id,
        "reply",
        context={},
        patient_id=test_patient.id,
        channels=["whatsapp"],
        message_kind="session",
        body_text="tarde",
        force_send=True,
    )
    assert msg.status == "skipped"


# --------------------------------------------------------------------------- #
# #287 — clinic preferred channel + fallback ordering
# --------------------------------------------------------------------------- #
@pytest.mark.asyncio
async def test_clinic_channels_missing_settings_row_is_email_only(db_session, test_clinic):
    """A clinic with no settings row (and no other channel configured)
    still resolves email-only — unchanged surface behavior.

    Strengthened for bug A5: the old implementation left this permanent —
    a row never got created, so the clinic stayed silently degraded even
    after an admin configured WhatsApp/SMS elsewhere, until someone
    happened to save the settings page once. The fix makes this
    self-healing: calling _clinic_channels() now creates the row (via
    get_or_create_clinic_settings) with the same safe defaults, so it
    stops being a one-way trap."""
    order = await NotificationGateway._clinic_channels(db_session, test_clinic.id)
    assert order == ["email"]

    settings = await NotificationService.get_clinic_settings(db_session, test_clinic.id)
    assert settings is not None, (
        "A5: a row must now exist after resolution, not stay permanently absent"
    )
    assert settings.preferred_channel == "email"
    assert settings.fallback_enabled is True


@pytest.mark.asyncio
async def test_clinic_channels_preferred_whatsapp_appends_email_fallback(
    db_session, test_clinic, whatsapp_adapter
):
    await _channel_settings(db_session, test_clinic.id, preferred="whatsapp", fallback=True)
    order = await NotificationGateway._clinic_channels(db_session, test_clinic.id)
    assert order == ["whatsapp", "email"]


@pytest.mark.asyncio
async def test_clinic_channels_no_fallback_is_preferred_only(
    db_session, test_clinic, whatsapp_adapter
):
    await _channel_settings(db_session, test_clinic.id, preferred="whatsapp", fallback=False)
    order = await NotificationGateway._clinic_channels(db_session, test_clinic.id)
    assert order == ["whatsapp"]


@pytest.mark.asyncio
async def test_clinic_channels_fallback_skips_unavailable_whatsapp(db_session, test_clinic):
    """Preferred email + fallback on, but no connected WhatsApp adapter:
    the order must not advertise a channel the clinic cannot use."""
    await _channel_settings(db_session, test_clinic.id, preferred="email", fallback=True)
    order = await NotificationGateway._clinic_channels(db_session, test_clinic.id)
    assert order == ["email"]


# --------------------------------------------------------------------------- #
# #287 bug 11 — missing prefs row must not block proactive WhatsApp
# --------------------------------------------------------------------------- #
@pytest.mark.asyncio
async def test_missing_prefs_row_does_not_block_whatsapp(
    db_session, test_patient, whatsapp_adapter
):
    """No NotificationPreference row exists: WhatsApp is opt-out like email,
    so a preferred-WhatsApp auto-send still resolves to WhatsApp."""
    await _channel_settings(db_session, test_patient.clinic_id, preferred="whatsapp")
    await _approved_hsm(db_session, test_patient.clinic_id)

    msg = await NotificationGateway.enqueue(
        db_session,
        test_patient.clinic_id,
        "appointment_confirmation",
        context={},
        patient_id=test_patient.id,
    )
    assert msg is not None
    assert msg.status == "queued"
    assert msg.channel == "whatsapp"
    assert msg.to_address == test_patient.phone


@pytest.mark.asyncio
async def test_explicit_whatsapp_opt_out_falls_back_to_email(
    db_session, test_patient, whatsapp_adapter
):
    """An explicit whatsapp_enabled=False still blocks proactive WhatsApp;
    with fallback enabled the send lands on email instead."""
    await _channel_settings(db_session, test_patient.clinic_id, preferred="whatsapp")
    await _approved_hsm(db_session, test_patient.clinic_id)
    db_session.add(
        NotificationPreference(
            clinic_id=test_patient.clinic_id,
            patient_id=test_patient.id,
            whatsapp_enabled=False,
        )
    )
    await db_session.commit()

    msg = await NotificationGateway.enqueue(
        db_session,
        test_patient.clinic_id,
        "appointment_confirmation",
        context={},
        patient_id=test_patient.id,
    )
    assert msg.status == "queued"
    assert msg.channel == "email"
    assert msg.to_address == test_patient.email


@pytest.mark.asyncio
async def test_explicit_email_opt_out_still_sends_on_whatsapp(
    db_session, test_patient, whatsapp_adapter
):
    """email_enabled=False opts out of email, not of every channel. The
    consent gate used to read it as a global opt-out, so a patient who
    turned email off and kept WhatsApp got no automatic notification."""
    await _channel_settings(db_session, test_patient.clinic_id, preferred="whatsapp")
    await _approved_hsm(db_session, test_patient.clinic_id)
    db_session.add(
        NotificationPreference(
            clinic_id=test_patient.clinic_id,
            patient_id=test_patient.id,
            email_enabled=False,
        )
    )
    await db_session.commit()

    msg = await NotificationGateway.enqueue(
        db_session,
        test_patient.clinic_id,
        "appointment_confirmation",
        context={},
        patient_id=test_patient.id,
    )
    assert msg.status == "queued"
    assert msg.channel == "whatsapp"
    assert msg.to_address == test_patient.phone


@pytest.mark.asyncio
async def test_skip_row_carries_preferred_channel_not_email(
    db_session, test_patient, whatsapp_adapter
):
    """Opt-out + fallback off ⇒ nothing viable. The skip row must be labeled
    with the clinic's preferred channel, not a hardcoded 'email'."""
    await _channel_settings(
        db_session, test_patient.clinic_id, preferred="whatsapp", fallback=False
    )
    await _approved_hsm(db_session, test_patient.clinic_id)
    db_session.add(
        NotificationPreference(
            clinic_id=test_patient.clinic_id,
            patient_id=test_patient.id,
            whatsapp_enabled=False,
        )
    )
    await db_session.commit()

    msg = await NotificationGateway.enqueue(
        db_session,
        test_patient.clinic_id,
        "appointment_confirmation",
        context={},
        patient_id=test_patient.id,
    )
    assert msg.status == "skipped"
    assert msg.error_message == "no_viable_channel"
    assert msg.channel == "whatsapp"


@pytest.mark.asyncio
async def test_force_send_whatsapp_needs_no_opt_in_but_still_needs_hsm(
    db_session, test_patient, whatsapp_adapter
):
    """A manual (force) WhatsApp send works without a prefs opt-in row, but
    proactive WhatsApp still requires an approved HSM — no direct-text
    fallback, ever."""
    await _channel_settings(db_session, test_patient.clinic_id, preferred="whatsapp")

    # No HSM mapped: not viable, even forced — the send is skipped.
    msg = await NotificationGateway.enqueue(
        db_session,
        test_patient.clinic_id,
        "appointment_confirmation",
        context={},
        patient_id=test_patient.id,
        channels=["whatsapp"],
        force_send=True,
    )
    assert msg.status == "skipped"
    assert msg.error_message == "no_viable_channel"

    # With an approved HSM the same forced send queues on WhatsApp.
    await _approved_hsm(db_session, test_patient.clinic_id)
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
    assert msg.to_address == test_patient.phone


@pytest.mark.asyncio
async def test_explicit_whatsapp_opt_out_blocks_even_force_send(
    db_session, test_patient, whatsapp_adapter
):
    """A recorded whatsapp_enabled=False blocks force sends too — the
    reminder cron and the staff Send buttons both pass force_send, and
    neither may override an explicit opt-out (same contract as
    email_enabled)."""
    await _channel_settings(db_session, test_patient.clinic_id, preferred="whatsapp")
    await _approved_hsm(db_session, test_patient.clinic_id)
    db_session.add(
        NotificationPreference(
            clinic_id=test_patient.clinic_id,
            patient_id=test_patient.id,
            whatsapp_enabled=False,
        )
    )
    await db_session.commit()

    msg = await NotificationGateway.enqueue(
        db_session,
        test_patient.clinic_id,
        "appointment_confirmation",
        context={},
        patient_id=test_patient.id,
        channels=["whatsapp"],
        force_send=True,
    )
    assert msg.status == "skipped"
    assert msg.error_message == "no_viable_channel"


# --------------------------------------------------------------------------- #
# Bugs A1 / A1c / A7 — shared root cause: EmailAdapter.supports() used to
# unconditionally return True, so (a) a disabled clinic's email still fell
# back to the global provider (A1), and (b) the channel resolver never
# advanced past email to a genuinely configured alternative (A7). Fixed via
# one shared resolver, EmailService.resolve_email_availability /
# describe_availability, used by send(), supports(), and the /test
# endpoint (A1c) alike.
# --------------------------------------------------------------------------- #
async def _smtp_settings(db: AsyncSession, clinic_id, **overrides):
    settings = ClinicSmtpSettings(clinic_id=clinic_id, **overrides)
    db.add(settings)
    await db.commit()
    return settings


@pytest.mark.asyncio
async def test_clinic_channels_fallback_skips_unavailable_email(
    db_session, test_clinic, whatsapp_adapter
):
    """Bug A7: preferred=whatsapp + fallback on, but the clinic's email is
    explicitly disabled — the fallback order must not advertise email as
    a viable next channel. Symmetric with the existing
    test_clinic_channels_fallback_skips_unavailable_whatsapp, which only
    ever exercised the WhatsApp-unavailable direction because
    EmailAdapter.supports() always returned True."""
    await _channel_settings(db_session, test_clinic.id, preferred="whatsapp", fallback=True)
    await _smtp_settings(db_session, test_clinic.id, provider="disabled")
    order = await NotificationGateway._clinic_channels(db_session, test_clinic.id)
    assert order == ["whatsapp"]


@pytest.mark.asyncio
async def test_email_adapter_supports_false_when_clinic_disabled(db_session, test_clinic):
    await _smtp_settings(db_session, test_clinic.id, provider="disabled")
    assert await EmailAdapter().supports(db_session, test_clinic.id) is False


@pytest.mark.asyncio
async def test_email_adapter_supports_false_when_smtp_incomplete(db_session, test_clinic):
    """INVALID_CONFIG (provider=smtp selected but no host) must also read
    as unsupported, not just DISABLED — a clinic mid-setup is just as
    unavailable as one that opted out."""
    await _smtp_settings(db_session, test_clinic.id, provider="smtp", host=None)
    assert await EmailAdapter().supports(db_session, test_clinic.id) is False


@pytest.mark.asyncio
async def test_email_adapter_supports_true_with_no_override_row(db_session, test_clinic):
    """No row at all ⇒ GLOBAL_FALLBACK, the authorized default — still
    supported, not confused with DISABLED."""
    assert await EmailAdapter().supports(db_session, test_clinic.id) is True


@pytest.mark.asyncio
async def test_email_send_skips_disabled_clinic_without_global_fallback(db_session, test_clinic):
    """Bug A1: a disabled clinic's email must never silently use the
    global provider."""
    await _smtp_settings(db_session, test_clinic.id, provider="disabled")
    result = await email_service.send(
        EmailMessage(to_email="patient@example.com", subject="x", body_html="<p>x</p>"),
        db=db_session,
        clinic_id=test_clinic.id,
    )
    assert result.status == EmailStatus.SKIPPED
    assert result.provider == "none"


@pytest.mark.asyncio
async def test_email_send_skips_invalid_config_without_global_fallback(db_session, test_clinic):
    await _smtp_settings(db_session, test_clinic.id, provider="smtp", host=None)
    result = await email_service.send(
        EmailMessage(to_email="patient@example.com", subject="x", body_html="<p>x</p>"),
        db=db_session,
        clinic_id=test_clinic.id,
    )
    assert result.status == EmailStatus.SKIPPED


@pytest.mark.asyncio
async def test_resolve_email_availability_classifies_every_state(db_session, test_clinic):
    """One shared resolver, one shared vocabulary — exercised directly so
    a future change to one branch can't silently drift from the others."""
    resolve = email_service.resolve_email_availability

    availability, provider = await resolve(db_session, test_clinic.id)
    assert availability is EmailAvailability.GLOBAL_FALLBACK
    assert provider is None

    await _smtp_settings(db_session, test_clinic.id, provider="disabled")
    availability, provider = await resolve(db_session, test_clinic.id)
    assert availability is EmailAvailability.DISABLED
    assert provider is None


@pytest.mark.asyncio
async def test_resolve_email_availability_available_with_complete_smtp(db_session, test_clinic):
    await _smtp_settings(
        db_session,
        test_clinic.id,
        provider="smtp",
        host="smtp.example.com",
        port=587,
        from_email="clinic@example.com",
    )
    availability, provider = await email_service.resolve_email_availability(
        db_session, test_clinic.id
    )
    assert availability is EmailAvailability.AVAILABLE
    assert provider is not None


@pytest.mark.asyncio
async def test_a1c_test_endpoint_uses_clinics_own_settings_not_global(db_session, test_clinic):
    """Bug A1c: test_email_connection used to call email_service.send()
    with no db/clinic_id, always exercising the global provider — a
    clinic's own disabled setting was invisible to this endpoint."""
    await _smtp_settings(db_session, test_clinic.id, provider="disabled")
    result = await NotificationService.test_email_connection(
        "someone@example.com", db_session, test_clinic.id
    )
    assert result.status == EmailStatus.SKIPPED


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("locale", "expected_fragment"),
    [
        ("en", "Connection successful"),
        ("fr", "Connexion réussie"),
        ("ar", "تم الاتصال بنجاح"),
        ("es", "¡Conexión exitosa!"),
    ],
)
async def test_connection_test_email_renders_in_clinic_locale(
    db_session, test_clinic, locale, expected_fragment, monkeypatch
):
    """GitHub #31 (DF-30, A1c-L): subject/HTML/text were hardcoded in
    Spanish regardless of the clinic's own communication_language — an
    admin couldn't use this to verify the patient-facing language."""
    from sqlalchemy import text

    import app.modules.notifications.service as service_module

    await db_session.execute(
        text("UPDATE clinics SET settings = :settings WHERE id = :id"),
        {"settings": f'{{"communication_language": "{locale}"}}', "id": test_clinic.id},
    )
    await db_session.commit()

    captured: list[EmailMessage] = []

    async def _capture_send(message, **kwargs):
        captured.append(message)
        return EmailResult(status=EmailStatus.SUCCESS, provider="console")

    monkeypatch.setattr(service_module.email_service, "send", _capture_send)

    await NotificationService.test_email_connection(
        "someone@example.com", db_session, test_clinic.id
    )

    assert len(captured) == 1
    assert expected_fragment in captured[0].body_html


@pytest.mark.asyncio
async def test_password_reset_path_is_unaffected_by_clinic_email_settings(db_session, test_clinic):
    """Explicit correction: account-recovery email must never be governed
    by a clinic's notification settings. forgot_password never threads
    clinic_id through email_service at all — confirm a global-only send
    (db/clinic_id both None, exactly forgot_password's call shape) still
    goes through the global provider, unaffected by this clinic's
    disablement, because clinic_id is never passed for that class of send
    in the first place."""
    await _smtp_settings(db_session, test_clinic.id, provider="disabled")
    result = await email_service.send(
        EmailMessage(to_email="user@example.com", subject="x", body_html="<p>x</p>")
    )
    assert result.status in (EmailStatus.SUCCESS, EmailStatus.FAILED)


# --------------------------------------------------------------------------- #
# Bug A5 — notification settings never initialized at clinic creation.
# --------------------------------------------------------------------------- #
@pytest.mark.asyncio
async def test_on_clinic_created_eagerly_initializes_settings(db_session, test_clinic):
    from app.modules.notifications.handlers import NotificationHandlers

    # No row exists yet for this clinic.
    assert await NotificationService.get_clinic_settings(db_session, test_clinic.id) is None

    await NotificationHandlers.on_clinic_created({"clinic_id": str(test_clinic.id)})

    settings = await NotificationService.get_clinic_settings(db_session, test_clinic.id)
    assert settings is not None
    assert settings.preferred_channel == "email"
    assert settings.fallback_enabled is True


@pytest.mark.asyncio
async def test_on_clinic_created_malformed_payload_is_swallowed_not_raised(db_session):
    """Own-session contract: a malformed payload must never raise."""
    from app.modules.notifications.handlers import NotificationHandlers

    await NotificationHandlers.on_clinic_created({})  # no clinic_id at all
    await NotificationHandlers.on_clinic_created({"clinic_id": "not-a-uuid"})


@pytest.mark.asyncio
async def test_recover_stuck_sending_moves_stale_row_to_manual_review(db_session, test_clinic):
    """Bug A2: a row stuck in 'sending' past the crash-recovery threshold
    must move to needs_manual_review — never silently resent, never
    switched to a different channel."""
    from sqlalchemy import update as sa_update

    msg = CommunicationMessage(
        clinic_id=test_clinic.id,
        channel="email",
        to_address="patient@example.com",
        template_key="appointment_confirmation",
        message_kind="template",
        status="sending",
        attempts=1,
    )
    db_session.add(msg)
    await db_session.commit()
    # Backdate past the threshold via a bulk UPDATE — assigning the ORM
    # attribute and committing would just re-trigger the onupdate hook.
    await db_session.execute(
        sa_update(CommunicationMessage)
        .where(CommunicationMessage.id == msg.id)
        .values(updated_at=datetime.now(UTC) - timedelta(minutes=15))
    )
    await db_session.commit()

    recovered = await NotificationGateway.recover_stuck_sending(db_session)
    assert recovered == 1

    await db_session.refresh(msg)
    assert msg.status == "needs_manual_review"
    assert msg.channel == "email", "must never be switched to a different channel"


@pytest.mark.asyncio
async def test_recover_stuck_sending_leaves_recent_sends_alone(db_session, test_clinic):
    """A send that only just started must not be touched — the sweep is
    a crash-recovery backstop, not a race against a normal-speed send."""
    msg = CommunicationMessage(
        clinic_id=test_clinic.id,
        channel="email",
        to_address="patient@example.com",
        template_key="appointment_confirmation",
        message_kind="template",
        status="sending",
        attempts=1,
    )
    db_session.add(msg)
    await db_session.commit()

    recovered = await NotificationGateway.recover_stuck_sending(db_session)
    assert recovered == 0

    await db_session.refresh(msg)
    assert msg.status == "sending"


@pytest.mark.asyncio
async def test_get_or_create_clinic_settings_is_concurrency_safe(db_session, test_clinic):
    """Genuine concurrency, not just repeated calls: two independent
    sessions (e.g. the clinic.created handler's own-session call racing a
    concurrent _clinic_channels() read in a request) both try to insert
    the row for the same clinic. The unique constraint must resolve the
    loser via the caught IntegrityError + re-read path, not a crash or a
    silent duplicate row."""
    import asyncio

    from app.database import async_session_maker

    async def create_in_own_session():
        async with async_session_maker() as db:
            settings = await NotificationService.get_or_create_clinic_settings(db, test_clinic.id)
            # get_or_create_clinic_settings itself only flushes, never
            # commits (so it's safe to call from inside someone else's
            # ambient transaction too) — this own, standalone session has
            # no other commit point, so this caller must be the one that
            # ends it, exactly like the real clinic.created handler does.
            await db.commit()
            return settings

    results = await asyncio.gather(
        create_in_own_session(), create_in_own_session(), return_exceptions=True
    )
    for r in results:
        if isinstance(r, Exception):
            raise r

    assert results[0].id == results[1].id

    async with async_session_maker() as verify_db:
        count = (
            await verify_db.execute(
                select(func.count())
                .select_from(ClinicNotificationSettings)
                .where(ClinicNotificationSettings.clinic_id == test_clinic.id)
            )
        ).scalar_one()
    assert count == 1, "exactly one row must exist, never a silent duplicate"


@pytest.mark.asyncio
async def test_get_or_create_clinic_settings_never_breaks_an_ambient_transaction(
    db_session, test_clinic
):
    """Direct regression test for the original bug: a caller further up
    the stack (the gateway, in production) keeps using the same session
    for other work *after* get_or_create_clinic_settings runs, inside
    the same still-open transaction — this must not raise
    `InvalidRequestError: Can't operate on closed transaction inside
    context manager`, which a direct `db.commit()` used to cause."""
    from app.core.auth.models import Clinic
    from app.database import async_session_maker

    other_clinic = Clinic(
        id=uuid4(), name="Ambient Txn Other Clinic", tax_id="B-AMBIENT-1", settings={}
    )
    db_session.add(other_clinic)
    await db_session.flush()  # same ambient transaction, prior work

    settings = await NotificationService.get_or_create_clinic_settings(db_session, test_clinic.id)
    assert settings is not None

    # The ambient transaction must still be fully usable afterward — the
    # exact operation that used to raise.
    await db_session.refresh(settings)
    db_session.add(
        Clinic(id=uuid4(), name="Ambient Txn Later Clinic", tax_id="B-AMBIENT-2", settings={})
    )
    await db_session.flush()
    await db_session.commit()

    async with async_session_maker() as verify_db:
        assert (await verify_db.get(Clinic, other_clinic.id)) is not None


@pytest.mark.asyncio
async def test_concurrent_settings_creation_never_rolls_back_the_callers_earlier_work(
    db_session, test_clinic
):
    """The fix's own safety claim, verified directly: when
    get_or_create_clinic_settings hits the concurrent-creation
    IntegrityError path, the caller's own, already-flushed earlier work
    in the same ambient transaction must survive — only the SAVEPOINT's
    own, narrower work gets undone.

    GitHub #33 (DF-32, A5-T): a prior version of this test flushed the
    competing row on `db_session` itself, *before* calling
    `get_or_create_clinic_settings` — so that function's own initial
    `get_clinic_settings` lookup found it immediately and returned at
    the very first `if settings: return settings` line, never reaching
    the insert / IntegrityError / rollback / re-read branch this test
    claims to exercise at all. The race only exists when the *other*
    writer's row lands strictly **after** this function's own first
    lookup but **before** its own insert flush — which single-session
    sequencing can never produce (by the time `db_session` could see
    the row, it would see it on the first lookup too). Forced here by
    patching `get_clinic_settings` so its first call (and only its
    first call) returns `None` regardless of DB state, while a second,
    independent session inserts and commits the real competing row in
    between — making the subsequent `db.add()` + flush hit a genuine,
    unmocked unique-constraint violation from Postgres itself.
    """
    from unittest.mock import patch

    from app.core.auth.models import Clinic
    from app.database import async_session_maker

    other_clinic = Clinic(
        id=uuid4(), name="Race Recovery Other Clinic", tax_id="B-RACE-1", settings={}
    )
    db_session.add(other_clinic)
    await db_session.flush()  # prior work in the SAME ambient transaction

    real_get_clinic_settings = NotificationService.get_clinic_settings
    lookup_calls = 0

    async def _first_lookup_misses(db, clinic_id):
        nonlocal lookup_calls
        lookup_calls += 1
        if lookup_calls == 1:
            return None  # force the miss, even though the row is about to exist
        return await real_get_clinic_settings(db, clinic_id)

    async with async_session_maker() as other_session:
        existing = ClinicNotificationSettings(clinic_id=test_clinic.id)
        other_session.add(existing)
        await other_session.commit()  # lands strictly after the forced miss above

    with patch.object(NotificationService, "get_clinic_settings", _first_lookup_misses):
        settings = await NotificationService.get_or_create_clinic_settings(
            db_session, test_clinic.id
        )

    assert lookup_calls == 2  # the forced miss, then the real post-recovery re-read
    assert settings.id == existing.id  # re-read the real row, not a duplicate

    # The earlier, unrelated work in this same ambient transaction must
    # have survived the recovery rollback — the whole point of using a
    # SAVEPOINT instead of a plain commit/rollback.
    await db_session.commit()
    async with async_session_maker() as verify_db:
        assert (await verify_db.get(Clinic, other_clinic.id)) is not None


@pytest.mark.asyncio
async def test_originating_transaction_rollback_takes_the_settings_row_with_it(test_clinic):
    """Atomicity, the fix's main improvement over the old behavior:
    if something else in the SAME ambient transaction fails later and
    the whole thing rolls back, the lazily-created settings row must
    roll back with it — not persist alone, durably, the way the old
    direct `db.commit()` made it do. Uses its own standalone session
    throughout (not the shared `db_session` fixture) so the explicit
    mid-test `rollback()` below can't interact with anything else the
    fixture itself holds open."""
    from app.database import async_session_maker

    async with async_session_maker() as db:
        assert await NotificationService.get_clinic_settings(db, test_clinic.id) is None

        settings = await NotificationService.get_or_create_clinic_settings(db, test_clinic.id)
        assert settings is not None  # visible within the still-open transaction

        # Something else in the same transaction now fails; the caller
        # rolls back everything, exactly like `get_db`'s own except-path
        # does.
        await db.rollback()

    async with async_session_maker() as verify_db:
        assert (
            await verify_db.execute(
                select(ClinicNotificationSettings).where(
                    ClinicNotificationSettings.clinic_id == test_clinic.id
                )
            )
        ).scalar_one_or_none() is None, (
            "the settings row must not survive a rollback of the transaction "
            "that created it — the old premature db.commit() incorrectly let it"
        )


# --------------------------------------------------------------------------- #
# needs_manual_review resolution lifecycle (A2 closure pass).
# --------------------------------------------------------------------------- #
async def _needs_review_message(db: AsyncSession, clinic_id) -> CommunicationMessage:
    msg = CommunicationMessage(
        clinic_id=clinic_id,
        channel="email",
        to_address="patient@example.com",
        template_key="appointment_confirmation",
        message_kind="template",
        status="needs_manual_review",
        attempts=1,
        error_message="stuck in 'sending'...",
    )
    db.add(msg)
    await db.commit()
    return msg


async def _make_admin_user(db: AsyncSession) -> "User":
    from app.core.auth.models import User

    user = User(
        email=f"admin-{uuid4().hex[:8]}@test.clinic",
        password_hash="not-a-real-hash",
        first_name="Admin",
        last_name="User",
        is_active=True,
    )
    db.add(user)
    await db.commit()
    return user


@pytest.mark.asyncio
async def test_resolve_manual_review_confirmed_sent(db_session, test_clinic):
    admin = await _make_admin_user(db_session)
    msg = await _needs_review_message(db_session, test_clinic.id)

    resolved = await NotificationService.resolve_manual_review(
        db_session, test_clinic.id, msg.id, "confirmed_sent", admin.id
    )
    assert resolved.status == "sent"
    assert resolved.resolution_action == "confirmed_sent"
    assert resolved.resolved_by_user_id == admin.id
    assert resolved.resolved_at is not None
    assert resolved.error_message is None


@pytest.mark.asyncio
async def test_resolve_manual_review_confirmed_not_sent_requeues(db_session, test_clinic):
    admin = await _make_admin_user(db_session)
    msg = await _needs_review_message(db_session, test_clinic.id)

    resolved = await NotificationService.resolve_manual_review(
        db_session, test_clinic.id, msg.id, "confirmed_not_sent_requeued", admin.id
    )
    assert resolved.status == "queued"
    assert resolved.channel == "email", "must stay on its original channel, never switched"
    assert resolved.next_attempt_at is not None


@pytest.mark.asyncio
async def test_resolve_manual_review_requeue_preserves_attempts_with_room_left(
    db_session, test_clinic
):
    """GitHub #127 (DF-123): a row resolved before exhausting its own
    attempt budget (4 of 5) must not get a bonus attempt from this path —
    `attempts` stays exactly what it was."""
    admin = await _make_admin_user(db_session)
    msg = await _needs_review_message(db_session, test_clinic.id)
    msg.attempts = 4
    await db_session.commit()

    resolved = await NotificationService.resolve_manual_review(
        db_session, test_clinic.id, msg.id, "confirmed_not_sent_requeued", admin.id
    )
    assert resolved.attempts == 4
    assert resolved.max_attempts == 5


@pytest.mark.asyncio
async def test_resolve_manual_review_requeue_at_exhausted_attempts_grants_one_more(
    db_session, test_clinic
):
    """GitHub #127 (DF-123): the row whose crashed attempt WAS its last
    allowed one (5 of 5) must come back out below `max_attempts`, or
    `dispatch_outbox`'s own `attempts < max_attempts` selection guard
    excludes it forever — it would sit `queued` in the UI while never
    actually being retried."""
    admin = await _make_admin_user(db_session)
    msg = await _needs_review_message(db_session, test_clinic.id)
    msg.attempts = 5
    await db_session.commit()

    resolved = await NotificationService.resolve_manual_review(
        db_session, test_clinic.id, msg.id, "confirmed_not_sent_requeued", admin.id
    )
    assert resolved.status == "queued"
    assert resolved.attempts == 4
    assert resolved.attempts < resolved.max_attempts
    # The decision itself is the audit trail — never silently reset to 0.
    assert resolved.resolved_by_user_id == admin.id
    assert resolved.resolution_action == "confirmed_not_sent_requeued"


@pytest.mark.asyncio
async def test_requeued_exhausted_message_is_actually_dispatched_exactly_once(
    db_session, test_clinic
):
    """End-to-end proof, not just an attempts-count assertion: after the
    #127 fix, a requeued exhausted row is genuinely selected and sent by
    the next `dispatch_outbox` tick — exactly one more time, never twice
    even if the tick runs again afterward."""

    class ControlledEmail:
        channel = Channel.EMAIL
        adapter_name = "df123_controlled_email_test"
        send_calls = 0

        async def supports(self, db, clinic_id):  # noqa: ARG002
            return True

        async def send(self, db, msg):  # noqa: ARG002
            self.send_calls += 1
            return AdapterResult(status=SendStatus.SENT, provider="df123_test")

    admin = await _make_admin_user(db_session)
    msg = await _needs_review_message(db_session, test_clinic.id)
    msg.attempts = 5
    msg.body_text = "hi"
    await db_session.commit()

    await NotificationService.resolve_manual_review(
        db_session, test_clinic.id, msg.id, "confirmed_not_sent_requeued", admin.id
    )

    adapter = ControlledEmail()
    channel_registry.register(adapter)
    try:
        attempted_first = await NotificationGateway.dispatch_outbox(db_session)
        await db_session.refresh(msg)
        assert msg.status == "sent"
        assert msg.attempts == 5  # consumed its one granted extra attempt

        attempted_second = await NotificationGateway.dispatch_outbox(db_session)
    finally:
        channel_registry.unregister("df123_controlled_email_test")

    assert attempted_first == 1
    assert adapter.send_calls == 1
    assert attempted_second == 0, "already sent — must not be picked up or sent a second time"


@pytest.mark.asyncio
async def test_resolve_manual_review_rejects_unknown_action(db_session, test_clinic):
    admin = await _make_admin_user(db_session)
    msg = await _needs_review_message(db_session, test_clinic.id)
    with pytest.raises(ValueError):
        await NotificationService.resolve_manual_review(
            db_session, test_clinic.id, msg.id, "just_resend_it", admin.id
        )


@pytest.mark.asyncio
async def test_resolve_manual_review_rejects_already_resolved(db_session, test_clinic):
    """A row not actually awaiting review (e.g. already resolved, or a
    normal queued/sent row) must not be silently re-resolved."""
    admin = await _make_admin_user(db_session)
    msg = await _needs_review_message(db_session, test_clinic.id)
    await NotificationService.resolve_manual_review(
        db_session, test_clinic.id, msg.id, "confirmed_sent", admin.id
    )
    with pytest.raises(ValueError):
        await NotificationService.resolve_manual_review(
            db_session, test_clinic.id, msg.id, "confirmed_not_sent_requeued", admin.id
        )


@pytest.mark.asyncio
async def test_resolve_manual_review_enforces_tenant_isolation(db_session, test_clinic):
    from app.core.auth.models import Clinic

    other_clinic = Clinic(
        id=uuid4(),
        name="Other Clinic",
        tax_id="B99999995",
        address={"street": "Otra", "city": "Madrid"},
        settings={},
    )
    db_session.add(other_clinic)
    await db_session.commit()

    admin = await _make_admin_user(db_session)
    msg = await _needs_review_message(db_session, test_clinic.id)

    with pytest.raises(LookupError):
        await NotificationService.resolve_manual_review(
            db_session, other_clinic.id, msg.id, "confirmed_sent", admin.id
        )


@pytest.mark.asyncio
async def test_resolve_manual_review_is_concurrency_safe(db_session, test_clinic):
    """Two admins racing to resolve the same ambiguous row (one
    confirming sent, one confirming requeue) must not both succeed —
    the row lock + status re-check must let exactly one decision win."""
    import asyncio

    from app.database import async_session_maker

    admin = await _make_admin_user(db_session)
    msg = await _needs_review_message(db_session, test_clinic.id)

    async def resolve_as(action: str):
        async with async_session_maker() as db:
            return await NotificationService.resolve_manual_review(
                db, test_clinic.id, msg.id, action, admin.id
            )

    results = await asyncio.gather(
        resolve_as("confirmed_sent"),
        resolve_as("confirmed_not_sent_requeued"),
        return_exceptions=True,
    )
    successes = [r for r in results if not isinstance(r, Exception)]
    failures = [r for r in results if isinstance(r, Exception)]
    assert len(successes) == 1, "exactly one resolution must win the race"
    assert len(failures) == 1
    assert isinstance(failures[0], ValueError)


@pytest.mark.asyncio
async def test_resolve_manual_review_rereads_the_row_under_its_own_lock(db_session, test_clinic):
    """A session that already has the message cached in its identity map
    from an earlier, unrelated read must not act on that stale instance
    once a wholly independent session has genuinely resolved the row.

    `.with_for_update()` alone correctly blocks until the other
    transaction commits, then re-reads the current row from Postgres —
    but without `.execution_options(populate_existing=True)`, SQLAlchemy
    discards that freshly-read row and hands back the session's existing
    (stale) Python object instead. The `status != "needs_manual_review"`
    guard would then see the stale cached status and wrongly let a second
    resolution through on an already-resolved row.
    """
    from app.database import async_session_maker

    admin = await _make_admin_user(db_session)
    msg = await _needs_review_message(db_session, test_clinic.id)

    # An earlier, unrelated read puts the row into db_session's identity
    # map while it's still pending.
    cached = (
        await db_session.execute(
            select(CommunicationMessage).where(CommunicationMessage.id == msg.id)
        )
    ).scalar_one()
    assert cached.status == "needs_manual_review"

    # A second admin resolves the same row for real, through a wholly
    # independent session/connection.
    async with async_session_maker() as other_db:
        await NotificationService.resolve_manual_review(
            other_db, test_clinic.id, msg.id, "confirmed_sent", admin.id
        )

    # db_session's identity map still holds the pre-resolution instance.
    # Resolving again on THIS session must see the row's current,
    # already-resolved state under its own lock, not the stale cache.
    with pytest.raises(ValueError):
        await NotificationService.resolve_manual_review(
            db_session, test_clinic.id, msg.id, "confirmed_not_sent_requeued", admin.id
        )


@pytest.mark.asyncio
async def test_clinic_scoped_send_templated_correctly_skips_when_disabled(db_session, test_clinic):
    """Closure pass: distinguishes the auth/security-email exemption
    (test_password_reset_path_is_unaffected_by_clinic_email_settings,
    above) from the *correct*, opposite behavior every other clinic-
    scoped caller gets — verifactu's cert-expiry alerts call
    send_templated() with db=/clinic_id= exactly like this, and must be
    skipped when the clinic disabled email, not exempted."""
    await _smtp_settings(db_session, test_clinic.id, provider="disabled")
    result = await email_service.send_templated(
        to_email="admin@example.com",
        template_key="verifactu_cert_expiry",
        context={"clinic_name": "Test", "days_left": 5, "is_expired": False},
        subject="Tu certificado Verifactu caduca pronto",
        db=db_session,
        clinic_id=test_clinic.id,
    )
    assert result.status == EmailStatus.SKIPPED


@pytest.mark.asyncio
async def test_delivery_status_delivered_does_not_regress_from_read(db_session, test_patient):
    """Pre-existing guard, re-asserted directly: a late/duplicate
    'delivered' webhook arriving after 'read' was already applied must
    never move the message backward."""
    msg = CommunicationMessage(
        clinic_id=test_patient.clinic_id,
        channel="whatsapp",
        to_address=test_patient.phone,
        patient_id=test_patient.id,
        template_key="appointment_reminder",
        status="read",
        provider="whatsapp_kapso",
        provider_message_id="wamid.read.1",
        read_at=datetime.now(UTC),
    )
    db_session.add(msg)
    await db_session.commit()

    updated = await NotificationGateway.record_delivery_status(
        db_session, test_patient.clinic_id, "wamid.read.1", "delivered"
    )
    assert updated.status == "read"


@pytest.mark.asyncio
async def test_delivery_status_stale_failed_does_not_regress_from_delivered(
    db_session, test_patient
):
    """Real defect found during the Phase 2 WhatsApp readiness audit: a
    stale/delayed/out-of-order 'failed' webhook arriving after this
    message already reached 'delivered' silently regressed its status
    backward — with no protection at all, unlike the 'delivered' branch's
    own existing guard against regressing from 'read'. Fixed by extending
    the same non-regression principle to 'failed'."""
    msg = CommunicationMessage(
        clinic_id=test_patient.clinic_id,
        channel="whatsapp",
        to_address=test_patient.phone,
        patient_id=test_patient.id,
        template_key="appointment_reminder",
        status="delivered",
        provider="whatsapp_kapso",
        provider_message_id="wamid.delivered.1",
        delivered_at=datetime.now(UTC),
    )
    db_session.add(msg)
    await db_session.commit()

    updated = await NotificationGateway.record_delivery_status(
        db_session, test_patient.clinic_id, "wamid.delivered.1", "failed"
    )
    assert updated.status == "delivered"


@pytest.mark.asyncio
async def test_delivery_status_stale_failed_does_not_regress_from_read(db_session, test_patient):
    msg = CommunicationMessage(
        clinic_id=test_patient.clinic_id,
        channel="whatsapp",
        to_address=test_patient.phone,
        patient_id=test_patient.id,
        template_key="appointment_reminder",
        status="read",
        provider="whatsapp_kapso",
        provider_message_id="wamid.read.2",
        read_at=datetime.now(UTC),
    )
    db_session.add(msg)
    await db_session.commit()

    updated = await NotificationGateway.record_delivery_status(
        db_session, test_patient.clinic_id, "wamid.read.2", "failed"
    )
    assert updated.status == "read"


@pytest.mark.asyncio
async def test_delivery_status_failed_still_applies_from_sent(db_session, test_patient):
    """The fix must not block the normal, common case: a genuinely failed
    delivery for a message that was only ever 'sent' still transitions.

    Corrected 2026-12-19 (GitHub #85, DF-84): this used to assert the
    stored status was "failed" — the exact literal dispatch_outbox's
    retry-eligible WHERE clause selects. A post-submission delivery
    failure is stored as the distinct, non-retryable "delivery_failed"
    instead; see test_delivery_failed_is_not_retried_by_the_outbox
    below for the regression this was actually filed against."""
    msg = CommunicationMessage(
        clinic_id=test_patient.clinic_id,
        channel="whatsapp",
        to_address=test_patient.phone,
        patient_id=test_patient.id,
        template_key="appointment_reminder",
        status="sent",
        provider="whatsapp_kapso",
        provider_message_id="wamid.sent.1",
    )
    db_session.add(msg)
    await db_session.commit()

    updated = await NotificationGateway.record_delivery_status(
        db_session, test_patient.clinic_id, "wamid.sent.1", "failed"
    )
    assert updated.status == "delivery_failed"


@pytest.mark.asyncio
async def test_delivery_failed_is_not_retried_by_the_outbox(db_session, test_patient):
    """GitHub #85 (DF-84): the actual regression — a delivery-failure
    callback on an already-provider-accepted message used to be stored
    as status="failed", the exact value dispatch_outbox's own
    retry-eligible WHERE clause selects. The provider already has this
    message; retrying it would resend a genuine duplicate to the
    patient."""
    msg = CommunicationMessage(
        clinic_id=test_patient.clinic_id,
        channel="whatsapp",
        to_address=test_patient.phone,
        patient_id=test_patient.id,
        template_key="appointment_reminder",
        status="sent",
        provider="whatsapp_kapso",
        provider_message_id="wamid.sent.2",
        attempts=1,
    )
    db_session.add(msg)
    await db_session.commit()

    await NotificationGateway.record_delivery_status(
        db_session, test_patient.clinic_id, "wamid.sent.2", "failed"
    )
    await db_session.refresh(msg)
    assert msg.status == "delivery_failed"

    attempted = await NotificationGateway.dispatch_outbox(db_session)
    assert attempted == 0
    await db_session.refresh(msg)
    assert msg.status == "delivery_failed"
    assert msg.attempts == 1  # untouched — never picked up for a retry


@pytest.mark.asyncio
async def test_duplicate_delivery_failed_webhook_is_idempotent(db_session, test_patient):
    """A second 'failed' webhook for the same message (provider retry,
    or two differently-keyed events describing the same outcome) must
    be a pure no-op — no re-stamped error_message, no re-publish."""
    msg = CommunicationMessage(
        clinic_id=test_patient.clinic_id,
        channel="whatsapp",
        to_address=test_patient.phone,
        patient_id=test_patient.id,
        template_key="appointment_reminder",
        status="sent",
        provider="whatsapp_kapso",
        provider_message_id="wamid.sent.3",
    )
    db_session.add(msg)
    await db_session.commit()

    first = await NotificationGateway.record_delivery_status(
        db_session, test_patient.clinic_id, "wamid.sent.3", "failed"
    )
    assert first.status == "delivery_failed"
    first_error = first.error_message

    second = await NotificationGateway.record_delivery_status(
        db_session, test_patient.clinic_id, "wamid.sent.3", "failed"
    )
    assert second.status == "delivery_failed"
    assert second.error_message == first_error


@pytest.mark.asyncio
async def test_bounced_status_is_accepted_and_terminal(db_session, test_patient):
    """SUB-A task 4: 'bounced' is a new, valid terminal status reachable
    from 'sent' (the normal case: an email bounces after Resend accepted
    it for delivery)."""
    msg = CommunicationMessage(
        clinic_id=test_patient.clinic_id,
        channel="email",
        to_address="patient@example.com",
        patient_id=test_patient.id,
        template_key="appointment_reminder",
        status="sent",
        provider="resend",
        provider_message_id="re_bounced_1",
    )
    db_session.add(msg)
    await db_session.commit()

    updated = await NotificationGateway.record_delivery_status(
        db_session, test_patient.clinic_id, "re_bounced_1", "bounced"
    )
    assert updated.status == "bounced"
    assert updated.error_message is not None


@pytest.mark.asyncio
async def test_delivered_after_bounced_does_not_regress(db_session, test_patient):
    """'bounced' is terminal: a late 'delivered' webhook arriving after it
    must never un-bounce the message."""
    msg = CommunicationMessage(
        clinic_id=test_patient.clinic_id,
        channel="email",
        to_address="patient@example.com",
        patient_id=test_patient.id,
        template_key="appointment_reminder",
        status="bounced",
        provider="resend",
        provider_message_id="re_bounced_2",
        error_message="Bounced: see email_suppressions",
    )
    db_session.add(msg)
    await db_session.commit()

    updated = await NotificationGateway.record_delivery_status(
        db_session, test_patient.clinic_id, "re_bounced_2", "delivered"
    )
    assert updated.status == "bounced"


@pytest.mark.asyncio
async def test_complained_after_delivered_is_accepted(db_session, test_patient):
    """A spam complaint arriving after a message was already marked
    delivered is a legitimate, later terminal state — unlike a stale
    'failed'/'delivered' webhook, this one must actually apply."""
    msg = CommunicationMessage(
        clinic_id=test_patient.clinic_id,
        channel="email",
        to_address="patient@example.com",
        patient_id=test_patient.id,
        template_key="appointment_reminder",
        status="delivered",
        provider="resend",
        provider_message_id="re_complained_1",
        delivered_at=datetime.now(UTC),
    )
    db_session.add(msg)
    await db_session.commit()

    updated = await NotificationGateway.record_delivery_status(
        db_session, test_patient.clinic_id, "re_complained_1", "complained"
    )
    assert updated.status == "complained"
    assert updated.error_message is not None


@pytest.mark.asyncio
async def test_duplicate_same_status_webhook_does_not_republish_event(
    db_session, test_patient, monkeypatch
):
    """A second webhook reporting the identical status (e.g. two
    different Resend event_ids both describing the same delivery) must be
    a pure no-op: no second NOTIFICATION_DELIVERED publish."""
    msg = CommunicationMessage(
        clinic_id=test_patient.clinic_id,
        channel="email",
        to_address="patient@example.com",
        patient_id=test_patient.id,
        template_key="appointment_reminder",
        status="sent",
        provider="resend",
        provider_message_id="re_dup_1",
    )
    db_session.add(msg)
    await db_session.commit()

    publish_calls = []
    original_publish = NotificationGateway._publish

    async def spy_publish(msg_arg, event_type):
        publish_calls.append(event_type)
        await original_publish(msg_arg, event_type)

    monkeypatch.setattr(NotificationGateway, "_publish", spy_publish)

    await NotificationGateway.record_delivery_status(
        db_session, test_patient.clinic_id, "re_dup_1", "delivered"
    )
    await NotificationGateway.record_delivery_status(
        db_session, test_patient.clinic_id, "re_dup_1", "delivered"
    )

    assert len(publish_calls) == 1


@pytest.mark.asyncio
async def test_sent_delivered_read_sequence_publishes_exactly_one_delivered_event(
    db_session, test_patient, monkeypatch
):
    """GitHub #121 (DF-118): the normal sent -> delivered -> read
    sequence used to publish NOTIFICATION_DELIVERED twice (once on each
    transition into "delivered" or "read") — one delivery fact must
    produce exactly one event, and it must carry the real delivery
    timestamp, never the original send time."""
    msg = CommunicationMessage(
        clinic_id=test_patient.clinic_id,
        channel="email",
        to_address="patient@example.com",
        patient_id=test_patient.id,
        template_key="appointment_reminder",
        status="sent",
        provider="resend",
        provider_message_id="re_seq_1",
        sent_at=datetime.now(UTC) - timedelta(minutes=10),
    )
    db_session.add(msg)
    await db_session.commit()

    published: list[tuple[str, dict]] = []
    from app.core.events import EventType, event_bus

    original_bus_publish = event_bus.publish

    async def spy_bus_publish(event_type, payload, **kwargs):
        published.append((event_type, payload))
        return await original_bus_publish(event_type, payload, **kwargs)

    monkeypatch.setattr(event_bus, "publish", spy_bus_publish)

    await NotificationGateway.record_delivery_status(
        db_session, test_patient.clinic_id, "re_seq_1", "delivered"
    )
    await NotificationGateway.record_delivery_status(
        db_session, test_patient.clinic_id, "re_seq_1", "read"
    )

    delivered_events = [p for t, p in published if t == EventType.NOTIFICATION_DELIVERED]
    assert len(delivered_events) == 1

    refreshed = await db_session.get(CommunicationMessage, msg.id)
    # The single published event must carry the delivery timestamp set
    # by the first (delivered) transition, not the original send time —
    # even though the message has since progressed to "read".
    assert delivered_events[0]["occurred_at"] == refreshed.delivered_at.isoformat()
    assert delivered_events[0]["occurred_at"] != refreshed.sent_at.isoformat()


@pytest.mark.asyncio
async def test_read_received_first_still_publishes_exactly_one_delivered_event(
    db_session, test_patient, monkeypatch
):
    """A read receipt arriving with no prior "delivered" webhook at all
    (sent -> read directly — a real allowed transition, e.g. a delayed
    or lost delivered callback) must still produce exactly one delivery
    fact, timestamped with the real read moment."""
    msg = CommunicationMessage(
        clinic_id=test_patient.clinic_id,
        channel="email",
        to_address="patient@example.com",
        patient_id=test_patient.id,
        template_key="appointment_reminder",
        status="sent",
        provider="resend",
        provider_message_id="re_seq_2",
        sent_at=datetime.now(UTC) - timedelta(minutes=10),
    )
    db_session.add(msg)
    await db_session.commit()

    published: list[tuple[str, dict]] = []
    from app.core.events import EventType, event_bus

    original_bus_publish = event_bus.publish

    async def spy_bus_publish(event_type, payload, **kwargs):
        published.append((event_type, payload))
        return await original_bus_publish(event_type, payload, **kwargs)

    monkeypatch.setattr(event_bus, "publish", spy_bus_publish)

    await NotificationGateway.record_delivery_status(
        db_session, test_patient.clinic_id, "re_seq_2", "read"
    )

    delivered_events = [p for t, p in published if t == EventType.NOTIFICATION_DELIVERED]
    assert len(delivered_events) == 1

    refreshed = await db_session.get(CommunicationMessage, msg.id)
    assert refreshed.status == "read"
    assert delivered_events[0]["occurred_at"] == refreshed.read_at.isoformat()


@pytest.mark.asyncio
async def test_duplicate_same_status_webhook_does_not_shift_delivered_at(db_session, test_patient):
    """Latent defect this task's rewrite fixes: a duplicate 'delivered'
    webhook must not re-stamp delivered_at with a fresh timestamp."""
    msg = CommunicationMessage(
        clinic_id=test_patient.clinic_id,
        channel="email",
        to_address="patient@example.com",
        patient_id=test_patient.id,
        template_key="appointment_reminder",
        status="sent",
        provider="resend",
        provider_message_id="re_dup_2",
    )
    db_session.add(msg)
    await db_session.commit()

    first = await NotificationGateway.record_delivery_status(
        db_session, test_patient.clinic_id, "re_dup_2", "delivered"
    )
    first_delivered_at = first.delivered_at
    assert first_delivered_at is not None

    second = await NotificationGateway.record_delivery_status(
        db_session, test_patient.clinic_id, "re_dup_2", "delivered"
    )
    assert second.delivered_at == first_delivered_at


# --------------------------------------------------------------------------- #
# resolve_patient_by_phone / record_inbound_reply ambiguity safety
# (GitHub #119, DF-116: a shared family/household number must never be
# resolved to an arbitrary guess).
# --------------------------------------------------------------------------- #
async def _patient(db_session, clinic_id, *, phone, first_name="Fam", last_name="Ily"):
    from app.modules.patients.models import Patient

    patient = Patient(
        id=uuid4(),
        clinic_id=clinic_id,
        first_name=first_name,
        last_name=last_name,
        phone=phone,
    )
    db_session.add(patient)
    await db_session.commit()
    return patient


@pytest.mark.asyncio
async def test_resolve_patient_by_phone_unique_exact_match(db_session, test_patient):
    candidates = await NotificationGateway.resolve_patient_by_phone(
        db_session, test_patient.clinic_id, test_patient.phone
    )
    assert [p.id for p in candidates] == [test_patient.id]


@pytest.mark.asyncio
async def test_resolve_patient_by_phone_no_match_returns_empty_list(db_session, test_clinic):
    candidates = await NotificationGateway.resolve_patient_by_phone(
        db_session, test_clinic.id, "+34600000000"
    )
    assert candidates == []


@pytest.mark.asyncio
async def test_resolve_patient_by_phone_shared_exact_number_is_ambiguous_not_a_crash(
    db_session, test_clinic
):
    """Two family members sharing one household line, same stored string.
    The old `.scalar_one_or_none()` raised `MultipleResultsFound` here —
    this must instead return every candidate, cleanly."""
    shared = "+34600111222"
    parent = await _patient(db_session, test_clinic.id, phone=shared, first_name="Maria")
    child = await _patient(db_session, test_clinic.id, phone=shared, first_name="Jose")

    candidates = await NotificationGateway.resolve_patient_by_phone(
        db_session, test_clinic.id, shared
    )
    assert {p.id for p in candidates} == {parent.id, child.id}


@pytest.mark.asyncio
async def test_resolve_patient_by_phone_suffix_collision_is_ambiguous_not_arbitrary(
    db_session, test_clinic
):
    """Two differently-formatted numbers that collide only on their last
    9 digits. The old `.first()` (no ORDER BY) picked one arbitrarily —
    this must surface both as candidates instead."""
    a = await _patient(db_session, test_clinic.id, phone="+34600111222", first_name="A")
    b = await _patient(db_session, test_clinic.id, phone="0034600111222", first_name="B")

    candidates = await NotificationGateway.resolve_patient_by_phone(
        db_session, test_clinic.id, "600111222"
    )
    assert {p.id for p in candidates} == {a.id, b.id}


@pytest.mark.asyncio
async def test_resolve_patient_by_phone_exact_tier_wins_over_suffix_tier(db_session, test_clinic):
    """An exact match (even if it were ambiguous) is strictly more precise
    evidence than a suffix collision — the suffix tier must never also be
    consulted once the exact tier found something."""
    exact = await _patient(db_session, test_clinic.id, phone="+34600111222", first_name="Exact")
    # A different full number that merely collides on the last 9 digits —
    # must NOT appear once an exact match already exists.
    await _patient(db_session, test_clinic.id, phone="0034600111222", first_name="SuffixOnly")

    candidates = await NotificationGateway.resolve_patient_by_phone(
        db_session, test_clinic.id, "+34600111222"
    )
    assert [p.id for p in candidates] == [exact.id]


@pytest.mark.asyncio
async def test_resolve_patient_by_phone_never_leaks_across_clinics(db_session, test_clinic):
    from app.core.auth.models import Clinic

    other_clinic = Clinic(
        id=uuid4(),
        name="Other Clinic DF116",
        tax_id="B88888881",
        address={"street": "Otra", "city": "Madrid"},
        settings={},
    )
    db_session.add(other_clinic)
    await db_session.commit()

    shared = "+34600333444"
    mine = await _patient(db_session, test_clinic.id, phone=shared, first_name="Mine")
    await _patient(db_session, other_clinic.id, phone=shared, first_name="TheirsNotMine")

    candidates = await NotificationGateway.resolve_patient_by_phone(
        db_session, test_clinic.id, shared
    )
    assert [p.id for p in candidates] == [mine.id]


@pytest.mark.asyncio
async def test_record_inbound_reply_stores_ambiguous_candidates_unassigned(db_session, test_clinic):
    a = await _patient(db_session, test_clinic.id, phone="+34600555666", first_name="A")
    b = await _patient(db_session, test_clinic.id, phone="+34600555666", first_name="B")

    msg = await NotificationGateway.record_inbound_reply(
        db_session,
        test_clinic.id,
        channel="whatsapp",
        from_address="+34600555666",
        body="hola, soy yo",
        patient_id=None,
        ambiguous_candidate_ids=[a.id, b.id],
        provider_message_id="wamid.df116.1",
    )
    assert msg.patient_id is None
    assert set(msg.ambiguous_candidate_ids) == {str(a.id), str(b.id)}


@pytest.mark.asyncio
async def test_record_inbound_reply_opt_out_on_ambiguous_sender_never_guesses_a_patient(
    db_session, test_clinic
):
    """GitHub #119 acceptance criterion: respect address-level opt-out
    without selecting a patient arbitrarily. A STOP from an ambiguous
    number must be recorded (`is_opt_out_keyword`) but must NOT flip
    `do_not_contact` on either candidate — that only happens once a
    human (or `assign_unassigned_message`) identifies the real sender."""
    a = await _patient(db_session, test_clinic.id, phone="+34600777888", first_name="A")
    b = await _patient(db_session, test_clinic.id, phone="+34600777888", first_name="B")

    msg = await NotificationGateway.record_inbound_reply(
        db_session,
        test_clinic.id,
        channel="whatsapp",
        from_address="+34600777888",
        body="STOP",
        patient_id=None,
        ambiguous_candidate_ids=[a.id, b.id],
        provider_message_id="wamid.df116.2",
    )
    assert msg.is_opt_out_keyword is True
    assert msg.patient_id is None

    await db_session.refresh(a)
    await db_session.refresh(b)
    assert a.do_not_contact is False
    assert b.do_not_contact is False


@pytest.mark.asyncio
async def test_record_inbound_reply_opt_out_on_unambiguous_sender_still_works(
    db_session, test_patient
):
    """Unchanged behavior for the ordinary, unambiguous case."""
    msg = await NotificationGateway.record_inbound_reply(
        db_session,
        test_patient.clinic_id,
        channel="whatsapp",
        from_address=test_patient.phone,
        body="STOP",
        patient_id=test_patient.id,
        provider_message_id="wamid.df116.3",
    )
    assert msg.is_opt_out_keyword is True
    await db_session.refresh(test_patient)
    assert test_patient.do_not_contact is True


# --------------------------------------------------------------------------- #
# Unassigned inbox service methods (GitHub #119, DF-116)
# --------------------------------------------------------------------------- #
@pytest.mark.asyncio
async def test_list_unassigned_messages_excludes_assigned_and_dismissed(db_session, test_clinic):
    a = await _patient(db_session, test_clinic.id, phone="+34601000001", first_name="A")

    unassigned = await NotificationGateway.record_inbound_reply(
        db_session,
        test_clinic.id,
        channel="whatsapp",
        from_address="+34601000001",
        body="hola",
        patient_id=None,
        ambiguous_candidate_ids=[a.id],
        provider_message_id="wamid.df116.list.1",
    )
    await NotificationGateway.record_inbound_reply(
        db_session,
        test_clinic.id,
        channel="whatsapp",
        from_address=a.phone,
        body="hola de nuevo",
        patient_id=a.id,
        provider_message_id="wamid.df116.list.2",
    )

    messages, total = await NotificationService.list_unassigned_messages(db_session, test_clinic.id)
    assert total == 1
    assert [m.id for m in messages] == [unassigned.id]

    admin = await _make_admin_user(db_session)
    await NotificationService.dismiss_unassigned_message(
        db_session, test_clinic.id, unassigned.id, admin.id
    )
    messages, total = await NotificationService.list_unassigned_messages(db_session, test_clinic.id)
    assert total == 0
    assert messages == []


@pytest.mark.asyncio
async def test_assign_unassigned_message_sets_patient_and_applies_opt_out(db_session, test_clinic):
    a = await _patient(db_session, test_clinic.id, phone="+34601000002", first_name="A")
    b = await _patient(db_session, test_clinic.id, phone="+34601000002", first_name="B")
    admin = await _make_admin_user(db_session)

    msg = await NotificationGateway.record_inbound_reply(
        db_session,
        test_clinic.id,
        channel="whatsapp",
        from_address="+34601000002",
        body="STOP",
        patient_id=None,
        ambiguous_candidate_ids=[a.id, b.id],
        provider_message_id="wamid.df116.assign.1",
    )

    resolved = await NotificationService.assign_unassigned_message(
        db_session, test_clinic.id, msg.id, a.id, admin.id
    )
    assert resolved.patient_id == a.id
    assert resolved.assigned_by_user_id == admin.id
    assert resolved.assigned_at is not None

    await db_session.refresh(a)
    await db_session.refresh(b)
    assert a.do_not_contact is True, "the real sender's opt-out is applied on assignment"
    assert b.do_not_contact is False, "never guessed onto the other candidate"

    prefs = await NotificationService.get_patient_preferences(db_session, test_clinic.id, a.id)
    assert prefs.last_inbound_at is not None


@pytest.mark.asyncio
async def test_assign_unassigned_message_rejects_already_assigned_row(db_session, test_patient):
    admin = await _make_admin_user(db_session)
    msg = await NotificationGateway.record_inbound_reply(
        db_session,
        test_patient.clinic_id,
        channel="whatsapp",
        from_address=test_patient.phone,
        body="hola",
        patient_id=test_patient.id,
        provider_message_id="wamid.df116.assign.2",
    )
    with pytest.raises(ValueError):
        await NotificationService.assign_unassigned_message(
            db_session, test_patient.clinic_id, msg.id, test_patient.id, admin.id
        )


@pytest.mark.asyncio
async def test_assign_unassigned_message_rejects_cross_clinic_patient(db_session, test_clinic):
    from app.core.auth.models import Clinic

    other_clinic = Clinic(
        id=uuid4(),
        name="Other Clinic DF116 Assign",
        tax_id="B88888882",
        address={"street": "Otra", "city": "Madrid"},
        settings={},
    )
    db_session.add(other_clinic)
    await db_session.commit()
    stranger = await _patient(db_session, other_clinic.id, phone="+34602000000", first_name="X")

    admin = await _make_admin_user(db_session)
    msg = await NotificationGateway.record_inbound_reply(
        db_session,
        test_clinic.id,
        channel="whatsapp",
        from_address="+34601999999",
        body="hola",
        patient_id=None,
        provider_message_id="wamid.df116.assign.3",
    )
    with pytest.raises(LookupError):
        await NotificationService.assign_unassigned_message(
            db_session, test_clinic.id, msg.id, stranger.id, admin.id
        )


# ============================================================================
# GitHub #52 (DF-51 · B25): cancel_scheduled
# ============================================================================


@pytest.mark.asyncio
async def test_cancel_scheduled_marks_a_queued_message_skipped(db_session, test_patient):
    msg = await NotificationGateway.enqueue(
        db_session,
        test_patient.clinic_id,
        "appointment_confirmation",
        context={},
        patient_id=test_patient.id,
        to_address=test_patient.email,
        scheduled_at=datetime(2030, 6, 15, 10, 0, tzinfo=UTC),
    )
    assert msg is not None
    await db_session.commit()

    cancelled = await NotificationGateway.cancel_scheduled(
        db_session, test_patient.clinic_id, msg.id
    )
    await db_session.commit()

    assert cancelled.status == "skipped"
    assert cancelled.error_message == "cancelled_before_send"
    assert cancelled.next_attempt_at is None


@pytest.mark.asyncio
async def test_cancel_scheduled_rejects_an_already_dispatched_message(db_session, test_patient):
    msg = await NotificationGateway.enqueue(
        db_session,
        test_patient.clinic_id,
        "appointment_confirmation",
        context={},
        patient_id=test_patient.id,
        to_address=test_patient.email,
    )
    assert msg is not None
    msg.status = "sent"
    await db_session.commit()

    with pytest.raises(ValueError):
        await NotificationGateway.cancel_scheduled(db_session, test_patient.clinic_id, msg.id)


@pytest.mark.asyncio
async def test_cancel_scheduled_rejects_an_already_cancelled_message(db_session, test_patient):
    msg = await NotificationGateway.enqueue(
        db_session,
        test_patient.clinic_id,
        "appointment_confirmation",
        context={},
        patient_id=test_patient.id,
        to_address=test_patient.email,
        scheduled_at=datetime(2030, 6, 15, 10, 0, tzinfo=UTC),
    )
    assert msg is not None
    await db_session.commit()
    await NotificationGateway.cancel_scheduled(db_session, test_patient.clinic_id, msg.id)
    await db_session.commit()

    with pytest.raises(ValueError):
        await NotificationGateway.cancel_scheduled(db_session, test_patient.clinic_id, msg.id)


@pytest.mark.asyncio
async def test_cancel_scheduled_raises_lookup_error_for_unknown_message(db_session, test_patient):
    with pytest.raises(LookupError):
        await NotificationGateway.cancel_scheduled(db_session, test_patient.clinic_id, uuid4())


@pytest.mark.asyncio
async def test_cancel_scheduled_enforces_tenant_isolation(db_session, test_patient):
    from app.core.auth.models import Clinic

    other_clinic = Clinic(
        id=uuid4(),
        name="Other Clinic DF51 Cancel",
        tax_id="B88888883",
        address={"street": "Otra", "city": "Madrid"},
        settings={},
    )
    db_session.add(other_clinic)
    await db_session.commit()

    msg = await NotificationGateway.enqueue(
        db_session,
        test_patient.clinic_id,
        "appointment_confirmation",
        context={},
        patient_id=test_patient.id,
        to_address=test_patient.email,
        scheduled_at=datetime(2030, 6, 15, 10, 0, tzinfo=UTC),
    )
    assert msg is not None
    await db_session.commit()

    # Same message id, wrong clinic -- must 404-equivalent, never leak
    # that the message exists under another tenant.
    with pytest.raises(LookupError):
        await NotificationGateway.cancel_scheduled(db_session, other_clinic.id, msg.id)


# ============================================================================
# GitHub #54 (DF-53 · B33): per-notification-type channel routing
# ============================================================================


async def _set_channel_order(db, clinic_id, notification_type: str, channel_order: list[str]):
    settings = await NotificationService.get_or_create_clinic_settings(db, clinic_id)
    current = dict(settings.settings) if settings.settings else {}
    current[notification_type] = {
        **current.get(notification_type, {}),
        "channel_order": channel_order,
    }
    settings.settings = current
    await db.commit()
    return settings


@pytest.mark.asyncio
async def test_clinic_channels_per_type_override_takes_priority(db_session, test_clinic):
    """A per-type override wins over the clinic-wide preferred_channel."""
    await _channel_settings(db_session, test_clinic.id, preferred="email", fallback=False)
    await _set_channel_order(db_session, test_clinic.id, "invoice_sent", ["whatsapp", "email"])

    order = await NotificationGateway._clinic_channels(db_session, test_clinic.id, "invoice_sent")
    assert order == ["whatsapp", "email"]


@pytest.mark.asyncio
async def test_clinic_channels_falls_back_to_clinic_wide_when_no_override_for_this_type(
    db_session, test_clinic
):
    """Overriding one type must not affect a different, unconfigured type."""
    await _channel_settings(db_session, test_clinic.id, preferred="email", fallback=False)
    await _set_channel_order(db_session, test_clinic.id, "invoice_sent", ["whatsapp"])

    order = await NotificationGateway._clinic_channels(
        db_session, test_clinic.id, "appointment_reminder"
    )
    assert order == ["email"]


@pytest.mark.asyncio
async def test_clinic_channels_no_override_at_all_uses_clinic_wide(db_session, test_clinic):
    await _channel_settings(db_session, test_clinic.id, preferred="email", fallback=False)
    order = await NotificationGateway._clinic_channels(db_session, test_clinic.id, "invoice_sent")
    assert order == ["email"]


@pytest.mark.asyncio
async def test_clinic_channels_per_type_override_filters_out_sms_defensively(
    db_session, test_clinic
):
    """SMS is deliberately excluded from this per-type override (it's a
    paid, rate-limited channel, not part of #54's scope) — filtered at
    read time too, not just at the settings-write endpoint, in case a
    row was ever written some other way."""
    await _channel_settings(db_session, test_clinic.id, preferred="email", fallback=False)
    await _set_channel_order(db_session, test_clinic.id, "invoice_sent", ["sms", "email"])

    order = await NotificationGateway._clinic_channels(db_session, test_clinic.id, "invoice_sent")
    assert order == ["email"]


@pytest.mark.asyncio
async def test_clinic_channels_override_with_no_valid_entries_falls_back(db_session, test_clinic):
    await _channel_settings(db_session, test_clinic.id, preferred="email", fallback=False)
    await _set_channel_order(db_session, test_clinic.id, "invoice_sent", ["sms"])

    order = await NotificationGateway._clinic_channels(db_session, test_clinic.id, "invoice_sent")
    assert order == ["email"]


@pytest.mark.asyncio
async def test_enqueue_honors_the_per_type_override_over_the_clinic_wide_default(
    db_session, test_patient, whatsapp_adapter
):
    """End-to-end proof: the clinic's own default is email, but a
    per-type override for invoice_sent sends it via WhatsApp instead."""
    await _channel_settings(db_session, test_patient.clinic_id, preferred="email", fallback=False)
    await _approved_hsm(db_session, test_patient.clinic_id, key="invoice_sent")
    await _set_channel_order(db_session, test_patient.clinic_id, "invoice_sent", ["whatsapp"])

    msg = await NotificationGateway.enqueue(
        db_session,
        test_patient.clinic_id,
        "invoice_sent",
        context={},
        patient_id=test_patient.id,
        force_send=True,
    )
    assert msg is not None
    assert msg.channel == "whatsapp"
    assert msg.to_address == test_patient.phone


@pytest.mark.asyncio
async def test_enqueue_without_an_override_still_uses_the_clinic_wide_default(
    db_session, test_patient, whatsapp_adapter
):
    """Same clinic as above, a *different* type with no override --
    confirms the clinic-wide default wasn't silently replaced globally."""
    await _channel_settings(db_session, test_patient.clinic_id, preferred="email", fallback=False)
    await _set_channel_order(db_session, test_patient.clinic_id, "invoice_sent", ["whatsapp"])

    msg = await NotificationGateway.enqueue(
        db_session,
        test_patient.clinic_id,
        "appointment_confirmation",
        context={},
        patient_id=test_patient.id,
        force_send=True,
    )
    assert msg is not None
    assert msg.channel == "email"


@pytest.mark.asyncio
async def test_enqueue_with_explicit_channels_param_ignores_any_per_type_override(
    db_session, test_patient, whatsapp_adapter
):
    """Explicit manual channel selection must never be silently overridden
    by a per-type auto-routing preference -- enqueue's own `channels or
    _clinic_channels(...)` short-circuit already guarantees this; this
    test pins it down as a behavioral contract, not an implementation
    detail someone could accidentally invert later."""
    await _channel_settings(
        db_session, test_patient.clinic_id, preferred="whatsapp", fallback=False
    )
    await _approved_hsm(db_session, test_patient.clinic_id, key="invoice_sent")
    await _set_channel_order(db_session, test_patient.clinic_id, "invoice_sent", ["whatsapp"])

    msg = await NotificationGateway.enqueue(
        db_session,
        test_patient.clinic_id,
        "invoice_sent",
        context={},
        patient_id=test_patient.id,
        force_send=True,
        channels=["email"],  # explicit manual selection
    )
    assert msg is not None
    assert msg.channel == "email"


@pytest.mark.asyncio
async def test_cancel_scheduled_sees_a_concurrent_dispatch_not_a_stale_cached_row(
    db_session, test_clinic
):
    """GitHub #52/#122-class regression test, using two genuinely independent
    sessions (not a single-session simulation): `cancel_scheduled`'s
    ``populate_existing=True`` must make its lock-acquiring SELECT return the
    row's *current* database state even when this exact session already has
    a stale copy of the same row cached in its identity map from an earlier
    read -- not the stale cached instance. Without the fix, a caller who reads
    a message earlier in the same request/session (exactly the scenario the
    fix's own docstring calls out) and then races a concurrent dispatch tick
    would have `cancel_scheduled` act on stale ``status='queued'`` data and
    incorrectly overwrite an already-*sent* message back to ``'skipped'`` --
    silently corrupting a message that had already gone out.

    Sequence, with real cross-session visibility (the row is committed, not
    just flushed, before the second session touches it -- otherwise the
    second session could never see it under normal READ COMMITTED
    isolation):
      1. Insert and commit a `queued` message.
      2. `db_session` reads it once -- this is what populates its identity
         map with a `queued`-status instance, the precondition for the bug.
      3. A second, independent session (`async_session_maker()`) updates the
         same row to `sent` and commits -- simulating `dispatch_outbox`
         completing the send concurrently.
      4. `db_session` calls `cancel_scheduled` on the same message id.

    Two assertions prove the fix is actually what's being exercised, not
    coincidence:
      - `cancel_scheduled` must raise referencing status `'sent'` (the FRESH
        value), proving its own query re-read the row rather than trusting
        the identity map.
      - A parallel, manually-built query against the *same* session that
        deliberately omits `populate_existing=True` is shown, in the same
        test, to return the STALE cached `queued` instance for the identical
        row -- the exact bug this fix prevents, reproduced side-by-side
        rather than asserted abstractly.
    """
    from app.database import async_session_maker
    from app.modules.notifications.models import CommunicationMessage

    msg = CommunicationMessage(
        id=uuid4(),
        clinic_id=test_clinic.id,
        channel="email",
        to_address="patient@example.com",
        template_key="appointment_reminder",
        status="queued",
    )
    db_session.add(msg)
    await db_session.commit()  # must be committed: the 2nd session needs to see it

    # Step 2: db_session reads it once now, populating its identity map.
    preload = await db_session.execute(
        select(CommunicationMessage).where(CommunicationMessage.id == msg.id)
    )
    cached = preload.scalar_one()
    assert cached.status == "queued"
    assert cached is msg or cached.id == msg.id  # same identity-mapped row

    # Step 3: a genuinely independent session dispatches it concurrently.
    async with async_session_maker() as other_session:
        other_row = (
            await other_session.execute(
                select(CommunicationMessage).where(CommunicationMessage.id == msg.id)
            )
        ).scalar_one()
        other_row.status = "sent"
        await other_session.commit()

    # Counterfactual, same session, same row, no populate_existing: this is
    # exactly what `cancel_scheduled`'s query would return WITHOUT its fix --
    # the stale, pre-dispatch identity-mapped instance, not the real
    # post-dispatch database state.
    stale = (
        await db_session.execute(
            select(CommunicationMessage).where(CommunicationMessage.id == msg.id)
        )
    ).scalar_one()
    assert stale.status == "queued", (
        "sanity check: without populate_existing, the identity map masks the "
        "concurrent update -- this is the bug cancel_scheduled's fix prevents"
    )

    # Step 4: the real fixed code path must see the FRESH state instead.
    with pytest.raises(ValueError, match="status 'sent'"):
        await NotificationGateway.cancel_scheduled(db_session, test_clinic.id, msg.id)
