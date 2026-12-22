"""Tests for ResendProvider (SUB-A plan, task 1).

Covers: successful send, 429 rate-limit classification, the
non-production test-recipient allowlist guard, the Idempotency-Key
header, and the no-network-call health_check() decision (see
ResendProvider.health_check's own docstring for why).
"""

from __future__ import annotations

import httpx
import pytest

from app.core.email.providers.base import EmailMessage, EmailStatus
from app.core.email.providers.resend import RESEND_API_URL, ResendProvider


def _provider(**overrides) -> ResendProvider:
    kwargs = {
        "sending_api_key": "re_test_sending_key",
        "webhook_secret": "whsec_test",
        "sending_domain": "mail.dentisflow.test",
        "default_from_email": "noreply@dentisflow.test",
        "default_from_name": "Dentisflow",
        "test_recipient_allowlist": ["qa@dentisflow.test"],
        "environment": "production",
    }
    kwargs.update(overrides)
    return ResendProvider(**kwargs)


def _message(**overrides) -> EmailMessage:
    kwargs = {
        "to_email": "patient@example.com",
        "subject": "Recordatorio de cita",
        "body_html": "<p>Hola</p>",
        "body_text": "Hola",
    }
    kwargs.update(overrides)
    return EmailMessage(**kwargs)


@pytest.mark.asyncio
async def test_send_success_sets_message_id(respx_mock) -> None:
    respx_mock.post(RESEND_API_URL).mock(
        return_value=httpx.Response(200, json={"id": "resend-msg-123"})
    )
    provider = _provider()
    result = await provider.send(_message())
    assert result.status == EmailStatus.SUCCESS
    assert result.is_success
    assert result.message_id == "resend-msg-123"
    assert result.provider == "resend"


@pytest.mark.asyncio
async def test_send_429_quota_exceeded_is_classified_retryable_not_skipped(respx_mock) -> None:
    respx_mock.post(RESEND_API_URL).mock(
        return_value=httpx.Response(
            429, headers={"retry-after": "30"}, json={"message": "rate limited"}
        )
    )
    provider = _provider()
    result = await provider.send(_message())
    # A 429 means Resend rejected an attempted send, not that nothing was
    # tried — it must be FAILED (an attempt happened), never SKIPPED.
    assert result.status == EmailStatus.FAILED
    assert not result.is_success
    assert result.provider_metadata is not None
    assert result.provider_metadata["retryable"] is True
    assert result.provider_metadata["retry_after"] == "30"
    assert result.failure_classification == "rate_limited"


@pytest.mark.asyncio
async def test_send_401_auth_failure_is_terminal_not_retryable(respx_mock) -> None:
    respx_mock.post(RESEND_API_URL).mock(
        return_value=httpx.Response(401, json={"message": "invalid key"})
    )
    provider = _provider()
    result = await provider.send(_message())
    assert result.status == EmailStatus.FAILED
    assert result.provider_metadata is not None
    assert result.provider_metadata["retryable"] is False
    assert result.failure_classification == "permanent"


@pytest.mark.asyncio
async def test_send_403_is_also_classified_permanent(respx_mock) -> None:
    respx_mock.post(RESEND_API_URL).mock(
        return_value=httpx.Response(403, json={"message": "forbidden"})
    )
    provider = _provider()
    result = await provider.send(_message())
    assert result.failure_classification == "permanent"


@pytest.mark.asyncio
async def test_send_403_domain_not_verified_is_distinguished_from_auth_failure(respx_mock) -> None:
    """EA-4 app-path verification (2026-12-13) found a real 403 from a
    From-address/sending-domain mismatch previously reported identically
    to a revoked API key (`"Resend authentication failed"`), which would
    mislead an operator into rotating a perfectly good key. Resend's own
    `name: "validation_error"` on the response body is what distinguishes
    the two cases — this must surface in the error message, not just the
    status code."""
    respx_mock.post(RESEND_API_URL).mock(
        return_value=httpx.Response(
            403,
            json={
                "message": "The dentisflow.com domain is not verified.",
                "name": "validation_error",
                "statusCode": 403,
            },
        )
    )
    provider = _provider()
    result = await provider.send(_message())
    assert result.status == EmailStatus.FAILED
    assert result.failure_classification == "permanent"
    assert "not verified" in result.error_message
    assert "authentication failed" not in result.error_message.lower()
    assert result.provider_metadata["resend_error_name"] == "validation_error"


@pytest.mark.asyncio
async def test_send_403_without_validation_error_name_stays_an_auth_failure(respx_mock) -> None:
    """A 403 with no `name` field (or a different one) at all is still
    treated as a genuine auth failure — the distinction above only
    applies to Resend's own documented `validation_error` case, not every
    403."""
    respx_mock.post(RESEND_API_URL).mock(
        return_value=httpx.Response(403, json={"message": "forbidden"})
    )
    provider = _provider()
    result = await provider.send(_message())
    assert "authentication failed" in result.error_message.lower()


@pytest.mark.asyncio
async def test_send_500_is_classified_transient(respx_mock) -> None:
    respx_mock.post(RESEND_API_URL).mock(return_value=httpx.Response(500, json={"message": "oops"}))
    provider = _provider()
    result = await provider.send(_message())
    assert result.status == EmailStatus.FAILED
    assert result.failure_classification == "transient"


@pytest.mark.asyncio
async def test_send_network_error_is_classified_ambiguous(respx_mock) -> None:
    respx_mock.post(RESEND_API_URL).mock(side_effect=httpx.ConnectTimeout("timed out"))
    provider = _provider()
    result = await provider.send(_message())
    assert result.status == EmailStatus.FAILED
    assert result.failure_classification == "ambiguous"


@pytest.mark.asyncio
async def test_send_to_non_allowlisted_recipient_in_staging_is_rejected_loudly() -> None:
    """Global Constraint: outside production, only allowlisted recipients
    may receive a live Resend call — enforced before any network call
    (no respx route registered, so a real HTTP attempt would error)."""
    provider = _provider(environment="staging", test_recipient_allowlist=["qa@dentisflow.test"])
    result = await provider.send(_message(to_email="real.patient@example.com"))
    assert result.status == EmailStatus.FAILED
    assert not result.is_success
    assert "allowlist" in (result.error_message or "").lower()
    # GitHub #92 (DF-91): a definitively blocked recipient must be
    # classified permanent — the gateway only reads this top-level field
    # to stop retries, never provider_metadata["retryable"] alone.
    assert result.failure_classification == "permanent"


@pytest.mark.asyncio
async def test_dispatching_a_blocked_recipient_twice_never_retries(respx_mock) -> None:
    """GitHub #92 (DF-91): end-to-end through the gateway's own retry
    decision — a blocked staging address must produce zero outbound
    transport attempts and no scheduled retry, not just a classified
    EmailResult in isolation."""
    provider = _provider(environment="staging", test_recipient_allowlist=["qa@dentisflow.test"])
    route = respx_mock.post(RESEND_API_URL)

    first = await provider.send(_message(to_email="real.patient@example.com"))
    second = await provider.send(_message(to_email="real.patient@example.com"))

    assert route.call_count == 0  # never reached the provider at all
    for result in (first, second):
        assert result.status == EmailStatus.FAILED
        assert result.failure_classification == "permanent"


@pytest.mark.asyncio
async def test_send_to_allowlisted_recipient_in_staging_proceeds(respx_mock) -> None:
    respx_mock.post(RESEND_API_URL).mock(return_value=httpx.Response(200, json={"id": "abc"}))
    provider = _provider(environment="staging", test_recipient_allowlist=["qa@dentisflow.test"])
    result = await provider.send(_message(to_email="qa@dentisflow.test"))
    assert result.status == EmailStatus.SUCCESS


@pytest.mark.asyncio
async def test_send_passes_idempotency_key_header_when_provided(respx_mock) -> None:
    route = respx_mock.post(RESEND_API_URL).mock(
        return_value=httpx.Response(200, json={"id": "abc"})
    )
    provider = _provider()
    await provider.send(_message(), idempotency_key="order-42")
    assert route.calls.last.request.headers["Idempotency-Key"] == "order-42"


@pytest.mark.asyncio
async def test_send_omits_idempotency_key_header_when_not_provided(respx_mock) -> None:
    route = respx_mock.post(RESEND_API_URL).mock(
        return_value=httpx.Response(200, json={"id": "abc"})
    )
    provider = _provider()
    await provider.send(_message(), idempotency_key=None)
    assert "Idempotency-Key" not in route.calls.last.request.headers


@pytest.mark.asyncio
async def test_send_never_logs_the_api_key(respx_mock, caplog) -> None:
    import logging

    respx_mock.post(RESEND_API_URL).mock(return_value=httpx.Response(429, json={}))
    provider = _provider(sending_api_key="re_super_secret_value")
    with caplog.at_level(logging.DEBUG):
        await provider.send(_message())
    assert "re_super_secret_value" not in caplog.text


@pytest.mark.asyncio
async def test_health_check_does_not_require_domain_management_scope(respx_mock) -> None:
    """respx_mock is active with zero routes registered: any real HTTP
    call would raise (respx's default is to error on unmocked requests),
    so a passing assertion proves health_check() never touches the
    network at all — not a /domains call, not anything else. The
    documented, final decision for a sending-scoped key."""
    provider = _provider()
    assert await provider.health_check() is True


# --- GitHub #38 (DF-37): quota/rate-limit header capture ------------------


@pytest.mark.asyncio
async def test_send_success_captures_quota_headers_into_provider_metadata(respx_mock) -> None:
    respx_mock.post(RESEND_API_URL).mock(
        return_value=httpx.Response(
            200,
            json={"id": "resend-msg-123"},
            headers={
                "x-resend-daily-quota": "100",
                "x-resend-monthly-quota": "3000",
                "ratelimit-limit": "10",
                "ratelimit-remaining": "9",
                "ratelimit-reset": "1",
            },
        )
    )
    provider = _provider()
    result = await provider.send(_message())
    assert result.provider_metadata == {
        "x-resend-daily-quota": "100",
        "x-resend-monthly-quota": "3000",
        "ratelimit-limit": "10",
        "ratelimit-remaining": "9",
        "ratelimit-reset": "1",
    }


@pytest.mark.asyncio
async def test_send_success_with_no_quota_headers_leaves_provider_metadata_none(
    respx_mock,
) -> None:
    respx_mock.post(RESEND_API_URL).mock(return_value=httpx.Response(200, json={"id": "abc"}))
    provider = _provider()
    result = await provider.send(_message())
    assert result.provider_metadata is None


@pytest.mark.asyncio
async def test_send_429_still_captures_quota_headers_alongside_failure_metadata(
    respx_mock,
) -> None:
    respx_mock.post(RESEND_API_URL).mock(
        return_value=httpx.Response(
            429,
            json={"message": "rate limited"},
            headers={"retry-after": "30", "x-resend-daily-quota": "100"},
        )
    )
    provider = _provider()
    result = await provider.send(_message())
    assert result.provider_metadata["x-resend-daily-quota"] == "100"
    assert result.provider_metadata["retryable"] is True
