"""Google Calendar API v3 adapter.

Real, documented endpoints (no invented fields):

- Consent screen:  GET  https://accounts.google.com/o/oauth2/v2/auth
- Token exchange:  POST https://oauth2.googleapis.com/token
- List calendars:  GET  https://www.googleapis.com/calendar/v3/users/me/calendarList
- Create event:    POST https://www.googleapis.com/calendar/v3/calendars/{calendarId}/events
- Update event:    PATCH https://www.googleapis.com/calendar/v3/calendars/{calendarId}/events/{eventId}
- Delete event:    DELETE https://www.googleapis.com/calendar/v3/calendars/{calendarId}/events/{eventId}

``access_type=offline&prompt=consent`` on the auth URL is required to get a
refresh token back on *every* consent (Google only returns one on the
user's very first grant otherwise).

httpx only, one ``AsyncClient`` per call with a timeout — same shape as
``whatsapp_kapso/client.py`` and ``integrations/client.py``. No real
network call is made by this module's own test suite; every test mocks
these calls (monkeypatch or ``httpx.MockTransport``).
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from urllib.parse import urlencode

import httpx

from app.config import settings

from .base import (
    CalendarAuthError,
    CalendarEventAlreadyExistsError,
    CalendarEventData,
    CalendarInfo,
    CalendarProviderAdapter,
    CalendarProviderAdapterError,
    TokenRefreshResult,
)

AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_URL = "https://oauth2.googleapis.com/token"  # noqa: S105 - not a secret, a public endpoint
API_BASE = "https://www.googleapis.com/calendar/v3"
SCOPES = (
    "https://www.googleapis.com/auth/calendar.events",
    "https://www.googleapis.com/auth/calendar.calendarlist.readonly",
)
SCOPE = " ".join(SCOPES)
_TIMEOUT = 15.0


def _raise_for_status(resp: httpx.Response, *, conflict_as_exists: bool = False) -> None:
    if resp.status_code in (401, 403):
        raise CalendarAuthError(
            f"Google Calendar returned HTTP {resp.status_code}: {resp.text[:500]}"
        )
    # 409/400 duplicate-ID on a client-id'd create — only reinterpreted
    # here, where the caller has verified it actually asked for this
    # (conflict_as_exists=True); every other call site keeps the plain,
    # generic error for a 409 it never expected.
    if conflict_as_exists and resp.status_code in (400, 409) and "duplicate" in resp.text.lower():
        raise CalendarEventAlreadyExistsError(
            f"Google Calendar reports the event id already exists: {resp.text[:500]}"
        )
    if resp.status_code >= 400:
        raise CalendarProviderAdapterError(
            f"Google Calendar returned HTTP {resp.status_code}: {resp.text[:500]}"
        )


async def _request(
    method: str, url: str, *, conflict_as_exists: bool = False, **kwargs
) -> httpx.Response:
    try:
        async with httpx.AsyncClient(timeout=_TIMEOUT) as client:
            resp = await client.request(method, url, **kwargs)
    except httpx.HTTPError as exc:
        raise CalendarProviderAdapterError(f"HTTP error talking to Google Calendar: {exc}") from exc
    _raise_for_status(resp, conflict_as_exists=conflict_as_exists)
    return resp


def _event_body(event: CalendarEventData) -> dict:
    return {
        "summary": event.summary,
        "description": event.description,
        "start": {"dateTime": event.start_time.isoformat(), "timeZone": event.timezone},
        "end": {"dateTime": event.end_time.isoformat(), "timeZone": event.timezone},
    }


class GoogleCalendarAdapter(CalendarProviderAdapter):
    provider = "google"
    # Verified, not assumed (see base.py's docstring + this module's own
    # research record): events.insert documents a caller-chosen `id`
    # (base32hex, 5-1024 chars, unique per calendar).
    supports_client_event_id = True

    def build_authorization_url(self, *, state: str, redirect_uri: str) -> str:
        params = {
            "client_id": settings.GOOGLE_CALENDAR_CLIENT_ID,
            "redirect_uri": redirect_uri,
            "response_type": "code",
            "scope": SCOPE,
            "access_type": "offline",
            "prompt": "consent",
            "state": state,
        }
        return f"{AUTH_URL}?{urlencode(params)}"

    async def exchange_code(self, *, code: str, redirect_uri: str) -> TokenRefreshResult:
        resp = await _request(
            "POST",
            TOKEN_URL,
            data={
                "client_id": settings.GOOGLE_CALENDAR_CLIENT_ID,
                "client_secret": settings.GOOGLE_CALENDAR_CLIENT_SECRET,
                "code": code,
                "grant_type": "authorization_code",
                "redirect_uri": redirect_uri,
            },
        )
        return self._parse_token_response(resp.json())

    async def refresh_access_token(self, *, refresh_token: str) -> TokenRefreshResult:
        resp = await _request(
            "POST",
            TOKEN_URL,
            data={
                "client_id": settings.GOOGLE_CALENDAR_CLIENT_ID,
                "client_secret": settings.GOOGLE_CALENDAR_CLIENT_SECRET,
                "refresh_token": refresh_token,
                "grant_type": "refresh_token",
            },
        )
        return self._parse_token_response(resp.json())

    @staticmethod
    def _parse_token_response(data: dict) -> TokenRefreshResult:
        expires_in = int(data.get("expires_in", 3600))
        return TokenRefreshResult(
            access_token=data["access_token"],
            expires_at=datetime.now(UTC).replace(microsecond=0) + timedelta(seconds=expires_in),
            # Google omits `refresh_token` on a refresh-token-grant response
            # (it only issues one at initial consent) — None means "keep
            # the one already stored".
            refresh_token=data.get("refresh_token"),
        )

    async def list_calendars(self, *, access_token: str) -> list[CalendarInfo]:
        resp = await _request(
            "GET",
            f"{API_BASE}/users/me/calendarList",
            headers={"Authorization": f"Bearer {access_token}"},
        )
        data = resp.json()
        return [
            CalendarInfo(
                id=item["id"],
                summary=item.get("summary", item["id"]),
                is_primary=bool(item.get("primary", False)),
            )
            for item in data.get("items", [])
        ]

    async def create_event(
        self,
        *,
        access_token: str,
        calendar_id: str,
        event: CalendarEventData,
        event_id: str | None = None,
        transaction_id: str | None = None,
    ) -> str:
        # transaction_id: no equivalent concept — Google's own
        # caller-chosen `id` already serves this purpose more strongly
        # (supports_client_event_id). Accepted for interface
        # compatibility only, never used.
        body = _event_body(event)
        if event_id is not None:
            body["id"] = event_id
        resp = await _request(
            "POST",
            f"{API_BASE}/calendars/{calendar_id}/events",
            headers={"Authorization": f"Bearer {access_token}"},
            json=body,
            conflict_as_exists=event_id is not None,
        )
        return resp.json()["id"]

    async def get_event(
        self, *, access_token: str, calendar_id: str, external_event_id: str
    ) -> CalendarEventData | None:
        """Reconciliation lookup (bug A2 closure) — only called after a
        CalendarEventAlreadyExistsError, to confirm and adopt the event
        that's already there rather than creating a second one."""
        try:
            resp = await _request(
                "GET",
                f"{API_BASE}/calendars/{calendar_id}/events/{external_event_id}",
                headers={"Authorization": f"Bearer {access_token}"},
            )
        except CalendarProviderAdapterError as exc:
            if "404" in str(exc):
                return None
            raise
        data = resp.json()
        start = data.get("start", {})
        end = data.get("end", {})
        return CalendarEventData(
            summary=data.get("summary", ""),
            description=data.get("description", ""),
            start_time=datetime.fromisoformat(start["dateTime"]),
            end_time=datetime.fromisoformat(end["dateTime"]),
            timezone=start.get("timeZone", "UTC"),
        )

    async def update_event(
        self,
        *,
        access_token: str,
        calendar_id: str,
        external_event_id: str,
        event: CalendarEventData,
    ) -> None:
        await _request(
            "PATCH",
            f"{API_BASE}/calendars/{calendar_id}/events/{external_event_id}",
            headers={"Authorization": f"Bearer {access_token}"},
            json=_event_body(event),
        )

    async def delete_event(
        self, *, access_token: str, calendar_id: str, external_event_id: str
    ) -> None:
        try:
            await _request(
                "DELETE",
                f"{API_BASE}/calendars/{calendar_id}/events/{external_event_id}",
                headers={"Authorization": f"Bearer {access_token}"},
            )
        except CalendarProviderAdapterError as exc:
            # Google returns 410 Gone for an event already deleted on the
            # provider side (e.g. deleted manually by the user) — that is
            # the outcome we wanted, not a failure.
            if "410" not in str(exc):
                raise
