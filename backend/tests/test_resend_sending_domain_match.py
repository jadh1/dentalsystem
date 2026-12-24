"""Regression for EMAIL_FROM_ADDRESS / RESEND_SENDING_DOMAIN consistency.

Found live during EA-4 app-path verification (2026-12-13): `.env.prod` had
EMAIL_FROM_ADDRESS on one domain while RESEND_SENDING_DOMAIN named a
different, actually-verified one — a mismatch that a raw Resend-account-
level check (domains/webhooks/API-key MCP calls) can never catch, because
it never sends through this app's own EmailService/ResendProvider code
path. Resend rejects every send in that state with a 403 "domain not
verified" validation error, which ResendProvider used to misreport
identically to a revoked/invalid API key (see test_resend_provider.py's
validation_error-vs-auth-failure tests for that half). This validator
catches the misconfiguration at boot instead of at the first real send.

Deliberately uses fictitious example.test domains throughout rather than
the real dentisflow.com/mail.dentisflow.com — the real domain already
changed once this program (mail.dentisflow.com -> dentisflow.com), and
this test's assertions are about the matching *logic*, not about today's
specific domain name.
"""

from __future__ import annotations

import pytest

from app.config import Settings

STRONG_KEY = "a" * 32


def _make_settings(**overrides):
    kwargs = {
        "DATABASE_URL": "postgresql://user:pass@localhost/db",
        "SECRET_KEY": STRONG_KEY,
        "BUDGET_PUBLIC_SECRET_KEY": "b" * 32,
        "AGENDA_PUBLIC_SECRET_KEY": "c" * 32,
        "WHATSAPP_KAPSO_SHARED_ACTION_SECRET_KEY": "d" * 32,
        "ENVIRONMENT": "production",
        "EMAIL_PROVIDER": "resend",
        "RESEND_API_KEY": "re_real_key_value",
        "EMAIL_FROM_ADDRESS": "noreply@mail.example.test",
        "RESEND_SENDING_DOMAIN": "mail.example.test",
    }
    kwargs.update(overrides)
    return Settings(**kwargs)


def test_matching_domain_boots_clean():
    settings = _make_settings()
    assert settings.EMAIL_FROM_ADDRESS == "noreply@mail.example.test"


def test_mismatched_domain_rejected():
    with pytest.raises(ValueError, match="does not match RESEND_SENDING_DOMAIN"):
        _make_settings(
            EMAIL_FROM_ADDRESS="noreply@example.test",
            RESEND_SENDING_DOMAIN="mail.example.test",
        )


def test_empty_sending_domain_skips_the_check():
    """RESEND_SENDING_DOMAIN is optional (CLAUDE.md: only RESEND_API_KEY is
    strictly required to boot with EMAIL_PROVIDER=resend) — nothing to
    compare against when it's unset."""
    settings = _make_settings(
        EMAIL_FROM_ADDRESS="noreply@example.test",
        RESEND_SENDING_DOMAIN="",
    )
    assert settings.RESEND_SENDING_DOMAIN == ""


def test_non_production_skips_the_check():
    settings = _make_settings(
        ENVIRONMENT="development",
        EMAIL_FROM_ADDRESS="noreply@example.test",
        RESEND_SENDING_DOMAIN="mail.example.test",
    )
    assert settings.ENVIRONMENT == "development"


def test_non_resend_provider_skips_the_check():
    settings = _make_settings(
        EMAIL_PROVIDER="smtp",
        EMAIL_FROM_ADDRESS="noreply@example.test",
        RESEND_SENDING_DOMAIN="mail.example.test",
    )
    assert settings.EMAIL_PROVIDER == "smtp"


def test_case_insensitive_match():
    settings = _make_settings(
        EMAIL_FROM_ADDRESS="noreply@Mail.Example.Test",
        RESEND_SENDING_DOMAIN="mail.example.test",
    )
    assert settings.EMAIL_FROM_ADDRESS == "noreply@Mail.Example.Test"
