"""Durable outbound idempotency and retry classification wired into the
outbox worker (SUB-A task 7).

Exercises the real chain: NotificationGateway.dispatch_outbox ->
EmailAdapter.send -> EmailService.send_templated/send ->
ResendProvider.send, with the Resend HTTP call itself mocked (respx).
``email_service``'s provider is injected directly (monkeypatch, reverted
automatically) rather than reconfigured through settings, to avoid any
risk of leaking real-provider state into other tests via the shared
singleton.
"""

import httpx
import pytest

from app.core.email.providers.resend import RESEND_API_URL, ResendProvider
from app.core.email.service import email_service
from app.modules.notifications.gateway import NotificationGateway
from app.modules.notifications.models import CommunicationMessage


@pytest.fixture
def resend_provider_active(monkeypatch):
    """Injects a real ResendProvider as the active provider. Lets the
    normal ``_initialize()`` run first (so the Jinja template
    environment is set up exactly as it would be otherwise) and then
    overrides only ``_provider`` — reverted automatically by
    monkeypatch, so no risk of leaking into other tests via the shared
    ``email_service`` singleton."""
    email_service._initialize()
    provider = ResendProvider(
        sending_api_key="re_test_key",
        webhook_secret="whsec_test",
        sending_domain="mail.dentisflow.test",
        default_from_email="noreply@dentisflow.test",
        default_from_name="Dentisflow",
        environment="production",
    )
    monkeypatch.setattr(email_service, "_provider", provider)
    return provider


async def _queued_email(
    db, test_patient, *, template_key="appointment_reminder"
) -> CommunicationMessage:
    msg = CommunicationMessage(
        clinic_id=test_patient.clinic_id,
        channel="email",
        to_address="patient@example.com",
        patient_id=test_patient.id,
        template_key=template_key,
        status="queued",
    )
    db.add(msg)
    await db.commit()
    return msg


@pytest.mark.asyncio
async def test_retry_of_same_outbox_row_reuses_same_idempotency_key(
    db_session, test_patient, resend_provider_active, respx_mock
):
    msg = await _queued_email(db_session, test_patient)
    seen_keys = []

    def _capture(request: httpx.Request) -> httpx.Response:
        seen_keys.append(request.headers.get("idempotency-key"))
        return httpx.Response(200, json={"id": "re_ok"})

    respx_mock.post(RESEND_API_URL).mock(side_effect=_capture)

    await NotificationGateway.dispatch_outbox(db_session)
    await db_session.refresh(msg)
    assert msg.status == "sent"

    # Force a second attempt of the SAME row by resetting it back to queued
    # (simulating a retry cycle) and dispatching again.
    msg.status = "queued"
    msg.next_attempt_at = None
    await db_session.commit()
    await NotificationGateway.dispatch_outbox(db_session)

    assert len(seen_keys) == 2
    assert seen_keys[0] == seen_keys[1]
    assert seen_keys[0] == str(msg.id)


@pytest.mark.asyncio
async def test_permanent_failure_does_not_consume_further_retry_attempts(
    db_session, test_patient, resend_provider_active, respx_mock
):
    msg = await _queued_email(db_session, test_patient)
    respx_mock.post(RESEND_API_URL).mock(
        return_value=httpx.Response(401, json={"message": "invalid key"})
    )

    await NotificationGateway.dispatch_outbox(db_session)
    await db_session.refresh(msg)

    assert msg.status == "failed"
    assert msg.attempts == msg.max_attempts
    assert msg.next_attempt_at is None

    # Confirms it will never be re-selected by dispatch_outbox again.
    attempted = await NotificationGateway.dispatch_outbox(db_session)
    assert attempted == 0


@pytest.mark.asyncio
async def test_rate_limited_failure_waits_at_least_retry_after(
    db_session, test_patient, resend_provider_active, respx_mock
):
    from datetime import UTC, datetime

    msg = await _queued_email(db_session, test_patient)
    respx_mock.post(RESEND_API_URL).mock(
        return_value=httpx.Response(
            429, headers={"retry-after": "120"}, json={"message": "rate limited"}
        )
    )

    before = datetime.now(UTC)
    await NotificationGateway.dispatch_outbox(db_session)
    await db_session.refresh(msg)

    assert msg.status == "failed"
    assert msg.next_attempt_at is not None
    delay = (msg.next_attempt_at - before).total_seconds()
    assert delay >= 115  # ~120s retry-after, not the generic 60s first-attempt backoff


@pytest.mark.asyncio
async def test_ambiguous_timeout_retry_is_idempotent_not_a_fresh_send(
    db_session, test_patient, resend_provider_active, respx_mock
):
    msg = await _queued_email(db_session, test_patient)
    seen_keys = []
    call_count = {"value": 0}

    def _flaky(request: httpx.Request) -> httpx.Response:
        call_count["value"] += 1
        seen_keys.append(request.headers.get("idempotency-key"))
        if call_count["value"] == 1:
            raise httpx.ConnectTimeout("timed out")
        return httpx.Response(200, json={"id": "re_ok_second_try"})

    respx_mock.post(RESEND_API_URL).mock(side_effect=_flaky)

    await NotificationGateway.dispatch_outbox(db_session)
    await db_session.refresh(msg)
    assert msg.status == "failed"
    assert (
        msg.next_attempt_at is not None
    )  # ambiguous still gets a normal retry, just an idempotent one

    msg.next_attempt_at = None  # force the retry to be due now
    await db_session.commit()
    await NotificationGateway.dispatch_outbox(db_session)
    await db_session.refresh(msg)

    assert msg.status == "sent"
    assert call_count["value"] == 2
    assert seen_keys[0] == seen_keys[1]  # the retry reused the identical idempotency key
