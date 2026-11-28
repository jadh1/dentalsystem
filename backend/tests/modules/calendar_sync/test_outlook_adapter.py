"""OutlookCalendarAdapter: real Microsoft Graph request/response shaping.

Same mocking convention as test_google_adapter.py: monkeypatch the
module's `_request` helper for most cases, one deeper test drives a real
`httpx.MockTransport`. No real network call anywhere in this file.
"""

from __future__ import annotations

from datetime import UTC, datetime

import httpx
import pytest

from app.config import settings
from app.modules.calendar_sync.adapters import outlook as outlook_adapter
from app.modules.calendar_sync.adapters.base import CalendarAuthError, CalendarEventData
from app.modules.calendar_sync.adapters.outlook import OutlookCalendarAdapter

EVENT = CalendarEventData(
    summary="Cleaning",
    description="Dentisflow appointment",
    start_time=datetime(2026, 12, 1, 10, 0, tzinfo=UTC),
    end_time=datetime(2026, 12, 1, 10, 30, tzinfo=UTC),
)


def test_build_authorization_url_uses_tenant(monkeypatch):
    monkeypatch.setattr(settings, "MICROSOFT_CALENDAR_CLIENT_ID", "client-456")
    monkeypatch.setattr(settings, "MICROSOFT_CALENDAR_TENANT", "contoso-tenant")
    url = OutlookCalendarAdapter().build_authorization_url(
        state="xyz", redirect_uri="https://example.com/cb"
    )
    assert url.startswith("https://login.microsoftonline.com/contoso-tenant/oauth2/v2.0/authorize?")
    assert "client_id=client-456" in url
    assert "state=xyz" in url
    assert "offline_access" in url


def test_build_authorization_url_defaults_to_common_tenant(monkeypatch):
    monkeypatch.setattr(settings, "MICROSOFT_CALENDAR_TENANT", "")
    url = OutlookCalendarAdapter().build_authorization_url(
        state="s", redirect_uri="https://example.com/cb"
    )
    assert url.startswith("https://login.microsoftonline.com/common/oauth2/v2.0/authorize?")


@pytest.mark.asyncio
async def test_exchange_code_parses_tokens(monkeypatch):
    async def fake_request(method, url, **kwargs):
        assert method == "POST"
        assert kwargs["data"]["grant_type"] == "authorization_code"
        return httpx.Response(
            200, json={"access_token": "AT1", "refresh_token": "RT1", "expires_in": 3600}
        )

    monkeypatch.setattr(outlook_adapter, "_request", fake_request)
    result = await OutlookCalendarAdapter().exchange_code(
        code="auth-code", redirect_uri="https://example.com/cb"
    )
    assert result.access_token == "AT1"
    assert result.refresh_token == "RT1"


@pytest.mark.asyncio
async def test_refresh_access_token_rotates_refresh_token(monkeypatch):
    """Unlike Google, Graph's v2 endpoint rotates the refresh token on
    every refresh — the adapter must always carry the new one through."""

    async def fake_request(method, url, **kwargs):
        assert kwargs["data"]["grant_type"] == "refresh_token"
        return httpx.Response(
            200, json={"access_token": "AT2", "refresh_token": "RT2", "expires_in": 3600}
        )

    monkeypatch.setattr(outlook_adapter, "_request", fake_request)
    result = await OutlookCalendarAdapter().refresh_access_token(refresh_token="RT1")
    assert result.access_token == "AT2"
    assert result.refresh_token == "RT2"


@pytest.mark.asyncio
async def test_list_calendars_marks_default(monkeypatch):
    async def fake_request(method, url, **kwargs):
        assert url == f"{outlook_adapter.GRAPH_BASE}/me/calendars"
        return httpx.Response(
            200,
            json={
                "value": [
                    {"id": "cal1", "name": "Calendar", "isDefaultCalendar": True},
                    {"id": "cal2", "name": "Birthdays"},
                ]
            },
        )

    monkeypatch.setattr(outlook_adapter, "_request", fake_request)
    calendars = await OutlookCalendarAdapter().list_calendars(access_token="AT")
    assert len(calendars) == 2
    default = next(c for c in calendars if c.is_primary)
    assert default.id == "cal1"


@pytest.mark.asyncio
async def test_create_event_posts_to_calendar_events(monkeypatch):
    captured = {}

    async def fake_request(method, url, **kwargs):
        captured["method"] = method
        captured["url"] = url
        captured["json"] = kwargs["json"]
        return httpx.Response(201, json={"id": "AAMk..."})

    monkeypatch.setattr(outlook_adapter, "_request", fake_request)
    external_id = await OutlookCalendarAdapter().create_event(
        access_token="AT", calendar_id="cal1", event=EVENT
    )
    assert external_id == "AAMk..."
    assert captured["method"] == "POST"
    assert captured["url"] == f"{outlook_adapter.GRAPH_BASE}/me/calendars/cal1/events"
    assert captured["json"]["subject"] == "Cleaning"
    assert captured["json"]["body"]["contentType"] == "text"


@pytest.mark.asyncio
async def test_create_event_with_transaction_id_includes_it_in_body(monkeypatch):
    """Closure pass: transactionId is a real, documented Event property
    (https://learn.microsoft.com/en-us/graph/api/resources/event) whose
    stated purpose is exactly client-retry dedup — must reach the
    request body verbatim when supplied."""
    captured = {}

    async def fake_request(method, url, **kwargs):
        captured["json"] = kwargs["json"]
        return httpx.Response(201, json={"id": "AAMk...", "transactionId": "txn-123"})

    monkeypatch.setattr(outlook_adapter, "_request", fake_request)
    await OutlookCalendarAdapter().create_event(
        access_token="AT", calendar_id="cal1", event=EVENT, transaction_id="txn-123"
    )
    assert captured["json"]["transactionId"] == "txn-123"


@pytest.mark.asyncio
async def test_create_event_without_transaction_id_omits_it(monkeypatch):
    """Every existing caller passes nothing and must be unaffected."""
    captured = {}

    async def fake_request(method, url, **kwargs):
        captured["json"] = kwargs["json"]
        return httpx.Response(201, json={"id": "AAMk..."})

    monkeypatch.setattr(outlook_adapter, "_request", fake_request)
    await OutlookCalendarAdapter().create_event(access_token="AT", calendar_id="cal1", event=EVENT)
    assert "transactionId" not in captured["json"]


@pytest.mark.asyncio
async def test_update_and_delete_address_event_by_id_not_calendar(monkeypatch):
    """Graph's update/delete for an event address `/me/events/{id}`
    directly — `calendar_id` is accepted on the adapter signature for
    symmetry with Google/create but Graph's own docs don't need it on
    these two calls."""
    captured = []

    async def fake_request(method, url, **kwargs):
        captured.append((method, url))
        return httpx.Response(200, json={})

    monkeypatch.setattr(outlook_adapter, "_request", fake_request)
    await OutlookCalendarAdapter().update_event(
        access_token="AT", calendar_id="cal1", external_event_id="evt_1", event=EVENT
    )
    await OutlookCalendarAdapter().delete_event(
        access_token="AT", calendar_id="cal1", external_event_id="evt_1"
    )
    assert captured[0] == ("PATCH", f"{outlook_adapter.GRAPH_BASE}/me/events/evt_1")
    assert captured[1] == ("DELETE", f"{outlook_adapter.GRAPH_BASE}/me/events/evt_1")


def test_403_maps_to_auth_error():
    resp = httpx.Response(403, json={"error": {"code": "Forbidden"}})
    with pytest.raises(CalendarAuthError):
        outlook_adapter._raise_for_status(resp)


@pytest.mark.asyncio
async def test_create_event_request_shape_over_mock_transport(monkeypatch):
    seen: dict = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["method"] = request.method
        seen["url"] = str(request.url)
        seen["authorization"] = request.headers.get("authorization")
        import json as _json

        seen["body"] = _json.loads(request.content)
        return httpx.Response(201, json={"id": "evt_graph_1"})

    real_async_client = httpx.AsyncClient

    def fake_async_client(*, timeout):
        return real_async_client(transport=httpx.MockTransport(handler))

    monkeypatch.setattr(outlook_adapter.httpx, "AsyncClient", fake_async_client)

    external_id = await OutlookCalendarAdapter().create_event(
        access_token="secret-token", calendar_id="cal1", event=EVENT
    )

    assert external_id == "evt_graph_1"
    assert seen["method"] == "POST"
    assert seen["url"] == f"{outlook_adapter.GRAPH_BASE}/me/calendars/cal1/events"
    assert seen["authorization"] == "Bearer secret-token"
    assert seen["body"]["subject"] == "Cleaning"
