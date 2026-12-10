"""Regression for KAPSO_WEBHOOK_BASE_URL's single-point validation.

Before this validator existed, the setting was an unvalidated raw string:
a missing scheme, a stray trailing slash, or an http:// value would reach
``service.py``'s ``_on_phone_number_created`` f-string join unexamined,
producing either a doubled ``//`` in the registered webhook URL or a
registration Kapso can never actually reach. Centralizing the check here
means every call site that reads this setting can trust it without its
own re-validation.
"""

from __future__ import annotations

import pytest

from app.config import Settings

STRONG_KEY = "a" * 32


def _make_settings(**overrides):
    kwargs = {
        "DATABASE_URL": "postgresql://user:pass@localhost/db",
        "SECRET_KEY": STRONG_KEY,
        "ENVIRONMENT": "development",
    }
    kwargs.update(overrides)
    return Settings(**kwargs)


def test_empty_url_boots_clean_and_disables_registration():
    settings = _make_settings(KAPSO_WEBHOOK_BASE_URL="")
    assert settings.KAPSO_WEBHOOK_BASE_URL == ""


def test_whitespace_only_url_normalizes_to_empty():
    settings = _make_settings(KAPSO_WEBHOOK_BASE_URL="   ")
    assert settings.KAPSO_WEBHOOK_BASE_URL == ""


def test_http_url_rejected():
    with pytest.raises(ValueError, match="must start with https://"):
        _make_settings(KAPSO_WEBHOOK_BASE_URL="http://backend.example.com")


def test_bare_hostname_rejected():
    with pytest.raises(ValueError, match="must start with https://"):
        _make_settings(KAPSO_WEBHOOK_BASE_URL="backend.example.com")


def test_trailing_slash_is_stripped():
    settings = _make_settings(KAPSO_WEBHOOK_BASE_URL="https://backend.example.com/")
    assert settings.KAPSO_WEBHOOK_BASE_URL == "https://backend.example.com"


def test_multiple_trailing_slashes_are_stripped():
    settings = _make_settings(KAPSO_WEBHOOK_BASE_URL="https://backend.example.com///")
    assert settings.KAPSO_WEBHOOK_BASE_URL == "https://backend.example.com"


def test_valid_https_url_passes_through():
    url = "https://backend.example.com"
    settings = _make_settings(KAPSO_WEBHOOK_BASE_URL=url)
    assert settings.KAPSO_WEBHOOK_BASE_URL == url


def test_https_tunnel_url_passes_through():
    """Dev commonly uses an ngrok/Cloudflare Tunnel URL — same validation."""
    url = "https://abcd1234.ngrok-free.app"
    settings = _make_settings(KAPSO_WEBHOOK_BASE_URL=url)
    assert settings.KAPSO_WEBHOOK_BASE_URL == url
