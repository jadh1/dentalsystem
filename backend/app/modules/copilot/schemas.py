"""Copilot Pydantic schemas (non-SSE endpoints)."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field


class SessionCreate(BaseModel):
    context: dict[str, Any] = Field(default_factory=dict)


class ConversationResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    title: str | None
    status: str
    provider: str
    model: str
    total_input_tokens: int
    total_output_tokens: int
    created_at: datetime
    updated_at: datetime


class MessageCreate(BaseModel):
    content: str = Field(min_length=1, max_length=8000)


class MessageResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    role: str
    content: list[dict[str, Any]]
    created_at: datetime


class ConfirmRequest(BaseModel):
    decision: Literal["confirm", "reject"]


class SettingsResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    provider: str
    model: str
    # Whether this clinic has its own API key stored for `provider` — never
    # the key itself (Kapso/sms_gateway convention).
    has_api_key: bool
    redaction_enabled: bool
    monthly_token_limit: int | None
    monthly_cost_limit_micro_usd: int | None
    digest_enabled: bool
    digest_hour: int
    digest_recipient_user_ids: list[UUID]
    period_input_tokens: int
    period_output_tokens: int


class ProviderOption(BaseModel):
    name: str
    label: str
    default_model: str
    # Whether this deployment has the provider's API key (or, for Ollama,
    # its base URL) set — never the credential itself. A provider can be
    # registered without being selectable in practice.
    configured: bool


class ProviderUsageResponse(BaseModel):
    """OpenRouter's own live view of the resolved key's usage/limit —
    the key's OWN spending cap, never the account's total credit balance
    (OpenRouter's own distinction). Cached on ``CopilotSettings``, refreshed
    on demand via ``POST /provider-usage/refresh``; this response never
    makes a network call itself.

    ``applicable`` is false for every provider other than ``openrouter`` —
    the frontend should hide the whole panel rather than show zeros.
    ``has_key`` is false when neither the clinic nor the deployment has a
    resolvable OpenRouter key — distinct from a failed live check
    (``sync_error`` set) against a key that does resolve.
    """

    provider: str
    applicable: bool
    has_key: bool
    usage_usd: float | None
    limit_usd: float | None
    limit_remaining_usd: float | None
    is_unlimited: bool | None
    synced_at: datetime | None
    sync_error: str | None


class TestConnectionRequest(BaseModel):
    """Ad-hoc fields test the candidate before it's saved; omitted ones
    fall back to the clinic's currently stored settings/key."""

    provider: str | None = Field(default=None, max_length=20)
    model: str | None = Field(default=None, max_length=100)
    api_key: str | None = Field(default=None, max_length=500)


class TestConnectionResult(BaseModel):
    success: bool
    error: str | None = None


class PendingItem(BaseModel):
    kind: Literal["recall", "budget"]
    id: str
    patient_id: str | None = None
    title: str | None = None
    link: str
    # kind-specific extras (reason/priority for recalls, number/amount for budgets)
    reason: str | None = None
    priority: str | None = None
    number: str | None = None
    amount: float | None = None


class NudgeResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    kind: str
    payload: dict[str, Any]
    created_at: datetime
    expires_at: datetime


class ToolStat(BaseModel):
    tool_name: str
    calls: int
    errors: int


class MetricsResponse(BaseModel):
    window_days: int
    total_tool_calls: int
    failed_tool_calls: int
    error_rate: float
    avg_execution_ms: int
    conversations: int
    top_tools: list[ToolStat]
    period_input_tokens: int
    period_output_tokens: int
    monthly_token_limit: int | None
    token_usage_pct: float | None


class SettingsUpdate(BaseModel):
    provider: str | None = Field(default=None, max_length=20)
    model: str | None = Field(default=None, max_length=100)
    # Write-only: a blank/omitted value leaves the stored key unchanged —
    # there is no "clear" action, same as Kapso's api_key field.
    api_key: str | None = Field(default=None, max_length=500)
    redaction_enabled: bool | None = None
    # ``null`` removes a limit. Zero stops the copilot; a negative value would too.
    monthly_token_limit: int | None = Field(default=None, ge=0)
    monthly_cost_limit_micro_usd: int | None = Field(default=None, ge=0)
    digest_enabled: bool | None = None
    digest_hour: int | None = Field(default=None, ge=0, le=23)
    # v2: full replacement of the recipient list. None = leave unchanged;
    # [] = clear all recipients (effectively mutes the digest).
    digest_recipient_user_ids: list[UUID] | None = None
