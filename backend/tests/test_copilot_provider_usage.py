"""fetch_key_info: OpenRouter's real /key response shapes, no real network.

Verified against OpenRouter's current API reference before writing this
module: GET https://openrouter.ai/api/v1/key, Bearer auth, response
{"data": {"usage": ..., "limit": ..., "limit_remaining": ...}} (limit and
limit_remaining are both null for an unlimited key — the key's OWN
spending cap, never the account's total credit balance).
"""

from __future__ import annotations

import httpx
import pytest

from app.config import settings
from app.modules.copilot import provider_usage as pu
from app.modules.copilot.service import CopilotSettingsService


def _fake_client(handler):
    real_async_client = httpx.AsyncClient

    def factory(*, timeout):
        return real_async_client(transport=httpx.MockTransport(handler))

    return factory


@pytest.mark.asyncio
async def test_key_with_limit_parses_correctly(monkeypatch):
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.method == "GET"
        assert str(request.url) == pu.OPENROUTER_KEY_INFO_URL
        assert request.headers.get("authorization") == "Bearer sk-or-test-123"
        return httpx.Response(
            200,
            json={
                "data": {
                    "label": "clinic-key",
                    "usage": 12.5,
                    "limit": 100.0,
                    "limit_remaining": 87.5,
                    "is_free_tier": False,
                }
            },
        )

    monkeypatch.setattr(pu.httpx, "AsyncClient", _fake_client(handler))
    info = await pu.fetch_key_info("sk-or-test-123")
    assert info.usage_usd == 12.5
    assert info.limit_usd == 100.0
    assert info.limit_remaining_usd == 87.5
    assert info.is_unlimited is False


@pytest.mark.asyncio
async def test_unlimited_key_has_null_limit_and_remaining(monkeypatch):
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={"data": {"usage": 3.0, "limit": None, "limit_remaining": None}},
        )

    monkeypatch.setattr(pu.httpx, "AsyncClient", _fake_client(handler))
    info = await pu.fetch_key_info("sk-or-test-123")
    assert info.usage_usd == 3.0
    assert info.limit_usd is None
    assert info.limit_remaining_usd is None
    assert info.is_unlimited is True


@pytest.mark.asyncio
async def test_invalid_key_raises_auth_error(monkeypatch):
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            401, json={"error": {"code": 401, "message": "No auth credentials found"}}
        )

    monkeypatch.setattr(pu.httpx, "AsyncClient", _fake_client(handler))
    with pytest.raises(pu.OpenRouterAuthError):
        await pu.fetch_key_info("sk-or-bad")


@pytest.mark.asyncio
async def test_rate_limited_raises_rate_limit_error(monkeypatch):
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            429,
            json={
                "error": {
                    "code": 429,
                    "message": "Rate limit exceeded",
                    "metadata": {"error_type": "rate_limit_exceeded"},
                }
            },
        )

    monkeypatch.setattr(pu.httpx, "AsyncClient", _fake_client(handler))
    with pytest.raises(pu.OpenRouterRateLimitedError):
        await pu.fetch_key_info("sk-or-test-123")


@pytest.mark.asyncio
async def test_server_error_raises_unavailable(monkeypatch):
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(503, text="upstream unavailable")

    monkeypatch.setattr(pu.httpx, "AsyncClient", _fake_client(handler))
    with pytest.raises(pu.OpenRouterUnavailableError):
        await pu.fetch_key_info("sk-or-test-123")


@pytest.mark.asyncio
async def test_malformed_json_raises_unavailable_not_crash(monkeypatch):
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=b"not json at all")

    monkeypatch.setattr(pu.httpx, "AsyncClient", _fake_client(handler))
    with pytest.raises(pu.OpenRouterUnavailableError):
        await pu.fetch_key_info("sk-or-test-123")


@pytest.mark.asyncio
async def test_response_missing_usage_field_raises_unavailable(monkeypatch):
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"data": {"limit": 10.0}})

    monkeypatch.setattr(pu.httpx, "AsyncClient", _fake_client(handler))
    with pytest.raises(pu.OpenRouterUnavailableError):
        await pu.fetch_key_info("sk-or-test-123")


@pytest.mark.asyncio
async def test_non_ascii_stored_key_raises_unavailable_not_a_crash(monkeypatch):
    """GitHub #384 (Schemathesis): PATCH /settings' api_key field has no
    charset restriction, so a fuzzed/malformed stored key can contain
    non-ASCII characters. httpx raises UnicodeEncodeError while encoding
    the Authorization header for the real OpenRouter call — a ValueError
    subclass, not httpx.HTTPError — which this function must still turn
    into OpenRouterUnavailableError per its own documented contract,
    rather than letting it propagate as an unhandled 500."""
    monkeypatch.setattr(pu.httpx, "AsyncClient", _fake_client(lambda request: None))
    with pytest.raises(pu.OpenRouterUnavailableError):
        await pu.fetch_key_info("sk-or-éé-not-ascii")


@pytest.mark.asyncio
async def test_network_error_raises_unavailable(monkeypatch):
    def raising_client(*, timeout):
        raise httpx.ConnectTimeout("timed out")

    monkeypatch.setattr(pu.httpx, "AsyncClient", raising_client)
    with pytest.raises(pu.OpenRouterUnavailableError):
        await pu.fetch_key_info("sk-or-test-123")


@pytest.mark.asyncio
async def test_api_key_never_appears_in_request_body(monkeypatch):
    """The key only ever travels in the Authorization header, never a
    body/query param that could end up logged by an intermediary."""
    seen: dict = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["url"] = str(request.url)
        seen["body"] = request.content
        return httpx.Response(
            200, json={"data": {"usage": 0.0, "limit": None, "limit_remaining": None}}
        )

    monkeypatch.setattr(pu.httpx, "AsyncClient", _fake_client(handler))
    await pu.fetch_key_info("sk-or-super-secret")
    assert "sk-or-super-secret" not in seen["url"]
    assert not seen["body"]


# ---------------------------------------------------------------- service layer


@pytest.mark.asyncio
async def test_non_openrouter_provider_is_a_silent_noop(db_session, test_clinic, monkeypatch):
    def fail_if_called(*_a, **_k):
        raise AssertionError("fetch_key_info must not be called for a non-openrouter provider")

    monkeypatch.setattr("app.modules.copilot.service.fetch_key_info", fail_if_called)
    row = await CopilotSettingsService.update(db_session, test_clinic.id, {"provider": "ollama"})
    assert row.provider == "ollama"
    row = await CopilotSettingsService.refresh_provider_usage(db_session, test_clinic.id)
    assert row.provider_usage_sync_error is None
    assert row.provider_usage_synced_at is None


@pytest.mark.asyncio
async def test_no_clinic_owned_key_sets_an_actionable_error_without_calling_openrouter(
    db_session, test_clinic, monkeypatch
):
    # Selecting openrouter at all requires a resolvable key at that
    # moment (service.update's own validation) — so select it while the
    # deployment-wide var exists, then remove it. The row still has no
    # clinic-owned key either way: refresh must never fall back to that
    # deployment-wide var to decide "has a key" for reporting purposes
    # (that fallback is exactly the shared-platform-balance leak this
    # module's Stage 1 fix closes — see
    # test_deployment_key_is_never_used_for_live_usage_reporting below).
    monkeypatch.setattr(settings, "OPENROUTER_API_KEY", "sk-or-temporarily-present")
    await CopilotSettingsService.update(db_session, test_clinic.id, {"provider": "openrouter"})
    monkeypatch.setattr(settings, "OPENROUTER_API_KEY", "")

    def fail_if_called(*_a, **_k):
        raise AssertionError("fetch_key_info must not be called with no clinic-owned key")

    monkeypatch.setattr("app.modules.copilot.service.fetch_key_info", fail_if_called)
    row = await CopilotSettingsService.refresh_provider_usage(db_session, test_clinic.id)
    assert row.provider_usage_sync_error == (
        "This clinic is using Dentisflow-managed AI — live balance is only "
        "available for a clinic's own OpenRouter key. Configure one below to see it."
    )
    assert row.provider_usage_synced_at is None


@pytest.mark.asyncio
async def test_successful_refresh_populates_every_field(db_session, test_clinic, monkeypatch):
    await CopilotSettingsService.update(
        db_session,
        test_clinic.id,
        {"provider": "openrouter", "api_key": "sk-or-clinic-key"},
    )

    async def fake_fetch(api_key: str) -> pu.OpenRouterKeyInfo:
        assert api_key == "sk-or-clinic-key"
        return pu.OpenRouterKeyInfo(
            usage_usd=4.2, limit_usd=50.0, limit_remaining_usd=45.8, is_unlimited=False
        )

    monkeypatch.setattr("app.modules.copilot.service.fetch_key_info", fake_fetch)
    row = await CopilotSettingsService.refresh_provider_usage(db_session, test_clinic.id)

    assert row.provider_usage_usd == 4.2
    assert row.provider_usage_limit_usd == 50.0
    assert row.provider_usage_limit_remaining_usd == 45.8
    assert row.provider_usage_is_unlimited is False
    assert row.provider_usage_synced_at is not None
    assert row.provider_usage_sync_error is None


@pytest.mark.asyncio
async def test_unlimited_key_is_reflected_on_the_row(db_session, test_clinic, monkeypatch):
    await CopilotSettingsService.update(
        db_session, test_clinic.id, {"provider": "openrouter", "api_key": "sk-or-unlimited"}
    )

    async def fake_fetch(api_key: str) -> pu.OpenRouterKeyInfo:
        return pu.OpenRouterKeyInfo(
            usage_usd=1.0, limit_usd=None, limit_remaining_usd=None, is_unlimited=True
        )

    monkeypatch.setattr("app.modules.copilot.service.fetch_key_info", fake_fetch)
    row = await CopilotSettingsService.refresh_provider_usage(db_session, test_clinic.id)
    assert row.provider_usage_is_unlimited is True
    assert row.provider_usage_limit_usd is None
    assert row.provider_usage_limit_remaining_usd is None


@pytest.mark.asyncio
async def test_failed_refresh_preserves_last_known_numbers(db_session, test_clinic, monkeypatch):
    """A failure must never fabricate/erase a previously-known number —
    only the error field and the (non-advancing) synced_at timestamp
    distinguish a fresh failure from stale-but-real data."""
    await CopilotSettingsService.update(
        db_session, test_clinic.id, {"provider": "openrouter", "api_key": "sk-or-clinic-key"}
    )

    async def fake_fetch_ok(api_key: str) -> pu.OpenRouterKeyInfo:
        return pu.OpenRouterKeyInfo(
            usage_usd=10.0, limit_usd=20.0, limit_remaining_usd=10.0, is_unlimited=False
        )

    monkeypatch.setattr("app.modules.copilot.service.fetch_key_info", fake_fetch_ok)
    first = await CopilotSettingsService.refresh_provider_usage(db_session, test_clinic.id)
    first_synced_at = first.provider_usage_synced_at
    assert first_synced_at is not None

    async def fake_fetch_fail(api_key: str):
        raise pu.OpenRouterAuthError("OpenRouter rejected this API key (401)")

    monkeypatch.setattr("app.modules.copilot.service.fetch_key_info", fake_fetch_fail)
    second = await CopilotSettingsService.refresh_provider_usage(db_session, test_clinic.id)

    assert second.provider_usage_usd == 10.0
    assert second.provider_usage_limit_usd == 20.0
    assert second.provider_usage_limit_remaining_usd == 10.0
    assert second.provider_usage_synced_at == first_synced_at
    assert "401" in second.provider_usage_sync_error


@pytest.mark.asyncio
async def test_deployment_key_is_never_used_for_live_usage_reporting(
    db_session, test_clinic, monkeypatch
):
    """The deployment-wide key funds actual inference (bridge.py's
    ``get_provider()`` still falls back to it, by design — Architecture A).
    This usage-REPORTING path must not: its "/key" balance is the shared
    account's aggregate figure across every clinic funded off it, not this
    one clinic's own number, so showing it here would leak platform-level
    financial data to an ordinary clinic admin (AI_OPENROUTER_CONFIGURATION_
    AND_BUDGET_INVESTIGATION.md §3/§10)."""
    monkeypatch.setattr(settings, "OPENROUTER_API_KEY", "sk-or-deployment-fallback")
    await CopilotSettingsService.update(db_session, test_clinic.id, {"provider": "openrouter"})

    def fail_if_called(*_a, **_k):
        raise AssertionError(
            "must never call OpenRouter's /key endpoint with the shared deployment key"
        )

    monkeypatch.setattr("app.modules.copilot.service.fetch_key_info", fail_if_called)
    row = await CopilotSettingsService.refresh_provider_usage(db_session, test_clinic.id)
    assert row.provider_usage_sync_error is not None
    assert row.provider_usage_usd is None


@pytest.mark.asyncio
async def test_clinic_key_takes_precedence_over_deployment_key(
    db_session, test_clinic, monkeypatch
):
    monkeypatch.setattr(settings, "OPENROUTER_API_KEY", "sk-or-deployment-fallback")
    await CopilotSettingsService.update(
        db_session,
        test_clinic.id,
        {"provider": "openrouter", "api_key": "sk-or-clinics-own-key"},
    )

    seen = {}

    async def fake_fetch(api_key: str) -> pu.OpenRouterKeyInfo:
        seen["api_key"] = api_key
        return pu.OpenRouterKeyInfo(
            usage_usd=0.0, limit_usd=None, limit_remaining_usd=None, is_unlimited=True
        )

    monkeypatch.setattr("app.modules.copilot.service.fetch_key_info", fake_fetch)
    await CopilotSettingsService.refresh_provider_usage(db_session, test_clinic.id)
    assert seen["api_key"] == "sk-or-clinics-own-key"
