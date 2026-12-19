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
from app.core.llm.factory import get_configured_api_key, get_provider_spec

from .models import CopilotSettings


async def copilot_integration_health(db: AsyncSession, clinic_id: UUID) -> IntegrationHealthStatus:
    settings = await db.get(CopilotSettings, clinic_id)
    # GitHub #111 (DF-110): `configured` used to require a clinic-level
    # encrypted key unconditionally — so an admin who explicitly selected
    # a keyless provider (Ollama) or deliberately relies on this
    # deployment's own managed/shared credentials (the centrally-funded
    # OpenRouter architecture, module CLAUDE.md) saw "No API key
    # configured" after a perfectly valid selection, as if they needed
    # to add one. A clinic that has never touched copilot settings at
    # all stays `not_configured` (unchanged) — this only corrects the
    # case where a provider has actually been selected. Mirrors the
    # exact precedence `router.list_providers` already uses per provider
    # option: keyless, or a deployment-wide key, or the clinic's own.
    if settings is None:
        configured = False
    else:
        spec = get_provider_spec(settings.provider)
        configured = (
            (not spec.needs_api_key)
            or bool(get_configured_api_key(spec))
            or settings.has_api_key
        )
    # provider_usage_* only means anything for OpenRouter (the live /key
    # check) — for a direct openai/anthropic key it stays perpetually
    # unset even on a perfectly healthy connection (module CLAUDE.md),
    # so it must never be read as a verification signal for those.
    is_openrouter = configured and settings is not None and settings.provider == "openrouter"

    reason_params: dict[str, str | int] | None = None
    if not configured:
        state = "not_configured"
        reason_code = "copilot.not_configured"
        detail = "No API key configured for the AI copilot."
        verified = None
        last_activity_at = None
    elif is_openrouter and settings.provider_usage_sync_error:
        state = "degraded"
        reason_code = "copilot.degraded_usage_sync_failed"
        # The sync-error text itself is an arbitrary upstream provider
        # error message — never translatable — so it's passed through as
        # a param rather than folded into the reason code. The frontend
        # interpolates it into the translated sentence; `detail` already
        # carries the full English fallback either way.
        reason_params = {"providerError": settings.provider_usage_sync_error}
        detail = (
            f"Configured, but the last usage check failed: {settings.provider_usage_sync_error}"
        )
        verified = bool(settings.provider_usage_synced_at)
        last_activity_at = settings.provider_usage_synced_at
    else:
        state = "ok"
        reason_code = "copilot.ok"
        reason_params = {"provider": settings.provider}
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
        reason_code=reason_code,
        reason_params=reason_params,
        last_activity_at=last_activity_at,
        counts=None,
    )
