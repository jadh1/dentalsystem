"""HTTP surface: /api/v1/calendar_sync/*.

Exercises the route layer end to end against the real app + DB, with the
provider adapter faked (no HTTP). RBAC, "always my own connection", and
the honest not_configured/connect/callback/disconnect flow are the things
worth testing at this layer — wire-shape correctness is covered by the
adapter tests, and the state machine by test_service.py.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from app.config import settings
from app.modules.calendar_sync import service as service_module
from app.modules.calendar_sync.adapters.base import CalendarInfo, TokenRefreshResult
from app.modules.calendar_sync.state import sign_state


class FakeAdapter:
    provider = "google"

    def build_authorization_url(self, *, state, redirect_uri):
        return f"https://accounts.google.com/o/oauth2/v2/auth?state={state}"

    async def exchange_code(self, *, code, redirect_uri):
        return TokenRefreshResult(
            access_token="AT", expires_at=datetime.now(UTC) + timedelta(hours=1), refresh_token="RT"
        )

    async def list_calendars(self, *, access_token):
        return [CalendarInfo(id="primary", summary="Primary", is_primary=True)]


@pytest.fixture
def configured_google(monkeypatch):
    monkeypatch.setattr(settings, "GOOGLE_CALENDAR_CLIENT_ID", "id")
    monkeypatch.setattr(settings, "GOOGLE_CALENDAR_CLIENT_SECRET", "secret")
    monkeypatch.setattr(settings, "GOOGLE_CALENDAR_REDIRECT_URI", "https://app.example/cb")
    monkeypatch.setattr(service_module, "get_adapter", lambda provider: FakeAdapter())


@pytest.fixture
def not_configured(monkeypatch):
    """Force both providers to the no-credentials state.

    Isolated from the developer's own environment: this repo's real
    ``.env`` carries live Google/Microsoft OAuth client credentials for
    manual calendar-sync testing, which would otherwise make the
    "not configured by default" tests fail against whichever local setup
    happens to be active.
    """
    monkeypatch.setattr(settings, "GOOGLE_CALENDAR_CLIENT_ID", "")
    monkeypatch.setattr(settings, "GOOGLE_CALENDAR_CLIENT_SECRET", "")
    monkeypatch.setattr(settings, "MICROSOFT_CALENDAR_CLIENT_ID", "")
    monkeypatch.setattr(settings, "MICROSOFT_CALENDAR_CLIENT_SECRET", "")


@pytest.mark.asyncio
async def test_settings_reports_not_configured_by_default(
    client, auth_headers, test_clinic, not_configured
):
    resp = await client.get("/api/v1/calendar_sync/settings", headers=auth_headers)
    assert resp.status_code == 200, resp.text
    data = resp.json()["data"]
    providers = {p["provider"]: p for p in data["providers"]}
    assert providers["google"]["configured"] is False
    assert providers["google"]["connection"] is None
    assert providers["microsoft"]["configured"] is False


@pytest.mark.asyncio
async def test_settings_requires_auth(client):
    resp = await client.get("/api/v1/calendar_sync/settings")
    assert resp.status_code in (401, 403)


@pytest.mark.asyncio
async def test_connect_400_when_not_configured(client, auth_headers, test_clinic, not_configured):
    resp = await client.get(
        "/api/v1/calendar_sync/google/connect", headers=auth_headers, follow_redirects=False
    )
    assert resp.status_code == 400


@pytest.mark.asyncio
async def test_connect_redirects_to_provider_when_configured(
    client, auth_headers, test_clinic, configured_google
):
    resp = await client.get(
        "/api/v1/calendar_sync/google/connect", headers=auth_headers, follow_redirects=False
    )
    assert resp.status_code == 307
    assert resp.headers["location"].startswith("https://accounts.google.com/")


@pytest.mark.asyncio
async def test_connect_unknown_provider_404(client, auth_headers, test_clinic):
    resp = await client.get(
        "/api/v1/calendar_sync/yahoo/connect", headers=auth_headers, follow_redirects=False
    )
    assert resp.status_code == 404


@pytest.mark.asyncio
async def test_callback_success_then_settings_shows_connected(
    client, auth_headers, test_clinic, configured_google
):
    me = await client.get("/api/v1/auth/me", headers=auth_headers)
    user_id = me.json()["data"]["user"]["id"]
    state = sign_state(clinic_id=test_clinic.id, user_id=user_id, provider="google")

    resp = await client.get(
        "/api/v1/calendar_sync/google/callback",
        params={"code": "auth-code", "state": state},
        headers=auth_headers,
        follow_redirects=False,
    )
    assert resp.status_code == 302
    assert "calendar_sync_status=connected" in resp.headers["location"]

    settings_resp = await client.get("/api/v1/calendar_sync/settings", headers=auth_headers)
    google = {p["provider"]: p for p in settings_resp.json()["data"]["providers"]}["google"]
    assert google["connection"]["status"] == "connected"


@pytest.mark.asyncio
async def test_callback_invalid_state_redirects_with_error(
    client, auth_headers, test_clinic, configured_google
):
    resp = await client.get(
        "/api/v1/calendar_sync/google/callback",
        params={"code": "auth-code", "state": "garbage"},
        headers=auth_headers,
        follow_redirects=False,
    )
    assert resp.status_code == 302
    assert "calendar_sync_status=invalid_state" in resp.headers["location"]


@pytest.mark.asyncio
async def test_callback_provider_error_param_redirects_with_error(
    client, auth_headers, test_clinic, configured_google
):
    resp = await client.get(
        "/api/v1/calendar_sync/google/callback",
        params={"error": "access_denied"},
        headers=auth_headers,
        follow_redirects=False,
    )
    assert resp.status_code == 302
    assert "calendar_sync_status=error" in resp.headers["location"]


@pytest.mark.asyncio
async def test_callback_state_minted_for_another_user_is_rejected(
    client, auth_headers, test_clinic, configured_google
):
    """A state token minted for a different user must not be honored even
    if the current request is otherwise authenticated — defense in depth
    against swapping the state param between two logged-in sessions."""
    from uuid import uuid4

    state = sign_state(clinic_id=test_clinic.id, user_id=uuid4(), provider="google")
    resp = await client.get(
        "/api/v1/calendar_sync/google/callback",
        params={"code": "auth-code", "state": state},
        headers=auth_headers,
        follow_redirects=False,
    )
    assert "calendar_sync_status=invalid_state" in resp.headers["location"]


@pytest.mark.asyncio
async def test_disconnect_404_when_never_connected(client, auth_headers, test_clinic):
    resp = await client.delete("/api/v1/calendar_sync/google/connection", headers=auth_headers)
    assert resp.status_code == 404


@pytest.mark.asyncio
async def test_disconnect_after_connect(client, auth_headers, test_clinic, configured_google):
    me = await client.get("/api/v1/auth/me", headers=auth_headers)
    user_id = me.json()["data"]["user"]["id"]
    state = sign_state(clinic_id=test_clinic.id, user_id=user_id, provider="google")
    await client.get(
        "/api/v1/calendar_sync/google/callback",
        params={"code": "auth-code", "state": state},
        headers=auth_headers,
        follow_redirects=False,
    )

    resp = await client.delete("/api/v1/calendar_sync/google/connection", headers=auth_headers)
    assert resp.status_code == 200, resp.text
    assert resp.json()["data"]["status"] == "disconnected"
