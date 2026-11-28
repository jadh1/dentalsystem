"""GoogleCalendarAdapter: real Calendar API v3 request/response shaping.

No real network call anywhere in this file. Most tests monkeypatch the
module's own `_request` helper (this repo's existing convention — see
`whatsapp_kapso`'s `client.send_message` monkeypatching — no `respx`
dependency exists here). One test (`test_create_event_request_shape`)
goes a level deeper and swaps `httpx.AsyncClient` for one backed by
`httpx.MockTransport`, asserting the exact method/URL/headers/JSON body
Dentisflow would send a real Google server.
"""

from __future__ import annotations

from datetime import UTC, datetime
from urllib.parse import parse_qs, urlparse

import httpx
import pytest

from app.config import settings
from app.modules.calendar_sync.adapters import google as google_adapter
from app.modules.calendar_sync.adapters.base import (
    CalendarAuthError,
    CalendarEventData,
    CalendarProviderAdapterError,
)
from app.modules.calendar_sync.adapters.google import GoogleCalendarAdapter

EVENT = CalendarEventData(
    summary="Cleaning",
    description="Dentisflow appointment",
    start_time=datetime(2026, 12, 1, 10, 0, tzinfo=UTC),
    end_time=datetime(2026, 12, 1, 10, 30, tzinfo=UTC),
)


def test_build_authorization_url_contains_required_params(monkeypatch):
    monkeypatch.setattr(settings, "GOOGLE_CALENDAR_CLIENT_ID", "client-123")
    url = GoogleCalendarAdapter().build_authorization_url(
        state="abc", redirect_uri="https://example.com/cb"
    )
    assert url.startswith("https://accounts.google.com/o/oauth2/v2/auth?")
    assert "client_id=client-123" in url
    assert "state=abc" in url
    assert "access_type=offline" in url
    assert "prompt=consent" in url
    scopes = set(parse_qs(urlparse(url).query)["scope"][0].split())
    assert scopes == {
        "https://www.googleapis.com/auth/calendar.events",
        "https://www.googleapis.com/auth/calendar.calendarlist.readonly",
    }


@pytest.mark.asyncio
async def test_exchange_code_parses_tokens(monkeypatch):
    async def fake_request(method, url, **kwargs):
        assert method == "POST"
        assert url == google_adapter.TOKEN_URL
        assert kwargs["data"]["grant_type"] == "authorization_code"
        assert kwargs["data"]["code"] == "auth-code"
        return httpx.Response(
            200,
            json={"access_token": "AT1", "refresh_token": "RT1", "expires_in": 3600},
        )

    monkeypatch.setattr(google_adapter, "_request", fake_request)
    result = await GoogleCalendarAdapter().exchange_code(
        code="auth-code", redirect_uri="https://example.com/cb"
    )
    assert result.access_token == "AT1"
    assert result.refresh_token == "RT1"
    assert result.expires_at > datetime.now(UTC)


@pytest.mark.asyncio
async def test_refresh_access_token_without_new_refresh_token(monkeypatch):
    async def fake_request(method, url, **kwargs):
        assert kwargs["data"]["grant_type"] == "refresh_token"
        return httpx.Response(200, json={"access_token": "AT2", "expires_in": 3600})

    monkeypatch.setattr(google_adapter, "_request", fake_request)
    result = await GoogleCalendarAdapter().refresh_access_token(refresh_token="RT1")
    assert result.access_token == "AT2"
    assert result.refresh_token is None  # "keep what's stored" signal


@pytest.mark.asyncio
async def test_list_calendars_marks_primary(monkeypatch):
    async def fake_request(method, url, **kwargs):
        assert url == f"{google_adapter.API_BASE}/users/me/calendarList"
        return httpx.Response(
            200,
            json={
                "items": [
                    {"id": "work@group", "summary": "Work"},
                    {"id": "me@example.com", "summary": "Primary", "primary": True},
                ]
            },
        )

    monkeypatch.setattr(google_adapter, "_request", fake_request)
    calendars = await GoogleCalendarAdapter().list_calendars(access_token="AT")
    assert len(calendars) == 2
    primary = next(c for c in calendars if c.is_primary)
    assert primary.id == "me@example.com"


@pytest.mark.asyncio
async def test_create_event_returns_external_id(monkeypatch):
    captured = {}

    async def fake_request(method, url, **kwargs):
        captured["method"] = method
        captured["url"] = url
        captured["json"] = kwargs["json"]
        return httpx.Response(200, json={"id": "evt_123"})

    monkeypatch.setattr(google_adapter, "_request", fake_request)
    external_id = await GoogleCalendarAdapter().create_event(
        access_token="AT", calendar_id="primary", event=EVENT
    )
    assert external_id == "evt_123"
    assert captured["method"] == "POST"
    assert captured["url"] == f"{google_adapter.API_BASE}/calendars/primary/events"
    assert captured["json"]["summary"] == "Cleaning"
    assert captured["json"]["start"]["dateTime"] == EVENT.start_time.isoformat()


@pytest.mark.asyncio
async def test_create_event_with_client_id_includes_id_in_body(monkeypatch):
    """Bug A2 closure: a caller-chosen id (the durable operation identity
    established before the external call) must reach Google's events.insert
    verbatim, per its documented caller-chosen-id support."""
    captured = {}

    async def fake_request(method, url, *, conflict_as_exists=False, **kwargs):
        captured["json"] = kwargs["json"]
        captured["conflict_as_exists"] = conflict_as_exists
        return httpx.Response(200, json={"id": "my-chosen-id"})

    monkeypatch.setattr(google_adapter, "_request", fake_request)
    external_id = await GoogleCalendarAdapter().create_event(
        access_token="AT", calendar_id="primary", event=EVENT, event_id="my-chosen-id"
    )
    assert external_id == "my-chosen-id"
    assert captured["json"]["id"] == "my-chosen-id"
    assert captured["conflict_as_exists"] is True


@pytest.mark.asyncio
async def test_create_event_duplicate_client_id_raises_already_exists(monkeypatch):
    """A 409 naming the id as a duplicate must surface as the specific
    reconciliation-triggering exception, not a generic adapter error."""
    from app.modules.calendar_sync.adapters.base import CalendarEventAlreadyExistsError

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(409, text='{"error": "duplicate resource id"}')

    real_async_client = httpx.AsyncClient

    def fake_async_client(*, timeout):
        return real_async_client(transport=httpx.MockTransport(handler))

    monkeypatch.setattr(google_adapter.httpx, "AsyncClient", fake_async_client)

    with pytest.raises(CalendarEventAlreadyExistsError):
        await GoogleCalendarAdapter().create_event(
            access_token="AT", calendar_id="primary", event=EVENT, event_id="already-there"
        )


@pytest.mark.asyncio
async def test_get_event_returns_none_on_404(monkeypatch):
    from app.modules.calendar_sync.adapters.base import CalendarProviderAdapterError

    async def fake_request(method, url, **kwargs):
        raise CalendarProviderAdapterError("Google Calendar returned HTTP 404: not found")

    monkeypatch.setattr(google_adapter, "_request", fake_request)
    result = await GoogleCalendarAdapter().get_event(
        access_token="AT", calendar_id="primary", external_event_id="missing"
    )
    assert result is None


@pytest.mark.asyncio
async def test_update_event_calls_patch(monkeypatch):
    captured = {}

    async def fake_request(method, url, **kwargs):
        captured["method"] = method
        captured["url"] = url
        return httpx.Response(200, json={})

    monkeypatch.setattr(google_adapter, "_request", fake_request)
    await GoogleCalendarAdapter().update_event(
        access_token="AT", calendar_id="primary", external_event_id="evt_123", event=EVENT
    )
    assert captured["method"] == "PATCH"
    assert captured["url"].endswith("/calendars/primary/events/evt_123")


@pytest.mark.asyncio
async def test_delete_event_calls_delete(monkeypatch):
    captured = {}

    async def fake_request(method, url, **kwargs):
        captured["method"] = method
        return httpx.Response(204)

    monkeypatch.setattr(google_adapter, "_request", fake_request)
    await GoogleCalendarAdapter().delete_event(
        access_token="AT", calendar_id="primary", external_event_id="evt_123"
    )
    assert captured["method"] == "DELETE"


@pytest.mark.asyncio
async def test_delete_event_tolerates_already_gone(monkeypatch):
    async def fake_request(method, url, **kwargs):
        raise CalendarProviderAdapterError("Google Calendar returned HTTP 410: Gone")

    monkeypatch.setattr(google_adapter, "_request", fake_request)
    # Must NOT raise — 410 means "already deleted", the outcome we wanted.
    await GoogleCalendarAdapter().delete_event(
        access_token="AT", calendar_id="primary", external_event_id="evt_123"
    )


def test_401_maps_to_auth_error():
    resp = httpx.Response(401, json={"error": "invalid_grant"})
    with pytest.raises(CalendarAuthError):
        google_adapter._raise_for_status(resp)


@pytest.mark.asyncio
async def test_create_event_request_shape_over_mock_transport(monkeypatch):
    """Deeper check: swap `httpx.AsyncClient` for one backed by
    `httpx.MockTransport` and assert the exact wire shape — method, URL,
    Authorization header, JSON body — matches Google's real documented
    contract. Still zero real network calls."""
    seen: dict = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["method"] = request.method
        seen["url"] = str(request.url)
        seen["authorization"] = request.headers.get("authorization")
        import json as _json

        seen["body"] = _json.loads(request.content)
        return httpx.Response(200, json={"id": "evt_999"})

    real_async_client = httpx.AsyncClient

    def fake_async_client(*, timeout):
        return real_async_client(transport=httpx.MockTransport(handler))

    monkeypatch.setattr(google_adapter.httpx, "AsyncClient", fake_async_client)

    external_id = await GoogleCalendarAdapter().create_event(
        access_token="secret-token", calendar_id="primary", event=EVENT
    )

    assert external_id == "evt_999"
    assert seen["method"] == "POST"
    assert seen["url"] == f"{google_adapter.API_BASE}/calendars/primary/events"
    assert seen["authorization"] == "Bearer secret-token"
    assert seen["body"]["summary"] == "Cleaning"
    assert seen["body"]["end"]["dateTime"] == EVENT.end_time.isoformat()
