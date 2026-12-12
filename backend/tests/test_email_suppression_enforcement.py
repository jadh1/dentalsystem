"""Suppression enforcement in the authoritative send path (SUB-A task 6).

The webhook (Task 3) only ever *recorded* a suppression; this task makes
EmailService.send() actually *check* it before resolving any provider —
recording a bounce without ever consulting it again would make the
whole suppression table decorative.
"""

import pytest

from app.core.email.providers.base import EmailMessage, EmailStatus
from app.core.email.service import email_service
from app.modules.notifications.models import ClinicSmtpSettings, EmailSuppression


async def _suppress(db, email_address: str, reason: str = "bounce"):
    db.add(
        EmailSuppression(
            clinic_id=None, provider="resend", email_address=email_address, reason=reason
        )
    )
    await db.commit()


@pytest.mark.asyncio
async def test_send_to_suppressed_address_is_skipped_no_provider_call(
    db_session, test_clinic, monkeypatch
):
    await _suppress(db_session, "bounced@example.com")

    async def _must_not_be_called(self, message):
        raise AssertionError("provider.send() must not be called for a suppressed recipient")

    monkeypatch.setattr(type(email_service.provider), "send", _must_not_be_called)

    message = EmailMessage(to_email="bounced@example.com", subject="Test", body_html="<p>hi</p>")
    result = await email_service.send(message, db=db_session, clinic_id=test_clinic.id)
    assert result.status == EmailStatus.SKIPPED
    assert "suppress" in (result.error_message or "").lower()


@pytest.mark.asyncio
async def test_send_to_suppressed_address_is_case_insensitive(db_session, test_clinic, monkeypatch):
    await _suppress(db_session, "bounced@example.com")

    async def _must_not_be_called(self, message):
        raise AssertionError("provider.send() must not be called")

    monkeypatch.setattr(type(email_service.provider), "send", _must_not_be_called)

    message = EmailMessage(to_email="Bounced@Example.com", subject="Test", body_html="<p>hi</p>")
    result = await email_service.send(message, db=db_session, clinic_id=test_clinic.id)
    assert result.status == EmailStatus.SKIPPED


@pytest.mark.asyncio
async def test_send_to_non_suppressed_address_proceeds_normally(db_session, test_clinic):
    # No suppression row for this address — the console provider (test
    # mode) actually sends (logs), proving the check doesn't false-positive.
    result = await email_service.send(
        EmailMessage(to_email="not-suppressed@example.com", subject="Test", body_html="<p>hi</p>"),
        db=db_session,
        clinic_id=test_clinic.id,
    )
    assert result.status == EmailStatus.SUCCESS


@pytest.mark.asyncio
async def test_suppression_check_applies_regardless_of_resolved_provider(
    db_session, test_clinic, monkeypatch
):
    """A clinic with its own SMTP override still gets the suppression
    skip — confirms the check isn't accidentally scoped only to the
    global/Resend path."""
    await _suppress(db_session, "bounced@example.com")
    db_session.add(
        ClinicSmtpSettings(
            clinic_id=test_clinic.id,
            provider="smtp",
            host="smtp.example.com",
            port=587,
            from_email="clinic@example.com",
            is_active=True,
        )
    )
    await db_session.commit()

    called = {"value": False}

    async def _must_not_be_called(self, message):
        called["value"] = True

    from app.core.email.providers.smtp import SMTPProvider

    monkeypatch.setattr(SMTPProvider, "send", _must_not_be_called)

    result = await email_service.send(
        EmailMessage(to_email="bounced@example.com", subject="Test", body_html="<p>hi</p>"),
        db=db_session,
        clinic_id=test_clinic.id,
    )
    assert result.status == EmailStatus.SKIPPED
    assert called["value"] is False


@pytest.mark.asyncio
async def test_send_without_db_session_skips_suppression_check(db_session, test_clinic):
    """No db session (e.g. the identity/security email path, which never
    threads one through) means there is nothing to check against — never
    blocks a mandatory send over an unavailable lookup."""
    await _suppress(db_session, "bounced@example.com")

    result = await email_service.send(
        EmailMessage(to_email="bounced@example.com", subject="Test", body_html="<p>hi</p>")
    )
    # No suppression check possible without db — proceeds through the
    # ordinary (console, in tests) provider path.
    assert result.status == EmailStatus.SUCCESS
