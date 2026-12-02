"""Tests for email header injection protection in EmailMessage."""

import pytest

from app.core.email.providers.base import EmailHeaderInjectionError, EmailMessage


def test_subject_with_crlf_is_rejected():
    """Subject containing CRLF should raise EmailHeaderInjectionError."""
    with pytest.raises(EmailHeaderInjectionError):
        EmailMessage(
            to_email="patient@example.com",
            subject="Reminder\r\nBcc: attacker@evil.com",
            body_html="<p>hi</p>",
        )


def test_to_name_with_crlf_is_rejected():
    """to_name containing newline should raise EmailHeaderInjectionError."""
    with pytest.raises(EmailHeaderInjectionError):
        EmailMessage(
            to_email="patient@example.com",
            to_name="Jane\nX-Injected: 1",
            subject="ok",
            body_html="<p>hi</p>",
        )


def test_custom_header_value_with_crlf_is_rejected():
    """Custom header value containing CRLF should raise EmailHeaderInjectionError."""
    with pytest.raises(EmailHeaderInjectionError):
        EmailMessage(
            to_email="patient@example.com",
            subject="ok",
            body_html="<p>hi</p>",
            headers={"X-Custom": "value\r\nBcc: attacker@evil.com"},
        )


def test_from_name_with_crlf_is_rejected():
    """from_name containing CRLF should raise EmailHeaderInjectionError."""
    with pytest.raises(EmailHeaderInjectionError):
        EmailMessage(
            to_email="patient@example.com",
            from_name="Clinic\r\nBcc: attacker@evil.com",
            subject="ok",
            body_html="<p>hi</p>",
        )


def test_reply_to_with_crlf_is_rejected():
    """reply_to containing CRLF should raise EmailHeaderInjectionError."""
    with pytest.raises(EmailHeaderInjectionError):
        EmailMessage(
            to_email="patient@example.com",
            reply_to="clinic@example.com\r\nBcc: attacker@evil.com",
            subject="ok",
            body_html="<p>hi</p>",
        )


def test_custom_header_key_with_crlf_is_rejected():
    """Custom header key containing CRLF should raise EmailHeaderInjectionError."""
    with pytest.raises(EmailHeaderInjectionError):
        EmailMessage(
            to_email="patient@example.com",
            subject="ok",
            body_html="<p>hi</p>",
            headers={"X-Custom\r\nBcc": "value"},
        )


def test_clean_values_construct_normally():
    """Clean values should construct normally without raising."""
    msg = EmailMessage(
        to_email="patient@example.com",
        subject="Appointment reminder",
        body_html="<p>hi</p>",
        to_name="Jane Doe",
        reply_to="clinic@example.com",
    )
    assert msg.subject == "Appointment reminder"
