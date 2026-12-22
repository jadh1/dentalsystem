"""GitHub #38 (DF-37): reconcile this deployment's own locally-
incremented WhatsApp counters against Kapso's real, Meta-billed usage.

Covers: self-managed clinics report "not applicable" (the central
platform key has no visibility into a self-managed clinic's own Kapso
project); a centrally-managed clinic with no WABA on record yet reports
a clear sync error, never a fabricated number; a successful live check
persists the real figures with a fresh ``synced_at``; a failed live
check preserves the last-known-good numbers and only updates
``provider_usage_sync_error`` (mirrors
``copilot.service.ClinicBudgetGuard``'s sibling
``refresh_provider_usage``, proven by a dedicated regression there).
"""

from __future__ import annotations

from datetime import UTC, datetime
from unittest.mock import AsyncMock, patch
from uuid import uuid4

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth.models import Clinic, Organization
from app.modules.whatsapp_kapso.client import KapsoError
from app.modules.whatsapp_kapso.models import WhatsappKapsoSettings
from app.modules.whatsapp_kapso.service import KapsoProviderUsageService


async def _org(db: AsyncSession, name: str = "Provider Usage Test Org") -> Organization:
    org = Organization(id=uuid4(), name=name)
    db.add(org)
    await db.flush()
    return org


async def _clinic(db: AsyncSession, organization_id, name: str, tax_id: str) -> Clinic:
    clinic = Clinic(
        id=uuid4(),
        name=name,
        tax_id=tax_id,
        organization_id=organization_id,
        address={"street": "Test St", "city": "Madrid"},
        settings={},
    )
    db.add(clinic)
    await db.flush()
    return clinic


@pytest.mark.asyncio
async def test_self_managed_clinic_reports_a_clear_not_applicable_error(db_session: AsyncSession):
    org = await _org(db_session)
    clinic = await _clinic(db_session, org.id, "Self-managed clinic", "SM-USG-1")
    row = WhatsappKapsoSettings(
        id=uuid4(), clinic_id=clinic.id, api_key_encrypted="enc:own-key"
    )
    db_session.add(row)
    await db_session.flush()

    result = await KapsoProviderUsageService.refresh(db_session, clinic.id)
    assert result.credential_mode == "self_managed"
    assert "self-managed" in result.provider_usage_sync_error.lower()
    assert result.provider_usage_billable_messages is None
    assert result.provider_usage_synced_at is None


@pytest.mark.asyncio
async def test_centrally_managed_with_no_waba_yet_reports_a_clear_error(
    db_session: AsyncSession,
):
    org = await _org(db_session)
    clinic = await _clinic(db_session, org.id, "Pending onboarding clinic", "SM-USG-2")
    row = WhatsappKapsoSettings(
        id=uuid4(), clinic_id=clinic.id, kapso_customer_id="cust_123", business_account_id=None
    )
    db_session.add(row)
    await db_session.flush()

    result = await KapsoProviderUsageService.refresh(db_session, clinic.id)
    assert result.provider_usage_sync_error is not None
    assert "no whatsapp business account" in result.provider_usage_sync_error.lower()


@pytest.mark.asyncio
async def test_successful_refresh_persists_real_figures_and_clears_any_prior_error(
    db_session: AsyncSession,
):
    org = await _org(db_session)
    clinic = await _clinic(db_session, org.id, "Connected clinic", "SM-USG-3")
    row = WhatsappKapsoSettings(
        id=uuid4(),
        clinic_id=clinic.id,
        kapso_customer_id="cust_456",
        business_account_id="waba_789",
        provider_usage_sync_error="stale error from a prior failed attempt",
    )
    db_session.add(row)
    await db_session.flush()

    fake_response = {
        "currency": "USD",
        "totals": {"customer_charge_micro_usd": 115000},
        "breakdown": [
            {"usage_kind": "messaging", "customer_charge_micro_usd": 90000, "billable_messages": 42}
        ],
    }
    with patch(
        "app.modules.whatsapp_kapso.client.get_waba_usage",
        new=AsyncMock(return_value=fake_response),
    ) as mock_get_usage:
        result = await KapsoProviderUsageService.refresh(db_session, clinic.id)

    mock_get_usage.assert_awaited_once()
    assert mock_get_usage.await_args.args[1] == "waba_789"
    assert result.provider_usage_billable_messages == 42
    assert result.provider_usage_charge_micro_usd == 115000
    assert result.provider_usage_sync_error is None
    assert result.provider_usage_synced_at is not None


@pytest.mark.asyncio
async def test_failed_refresh_preserves_last_known_good_numbers(db_session: AsyncSession):
    org = await _org(db_session)
    clinic = await _clinic(db_session, org.id, "Flaky clinic", "SM-USG-4")
    last_sync = datetime(2026, 1, 1, tzinfo=UTC)
    row = WhatsappKapsoSettings(
        id=uuid4(),
        clinic_id=clinic.id,
        kapso_customer_id="cust_999",
        business_account_id="waba_999",
        provider_usage_billable_messages=10,
        provider_usage_charge_micro_usd=5000,
        provider_usage_synced_at=last_sync,
    )
    db_session.add(row)
    await db_session.flush()

    with patch(
        "app.modules.whatsapp_kapso.client.get_waba_usage",
        new=AsyncMock(side_effect=KapsoError("Kapso returned HTTP 500")),
    ):
        result = await KapsoProviderUsageService.refresh(db_session, clinic.id)

    assert result.provider_usage_sync_error is not None
    assert "500" in result.provider_usage_sync_error
    # Last-known-good numbers untouched, never wiped or guessed.
    assert result.provider_usage_billable_messages == 10
    assert result.provider_usage_charge_micro_usd == 5000
    assert result.provider_usage_synced_at == last_sync


@pytest.mark.asyncio
async def test_refresh_raises_value_error_for_an_unconfigured_clinic(db_session: AsyncSession):
    with pytest.raises(ValueError):
        await KapsoProviderUsageService.refresh(db_session, uuid4())
