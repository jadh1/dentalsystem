"""Provider-agnostic contract every calendar adapter implements.

Mirrors the shape of ``whatsapp_kapso``'s ``KapsoAdapter``/``client.py``
split: a small dataclass payload in, a thin typed result out, errors
mapped to one exception hierarchy so callers (``tasks.py``) never branch
on provider-specific exception types.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass
from datetime import datetime


@dataclass(frozen=True)
class CalendarEventData:
    """Provider-agnostic projection of one appointment onto a calendar event.

    Built by ``service.py`` from the live ``agenda.Appointment`` row (never
    from a stale event payload) immediately before the adapter call, so the
    external event always reflects the appointment's current fields.
    """

    summary: str
    description: str
    start_time: datetime  # timezone-aware, UTC
    end_time: datetime  # timezone-aware, UTC
    timezone: str = "UTC"


@dataclass(frozen=True)
class TokenRefreshResult:
    """Result of an OAuth code exchange or refresh-token call."""

    access_token: str
    expires_at: datetime
    # Some providers (Google, on first consent) return a refresh token
    # only once; Microsoft's v2 endpoint rotates it on every refresh.
    # ``None`` means "unchanged — keep the stored one".
    refresh_token: str | None = None


@dataclass(frozen=True)
class CalendarInfo:
    """One calendar the connected account can write to (connect-time probe)."""

    id: str
    summary: str
    is_primary: bool = False


class CalendarProviderAdapterError(Exception):
    """Any failure talking to the provider (transport error or non-2xx)."""


class CalendarAuthError(CalendarProviderAdapterError):
    """Token invalid/expired/revoked. Caller marks the connection ``error``
    rather than silently retrying with a token that will never work."""


class CalendarEventAlreadyExistsError(CalendarProviderAdapterError):
    """``create_event(event_id=...)`` was called with an id the provider
    already has (bug A2 closure's durable-identity design). Raised only
    by a provider with ``supports_client_event_id = True`` — a genuine
    duplicate-id conflict, not a generic transport/HTTP failure, so the
    dispatcher can reconcile (fetch + adopt the existing event) instead
    of treating it as an ordinary error to retry."""


class CalendarProviderAdapter(ABC):
    """Real REST wire contract for one external calendar provider.

    No DB, no model imports — every method takes plain strings (tokens,
    ids) and returns plain strings/dataclasses, which is what makes these
    adapters trivially unit-testable against mocked HTTP.
    """

    provider: str

    # Closure pass (bug A2's calendar_sync instance): True when this
    # provider lets the caller specify the event's own ``id`` on create,
    # verified against each provider's real, documented capability
    # rather than assumed universal — Google Calendar's events.insert
    # does (base32hex, 5-1024 chars, unique per calendar); Microsoft
    # Graph's Events API does not document any equivalent, and its own
    # extensibility docs state custom/open extensions "aren't ...
    # filterable", so no reliable provider-side reconciliation exists
    # for Outlook either. A provider with this False must never be
    # treated as exactly-once — an ambiguous create for it is handled
    # by the dispatcher's `needs_reconciliation` fallback, not retried
    # blindly.
    supports_client_event_id: bool = False

    # Closure-pass correction: Microsoft Graph's Event resource has a
    # real, documented `transactionId` property — verified via
    # https://learn.microsoft.com/en-us/graph/api/resources/event (its
    # own words): "A custom identifier specified by a client app for
    # the server to avoid redundant POST operations in case of client
    # retries to create the same event. It's useful when low network
    # connectivity causes the client to time out before receiving a
    # response from the server for the client's prior create-event
    # request." This is a different mechanism from
    # ``supports_client_event_id`` (Google: the id itself is the
    # identity, conflict-checkable via get_event) — transactionId is a
    # dedup *hint* the server is documented to act on, not a resource
    # identifier we can later query by. **Not verified against a live
    # account this pass**: Microsoft's own docs state the purpose
    # unambiguously but do not spell out the exact retry response
    # contract (e.g. whether a retry transparently returns the original
    # event or under what conditions it might not) — disclosed, not
    # assumed.
    supports_transaction_id: bool = False

    async def get_event(
        self, *, access_token: str, calendar_id: str, external_event_id: str
    ) -> CalendarEventData | None:
        """Fetch an event by id, or None if it doesn't exist (404).

        Only meaningful — and only implemented — for a provider where
        ``supports_client_event_id`` is True: that's what makes "does an
        event with this id already exist" a real reconciliation
        question rather than a guess. The default raises, so a provider
        that never overrides it (because it has no client-id capability
        to reconcile against) fails loudly if ever called by mistake,
        rather than silently returning None.
        """
        raise NotImplementedError(f"{self.provider} does not support event reconciliation")

    # ------------------------------------------------------------------ OAuth
    @abstractmethod
    def build_authorization_url(self, *, state: str, redirect_uri: str) -> str:
        """Build the provider's consent-screen URL for the connect step."""

    @abstractmethod
    async def exchange_code(self, *, code: str, redirect_uri: str) -> TokenRefreshResult:
        """Exchange an OAuth authorization code for an access/refresh token pair."""

    @abstractmethod
    async def refresh_access_token(self, *, refresh_token: str) -> TokenRefreshResult:
        """Use a stored refresh token to obtain a fresh access token."""

    # --------------------------------------------------------------- Calendar
    @abstractmethod
    async def list_calendars(self, *, access_token: str) -> list[CalendarInfo]:
        """List calendars the connected account can write to.

        Called once right after ``exchange_code`` succeeds — the "real
        provider call" that turns a token exchange into an honest
        ``connected`` status, per the project's verify-before-claiming
        pattern (``KapsoSettingsPage``/``TelephonySettingsPage``).
        """

    @abstractmethod
    async def create_event(
        self,
        *,
        access_token: str,
        calendar_id: str,
        event: CalendarEventData,
        event_id: str | None = None,
        transaction_id: str | None = None,
    ) -> str:
        """Create an event on the external calendar. Returns its external id.

        ``event_id``: a caller-chosen stable id, only meaningful when
        ``supports_client_event_id`` is True (Google) — every existing
        caller passes nothing and is unaffected. An implementation that
        receives this and finds the id already taken must raise
        ``CalendarEventAlreadyExistsError`` (not a generic
        ``CalendarProviderAdapterError``) so the dispatcher can tell a
        genuine duplicate-id conflict apart from any other failure.

        ``transaction_id``: a caller-chosen dedup hint, only meaningful
        when ``supports_transaction_id`` is True (Outlook) — passed
        through verbatim; the server is documented to use it to avoid
        creating a redundant event on a client retry. Unlike
        ``event_id``, this is never used to look the event up again —
        trust in its effect is the provider's documented behavior, not
        this codebase's own verification.
        """

    @abstractmethod
    async def update_event(
        self,
        *,
        access_token: str,
        calendar_id: str,
        external_event_id: str,
        event: CalendarEventData,
    ) -> None:
        """Update an existing external event in place."""

    @abstractmethod
    async def delete_event(
        self, *, access_token: str, calendar_id: str, external_event_id: str
    ) -> None:
        """Delete an external event (appointment cancelled)."""
