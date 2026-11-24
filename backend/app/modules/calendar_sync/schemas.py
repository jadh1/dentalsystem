"""Pydantic V2 schemas for calendar_sync's HTTP surface."""

from __future__ import annotations

from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, ConfigDict


class CalendarConnectionResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    provider: str
    status: str
    external_calendar_id: str | None
    last_synced_at: datetime | None
    last_error: str | None
    created_at: datetime


class ProviderSettingsResponse(BaseModel):
    """One provider's state for the current staff member, in the current clinic."""

    provider: str
    configured: bool  # instance has GOOGLE_*/MICROSOFT_* client credentials set
    connection: CalendarConnectionResponse | None = None


class CalendarSyncSettingsResponse(BaseModel):
    providers: list[ProviderSettingsResponse]
