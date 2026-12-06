"""GET/POST /api/v1/copilot/provider-usage — RBAC, isolation, security.

GET must never contact OpenRouter (cached read only); POST is the only
path that does. The decrypted key must never appear in any response
body, and a clinic's cached usage must never leak to another clinic.
"""

from __future__ import annotations

from uuid import uuid4

import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth.models import Clinic, ClinicMembership, User
from app.core.auth.service import create_access_token, hash_password
from app.modules.copilot.service import CopilotSettingsService

PROVIDER_USAGE = "/api/v1/copilot/provider-usage"
PROVIDER_USAGE_REFRESH = "/api/v1/copilot/provider-usage/refresh"


async def _configure_openrouter(db_session, clinic_id, api_key="sk-or-clinic-key"):
    await CopilotSettingsService.update(
        db_session, clinic_id, {"provider": "openrouter", "api_key": api_key}
    )
    await db_session.commit()


async def _non_admin_headers(db_session: AsyncSession, clinic_id) -> dict[str, str]:
    """A dentist in the same clinic — has copilot.chat, not copilot.configure."""
    user = User(
        email=f"dentist-{uuid4().hex[:8]}@test.clinic",
        password_hash=hash_password("TestPass1234"),
        first_name="Dentist",
        last_name="NoConfig",
    )
    db_session.add(user)
    await db_session.flush()
    db_session.add(ClinicMembership(user_id=user.id, clinic_id=clinic_id, role="dentist"))
    await db_session.commit()
    token = create_access_token(user.id, token_version=user.token_version)
    return {"Authorization": f"Bearer {token}"}


async def _other_clinic_headers(db_session: AsyncSession) -> tuple[dict[str, str], Clinic]:
    clinic = Clinic(
        id=uuid4(),
        name="Other Clinic",
        tax_id=f"B{uuid4().hex[:8]}",
        address={"street": "Otra", "city": "Madrid"},
        settings={"slot_duration_min": 15},
    )
    db_session.add(clinic)
    await db_session.flush()
    user = User(
        email=f"other-admin-{uuid4().hex[:8]}@test.clinic",
        password_hash=hash_password("TestPass1234"),
        first_name="Other",
        last_name="Admin",
    )
    db_session.add(user)
    await db_session.flush()
    db_session.add(ClinicMembership(user_id=user.id, clinic_id=clinic.id, role="admin"))
    await db_session.commit()
    token = create_access_token(user.id, token_version=user.token_version)
    return {"Authorization": f"Bearer {token}"}, clinic


@pytest.mark.asyncio
async def test_get_never_calls_openrouter(
    client: AsyncClient, auth_headers: dict, db_session: AsyncSession, test_clinic, monkeypatch
):
    await _configure_openrouter(db_session, test_clinic.id)

    def fail_if_called(*_a, **_k):
        raise AssertionError("GET must never trigger a live OpenRouter call")

    monkeypatch.setattr("app.modules.copilot.service.fetch_key_info", fail_if_called)

    resp = await client.get(PROVIDER_USAGE, headers=auth_headers)
    assert resp.status_code == 200
    body = resp.json()["data"]
    assert body["provider"] == "openrouter"
    assert body["applicable"] is True
    assert body["has_key"] is True


@pytest.mark.asyncio
async def test_refresh_populates_and_get_then_reflects_it(
    client: AsyncClient, auth_headers: dict, db_session: AsyncSession, test_clinic, monkeypatch
):
    await _configure_openrouter(db_session, test_clinic.id)

    async def fake_fetch(api_key: str):
        from app.modules.copilot.provider_usage import OpenRouterKeyInfo

        assert api_key == "sk-or-clinic-key"
        return OpenRouterKeyInfo(
            usage_usd=2.5, limit_usd=10.0, limit_remaining_usd=7.5, is_unlimited=False
        )

    monkeypatch.setattr("app.modules.copilot.service.fetch_key_info", fake_fetch)

    resp = await client.post(PROVIDER_USAGE_REFRESH, headers=auth_headers)
    assert resp.status_code == 200
    body = resp.json()["data"]
    assert body["usage_usd"] == 2.5
    assert body["limit_usd"] == 10.0
    assert body["limit_remaining_usd"] == 7.5
    assert body["is_unlimited"] is False
    assert body["sync_error"] is None
    assert body["synced_at"] is not None

    resp2 = await client.get(PROVIDER_USAGE, headers=auth_headers)
    assert resp2.json()["data"]["usage_usd"] == 2.5


@pytest.mark.asyncio
async def test_non_openrouter_provider_reports_not_applicable(
    client: AsyncClient, auth_headers: dict, db_session: AsyncSession, test_clinic
):
    await CopilotSettingsService.update(db_session, test_clinic.id, {"provider": "ollama"})
    await db_session.commit()
    resp = await client.get(PROVIDER_USAGE, headers=auth_headers)
    body = resp.json()["data"]
    assert body["applicable"] is False
    assert body["provider"] == "ollama"


@pytest.mark.asyncio
async def test_refresh_requires_copilot_configure_permission(
    client: AsyncClient, db_session: AsyncSession, test_clinic
):
    headers = await _non_admin_headers(db_session, test_clinic.id)
    resp = await client.post(PROVIDER_USAGE_REFRESH, headers=headers)
    assert resp.status_code == 403
    resp = await client.get(PROVIDER_USAGE, headers=headers)
    assert resp.status_code == 403


@pytest.mark.asyncio
async def test_cross_clinic_usage_never_leaks(
    client: AsyncClient, auth_headers: dict, db_session: AsyncSession, test_clinic, monkeypatch
):
    await _configure_openrouter(db_session, test_clinic.id, api_key="sk-or-clinic-a-secret")

    async def fake_fetch(api_key: str):
        from app.modules.copilot.provider_usage import OpenRouterKeyInfo

        return OpenRouterKeyInfo(
            usage_usd=99.0, limit_usd=100.0, limit_remaining_usd=1.0, is_unlimited=False
        )

    monkeypatch.setattr("app.modules.copilot.service.fetch_key_info", fake_fetch)
    await client.post(PROVIDER_USAGE_REFRESH, headers=auth_headers)

    other_headers, other_clinic = await _other_clinic_headers(db_session)
    resp = await client.get(PROVIDER_USAGE, headers=other_headers)
    body = resp.json()["data"]
    # The other clinic has never configured anything — its own, separate
    # (empty) row, never clinic A's 99.0/100.0/1.0. It defaults to
    # "openrouter" (Dentisflow-managed AI), so `applicable` is True, but
    # with no own key it must never have a real usage number at all.
    assert body["usage_usd"] is None
    assert body["limit_usd"] is None
    assert body["applicable"] is True
    assert body["has_key"] is False


@pytest.mark.asyncio
async def test_decrypted_key_never_appears_in_any_response(
    client: AsyncClient, auth_headers: dict, db_session: AsyncSession, test_clinic, monkeypatch
):
    secret_key = "sk-or-must-never-leak-this-value"
    await _configure_openrouter(db_session, test_clinic.id, api_key=secret_key)

    async def fake_fetch(api_key: str):
        from app.modules.copilot.provider_usage import OpenRouterKeyInfo

        assert api_key == secret_key
        return OpenRouterKeyInfo(
            usage_usd=1.0, limit_usd=None, limit_remaining_usd=None, is_unlimited=True
        )

    monkeypatch.setattr("app.modules.copilot.service.fetch_key_info", fake_fetch)

    resp = await client.post(PROVIDER_USAGE_REFRESH, headers=auth_headers)
    assert secret_key not in resp.text

    resp2 = await client.get(PROVIDER_USAGE, headers=auth_headers)
    assert secret_key not in resp2.text

    resp3 = await client.get("/api/v1/copilot/settings", headers=auth_headers)
    assert secret_key not in resp3.text


@pytest.mark.asyncio
async def test_refresh_failure_is_surfaced_without_wiping_prior_data(
    client: AsyncClient, auth_headers: dict, db_session: AsyncSession, test_clinic, monkeypatch
):
    await _configure_openrouter(db_session, test_clinic.id)

    async def fake_fetch_ok(api_key: str):
        from app.modules.copilot.provider_usage import OpenRouterKeyInfo

        return OpenRouterKeyInfo(
            usage_usd=5.0, limit_usd=10.0, limit_remaining_usd=5.0, is_unlimited=False
        )

    monkeypatch.setattr("app.modules.copilot.service.fetch_key_info", fake_fetch_ok)
    await client.post(PROVIDER_USAGE_REFRESH, headers=auth_headers)

    async def fake_fetch_fail(api_key: str):
        from app.modules.copilot.provider_usage import OpenRouterAuthError

        raise OpenRouterAuthError("OpenRouter rejected this API key (401)")

    monkeypatch.setattr("app.modules.copilot.service.fetch_key_info", fake_fetch_fail)
    resp = await client.post(PROVIDER_USAGE_REFRESH, headers=auth_headers)
    body = resp.json()["data"]
    assert body["usage_usd"] == 5.0  # preserved, not wiped or fabricated
    assert body["sync_error"] is not None and "401" in body["sync_error"]


@pytest.mark.asyncio
async def test_managed_ai_without_own_key_never_leaks_the_shared_platform_balance(
    client: AsyncClient, auth_headers: dict, db_session: AsyncSession, test_clinic, monkeypatch
):
    """A clinic on Dentisflow-managed AI (no clinic-owned key — relying on
    this deployment's shared OPENROUTER_API_KEY to actually run inference)
    must never see that *shared* key's own balance reported as if it were
    its personal usage. The shared key's `/key` balance is platform-
    aggregate information — every other clinic funded off the same
    deployment key contributes to that number — so it must never reach a
    clinic's settings screen just because the clinic's provider happens to
    default to "openrouter".
    """
    # test_clinic's row defaults to openrouter (Stage 1) with no own key —
    # get_or_create() is triggered by the GET below, nothing to set up.

    def fail_if_called(*_a, **_k):
        raise AssertionError(
            "must never call OpenRouter's /key endpoint with the shared "
            "platform key on a clinic's behalf"
        )

    monkeypatch.setattr("app.modules.copilot.service.fetch_key_info", fail_if_called)

    resp = await client.get(PROVIDER_USAGE, headers=auth_headers)
    assert resp.status_code == 200
    body = resp.json()["data"]
    assert body["provider"] == "openrouter"
    assert body["has_key"] is False
    assert body["usage_usd"] is None

    resp2 = await client.post(PROVIDER_USAGE_REFRESH, headers=auth_headers)
    assert resp2.status_code == 200
    body2 = resp2.json()["data"]
    assert body2["has_key"] is False
    assert body2["usage_usd"] is None
    assert body2["sync_error"] is not None  # actionable, not silently empty


@pytest.mark.asyncio
async def test_own_key_still_reports_real_usage_once_configured(
    client: AsyncClient, auth_headers: dict, db_session: AsyncSession, test_clinic, monkeypatch
):
    """The fix must not also break the legitimate case: a clinic that
    brought its own OpenRouter key must still see its own real balance."""
    await _configure_openrouter(db_session, test_clinic.id, api_key="sk-or-this-clinics-key")

    async def fake_fetch(api_key: str):
        from app.modules.copilot.provider_usage import OpenRouterKeyInfo

        assert api_key == "sk-or-this-clinics-key"
        return OpenRouterKeyInfo(
            usage_usd=3.0, limit_usd=10.0, limit_remaining_usd=7.0, is_unlimited=False
        )

    monkeypatch.setattr("app.modules.copilot.service.fetch_key_info", fake_fetch)

    resp = await client.get(PROVIDER_USAGE, headers=auth_headers)
    assert resp.json()["data"]["has_key"] is True

    resp2 = await client.post(PROVIDER_USAGE_REFRESH, headers=auth_headers)
    body2 = resp2.json()["data"]
    assert body2["has_key"] is True
    assert body2["usage_usd"] == 3.0
