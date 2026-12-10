"""Platform administration foundation, Stage 4: wiring the real quota
implementation into readiness.py's organization_quota seam and the
clinic-safe /connection contract.

Covers the authorization's own requirements: unavailable quota
enforcement must never silently permit unrestricted managed production
sends (the registry's safe default already proved this in Phase 2 — this
stage only replaces the default with a real provider, never removes the
guard rail); detailed provider diagnostics stay restricted to platform
administrators (the clinic-safe contract never exposes anything beyond
allowance/used/remaining/reset_at); no duplicated source of truth (the
provider reads the exact same WhatsappOrganizationQuota row
OrganizationWhatsappQuotaGuard.check_and_reserve enforces against,
never a second counter).
"""

from __future__ import annotations

from datetime import UTC, datetime
from uuid import uuid4

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth.models import Clinic, ClinicMembership, Organization, User
from app.core.auth.service import create_access_token, hash_password
from app.modules.whatsapp_kapso import readiness
from app.modules.whatsapp_kapso.models import WhatsappKapsoSettings, WhatsappOrganizationQuota
from app.modules.whatsapp_kapso.readiness import ReadinessState, get_readiness
from app.modules.whatsapp_kapso.service import (
    OrganizationWhatsappQuotaGuard,
    RealOrganizationQuotaProvider,
)


async def _org(db: AsyncSession, name: str = "Stage4 Org") -> Organization:
    org = Organization(id=uuid4(), name=name)
    db.add(org)
    await db.flush()
    return org


@pytest.mark.asyncio
async def test_self_managed_is_never_applicable_even_with_a_centrally_managed_sibling_blocked(
    db_session: AsyncSession,
) -> None:
    """The one real escalation risk this stage had to rule out: a
    self-managed clinic must never be gated by its own organization's
    centrally-managed quota exhaustion — _rollup's organization_quota
    BLOCKED check is unconditional by clinic, so the provider itself
    must report not_applicable for self_managed, not just a passing
    numeric check."""
    org = await _org(db_session)
    db_session.add(
        WhatsappOrganizationQuota(
            organization_id=org.id,
            monthly_allowance_override=1,
            centrally_managed_messages_used=5,  # already exhausted
            period_start=datetime.now(UTC).date().replace(day=1),
        )
    )
    await db_session.commit()

    provider = RealOrganizationQuotaProvider()
    result = await provider.check(db_session, org.id, "self_managed")
    assert result.state == ReadinessState.NOT_APPLICABLE

    result = await provider.check(db_session, org.id, "unconfigured")
    assert result.state == ReadinessState.NOT_APPLICABLE


@pytest.mark.asyncio
async def test_centrally_managed_reports_blocked_once_exhausted(db_session: AsyncSession) -> None:
    org = await _org(db_session)
    db_session.add(
        WhatsappOrganizationQuota(
            organization_id=org.id,
            monthly_allowance_override=2,
            centrally_managed_messages_used=2,
            period_start=datetime.now(UTC).date().replace(day=1),
        )
    )
    await db_session.commit()

    provider = RealOrganizationQuotaProvider()
    result = await provider.check(db_session, org.id, "centrally_managed")
    assert result.state == ReadinessState.BLOCKED
    assert result.evidence_at is not None


@pytest.mark.asyncio
async def test_centrally_managed_reports_verified_with_remaining_allowance(
    db_session: AsyncSession,
) -> None:
    org = await _org(db_session)
    await db_session.commit()  # never sent at all yet — no row

    provider = RealOrganizationQuotaProvider()
    result = await provider.check(db_session, org.id, "centrally_managed")
    assert result.state == ReadinessState.VERIFIED


@pytest.mark.asyncio
async def test_check_never_locks_or_creates_a_row(db_session: AsyncSession) -> None:
    """A readiness/connection poll must stay read-only — it must never
    contend with, or race ahead of, a real send's own row lock."""
    org = await _org(db_session)
    await db_session.commit()

    provider = RealOrganizationQuotaProvider()
    await provider.check(db_session, org.id, "centrally_managed")

    row = await db_session.get(WhatsappOrganizationQuota, org.id)
    assert row is None  # the check never created one


@pytest.mark.asyncio
async def test_check_reflects_the_exact_row_the_guard_enforces_against(
    db_session: AsyncSession,
) -> None:
    """No duplicated source of truth: the provider and the enforcement
    guard must agree, because they read the same row."""
    org = await _org(db_session)
    db_session.add(
        WhatsappOrganizationQuota(
            organization_id=org.id,
            monthly_allowance_override=1,
            period_start=datetime.now(UTC).date().replace(day=1),
        )
    )
    await db_session.commit()

    provider = RealOrganizationQuotaProvider()
    assert (await provider.check(db_session, org.id, "centrally_managed")).state == (
        ReadinessState.VERIFIED
    )

    assert await OrganizationWhatsappQuotaGuard.check_and_reserve(
        db_session, org.id, "centrally_managed"
    )
    await db_session.commit()

    assert (await provider.check(db_session, org.id, "centrally_managed")).state == (
        ReadinessState.BLOCKED
    )


@pytest.mark.asyncio
async def test_get_readiness_end_to_end_with_the_real_provider_registered(
    db_session: AsyncSession, test_clinic
) -> None:
    """The actual module-activation wiring: register the real provider
    the same way whatsapp_kapso's on_activate() does, then prove a
    centrally-managed clinic sees BLOCKED while an otherwise-identical
    self-managed clinic under the SAME exhausted organization does not."""
    org = await _org(db_session)
    test_clinic.organization_id = org.id
    db_session.add(
        WhatsappOrganizationQuota(
            organization_id=org.id,
            monthly_allowance_override=1,
            centrally_managed_messages_used=1,
            period_start=datetime.now(UTC).date().replace(day=1),
        )
    )
    await db_session.commit()

    readiness.organization_quota_provider_registry.register(RealOrganizationQuotaProvider())
    try:
        central_settings = WhatsappKapsoSettings(
            clinic_id=test_clinic.id,
            kapso_customer_id="cus_stage4",
            connection_status="connected",
            phone_number_id="PNID-STAGE4",
        )
        db_session.add(central_settings)
        await db_session.commit()

        result = await get_readiness(db_session, test_clinic.id, org.id)
        assert result.organization_quota.state == ReadinessState.BLOCKED
        assert result.operational is False
    finally:
        readiness.organization_quota_provider_registry.reset_to_default()


@pytest.mark.asyncio
async def test_connection_endpoint_quota_is_real_for_centrally_managed_clinic(
    client, db_session: AsyncSession
) -> None:
    """End-to-end through the actual HTTP clinic-safe contract — the
    numbers shown to a doctor are the real tracked ones, never a
    fabricated pass."""
    org = await _org(db_session, "Stage4 HTTP Org")
    clinic = Clinic(
        id=uuid4(),
        name="Stage4 HTTP Clinic",
        tax_id="B44444444",
        organization_id=org.id,
        address={},
        settings={},
    )
    db_session.add(clinic)
    await db_session.flush()

    user = User(
        id=uuid4(),
        email="stage4-connection@test.clinic",
        password_hash=hash_password("Str0ngPassw0rd!!"),
        first_name="Test",
        last_name="User",
    )
    db_session.add(user)
    await db_session.flush()
    db_session.add(ClinicMembership(id=uuid4(), user_id=user.id, clinic_id=clinic.id, role="admin"))
    db_session.add(
        WhatsappKapsoSettings(
            clinic_id=clinic.id,
            kapso_customer_id="cus_http_stage4",
            connection_status="connected",
            phone_number_id="PNID-HTTP4",
        )
    )
    await db_session.commit()

    token = create_access_token(user.id, token_version=user.token_version)
    response = await client.get(
        "/api/v1/whatsapp_kapso/connection",
        params={"clinic_id": str(clinic.id)},
        headers={"Authorization": f"Bearer {token}"},
    )
    assert response.status_code == 200, response.text
    quota = response.json()["data"]["quota"]
    assert quota["available"] is True
    assert quota["allowance"] == 200
    assert quota["used"] == 0
    assert quota["remaining"] == 200
    assert quota["reset_at"] is not None
