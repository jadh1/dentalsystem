"""Integration-health contributor for copilot (B24).

Owns the ``copilot`` entry (the LLM provider connection — OpenRouter or
whichever ``provider`` is configured, not a messaging channel). Reads
``CopilotSettings`` directly rather than through
``CopilotSettingsService.get_or_create`` — a health check must never
have the side effect of creating a settings row for a clinic that never
configured one.
"""

from __future__ import annotations

from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.integrations.types import IntegrationHealthStatus

from .models import CopilotSettings


async def copilot_integration_health(db: AsyncSession, clinic_id: UUID) -> IntegrationHealthStatus:
    settings = await db.get(CopilotSettings, clinic_id)
    configured = settings is not None and settings.has_api_key
    # provider_usage_* only means anything for OpenRouter (the live /key
    # check) — for a direct openai/anthropic key it stays perpetually
    # unset even on a perfectly healthy connection (module CLAUDE.md),
    # so it must never be read as a verification signal for those.
    is_openrouter = configured and settings.provider == "openrouter"

    if not configured:
        state = "not_configured"
        detail = "No API key configured for the AI copilot."
        verified = None
        last_activity_at = None
    elif is_openrouter and settings.provider_usage_sync_error:
        state = "degraded"
        detail = (
            f"Configured, but the last usage check failed: {settings.provider_usage_sync_error}"
        )
        verified = bool(settings.provider_usage_synced_at)
        last_activity_at = settings.provider_usage_synced_at
    else:
        state = "ok"
        detail = f"Connected via {settings.provider}."
        verified = bool(settings.provider_usage_synced_at) if is_openrouter else None
        last_activity_at = settings.provider_usage_synced_at if is_openrouter else None

    return IntegrationHealthStatus(
        channel="copilot",
        display_name="AI Copilot",
        state=state,
        configured=configured,
        verified=verified,
        detail=detail,
        last_activity_at=last_activity_at,
        counts=None,
    )
