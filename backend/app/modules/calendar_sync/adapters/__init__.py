"""Provider adapters for calendar_sync.

Each adapter wraps one external calendar provider's real, documented REST
contract. Adapters are pure wire + OAuth: no DB access, no business logic —
``service.py``/``tasks.py`` own persistence and orchestration.
"""

from .base import (
    CalendarAuthError,
    CalendarEventAlreadyExistsError,
    CalendarEventData,
    CalendarProviderAdapter,
    CalendarProviderAdapterError,
    TokenRefreshResult,
)
from .google import GoogleCalendarAdapter
from .outlook import OutlookCalendarAdapter

__all__ = [
    "CalendarAuthError",
    "CalendarEventAlreadyExistsError",
    "CalendarEventData",
    "CalendarProviderAdapter",
    "CalendarProviderAdapterError",
    "GoogleCalendarAdapter",
    "OutlookCalendarAdapter",
    "TokenRefreshResult",
    "get_adapter",
]

_ADAPTERS: dict[str, CalendarProviderAdapter] = {
    "google": GoogleCalendarAdapter(),
    "microsoft": OutlookCalendarAdapter(),
}


def get_adapter(provider: str) -> CalendarProviderAdapter:
    try:
        return _ADAPTERS[provider]
    except KeyError:
        raise ValueError(f"Unknown calendar provider: {provider!r}") from None
