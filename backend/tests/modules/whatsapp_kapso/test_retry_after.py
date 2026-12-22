"""End-to-end regression for outbound Kapso 429 / Retry-After handling.

Covers the pre-cutover hardening request:
1. HTTP 429 from Kapso.
2. Valid Retry-After header.
3. Missing / malformed / unsupported (non-finite, overflow-scale) header
   values.
4. Interaction with the existing exponential backoff.
5. Two clinics rate-limited independently.
6. Retry persistence (not picked up again before the delay elapses) and
   eventual recovery (picked up and sent once it does).

The chain under test: ``client._parse_retry_after`` → ``KapsoAdapter.send``
(maps ``KapsoRateLimitedError`` → ``AdapterResult.retry_after_seconds``) →
``NotificationGateway._mark_failed`` (sets ``next_attempt_at``) →
``dispatch_outbox`` (only re-picks up a row once ``next_attempt_at`` has
passed).
"""

from __future__ import annotations

import math
from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock, patch
from uuid import uuid4

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth.models import Clinic, Organization
from app.core.email.encryption import encrypt_password
from app.modules.notifications.channels import Channel, SendStatus, channel_registry
from app.modules.notifications.gateway import NotificationGateway, _backoff_seconds
from app.modules.notifications.models import CommunicationMessage, NotificationPreference
from app.modules.notifications.service import NotificationService
from app.modules.whatsapp_kapso import client
from app.modules.whatsapp_kapso.adapter import KapsoAdapter
from app.modules.whatsapp_kapso.models import WhatsappKapsoSettings

# --------------------------------------------------------------------------- #
# 1. Pure unit coverage: client._parse_retry_after
# --------------------------------------------------------------------------- #


def test_parse_retry_after_valid_seconds():
    assert client._parse_retry_after("120") == 120.0


def test_parse_retry_after_valid_seconds_with_fraction():
    assert client._parse_retry_after("2.5") == 2.5


def test_parse_retry_after_missing():
    assert client._parse_retry_after(None) is None


def test_parse_retry_after_empty_string():
    assert client._parse_retry_after("") is None


def test_parse_retry_after_http_date_falls_back_to_none():
    """The HTTP-date form is deliberately not parsed (see the docstring) —
    unsupported, not an error; callers fall back to exponential backoff."""
    assert client._parse_retry_after("Wed, 21 Oct 2026 07:28:00 GMT") is None


def test_parse_retry_after_malformed_falls_back_to_none():
    assert client._parse_retry_after("soon please") is None


def test_parse_retry_after_negative_is_clamped_to_zero():
    assert client._parse_retry_after("-50") == 0.0


def test_parse_retry_after_infinity_is_rejected():
    """Confirmed defect (pre-fix): 'inf' parses as a Python float with no
    ValueError, so it reached `timedelta(seconds=...)` at the gateway and
    raised OverflowError. Must be treated the same as a malformed value."""
    assert client._parse_retry_after("inf") is None
    assert client._parse_retry_after("Infinity") is None
    assert client._parse_retry_after("-inf") is None


def test_parse_retry_after_overflow_string_is_rejected():
    """'1e400' has no ValueError either — float() silently overflows it to
    inf. Same defect class as plain 'inf', same fix."""
    assert client._parse_retry_after("1e400") is None


def test_parse_retry_after_huge_but_finite_value_is_capped():
    """Finite but far beyond anything timedelta can hold without
    overflowing — capped, not rejected outright, so a legitimately large
    (if unusual) provider delay still produces a usable value."""
    result = client._parse_retry_after("1e100")
    assert result is not None
    assert math.isfinite(result)
    assert result == client._MAX_RETRY_AFTER_SECONDS
    # And the cap is actually usable by a timedelta — this is the
    # regression this whole chain protects against.
    timedelta(seconds=result)


def test_parse_retry_after_ordinary_large_value_passes_through_uncapped():
    """A legitimate multi-hour delay well under the cap is used verbatim."""
    assert client._parse_retry_after("3600") == 3600.0


# --------------------------------------------------------------------------- #
# 2. Adapter level: a 429 maps to AdapterResult.retry_after_seconds
# --------------------------------------------------------------------------- #


async def _kapso_settings(db: AsyncSession, clinic_id) -> WhatsappKapsoSettings:
    settings = WhatsappKapsoSettings(
        clinic_id=clinic_id,
        api_key_encrypted=encrypt_password("k"),
        phone_number_id="PNID1",
        webhook_secret_encrypted=encrypt_password("s"),
        is_active=True,
    )
    db.add(settings)
    await db.commit()
    return settings


@pytest.mark.asyncio
async def test_adapter_maps_429_with_valid_retry_after(
    db_session: AsyncSession, test_patient, test_clinic
):
    # test_clinic (conftest.py) has no Organization at all — give it one
    # so this send actually exercises the send path, not the adapter's
    # organization-integrity fail-closed check (Stage 3).
    org = Organization(id=uuid4(), name="Retry Test Org")
    db_session.add(org)
    await db_session.flush()
    test_clinic.organization_id = org.id
    await db_session.commit()

    await _kapso_settings(db_session, test_patient.clinic_id)
    adapter = KapsoAdapter()
    from app.modules.notifications.channels import OutboundMessage

    msg = OutboundMessage(
        channel=Channel.WHATSAPP,
        to_address=test_patient.phone,
        clinic_id=test_patient.clinic_id,
        template_key="appointment_reminder",
        message_kind="session",
        body_text="hi",
    )
    with patch.object(
        client, "_post", AsyncMock(side_effect=client.KapsoRateLimitedError("429", 45.0))
    ):
        result = await adapter.send(db_session, msg)
    assert result.status == SendStatus.FAILED
    assert result.retry_after_seconds == 45.0


@pytest.mark.asyncio
async def test_adapter_maps_429_without_retry_after_header(db_session: AsyncSession, test_patient):
    await _kapso_settings(db_session, test_patient.clinic_id)
    adapter = KapsoAdapter()
    from app.modules.notifications.channels import OutboundMessage

    msg = OutboundMessage(
        channel=Channel.WHATSAPP,
        to_address=test_patient.phone,
        clinic_id=test_patient.clinic_id,
        template_key="appointment_reminder",
        message_kind="session",
        body_text="hi",
    )
    with patch.object(
        client, "_post", AsyncMock(side_effect=client.KapsoRateLimitedError("429", None))
    ):
        result = await adapter.send(db_session, msg)
    assert result.status == SendStatus.FAILED
    assert result.retry_after_seconds is None


# --------------------------------------------------------------------------- #
# 3. End-to-end through the gateway: persistence, backoff interaction,
#    eventual recovery, and two-clinic independence.
# --------------------------------------------------------------------------- #


class _ScriptedWhatsApp:
    """A fake adapter whose `send` plays back a fixed script of results,
    one per call — lets a test drive "rate-limited, then eventually sent"
    without a real Kapso connection."""

    channel = Channel.WHATSAPP
    adapter_name = "scripted_whatsapp_test"

    def __init__(self, results):
        self._results = list(results)
        self.calls = 0

    async def supports(self, db, clinic_id):  # noqa: ARG002
        return True

    async def send(self, db, msg):  # noqa: ARG002
        result = self._results[min(self.calls, len(self._results) - 1)]
        self.calls += 1
        return result


def _failed(retry_after=None, error="rate limited"):
    from app.modules.notifications.channels import AdapterResult

    return AdapterResult(
        status=SendStatus.FAILED,
        provider="scripted_whatsapp_test",
        error_message=error,
        retry_after_seconds=retry_after,
    )


def _sent():
    from app.modules.notifications.channels import AdapterResult

    return AdapterResult(status=SendStatus.SENT, provider="scripted_whatsapp_test")


@pytest.fixture
def scripted_adapter():
    holder = {}

    def _register(results):
        adapter = _ScriptedWhatsApp(results)
        holder["adapter"] = adapter
        channel_registry.register(adapter)
        return adapter

    yield _register
    if "adapter" in holder:
        channel_registry.unregister(holder["adapter"].adapter_name)


async def _queue_whatsapp_message(
    db: AsyncSession, clinic_id, *, patient_id=None, to_address="+34600000000", max_attempts=5
) -> CommunicationMessage:
    """A row built directly rather than through `enqueue()` — deliberately
    bypasses `_resolve_channel`'s session-window/template-approval gating
    AT ENQUEUE TIME (a separate concern from this file's subject: once a
    message IS queued, does dispatch/retry/backoff behave correctly).
    Matches the shape `enqueue()` itself would produce for a queued
    whatsapp session message.

    GitHub #86/#114/#117/#123/#124/#126 (already shipped,
    `_revalidate_before_dispatch`): dispatch re-checks the same
    eligibility fresh, immediately before every send attempt —
    including retries — not just once at enqueue time. Two distinct
    re-checks in `_resolve_channel`'s whatsapp branch, both now
    satisfied here so retry/backoff can be exercised in isolation from
    either (never to bypass them — dispatch doesn't let either be
    bypassed anymore):
    - `patient_id` set: a `message_kind="session"` row is rejected
      unless the patient has an open 24h session window
      (`NotificationPreference.last_inbound_at` within the last 24h).
    - `patient_id` None (a staff/no-patient send): there is no session
      concept for a staff recipient, so `_resolve_channel` always takes
      the proactive path, which unconditionally requires an *approved*
      Meta template (HSM) for this clinic + template_key + locale — the
      locale `_locale_of()` falls back to when a message carries no
      explicit one ("es").
    """
    if patient_id is not None:
        db.add(
            NotificationPreference(
                clinic_id=clinic_id,
                patient_id=patient_id,
                last_inbound_at=datetime.now(UTC),
            )
        )
    else:
        await NotificationService.upsert_provider_template(
            db,
            clinic_id,
            template_key="appointment_confirmation",
            locale="es",
            provider_template_name="appointment_confirmation",
            provider_template_status="approved",
            channel="whatsapp",
        )
    msg = CommunicationMessage(
        clinic_id=clinic_id,
        channel="whatsapp",
        to_address=to_address,
        patient_id=patient_id,
        template_key="appointment_confirmation",
        message_kind="session",
        body_text="hi",
        status="queued",
        max_attempts=max_attempts,
    )
    db.add(msg)
    await db.commit()
    return msg


@pytest.mark.asyncio
async def test_retry_after_sets_next_attempt_and_is_not_picked_up_early(
    db_session: AsyncSession, test_patient, scripted_adapter
):
    scripted_adapter([_failed(retry_after=120.0)])
    msg = await _queue_whatsapp_message(
        db_session, test_patient.clinic_id, patient_id=test_patient.id
    )

    attempted = await NotificationGateway.dispatch_outbox(db_session)
    assert attempted == 1

    await db_session.refresh(msg)
    assert msg.status == "failed"
    assert msg.attempts == 1
    now = datetime.now(UTC)
    assert msg.next_attempt_at > now + timedelta(seconds=100)  # ~120s out, not exponential's 60s

    # A dispatch tick right now must not re-pick it up — the delay hasn't
    # elapsed (retry persistence).
    attempted_again = await NotificationGateway.dispatch_outbox(db_session)
    assert attempted_again == 0


@pytest.mark.asyncio
async def test_missing_retry_after_falls_back_to_exponential_backoff(
    db_session: AsyncSession, test_patient, scripted_adapter
):
    scripted_adapter([_failed(retry_after=None)])
    msg = await _queue_whatsapp_message(
        db_session, test_patient.clinic_id, patient_id=test_patient.id
    )

    await NotificationGateway.dispatch_outbox(db_session)
    await db_session.refresh(msg)

    expected = datetime.now(UTC) + timedelta(seconds=_backoff_seconds(1))
    # within a couple seconds of the first-attempt exponential delay (60s)
    assert abs((msg.next_attempt_at - expected).total_seconds()) < 5


@pytest.mark.asyncio
async def test_retry_eventually_recovers_once_delay_elapses(
    db_session: AsyncSession, test_patient, scripted_adapter
):
    """Persistence AND eventual recovery in one flow: rate-limited once,
    then succeeds on the next attempt once next_attempt_at is due."""
    scripted_adapter([_failed(retry_after=30.0), _sent()])
    msg = await _queue_whatsapp_message(
        db_session, test_patient.clinic_id, patient_id=test_patient.id
    )

    await NotificationGateway.dispatch_outbox(db_session)
    await db_session.refresh(msg)
    assert msg.status == "failed"

    # Simulate the delay having elapsed (never actually sleep in a test).
    msg.next_attempt_at = datetime.now(UTC) - timedelta(seconds=1)
    await db_session.commit()

    attempted = await NotificationGateway.dispatch_outbox(db_session)
    assert attempted == 1
    await db_session.refresh(msg)
    assert msg.status == "sent"
    assert msg.attempts == 2


@pytest.mark.asyncio
async def test_rate_limit_exhausts_max_attempts_without_crashing(
    db_session: AsyncSession, test_patient, scripted_adapter
):
    """A message permanently rate-limited (or the provider keeps saying
    429) still respects max_attempts — it ends in 'failed' for good, not
    an infinite retry loop or an unhandled exception."""
    adapter = scripted_adapter([_failed(retry_after=0.0)])
    msg = await _queue_whatsapp_message(
        db_session, test_patient.clinic_id, patient_id=test_patient.id, max_attempts=3
    )

    for _ in range(5):
        await NotificationGateway.dispatch_outbox(db_session)
        msg.next_attempt_at = datetime.now(UTC) - timedelta(seconds=1)
        await db_session.commit()

    await db_session.refresh(msg)
    assert msg.status == "failed"
    assert msg.attempts == 3  # never exceeded max_attempts
    assert adapter.calls == 3  # never sent again past the cap


@pytest.mark.asyncio
async def test_two_clinics_rate_limited_independently(
    db_session: AsyncSession, test_patient, scripted_adapter
):
    """Clinic A's 429 (long Retry-After) must never delay or block clinic
    B's message in the same dispatch tick."""
    other_clinic = Clinic(
        id=uuid4(),
        name="Second Test Clinic",
        tax_id="B12312312",
        address={"street": "Other St", "city": "Bilbao"},
        settings={"slot_duration_min": 15},
    )
    db_session.add(other_clinic)
    await db_session.commit()

    adapter = _ScriptedWhatsApp([])  # per-call script below, keyed by to_address

    async def _send(db, outbound):  # noqa: ARG001
        from app.modules.notifications.channels import AdapterResult

        if outbound.clinic_id == test_patient.clinic_id:
            return AdapterResult(
                status=SendStatus.FAILED,
                provider="scripted_whatsapp_test",
                error_message="rate limited",
                retry_after_seconds=3600.0,
            )
        return AdapterResult(status=SendStatus.SENT, provider="scripted_whatsapp_test")

    adapter.send = _send
    channel_registry.register(adapter)
    try:
        msg_a = await _queue_whatsapp_message(
            db_session, test_patient.clinic_id, patient_id=test_patient.id
        )
        msg_b = await _queue_whatsapp_message(
            db_session, other_clinic.id, to_address="+34600000099"
        )

        attempted = await NotificationGateway.dispatch_outbox(db_session)
        assert attempted == 2

        await db_session.refresh(msg_a)
        await db_session.refresh(msg_b)
        assert msg_a.status == "failed"
        assert msg_a.next_attempt_at > datetime.now(UTC) + timedelta(seconds=3000)
        assert msg_b.status == "sent"  # unaffected by clinic A's rate limit
    finally:
        channel_registry.unregister(adapter.adapter_name)


@pytest.mark.asyncio
async def test_malformed_retry_after_from_real_response_falls_back_to_backoff(
    db_session: AsyncSession, test_patient
):
    """Closes the loop end-to-end through the real client/adapter (not the
    scripted fake): a 429 with an unusable Retry-After value must still
    resolve to the exponential-backoff delay, never raise."""
    await _kapso_settings(db_session, test_patient.clinic_id)
    channel_registry.register(KapsoAdapter())
    try:
        msg = await _queue_whatsapp_message(
            db_session, test_patient.clinic_id, patient_id=test_patient.id
        )

        unusable_retry_after = client._parse_retry_after("inf")  # None, post-fix
        with patch.object(
            client,
            "_post",
            AsyncMock(side_effect=client.KapsoRateLimitedError("429 inf", unusable_retry_after)),
        ):
            attempted = await NotificationGateway.dispatch_outbox(db_session)
        assert attempted == 1

        await db_session.refresh(msg)
        assert msg.status == "failed"
        expected = datetime.now(UTC) + timedelta(seconds=_backoff_seconds(1))
        assert abs((msg.next_attempt_at - expected).total_seconds()) < 5
    finally:
        channel_registry.unregister(KapsoAdapter.adapter_name)
