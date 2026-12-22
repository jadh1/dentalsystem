"""GitHub #111 (DF-110): copilot_integration_health's `configured` field
used to require a clinic-level encrypted API key unconditionally, so an
admin who explicitly selected a keyless provider (Ollama) or who relies
on this deployment's own managed/shared credentials (the centrally-funded
OpenRouter architecture) saw "No API key configured" after a perfectly
valid selection. `configured` must now match router.list_providers'
own per-provider precedence: keyless, or a deployment-wide key, or the
clinic's own.
"""

from __future__ import annotations

from uuid import UUID

import pytest

from app.modules.copilot.integration_health import copilot_integration_health
from app.modules.copilot.service import CopilotSettingsService


@pytest.mark.asyncio
async def test_never_touched_settings_reports_not_configured(db_session, test_clinic):
    """No CopilotSettings row at all — unchanged, regression guard
    against the existing test_integration_health.py expectation."""
    health = await copilot_integration_health(db_session, test_clinic.id)
    assert health.state == "not_configured"
    assert health.configured is False


@pytest.mark.asyncio
async def test_keyless_provider_with_no_clinic_key_is_configured(
    db_session, test_clinic, client, auth_headers
):
    me = await client.get("/api/v1/auth/me", headers=auth_headers)
    user_id = UUID(me.json()["data"]["user"]["id"])
    await CopilotSettingsService.update(
        db_session, test_clinic.id, {"provider": "ollama"}, acting_user_id=user_id
    )
    await db_session.commit()

    health = await copilot_integration_health(db_session, test_clinic.id)
    assert health.configured is True
    assert health.state != "not_configured"


@pytest.mark.asyncio
async def test_deployment_managed_openrouter_with_no_clinic_key_is_configured(
    db_session, test_clinic, client, auth_headers, monkeypatch
):
    """A deployment-wide managed OPENROUTER_API_KEY (the centrally-funded
    architecture) must make a clinic that explicitly selected openrouter
    and never added its own key report configured, never "add a key"
    when one already funds every such clinic's requests. Monkeypatched
    rather than relying on the real environment actually having one set
    (same per-test isolation convention as the sibling tests below) —
    this must pass identically whether or not this deployment happens to
    have a real key configured, including in CI, which has none."""
    from app.config import settings as app_settings

    monkeypatch.setattr(
        app_settings, "OPENROUTER_API_KEY", "test-stub-key-never-used-for-a-real-call"
    )
    me = await client.get("/api/v1/auth/me", headers=auth_headers)
    user_id = UUID(me.json()["data"]["user"]["id"])
    await CopilotSettingsService.update(
        db_session, test_clinic.id, {"provider": "openrouter"}, acting_user_id=user_id
    )
    await db_session.commit()

    health = await copilot_integration_health(db_session, test_clinic.id)
    assert health.configured is True


@pytest.mark.asyncio
async def test_key_requiring_provider_with_no_deployment_or_clinic_key_is_not_configured(
    db_session, test_clinic, monkeypatch
):
    """The opposite case must still correctly report not_configured —
    the fix widens recognition, it never papers over a genuinely
    missing required key. Bypasses CopilotSettingsService.update's own
    write-time validation (which already refuses this exact selection)
    to cover a row left stale by a deployment key removed after the
    fact — the health check must re-evaluate current reality, not trust
    whatever passed validation at write time."""
    from app.config import settings as app_settings

    monkeypatch.setattr(app_settings, "OPENAI_API_KEY", "")
    row = await CopilotSettingsService.get_or_create(db_session, test_clinic.id)
    row.provider = "openai"
    row.model = "gpt-4o-mini"
    await db_session.commit()

    health = await copilot_integration_health(db_session, test_clinic.id)
    assert health.configured is False
    assert health.state == "not_configured"


@pytest.mark.asyncio
async def test_clinic_owned_key_still_counts_as_configured(
    db_session, test_clinic, client, auth_headers, monkeypatch
):
    """The pre-existing, correct case — a clinic's own stored key — must
    be unaffected by widening the other two paths."""
    from app.config import settings as app_settings

    monkeypatch.setattr(app_settings, "OPENAI_API_KEY", "")
    me = await client.get("/api/v1/auth/me", headers=auth_headers)
    user_id = UUID(me.json()["data"]["user"]["id"])
    await CopilotSettingsService.update(
        db_session,
        test_clinic.id,
        {"provider": "openai", "api_key": "sk-clinic-owned-key"},
        acting_user_id=user_id,
    )
    await db_session.commit()

    health = await copilot_integration_health(db_session, test_clinic.id)
    assert health.configured is True
