"""COPILOT_PROVIDER_DEFAULT must name a provider Dentisflow actually funds.

Root cause of the "AI doesn't work" defect: the deployment-wide default
pointed at ``openai`` while the only credential this platform centrally
funds and forwards everywhere is ``OPENROUTER_API_KEY`` (``.env``,
``docker-compose.yml``, ``docker-compose.prod.yml``). A clinic's very
first Copilot interaction lazy-creates its settings row from this default
(``CopilotSettingsService.get_or_create``) and, with no ``OPENAI_API_KEY``
configured anywhere, that first turn always raised ``LLMConfigError`` no
matter how valid the OpenRouter key sitting right next to it was.
"""

from __future__ import annotations

from uuid import uuid4

import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import Settings
from app.core.auth.models import Clinic, ClinicMembership
from app.modules.copilot.service import CopilotSettingsService


def test_the_default_provider_is_openrouter() -> None:
    """Dentisflow-managed AI is funded through OpenRouter — the default
    provider every brand-new clinic lazy-creates its settings with must
    be the one credential this platform actually forwards everywhere."""
    assert Settings.model_fields["COPILOT_PROVIDER_DEFAULT"].default == "openrouter"


@pytest.mark.asyncio
async def test_a_brand_new_clinic_resolves_openrouter_with_no_manual_configuration(
    db_session: AsyncSession,
) -> None:
    """A clinic that has never touched /settings/integrations/copilot must
    not need a manual DB edit (or any admin action) to land on a provider
    this deployment actually has a credential for."""
    clinic = Clinic(
        id=uuid4(),
        name="Fresh Clinic",
        tax_id=f"B{uuid4().hex[:8]}",
        address={"street": "Nueva", "city": "Madrid"},
        settings={"slot_duration_min": 15},
    )
    db_session.add(clinic)
    await db_session.flush()

    row = await CopilotSettingsService.get_or_create(db_session, clinic.id)

    assert row.provider == "openrouter"


@pytest.mark.asyncio
async def test_settings_endpoint_reports_openrouter_for_a_fresh_clinic(
    client: AsyncClient, auth_headers: dict, test_clinic
) -> None:
    """Same guarantee through the real authenticated HTTP path a clinic
    admin actually hits — not just the service layer."""
    resp = await client.get("/api/v1/copilot/settings", headers=auth_headers)
    assert resp.status_code == 200
    assert resp.json()["data"]["provider"] == "openrouter"


@pytest.mark.asyncio
async def test_existing_explicit_provider_choice_is_never_overridden(
    db_session: AsyncSession, test_clinic
) -> None:
    """A clinic that already configured its own provider/key keeps it —
    the default only ever applies at first-ever creation."""
    await CopilotSettingsService.update(
        db_session, test_clinic.id, {"provider": "anthropic", "api_key": "sk-ant-own-key"}
    )
    await db_session.commit()

    row = await CopilotSettingsService.get_or_create(db_session, test_clinic.id)

    assert row.provider == "anthropic"
