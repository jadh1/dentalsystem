"""Platform administration foundation, Stage 3: organization-level WhatsApp
quota enforcement (2026-12-10).

Covers the authorization's own verification list: atomic enforcement
under concurrency, correct accounting for failed sends, exhausted-
allowance behavior, monthly rollover, tenant isolation (organization_id
resolved server-side, never client-supplied), the self-managed-tracked-
never-enforced distinction, the organization-integrity fail-closed path,
and the platform-admin HTTP surface's own permission gating (reusing the
``platform.whatsapp_quota.*``/``platform.whatsapp_usage.read`` grants
Stage 2 already seeded).
"""

from __future__ import annotations

import asyncio
from uuid import uuid4

import pytest
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth.models import Clinic, Organization, PlatformMembership, Role, User
from app.core.auth.service import create_access_token, hash_password
from app.database import async_session_maker
from app.modules.notifications.channels import Channel, OutboundMessage
from app.modules.whatsapp_kapso.adapter import KapsoAdapter
from app.modules.whatsapp_kapso.models import WhatsappKapsoSettings, WhatsappOrganizationQuota
from app.modules.whatsapp_kapso.service import (
    OrganizationWhatsappQuotaAdmin,
    OrganizationWhatsappQuotaGuard,
)


async def _org(db: AsyncSession, name: str = "Quota Test Org") -> Organization:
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


async def _user(db: AsyncSession, email: str) -> User:
    user = User(
        id=uuid4(),
        email=email,
        password_hash=hash_password("Str0ngPassw0rd!!"),
        first_name="Test",
        last_name="User",
    )
    db.add(user)
    await db.flush()
    return user


async def _platform_member(db: AsyncSession, user_id, role_name: str) -> PlatformMembership:
    role = (
        await db.execute(select(Role).where(Role.name == role_name, Role.scope == "platform"))
    ).scalar_one()
    m = PlatformMembership(id=uuid4(), user_id=user_id, role_id=role.id)
    db.add(m)
    await db.flush()
    return m


def _headers(user: User) -> dict[str, str]:
    token = create_access_token(user.id, token_version=user.token_version)
    return {"Authorization": f"Bearer {token}"}


# --------------------------------------------------------------------------- #
# OrganizationWhatsappQuotaGuard — unit level
# --------------------------------------------------------------------------- #


@pytest.mark.asyncio
async def test_self_managed_always_succeeds_but_is_still_counted(db_session: AsyncSession) -> None:
    org = await _org(db_session)
    await db_session.commit()

    for _ in range(50):
        ok = await OrganizationWhatsappQuotaGuard.check_and_reserve(
            db_session, org.id, "self_managed"
        )
        assert ok is True
    await db_session.commit()

    row = await db_session.get(WhatsappOrganizationQuota, org.id)
    assert row.self_managed_messages_used == 50
    assert row.centrally_managed_messages_used == 0


@pytest.mark.asyncio
async def test_centrally_managed_blocked_once_default_allowance_exhausted(
    db_session: AsyncSession,
) -> None:
    org = await _org(db_session)
    # Platform default is 200 — use an explicit override to keep this
    # test fast and independent of that constant.
    db_session.add(
        WhatsappOrganizationQuota(
            organization_id=org.id,
            monthly_allowance_override=3,
            period_start=__import__("datetime")
            .datetime.now(__import__("datetime").UTC)
            .date()
            .replace(day=1),
        )
    )
    await db_session.commit()

    results = [
        await OrganizationWhatsappQuotaGuard.check_and_reserve(
            db_session, org.id, "centrally_managed"
        )
        for _ in range(5)
    ]
    await db_session.commit()

    assert results == [True, True, True, False, False]
    row = await db_session.get(WhatsappOrganizationQuota, org.id)
    assert row.centrally_managed_messages_used == 3


@pytest.mark.asyncio
async def test_is_unlimited_takes_precedence_over_any_numeric_override(
    db_session: AsyncSession,
) -> None:
    org = await _org(db_session)
    db_session.add(
        WhatsappOrganizationQuota(
            organization_id=org.id,
            monthly_allowance_override=1,
            is_unlimited=True,
            period_start=__import__("datetime")
            .datetime.now(__import__("datetime").UTC)
            .date()
            .replace(day=1),
        )
    )
    await db_session.commit()

    for _ in range(20):
        ok = await OrganizationWhatsappQuotaGuard.check_and_reserve(
            db_session, org.id, "centrally_managed"
        )
        assert ok is True
    await db_session.commit()


@pytest.mark.asyncio
async def test_record_failure_reverses_the_reservation_exactly_once(
    db_session: AsyncSession,
) -> None:
    org = await _org(db_session)
    await db_session.commit()

    assert await OrganizationWhatsappQuotaGuard.check_and_reserve(
        db_session, org.id, "centrally_managed"
    )
    await OrganizationWhatsappQuotaGuard.record_failure(db_session, org.id, "centrally_managed")
    await db_session.commit()

    row = await db_session.get(WhatsappOrganizationQuota, org.id)
    assert row.centrally_managed_messages_used == 0


@pytest.mark.asyncio
async def test_record_failure_never_goes_negative(db_session: AsyncSession) -> None:
    org = await _org(db_session)
    await db_session.commit()
    # No quota row exists at all yet (no prior reservation) — a defensive
    # call must be a safe no-op, never create a row or raise.
    await OrganizationWhatsappQuotaGuard.record_failure(db_session, org.id, "centrally_managed")
    await db_session.commit()
    row = await db_session.get(WhatsappOrganizationQuota, org.id)
    assert row is None

    # Now with a real row sitting at zero (e.g. only self-managed sends
    # so far) — still must not underflow below zero.
    assert await OrganizationWhatsappQuotaGuard.check_and_reserve(
        db_session, org.id, "self_managed"
    )
    await db_session.commit()
    await OrganizationWhatsappQuotaGuard.record_failure(db_session, org.id, "centrally_managed")
    await db_session.commit()
    row = await db_session.get(WhatsappOrganizationQuota, org.id)
    assert row.centrally_managed_messages_used == 0


@pytest.mark.asyncio
async def test_monthly_rollover_resets_counters_on_next_check(db_session: AsyncSession) -> None:
    import datetime as dt

    org = await _org(db_session)
    last_month = (dt.datetime.now(dt.UTC).date().replace(day=1)) - dt.timedelta(days=1)
    last_month_start = last_month.replace(day=1)
    db_session.add(
        WhatsappOrganizationQuota(
            organization_id=org.id,
            period_start=last_month_start,
            centrally_managed_messages_used=199,
            self_managed_messages_used=42,
            bonus_allowance_this_period=50,
        )
    )
    await db_session.commit()

    ok = await OrganizationWhatsappQuotaGuard.check_and_reserve(
        db_session, org.id, "centrally_managed"
    )
    await db_session.commit()
    assert ok is True

    row = await db_session.get(WhatsappOrganizationQuota, org.id)
    assert row.period_start == dt.datetime.now(dt.UTC).date().replace(day=1)
    assert row.centrally_managed_messages_used == 1  # rolled to 0, then this check's own +1
    assert row.self_managed_messages_used == 0
    assert row.bonus_allowance_this_period == 0


@pytest.mark.asyncio
async def test_concurrent_sends_at_exactly_the_remaining_allowance(
    db_session: AsyncSession,
) -> None:
    """N concurrent sends for one organization sitting exactly at its
    remaining allowance — exactly the allowed count succeed, the rest
    fail cleanly, final counter is exact (no lost updates, no
    over-count). Genuine two-connection-plus concurrency, not simulated."""
    org = await _org(db_session)
    db_session.add(
        WhatsappOrganizationQuota(
            organization_id=org.id,
            monthly_allowance_override=5,
            period_start=__import__("datetime")
            .datetime.now(__import__("datetime").UTC)
            .date()
            .replace(day=1),
        )
    )
    await db_session.commit()
    org_id = org.id

    async def _attempt() -> bool:
        async with async_session_maker() as db:
            ok = await OrganizationWhatsappQuotaGuard.check_and_reserve(
                db, org_id, "centrally_managed"
            )
            await db.commit()
            return ok

    results = await asyncio.gather(*[_attempt() for _ in range(10)])

    async with async_session_maker() as db:
        row = await db.get(WhatsappOrganizationQuota, org_id)
        final_count = row.centrally_managed_messages_used

    assert sum(results) == 5
    assert final_count == 5


# --------------------------------------------------------------------------- #
# Adapter integration — organization-integrity fail-closed
# --------------------------------------------------------------------------- #


@pytest.mark.asyncio
async def test_clinic_with_no_organization_id_refuses_to_send_never_reaches_guard(
    db_session: AsyncSession, monkeypatch
) -> None:
    clinic = Clinic(
        id=uuid4(),
        name="Orphan Clinic",
        tax_id="B99999999",
        organization_id=None,
        address={},
        settings={},
    )
    db_session.add(clinic)
    await db_session.flush()
    settings_row = WhatsappKapsoSettings(
        clinic_id=clinic.id,
        kapso_customer_id="cus_orphan",
        connection_status="connected",
        phone_number_id="PNID-ORPHAN",
        is_active=True,
    )
    db_session.add(settings_row)
    await db_session.commit()

    called = {"guard": False}

    async def _fail_if_called(*args, **kwargs):
        called["guard"] = True
        return True

    monkeypatch.setattr(OrganizationWhatsappQuotaGuard, "check_and_reserve", _fail_if_called)

    result = await KapsoAdapter().send(
        db_session,
        OutboundMessage(
            clinic_id=clinic.id,
            channel=Channel.WHATSAPP,
            to_address="+15550001111",
            template_key="test_template",
            message_kind="session",
            body_text="hello",
        ),
    )

    assert result.status.value == "failed"
    assert "organization_id" in (result.error_message or "")
    assert called["guard"] is False


# --------------------------------------------------------------------------- #
# HTTP surface
# --------------------------------------------------------------------------- #


@pytest.mark.asyncio
async def test_clinic_quota_endpoint_requires_organization_but_no_platform_permission(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    from app.core.auth.models import ClinicMembership

    org = await _org(db_session)
    clinic = await _clinic(db_session, org.id, "Quota Clinic", "B11111111")
    user = await _user(db_session, "clinic-admin-quota@test.clinic")
    db_session.add(ClinicMembership(id=uuid4(), user_id=user.id, clinic_id=clinic.id, role="admin"))
    await db_session.commit()

    response = await client.get(
        "/api/v1/whatsapp_kapso/quota",
        params={"clinic_id": str(clinic.id)},
        headers=_headers(user),
    )
    assert response.status_code == 200, response.text
    data = response.json()["data"]
    assert data["organization_id"] == str(org.id)
    assert data["is_unlimited"] is False
    assert data["used"] == 0


@pytest.mark.asyncio
async def test_platform_admin_can_read_and_write_default_quota(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    admin = await _user(db_session, "quota-platform-admin@test.clinic")
    await _platform_member(db_session, admin.id, "platform_admin")
    await db_session.commit()

    before = await client.get(
        "/api/v1/whatsapp_kapso/platform/quota/default", headers=_headers(admin)
    )
    assert before.status_code == 200, before.text
    assert before.json()["data"]["amount"] == 200

    updated = await client.put(
        "/api/v1/whatsapp_kapso/platform/quota/default",
        json={"amount": 500},
        headers=_headers(admin),
    )
    assert updated.status_code == 200, updated.text
    assert updated.json()["data"]["amount"] == 500

    after = await client.get(
        "/api/v1/whatsapp_kapso/platform/quota/default", headers=_headers(admin)
    )
    assert after.json()["data"]["amount"] == 500


@pytest.mark.asyncio
async def test_non_platform_user_denied_on_every_platform_quota_endpoint(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    user = await _user(db_session, "no-platform-access@test.clinic")
    await db_session.commit()

    for method, path, body in [
        ("get", "/api/v1/whatsapp_kapso/platform/quota/default", None),
        ("put", "/api/v1/whatsapp_kapso/platform/quota/default", {"amount": 10}),
        ("get", "/api/v1/whatsapp_kapso/platform/quota/organizations", None),
        ("get", "/api/v1/whatsapp_kapso/platform/usage", None),
    ]:
        call = getattr(client, method)
        response = await (
            call(path, headers=_headers(user))
            if body is None
            else call(path, json=body, headers=_headers(user))
        )
        assert response.status_code == 403, f"{method} {path}: {response.text}"


@pytest.mark.asyncio
async def test_platform_admin_can_set_and_clear_an_organization_override(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    admin = await _user(db_session, "org-override-admin@test.clinic")
    await _platform_member(db_session, admin.id, "platform_admin")
    org = await _org(db_session, "Overridden Org")
    await db_session.commit()

    set_resp = await client.put(
        f"/api/v1/whatsapp_kapso/platform/quota/organizations/{org.id}",
        json={"monthly_allowance_override": 999, "bonus_allowance_this_period": 10},
        headers=_headers(admin),
    )
    assert set_resp.status_code == 200, set_resp.text
    data = set_resp.json()["data"]
    assert data["monthly_allowance_override"] == 999
    assert data["effective_allowance"] == 1009
    assert data["organization_name"] == "Overridden Org"

    clear_resp = await client.put(
        f"/api/v1/whatsapp_kapso/platform/quota/organizations/{org.id}",
        json={"monthly_allowance_override": None},
        headers=_headers(admin),
    )
    assert clear_resp.status_code == 200, clear_resp.text
    assert clear_resp.json()["data"]["monthly_allowance_override"] is None


@pytest.mark.asyncio
async def test_platform_admin_update_writes_an_audit_log(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    from app.core.auth.models import PlatformAuditLog

    admin = await _user(db_session, "audited-admin@test.clinic")
    await _platform_member(db_session, admin.id, "platform_admin")
    org = await _org(db_session, "Audited Org")
    await db_session.commit()

    response = await client.put(
        f"/api/v1/whatsapp_kapso/platform/quota/organizations/{org.id}",
        json={"is_unlimited": True},
        headers=_headers(admin),
    )
    assert response.status_code == 200, response.text

    logs = (
        (
            await db_session.execute(
                select(PlatformAuditLog).where(
                    PlatformAuditLog.target_organization_id == org.id,
                    PlatformAuditLog.action == "whatsapp_quota.organization.set",
                )
            )
        )
        .scalars()
        .all()
    )
    assert len(logs) == 1
    assert logs[0].actor_user_id == admin.id


@pytest.mark.asyncio
async def test_organization_quota_list_never_creates_a_row_for_an_untouched_organization(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    admin = await _user(db_session, "list-only-admin@test.clinic")
    await _platform_member(db_session, admin.id, "platform_admin")
    org = await _org(db_session, "Never Touched Org")
    await db_session.commit()

    response = await client.get(
        "/api/v1/whatsapp_kapso/platform/quota/organizations", headers=_headers(admin)
    )
    assert response.status_code == 200, response.text
    entry = next(d for d in response.json()["data"] if d["organization_id"] == str(org.id))
    assert entry["effective_allowance"] == 200  # the platform default, not a created row's value

    row = await db_session.get(WhatsappOrganizationQuota, org.id)
    assert row is None


@pytest.mark.asyncio
async def test_usage_totals_aggregate_across_organizations(db_session: AsyncSession) -> None:
    org_a = await _org(db_session, "Usage Org A")
    org_b = await _org(db_session, "Usage Org B")
    await db_session.commit()

    for _ in range(3):
        await OrganizationWhatsappQuotaGuard.check_and_reserve(
            db_session, org_a.id, "centrally_managed"
        )
    for _ in range(2):
        await OrganizationWhatsappQuotaGuard.check_and_reserve(db_session, org_b.id, "self_managed")
    await db_session.commit()

    totals = await OrganizationWhatsappQuotaAdmin.usage_totals(db_session)
    assert totals["total_centrally_managed_messages_used"] >= 3
    assert totals["total_self_managed_messages_used"] >= 2
