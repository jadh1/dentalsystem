"""Microsoft Graph calendar adapter (Outlook / Microsoft 365).

Delegated (user) permissions, not application permissions: a calendar
connection here represents one staff member's own mailbox/calendar, so the
token is scoped to that signed-in user — ``/me/...`` endpoints, never
``/users/{id}/...`` (the latter is the app-permission shape, which would
need admin consent for every mailbox in the tenant and doesn't match
"personal calendar connection").

Real, documented endpoints:

- Consent screen:  GET  https://login.microsoftonline.com/{tenant}/oauth2/v2.0/authorize
- Token endpoint:  POST https://login.microsoftonline.com/{tenant}/oauth2/v2.0/token
- List calendars:  GET  https://graph.microsoft.com/v1.0/me/calendars
- Create event:    POST https://graph.microsoft.com/v1.0/me/calendars/{calendarId}/events
- Update event:    PATCH https://graph.microsoft.com/v1.0/me/events/{eventId}
- Delete event:    DELETE https://graph.microsoft.com/v1.0/me/events/{eventId}

``MICROSOFT_CALENDAR_TENANT`` defaults to ``common`` (both personal
Microsoft accounts and work/school accounts from any Entra tenant); an
operator restricts it to a specific tenant id in ``.env`` if the instance
should only accept one organization.

httpx only, one ``AsyncClient`` per call with a timeout — mirrors
``google.py`` and the rest of the codebase's thin REST clients.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from urllib.parse import urlencode

import httpx

from app.config import settings

from .base import (
    CalendarAuthError,
    CalendarEventData,
    CalendarInfo,
    CalendarProviderAdapter,
    CalendarProviderAdapterError,
    TokenRefreshResult,
)

GRAPH_BASE = "https://graph.microsoft.com/v1.0"
SCOPE = "offline_access Calendars.ReadWrite"
_TIMEOUT = 15.0


def _tenant() -> str:
    return settings.MICROSOFT_CALENDAR_TENANT or "common"


def _auth_url() -> str:
    return f"https://login.microsoftonline.com/{_tenant()}/oauth2/v2.0/authorize"


def _token_url() -> str:
    return f"https://login.microsoftonline.com/{_tenant()}/oauth2/v2.0/token"  # noqa: S105


def _raise_for_status(resp: httpx.Response) -> None:
    if resp.status_code in (401, 403):
        raise CalendarAuthError(
            f"Microsoft Graph returned HTTP {resp.status_code}: {resp.text[:500]}"
        )
    if resp.status_code >= 400:
        raise CalendarProviderAdapterError(
            f"Microsoft Graph returned HTTP {resp.status_code}: {resp.text[:500]}"
        )


async def _request(method: str, url: str, **kwargs) -> httpx.Response:
    try:
        async with httpx.AsyncClient(timeout=_TIMEOUT) as client:
            resp = await client.request(method, url, **kwargs)
    except httpx.HTTPError as exc:
        raise CalendarProviderAdapterError(f"HTTP error talking to Microsoft Graph: {exc}") from exc
    _raise_for_status(resp)
    return resp


def _event_body(event: CalendarEventData) -> dict:
    return {
        "subject": event.summary,
        "body": {"contentType": "text", "content": event.description},
        "start": {"dateTime": event.start_time.isoformat(), "timeZone": event.timezone},
        "end": {"dateTime": event.end_time.isoformat(), "timeZone": event.timezone},
    }


class OutlookCalendarAdapter(CalendarProviderAdapter):
    provider = "microsoft"
    # Verified, not assumed (this module's own research record):
    # the Event resource documents a real transactionId property for
    # exactly this purpose. Unverified against a live account — see
    # base.py's docstring on supports_transaction_id.
    supports_transaction_id = True

    def build_authorization_url(self, *, state: str, redirect_uri: str) -> str:
        params = {
            "client_id": settings.MICROSOFT_CALENDAR_CLIENT_ID,
            "redirect_uri": redirect_uri,
            "response_type": "code",
            "response_mode": "query",
            "scope": SCOPE,
            "state": state,
        }
        return f"{_auth_url()}?{urlencode(params)}"

    async def exchange_code(self, *, code: str, redirect_uri: str) -> TokenRefreshResult:
        resp = await _request(
            "POST",
            _token_url(),
            data={
                "client_id": settings.MICROSOFT_CALENDAR_CLIENT_ID,
                "client_secret": settings.MICROSOFT_CALENDAR_CLIENT_SECRET,
                "code": code,
                "grant_type": "authorization_code",
                "redirect_uri": redirect_uri,
                "scope": SCOPE,
            },
        )
        return self._parse_token_response(resp.json())

    async def refresh_access_token(self, *, refresh_token: str) -> TokenRefreshResult:
        resp = await _request(
            "POST",
            _token_url(),
            data={
                "client_id": settings.MICROSOFT_CALENDAR_CLIENT_ID,
                "client_secret": settings.MICROSOFT_CALENDAR_CLIENT_SECRET,
                "refresh_token": refresh_token,
                "grant_type": "refresh_token",
                "scope": SCOPE,
            },
        )
        return self._parse_token_response(resp.json())

    @staticmethod
    def _parse_token_response(data: dict) -> TokenRefreshResult:
        expires_in = int(data.get("expires_in", 3600))
        return TokenRefreshResult(
            access_token=data["access_token"],
            expires_at=datetime.now(UTC).replace(microsecond=0) + timedelta(seconds=expires_in),
            # The v2 token endpoint rotates the refresh token on every
            # refresh (unlike Google) — always carries a new one.
            refresh_token=data.get("refresh_token"),
        )

    async def list_calendars(self, *, access_token: str) -> list[CalendarInfo]:
        resp = await _request(
            "GET",
            f"{GRAPH_BASE}/me/calendars",
            headers={"Authorization": f"Bearer {access_token}"},
        )
        data = resp.json()
        return [
            CalendarInfo(
                id=item["id"],
                summary=item.get("name", item["id"]),
                is_primary=bool(item.get("isDefaultCalendar", False)),
            )
            for item in data.get("value", [])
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
        # event_id: no caller-chosen `id` is documented for Outlook's
        # Events API — accepted only for interface compatibility, never
        # used. transaction_id: verified, not assumed — the Event
        # resource documents this field for exactly this purpose ("avoid
        # redundant POST operations in case of client retries to create
        # the same event"). Passed through verbatim; trusting the
        # server's documented behavior is this adapter's whole
        # contribution here — this codebase has no way to independently
        # confirm a retry didn't create a duplicate (no filterable
        # identity to check against, per the extensibility research
        # already on record), which is why this is disclosed as
        # unverified rather than claimed as a tested guarantee.
        body = _event_body(event)
        if transaction_id is not None:
            body["transactionId"] = transaction_id
        resp = await _request(
            "POST",
            f"{GRAPH_BASE}/me/calendars/{calendar_id}/events",
            headers={"Authorization": f"Bearer {access_token}"},
            json=body,
        )
        return resp.json()["id"]

    async def update_event(
        self,
        *,
        access_token: str,
        calendar_id: str,
        external_event_id: str,
        event: CalendarEventData,
    ) -> None:
        # Graph update/delete address the event by its own id directly
        # (`/me/events/{id}`) rather than nested under the calendar —
        # a Graph event id is globally unique per mailbox, so `calendar_id`
        # is not needed on these two calls (documented Graph behavior).
        await _request(
            "PATCH",
            f"{GRAPH_BASE}/me/events/{external_event_id}",
            headers={"Authorization": f"Bearer {access_token}"},
            json=_event_body(event),
        )

    async def delete_event(
        self, *, access_token: str, calendar_id: str, external_event_id: str
    ) -> None:
        try:
            await _request(
                "DELETE",
                f"{GRAPH_BASE}/me/events/{external_event_id}",
                headers={"Authorization": f"Bearer {access_token}"},
            )
        except CalendarProviderAdapterError as exc:
            # Graph returns 404 if the event was already removed
            # (e.g. deleted manually on the provider side) — that is the
            # outcome we wanted, not a failure.
            if "404" not in str(exc):
                raise
