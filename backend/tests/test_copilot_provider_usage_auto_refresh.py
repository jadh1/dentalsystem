"""GitHub #37 (DF-36), CLAUDE.md SC-1 "automatic usage monitoring":
``refresh_all_provider_usage`` periodically calls OpenRouter's own
``/key`` endpoint for every clinic using its own API key, instead of
leaving this entirely to a manual ``POST /provider-usage/refresh``.

The task opens its own sessions via ``async_session_maker``, so test
fixtures must be committed before invoking it (same convention as
``test_copilot_digest.py``).
"""

from __future__ import annotations

from unittest.mock import AsyncMock, patch

import pytest
import pytest_asyncio

from app.core.email.encryption import encrypt_password
from app.database import engine
from app.modules.copilot.provider_usage import OpenRouterKeyInfo
from app.modules.copilot.service import CopilotSettingsService
from app.modules.copilot.tasks import refresh_all_provider_usage


@pytest_asyncio.fixture(autouse=True)
async def _dispose_global_pool():
    await engine.dispose()
    yield
    await engine.dispose()


@pytest.mark.asyncio
async def test_refreshes_only_clinics_with_their_own_openrouter_key(
    db_session, test_clinic
) -> None:
    """The deployment-wide shared key's own balance is a platform-
    aggregate figure — this task must never even attempt to refresh it
    for a managed (no-own-key) clinic. Only an own-key clinic's row
    should ever be touched."""
    row = await CopilotSettingsService.get_or_create(db_session, test_clinic.id)
    row.provider = "openrouter"
    row.api_key_encrypted = encrypt_password("sk-or-v1-the-clinics-own-key")
    await db_session.commit()

    with patch(
        "app.modules.copilot.service.fetch_key_info",
        new=AsyncMock(
            return_value=OpenRouterKeyInfo(
                usage_usd=1.23, limit_usd=10.0, limit_remaining_usd=8.77, is_unlimited=False
            )
        ),
    ) as mock_fetch:
        await refresh_all_provider_usage()

    mock_fetch.assert_awaited_once()

    await db_session.refresh(row)
    assert row.provider_usage_usd == 1.23
    assert row.provider_usage_synced_at is not None


@pytest.mark.asyncio
async def test_never_refreshes_a_managed_clinic_with_no_own_key(db_session, test_clinic) -> None:
    row = await CopilotSettingsService.get_or_create(db_session, test_clinic.id)
    row.provider = "openrouter"
    assert row.api_key_encrypted is None
    await db_session.commit()

    with patch(
        "app.modules.copilot.service.fetch_key_info", new=AsyncMock()
    ) as mock_fetch:
        await refresh_all_provider_usage()

    mock_fetch.assert_not_awaited()


@pytest.mark.asyncio
async def test_a_failing_clinic_never_blocks_the_others(db_session, test_clinic) -> None:
    """Per-clinic isolation, same shape as the digest task: one clinic's
    network/auth failure must not prevent another clinic's refresh."""
    from uuid import uuid4

    from app.core.auth.models import Clinic

    other_clinic = Clinic(
        id=uuid4(),
        name="Second clinic",
        tax_id="AUTOREFRESH-2",
        address={"street": "Test St", "city": "Madrid"},
        settings={},
    )
    db_session.add(other_clinic)
    await db_session.flush()

    row_a = await CopilotSettingsService.get_or_create(db_session, test_clinic.id)
    row_a.provider = "openrouter"
    row_a.api_key_encrypted = encrypt_password("sk-or-v1-clinic-a-key")
    row_b = await CopilotSettingsService.get_or_create(db_session, other_clinic.id)
    row_b.provider = "openrouter"
    row_b.api_key_encrypted = encrypt_password("sk-or-v1-clinic-b-key")
    await db_session.commit()

    async def _fetch_side_effect(api_key: str):
        from app.modules.copilot.provider_usage import OpenRouterAuthError

        if "clinic-a" in api_key:
            raise OpenRouterAuthError("401")
        return OpenRouterKeyInfo(
            usage_usd=5.0, limit_usd=None, limit_remaining_usd=None, is_unlimited=True
        )

    with patch(
        "app.modules.copilot.service.fetch_key_info", new=AsyncMock(side_effect=_fetch_side_effect)
    ):
        await refresh_all_provider_usage()  # must not raise

    await db_session.refresh(row_a)
    await db_session.refresh(row_b)
    assert row_a.provider_usage_sync_error is not None
    assert row_b.provider_usage_usd == 5.0
