"""Org-scoped domain management endpoints with entitlement enforcement
(SUB-K task 4).

Every check — entitlement, per-org cap, platform-wide cap — happens
locally before any Resend API call, never discovered as a Resend-side
rejection. The hostname-conflict case returns a generic 409 that never
names the other organization.
"""

from __future__ import annotations

from uuid import uuid4

import httpx
import pytest
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth.models import Organization, OrganizationMembership, Role, User
from app.core.auth.service import create_access_token, hash_password
from app.core.email.resend_domains import RESEND_DOMAINS_API_URL
from app.modules.notifications.models import OrganizationEmailDomain, OrganizationEmailQuota

DOMAINS_URL = "/api/v1/notifications/organizations/email-domains"


async def _org(db: AsyncSession, name: str = "SUB-K Router Test Org") -> Organization:
    org = Organization(id=uuid4(), name=name)
    db.add(org)
    await db.flush()
    return org


async def _user(db: AsyncSession, email: str) -> User:
    user = User(
        id=uuid4(),
        email=email,
        password_hash=hash_password("Str0ngPassw0rd!!"),
        first_name="Org",
        last_name="Admin",
        is_active=True,
    )
    db.add(user)
    await db.flush()
    return user


async def _org_admin(db: AsyncSession, organization_id, email: str) -> User:
    user = await _user(db, email)
    role = (
        await db.execute(select(Role).where(Role.name == "org_admin", Role.scope == "organization"))
    ).scalar_one()
    db.add(
        OrganizationMembership(
            id=uuid4(), user_id=user.id, organization_id=organization_id, role_id=role.id
        )
    )
    await db.flush()
    return user


def _headers(user: User) -> dict[str, str]:
    token = create_access_token(user.id, token_version=user.token_version)
    return {"Authorization": f"Bearer {token}"}


async def _entitled_org(db: AsyncSession, max_domains: int = 5) -> Organization:
    org = await _org(db)
    db.add(
        OrganizationEmailQuota(
            organization_id=org.id,
            custom_domains_enabled=True,
            max_domains=max_domains,
            period_start=__import__("datetime").date.today().replace(day=1),
        )
    )
    await db.flush()
    return org


@pytest.mark.asyncio
async def test_create_domain_persists_resend_response(
    client: AsyncClient, db_session: AsyncSession, respx_mock
):
    org = await _entitled_org(db_session)
    admin = await _org_admin(db_session, org.id, "entitled-admin@example.com")
    await db_session.commit()
    respx_mock.post(RESEND_DOMAINS_API_URL).mock(
        return_value=httpx.Response(
            200,
            json={
                "id": "domain_abc",
                "name": "clinic.example.com",
                "status": "not_started",
                "records": [],
            },
        )
    )

    r = await client.post(
        DOMAINS_URL, json={"hostname": "clinic.example.com"}, headers=_headers(admin)
    )
    assert r.status_code == 201, r.text
    assert r.json()["data"]["hostname"] == "clinic.example.com"
    assert r.json()["data"]["resend_domain_id"] == "domain_abc"


@pytest.mark.asyncio
async def test_create_rejected_when_custom_domains_not_entitled(
    client: AsyncClient, db_session: AsyncSession
):
    org = await _org(db_session)
    admin = await _org_admin(db_session, org.id, "not-entitled-admin@example.com")
    await db_session.commit()

    r = await client.post(
        DOMAINS_URL, json={"hostname": "clinic.example.com"}, headers=_headers(admin)
    )
    assert r.status_code == 403


@pytest.mark.asyncio
async def test_create_rejected_when_org_at_max_domains(
    client: AsyncClient, db_session: AsyncSession
):
    org = await _entitled_org(db_session, max_domains=1)
    admin = await _org_admin(db_session, org.id, "at-max-admin@example.com")
    db_session.add(
        OrganizationEmailDomain(
            organization_id=org.id,
            hostname="already-have-one.example.com",
            region="us-east-1",
            status="verified",
            dns_records={},
        )
    )
    await db_session.commit()

    r = await client.post(
        DOMAINS_URL, json={"hostname": "second.example.com"}, headers=_headers(admin)
    )
    assert r.status_code == 409


@pytest.mark.asyncio
async def test_create_rejected_when_platform_at_total_domain_cap(
    client: AsyncClient, db_session: AsyncSession, monkeypatch
):
    from app.modules.notifications import domain_reconciliation

    monkeypatch.setattr(domain_reconciliation, "DEFAULT_PLATFORM_MAX_TOTAL_DOMAINS", 0)
    org = await _entitled_org(db_session)
    admin = await _org_admin(db_session, org.id, "platform-cap-admin@example.com")
    await db_session.commit()

    r = await client.post(
        DOMAINS_URL, json={"hostname": "clinic.example.com"}, headers=_headers(admin)
    )
    assert r.status_code == 409


@pytest.mark.asyncio
async def test_hostname_conflict_error_does_not_name_the_other_organization(
    client: AsyncClient, db_session: AsyncSession
):
    taken_by_org = await _org(db_session, "Takes The Hostname First")
    db_session.add(
        OrganizationEmailDomain(
            organization_id=taken_by_org.id,
            hostname="shared-claim.example.com",
            region="us-east-1",
            status="verified",
            dns_records={},
        )
    )
    org = await _entitled_org(db_session)
    admin = await _org_admin(db_session, org.id, "conflict-admin@example.com")
    await db_session.commit()
    taken_by_org_id = taken_by_org.id  # captured before the request — the
    # endpoint's own rollback (same shared session, harness limitation
    # #188) expires this object afterward.

    r = await client.post(
        DOMAINS_URL, json={"hostname": "shared-claim.example.com"}, headers=_headers(admin)
    )
    assert r.status_code == 409
    assert "Takes The Hostname First" not in r.text
    assert str(taken_by_org_id) not in r.text


async def _other_org_with_domain(db: AsyncSession) -> tuple[Organization, OrganizationEmailDomain]:
    other = await _org(db, "Other Organization")
    domain = OrganizationEmailDomain(
        organization_id=other.id,
        hostname="other-org-domain.example.com",
        region="us-east-1",
        status="verified",
        dns_records={},
    )
    db.add(domain)
    await db.flush()
    return other, domain


@pytest.mark.asyncio
async def test_cannot_get_another_organizations_domain(
    client: AsyncClient, db_session: AsyncSession
):
    _other, other_domain = await _other_org_with_domain(db_session)
    org = await _entitled_org(db_session)
    admin = await _org_admin(db_session, org.id, "cannot-get-admin@example.com")
    await db_session.commit()

    r = await client.get(f"{DOMAINS_URL}/{other_domain.id}", headers=_headers(admin))
    assert r.status_code == 404


@pytest.mark.asyncio
async def test_cannot_verify_another_organizations_domain(
    client: AsyncClient, db_session: AsyncSession
):
    _other, other_domain = await _other_org_with_domain(db_session)
    org = await _entitled_org(db_session)
    admin = await _org_admin(db_session, org.id, "cannot-verify-admin@example.com")
    await db_session.commit()

    r = await client.post(f"{DOMAINS_URL}/{other_domain.id}/verify", headers=_headers(admin))
    assert r.status_code == 404


@pytest.mark.asyncio
async def test_cannot_delete_another_organizations_domain(
    client: AsyncClient, db_session: AsyncSession
):
    _other, other_domain = await _other_org_with_domain(db_session)
    org = await _entitled_org(db_session)
    admin = await _org_admin(db_session, org.id, "cannot-delete-admin@example.com")
    await db_session.commit()

    r = await client.delete(f"{DOMAINS_URL}/{other_domain.id}", headers=_headers(admin))
    assert r.status_code == 404


@pytest.mark.asyncio
async def test_deleting_active_domain_clears_organization_settings_pointer(
    client: AsyncClient, db_session: AsyncSession, respx_mock
):
    from app.modules.notifications.models import OrganizationEmailSettings

    org = await _entitled_org(db_session)
    domain = OrganizationEmailDomain(
        organization_id=org.id,
        resend_domain_id="domain_active",
        hostname="active.example.com",
        region="us-east-1",
        status="verified",
        dns_records={},
    )
    db_session.add(domain)
    await db_session.flush()
    db_session.add(OrganizationEmailSettings(organization_id=org.id, active_domain_id=domain.id))
    admin = await _org_admin(db_session, org.id, "deleting-active-admin@example.com")
    await db_session.commit()
    domain_id = domain.id

    respx_mock.delete(f"{RESEND_DOMAINS_API_URL}/domain_active").mock(
        return_value=httpx.Response(200)
    )

    r = await client.delete(f"{DOMAINS_URL}/{domain_id}", headers=_headers(admin))
    assert r.status_code == 200, r.text

    settings_row = await db_session.get(OrganizationEmailSettings, org.id)
    assert settings_row.active_domain_id is None


@pytest.mark.asyncio
async def test_entitlement_endpoint_reports_entitled_org(
    client: AsyncClient, db_session: AsyncSession
):
    """SUB-K task 8: a narrow, read-only entitlement subset — never the
    commercial allowance/usage fields — so the frontend can show a
    clear message instead of a doomed POST attempt."""
    org = await _entitled_org(db_session, max_domains=3)
    admin = await _org_admin(db_session, org.id, "entitlement-read-admin@example.com")
    await db_session.commit()

    r = await client.get(f"{DOMAINS_URL}/entitlement", headers=_headers(admin))
    assert r.status_code == 200, r.text
    assert r.json()["data"]["custom_domains_enabled"] is True
    assert r.json()["data"]["max_domains"] == 3
    assert r.json()["data"]["current_domain_count"] == 0


@pytest.mark.asyncio
async def test_entitlement_endpoint_reports_not_entitled_org(
    client: AsyncClient, db_session: AsyncSession
):
    org = await _org(db_session)
    admin = await _org_admin(db_session, org.id, "entitlement-not-entitled-admin@example.com")
    await db_session.commit()

    r = await client.get(f"{DOMAINS_URL}/entitlement", headers=_headers(admin))
    assert r.status_code == 200, r.text
    assert r.json()["data"]["custom_domains_enabled"] is False


@pytest.mark.asyncio
async def test_verifying_a_deleting_domain_is_a_no_op(
    client: AsyncClient, db_session: AsyncSession, respx_mock
):
    """GitHub #97 (DF-96): a domain already mid-deletion must never be
    re-verified -- that would write back whatever Resend still reports
    (stale, since the delete may not have landed there yet) over a
    committed local removal intent."""
    org = await _entitled_org(db_session)
    admin = await _org_admin(db_session, org.id, "verify-deleting-admin@example.com")
    domain = OrganizationEmailDomain(
        organization_id=org.id,
        resend_domain_id="domain_verify_deleting",
        hostname="verify-deleting.example.com",
        region="us-east-1",
        status="deleting",
        dns_records={},
    )
    db_session.add(domain)
    await db_session.commit()

    route = respx_mock.post(f"{RESEND_DOMAINS_API_URL}/domain_verify_deleting/verify")

    r = await client.post(f"{DOMAINS_URL}/{domain.id}/verify", headers=_headers(admin))
    assert r.status_code == 200, r.text

    assert not route.called, "a deleting domain must never be sent to Resend's verify endpoint"
    await db_session.refresh(domain)
    assert domain.status == "deleting"


@pytest.mark.asyncio
async def test_a_status_free_verify_response_does_not_renew_verification_evidence(
    client: AsyncClient, db_session: AsyncSession, respx_mock
):
    """GitHub #101 (DF-100): a verify() response with no "status" field
    must not be treated as fresh re-confirmation of whatever status is
    already stored."""
    from datetime import UTC, datetime, timedelta

    org = await _entitled_org(db_session)
    admin = await _org_admin(db_session, org.id, "verify-status-free-admin@example.com")
    stale = datetime.now(UTC) - timedelta(hours=25)
    domain = OrganizationEmailDomain(
        organization_id=org.id,
        resend_domain_id="domain_verify_status_free",
        hostname="verify-status-free.example.com",
        region="us-east-1",
        status="verified",
        dns_records={},
        last_checked_at=stale,
        last_verified_at=stale,
    )
    db_session.add(domain)
    await db_session.commit()

    respx_mock.post(f"{RESEND_DOMAINS_API_URL}/domain_verify_status_free/verify").mock(
        return_value=httpx.Response(200, json={"id": "domain_verify_status_free"})
    )

    r = await client.post(f"{DOMAINS_URL}/{domain.id}/verify", headers=_headers(admin))
    assert r.status_code == 200, r.text

    await db_session.refresh(domain)
    assert domain.status == "verified"
    assert domain.last_checked_at is not None and domain.last_checked_at > stale
    assert domain.last_verified_at == stale, (
        "no genuine verification evidence arrived -- last_verified_at must not advance"
    )
