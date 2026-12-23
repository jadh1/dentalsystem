"""Kapso plan capacity gate (GitHub #389 engineering item 2 — "implement
subscription capacity checks and prevent unauthorized provisioning"),
including the live-reconciliation rewrite (2026-12-23 audit follow-up).

Kapso's own HTTP API is always mocked (monkeypatched on `client`) — none of
this talks to a real Kapso account, and nothing here purchases, upgrades,
or downgrades anything. Covers: the default matches Kapso's real Free-plan
limit (1 number), live-vs-local reconciliation in every combination (the
root-cause scenario a live Kapso MCP audit actually found — a real
production number with zero matching local rows), sandbox exclusion,
concurrent onboarding under a real two-session race, provider failure modes
(timeout/5xx/rate-limit/pagination) failing closed rather than silently
permitting onboarding, capacity configuration changes, and the HTTP
surface's permission gating.
"""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.core.auth.models import (
    Clinic,
    ClinicMembership,
    Organization,
    PlatformMembership,
    Role,
    User,
)
from app.core.auth.service import create_access_token, hash_password
from app.database import async_session_maker
from app.modules.whatsapp_kapso import client as kapso_client
from app.modules.whatsapp_kapso.models import WhatsappKapsoSettings
from app.modules.whatsapp_kapso.service import (
    KapsoCapacityAdmin,
    KapsoNotConfiguredError,
    KapsoService,
)


async def _org(db: AsyncSession, name: str = "Capacity Test Org") -> Organization:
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


@pytest.fixture(autouse=True)
def _central_config(monkeypatch):
    monkeypatch.setattr(settings, "KAPSO_API_KEY", "central-api-key")
    monkeypatch.setattr(settings, "KAPSO_WEBHOOK_SECRET", "central-webhook-secret")
    monkeypatch.setattr(settings, "KAPSO_WEBHOOK_BASE_URL", "https://backend.example.com")
    monkeypatch.setattr(settings, "ENVIRONMENT", "test")


def _number(phone_number_id: str, *, kind: str = "production") -> dict:
    return {"id": phone_number_id, "phone_number_id": phone_number_id, "kind": kind}


def _mock_live_numbers(monkeypatch, numbers: list[dict]) -> None:
    async def fake_list_all_phone_numbers(api_key):
        return numbers

    monkeypatch.setattr(kapso_client, "list_all_phone_numbers", fake_list_all_phone_numbers)


def _mock_onboarding(monkeypatch, customer_id: str = "cus_new"):
    async def fake_list_customers(api_key, *, external_customer_id):
        return None

    async def fake_create_customer(api_key, *, name, external_customer_id):
        return {"id": customer_id}

    async def fake_create_setup_link(api_key, customer_id_, **kw):
        return {
            "id": "link_abc",
            "url": "https://setup.kapso.ai/s/abc",
            "expires_at": "2026-12-20T00:00:00Z",
        }

    monkeypatch.setattr(kapso_client, "list_customers", fake_list_customers)
    monkeypatch.setattr(kapso_client, "create_customer", fake_create_customer)
    monkeypatch.setattr(kapso_client, "create_setup_link", fake_create_setup_link)


# --------------------------------------------------------------------------- #
# Live-vs-local reconciliation (root cause: GitHub #389 live audit)
# --------------------------------------------------------------------------- #


@pytest.mark.asyncio
async def test_default_capacity_matches_kapso_free_plan(db_session: AsyncSession) -> None:
    assert await KapsoCapacityAdmin.get_platform_capacity(db_session) == 1


@pytest.mark.asyncio
async def test_external_number_with_no_local_record_still_counts(
    db_session: AsyncSession, monkeypatch
) -> None:
    """The exact scenario the live Kapso MCP audit found: a real,
    connected production number exists on Kapso's side with ZERO matching
    `WhatsappKapsoSettings` row locally. The count must still report it —
    this is the root-cause regression guard."""
    _mock_live_numbers(monkeypatch, [_number("live_only_number")])
    assert await KapsoCapacityAdmin.provisioned_or_pending_count(db_session) == 1


@pytest.mark.asyncio
async def test_local_pending_record_with_no_provider_number_counts_once(
    db_session: AsyncSession, monkeypatch
) -> None:
    """A Kapso customer + setup link already exist locally (`pending`),
    but no real number has attached yet — invisible to Kapso's own number
    list, so it must be counted from the local side instead."""
    org = await _org(db_session)
    clinic = await _clinic(db_session, org.id, "Pending Only Clinic", "TAX-PO")
    db_session.add(
        WhatsappKapsoSettings(
            clinic_id=clinic.id, kapso_customer_id="cus_pending_only", connection_status="pending"
        )
    )
    await db_session.commit()
    _mock_live_numbers(monkeypatch, [])
    assert await KapsoCapacityAdmin.provisioned_or_pending_count(db_session) == 1


@pytest.mark.asyncio
async def test_matched_local_and_provider_record_counts_once_not_twice(
    db_session: AsyncSession, monkeypatch
) -> None:
    """A local `connected` row AND Kapso's own number list both represent
    the SAME physical number (same `phone_number_id`) — must count as 1,
    never 2."""
    org = await _org(db_session)
    clinic = await _clinic(db_session, org.id, "Matched Clinic", "TAX-MATCH")
    db_session.add(
        WhatsappKapsoSettings(
            clinic_id=clinic.id,
            kapso_customer_id="cus_matched",
            phone_number_id="shared_phone_id",
            connection_status="connected",
        )
    )
    await db_session.commit()
    _mock_live_numbers(monkeypatch, [_number("shared_phone_id")])
    assert await KapsoCapacityAdmin.provisioned_or_pending_count(db_session) == 1


@pytest.mark.asyncio
async def test_sandbox_number_excluded_from_capacity(db_session: AsyncSession, monkeypatch) -> None:
    """The shared Kapso sandbox test number (`kind: "sandbox"`) never
    consumes a real plan slot — confirmed against the live project's own
    data, where the sandbox entry's `customer_id`/`status` are null."""
    _mock_live_numbers(monkeypatch, [_number("sandbox_number", kind="sandbox")])
    assert await KapsoCapacityAdmin.provisioned_or_pending_count(db_session) == 0


@pytest.mark.asyncio
async def test_multiple_local_pending_reservations_all_count(
    db_session: AsyncSession, monkeypatch
) -> None:
    org = await _org(db_session)
    clinic_a = await _clinic(db_session, org.id, "Pending A", "TAX-PA")
    clinic_b = await _clinic(db_session, org.id, "Pending B", "TAX-PB")
    db_session.add_all(
        [
            WhatsappKapsoSettings(
                clinic_id=clinic_a.id, kapso_customer_id="cus_a", connection_status="pending"
            ),
            WhatsappKapsoSettings(
                clinic_id=clinic_b.id, kapso_customer_id="cus_b", connection_status="pending"
            ),
        ]
    )
    await db_session.commit()
    _mock_live_numbers(monkeypatch, [])
    assert await KapsoCapacityAdmin.provisioned_or_pending_count(db_session) == 2


@pytest.mark.asyncio
@pytest.mark.parametrize("terminal_status", ["disconnected", "expired", "error"])
async def test_terminal_status_local_rows_never_count(
    db_session: AsyncSession, monkeypatch, terminal_status
) -> None:
    """Failed/expired/disconnected onboarding attempts never reserve
    capacity — only `pending` (unattached) and whatever Kapso's own
    number list actually reports as `production`."""
    org = await _org(db_session)
    clinic = await _clinic(
        db_session, org.id, f"{terminal_status} clinic", f"TAX-{terminal_status}"
    )
    db_session.add(
        WhatsappKapsoSettings(
            clinic_id=clinic.id,
            kapso_customer_id=f"cus_{terminal_status}",
            connection_status=terminal_status,
        )
    )
    await db_session.commit()
    _mock_live_numbers(monkeypatch, [])
    assert await KapsoCapacityAdmin.provisioned_or_pending_count(db_session) == 0


# --------------------------------------------------------------------------- #
# onboard_clinic integration — capacity check wired in
# --------------------------------------------------------------------------- #


@pytest.mark.asyncio
async def test_new_onboarding_blocked_once_capacity_consumed(
    db_session: AsyncSession, monkeypatch
) -> None:
    org = await _org(db_session)
    new_clinic = await _clinic(db_session, org.id, "New Clinic", "TAX-NEW")
    await db_session.commit()

    _mock_live_numbers(monkeypatch, [_number("occupied_number")])
    _mock_onboarding(monkeypatch)
    with pytest.raises(KapsoNotConfiguredError, match="capacity exhausted"):
        await KapsoService.onboard_clinic(db_session, new_clinic.id)


@pytest.mark.asyncio
async def test_new_onboarding_succeeds_with_available_capacity(
    db_session: AsyncSession, monkeypatch
) -> None:
    org = await _org(db_session)
    new_clinic = await _clinic(db_session, org.id, "New Clinic Avail", "TAX-AVAIL")
    await db_session.commit()

    _mock_live_numbers(monkeypatch, [])
    _mock_onboarding(monkeypatch)
    row, url = await KapsoService.onboard_clinic(db_session, new_clinic.id)
    assert row.kapso_customer_id == "cus_new"


@pytest.mark.asyncio
async def test_existing_customer_retry_never_blocked_by_capacity(
    db_session: AsyncSession, monkeypatch
) -> None:
    """A clinic already mid-onboarding (own kapso_customer_id already set)
    retrying after an expired link must succeed even at full capacity —
    the capacity check only ever gates brand-new customer creation, and
    never even calls Kapso's live number list for a retry."""
    org = await _org(db_session)
    retrying_clinic = await _clinic(db_session, org.id, "Retrying Clinic", "TAX-RETRY")
    db_session.add(
        WhatsappKapsoSettings(
            clinic_id=retrying_clinic.id,
            kapso_customer_id="cus_retrying",
            connection_status="pending",
        )
    )
    await db_session.commit()

    async def fail_if_called(api_key):
        raise AssertionError("a retry must never call the live capacity check at all")

    monkeypatch.setattr(kapso_client, "list_all_phone_numbers", fail_if_called)

    async def fake_create_setup_link(api_key, customer_id_, **kw):
        assert customer_id_ == "cus_retrying"
        return {
            "id": "link_retry",
            "url": "https://setup.kapso.ai/s/retry",
            "expires_at": "2026-12-20T00:00:00Z",
        }

    monkeypatch.setattr(kapso_client, "create_setup_link", fake_create_setup_link)

    row, url = await KapsoService.onboard_clinic(db_session, retrying_clinic.id)
    assert row.kapso_customer_id == "cus_retrying"
    assert url == "https://setup.kapso.ai/s/retry"


@pytest.mark.asyncio
async def test_raising_platform_capacity_unblocks_new_onboarding(
    db_session: AsyncSession, monkeypatch
) -> None:
    org = await _org(db_session)
    new_clinic = await _clinic(db_session, org.id, "New Clinic 4", "TAX-NEW4")
    admin = await _user(db_session, "capacity-admin@test.clinic")
    await db_session.commit()

    _mock_live_numbers(monkeypatch, [_number("occupied_number")])
    _mock_onboarding(monkeypatch)
    with pytest.raises(KapsoNotConfiguredError):
        await KapsoService.onboard_clinic(db_session, new_clinic.id)

    await KapsoCapacityAdmin.set_platform_capacity(db_session, 2, actor_user_id=admin.id)

    row, url = await KapsoService.onboard_clinic(db_session, new_clinic.id)
    assert row.kapso_customer_id == "cus_new"


# --------------------------------------------------------------------------- #
# Provider failure modes — must fail closed, never "capacity available"
# --------------------------------------------------------------------------- #


@pytest.mark.asyncio
async def test_provider_timeout_refuses_onboarding_not_permits_it(
    db_session: AsyncSession, monkeypatch
) -> None:
    org = await _org(db_session)
    new_clinic = await _clinic(db_session, org.id, "Timeout Clinic", "TAX-TIMEOUT")
    await db_session.commit()

    async def timing_out(api_key):
        raise kapso_client.KapsoError("HTTP error talking to Kapso: timed out")

    monkeypatch.setattr(kapso_client, "list_all_phone_numbers", timing_out)
    _mock_onboarding(monkeypatch)
    with pytest.raises(KapsoNotConfiguredError, match="could not verify"):
        await KapsoService.onboard_clinic(db_session, new_clinic.id)


@pytest.mark.asyncio
async def test_provider_5xx_failure_refuses_onboarding(
    db_session: AsyncSession, monkeypatch
) -> None:
    org = await _org(db_session)
    new_clinic = await _clinic(db_session, org.id, "5xx Clinic", "TAX-5XX")
    await db_session.commit()

    async def server_error(api_key):
        raise kapso_client.KapsoError("Kapso returned HTTP 500: internal error")

    monkeypatch.setattr(kapso_client, "list_all_phone_numbers", server_error)
    _mock_onboarding(monkeypatch)
    with pytest.raises(KapsoNotConfiguredError, match="could not verify"):
        await KapsoService.onboard_clinic(db_session, new_clinic.id)


@pytest.mark.asyncio
async def test_provider_rate_limit_refuses_onboarding(
    db_session: AsyncSession, monkeypatch
) -> None:
    org = await _org(db_session)
    new_clinic = await _clinic(db_session, org.id, "Rate Limited Clinic", "TAX-RL")
    await db_session.commit()

    async def rate_limited(api_key):
        raise kapso_client.KapsoRateLimitedError("Kapso returned HTTP 429", retry_after_seconds=5.0)

    monkeypatch.setattr(kapso_client, "list_all_phone_numbers", rate_limited)
    _mock_onboarding(monkeypatch)
    with pytest.raises(KapsoNotConfiguredError, match="could not verify"):
        await KapsoService.onboard_clinic(db_session, new_clinic.id)


@pytest.mark.asyncio
async def test_platform_capacity_http_endpoint_returns_503_on_provider_failure(
    client: AsyncClient, db_session: AsyncSession, monkeypatch
) -> None:
    admin = await _user(db_session, "capacity-503-admin@test.clinic")
    await _platform_member(db_session, admin.id, "platform_admin")
    await db_session.commit()

    async def failing(api_key):
        raise kapso_client.KapsoError("HTTP error talking to Kapso: connection refused")

    monkeypatch.setattr(kapso_client, "list_all_phone_numbers", failing)

    response = await client.get("/api/v1/whatsapp_kapso/platform/capacity", headers=_headers(admin))
    assert response.status_code == 503, response.text


# --------------------------------------------------------------------------- #
# client.list_all_phone_numbers — pagination, independent of the gate above
# --------------------------------------------------------------------------- #


@pytest.mark.asyncio
async def test_list_all_phone_numbers_follows_pagination(monkeypatch) -> None:
    pages = {
        1: {"data": [_number("n1"), _number("n2")], "meta": {"total_pages": 2}},
        2: {"data": [_number("n3")], "meta": {"total_pages": 2}},
    }
    seen_pages = []

    async def fake_get(api_key, url, params=None):
        seen_pages.append(params["page"])
        return pages[params["page"]]

    monkeypatch.setattr(kapso_client, "_get", fake_get)
    numbers = await kapso_client.list_all_phone_numbers("fake-key")
    assert [n["id"] for n in numbers] == ["n1", "n2", "n3"]
    assert seen_pages == [1, 2]


@pytest.mark.asyncio
async def test_list_all_phone_numbers_propagates_transport_error(monkeypatch) -> None:
    async def fake_get(api_key, url, params=None):
        raise kapso_client.KapsoError("HTTP error talking to Kapso: boom")

    monkeypatch.setattr(kapso_client, "_get", fake_get)
    with pytest.raises(kapso_client.KapsoError):
        await kapso_client.list_all_phone_numbers("fake-key")


# --------------------------------------------------------------------------- #
# Real concurrency — two separate sessions, not a same-session simulation
# --------------------------------------------------------------------------- #


@pytest.mark.asyncio
async def test_concurrent_onboarding_for_two_different_clinics_never_both_exceed_capacity() -> None:
    """Two genuinely concurrent `onboard_clinic` calls for two DIFFERENT
    clinics, against a Free-plan capacity of 1 with zero numbers occupied
    yet: exactly one must succeed, the other must be refused — never both
    succeeding (which would silently exceed the real plan limit). Uses
    two independent DB sessions + ``asyncio.gather``, the same shape this
    codebase's own currency-concurrency tests use, since a same-session
    simulation never actually exercises the advisory lock."""
    import app.modules.whatsapp_kapso.client as real_client_module

    async with async_session_maker() as setup_db:
        org = await _org(setup_db)
        clinic_a = await _clinic(setup_db, org.id, "Racer A", "TAX-RACE-A")
        clinic_b = await _clinic(setup_db, org.id, "Racer B", "TAX-RACE-B")
        await setup_db.commit()
        clinic_a_id, clinic_b_id = clinic_a.id, clinic_b.id

    import app.config as app_config

    original_api_key = app_config.settings.KAPSO_API_KEY
    app_config.settings.KAPSO_API_KEY = "central-api-key"

    original_list_all = real_client_module.list_all_phone_numbers
    original_list_customers = real_client_module.list_customers
    original_create_customer = real_client_module.create_customer
    original_create_setup_link = real_client_module.create_setup_link

    counter = {"customers_created": 0}

    async def fake_list_all_phone_numbers(api_key):
        return []

    async def fake_list_customers(api_key, *, external_customer_id):
        return None

    async def fake_create_customer(api_key, *, name, external_customer_id):
        counter["customers_created"] += 1
        return {"id": f"cus_race_{counter['customers_created']}"}

    async def fake_create_setup_link(api_key, customer_id, **kw):
        return {"id": "link_race", "url": "https://setup.kapso.ai/s/race", "expires_at": None}

    real_client_module.list_all_phone_numbers = fake_list_all_phone_numbers
    real_client_module.list_customers = fake_list_customers
    real_client_module.create_customer = fake_create_customer
    real_client_module.create_setup_link = fake_create_setup_link
    try:

        async def attempt(clinic_id):
            async with async_session_maker() as db:
                try:
                    await KapsoService.onboard_clinic(db, clinic_id)
                    return "succeeded"
                except KapsoNotConfiguredError:
                    return "refused"

        results = await asyncio.gather(attempt(clinic_a_id), attempt(clinic_b_id))
    finally:
        real_client_module.list_all_phone_numbers = original_list_all
        real_client_module.list_customers = original_list_customers
        real_client_module.create_customer = original_create_customer
        real_client_module.create_setup_link = original_create_setup_link
        app_config.settings.KAPSO_API_KEY = original_api_key

    assert sorted(results) == ["refused", "succeeded"], (
        f"expected exactly one success and one refusal at capacity=1, got {results}"
    )


# --------------------------------------------------------------------------- #
# HTTP surface
# --------------------------------------------------------------------------- #


@pytest.mark.asyncio
async def test_platform_admin_can_read_and_write_capacity(
    client: AsyncClient, db_session: AsyncSession, monkeypatch
) -> None:
    admin = await _user(db_session, "capacity-platform-admin@test.clinic")
    await _platform_member(db_session, admin.id, "platform_admin")
    await db_session.commit()
    _mock_live_numbers(monkeypatch, [])

    before = await client.get("/api/v1/whatsapp_kapso/platform/capacity", headers=_headers(admin))
    assert before.status_code == 200, before.text
    assert before.json()["data"]["capacity"] == 1
    assert before.json()["data"]["provisioned_or_pending"] == 0

    updated = await client.put(
        "/api/v1/whatsapp_kapso/platform/capacity",
        json={"capacity": 3},
        headers=_headers(admin),
    )
    assert updated.status_code == 200, updated.text
    assert updated.json()["data"]["capacity"] == 3

    after = await client.get("/api/v1/whatsapp_kapso/platform/capacity", headers=_headers(admin))
    assert after.json()["data"]["capacity"] == 3


@pytest.mark.asyncio
async def test_non_platform_user_denied_on_capacity_endpoints(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    user = await _user(db_session, "no-platform-access-capacity@test.clinic")
    await db_session.commit()

    for method, body in [("get", None), ("put", {"capacity": 2})]:
        call = getattr(client, method)
        response = await (
            call("/api/v1/whatsapp_kapso/platform/capacity", headers=_headers(user))
            if body is None
            else call("/api/v1/whatsapp_kapso/platform/capacity", json=body, headers=_headers(user))
        )
        assert response.status_code == 403, response.text


@pytest.mark.asyncio
async def test_clinic_admin_role_never_grants_platform_capacity_access(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    """A full clinic-admin (`role="admin"`, wildcard within their own
    clinic) must still be denied on the platform-only capacity endpoints
    — clinic-scoped RBAC and platform-scoped RBAC are disjoint systems
    (ADR 0048), confirmed here specifically for capacity rather than
    assumed from the quota endpoints' own equivalent test."""
    org = await _org(db_session)
    clinic = await _clinic(db_session, org.id, "Capacity Clinic Admin", "TAX-CLINADMIN")
    user = await _user(db_session, "clinic-admin-capacity@test.clinic")
    db_session.add(ClinicMembership(id=uuid4(), user_id=user.id, clinic_id=clinic.id, role="admin"))
    await db_session.commit()

    for method, body in [("get", None), ("put", {"capacity": 2})]:
        call = getattr(client, method)
        response = await (
            call("/api/v1/whatsapp_kapso/platform/capacity", headers=_headers(user))
            if body is None
            else call("/api/v1/whatsapp_kapso/platform/capacity", json=body, headers=_headers(user))
        )
        assert response.status_code == 403, response.text


# --------------------------------------------------------------------------- #
# Reconciliation jobs releasing/consuming capacity through the REAL code path
# (not just a row manually set to a terminal status) — item 8 of the
# 2026-12-23 follow-up: verify reservation expiry and abandoned onboarding
# through the real reconcile_pending_onboarding function.
# --------------------------------------------------------------------------- #


@pytest.mark.asyncio
async def test_expired_reservation_reconciliation_frees_capacity_for_a_new_clinic(
    db_session: AsyncSession, monkeypatch
) -> None:
    """An abandoned onboarding attempt (setup link expired, clinic never
    finished Meta's hosted flow) reserves capacity until
    ``reconcile_pending_onboarding`` actually runs and marks it
    ``expired`` — at capacity=1, a second clinic must stay blocked right
    up until that reconciliation happens, then succeed immediately after,
    through the REAL reconciliation code path (not a row edited directly
    by the test), proving the capacity fix and the existing abandoned-
    session reconciliation job correctly compose."""
    org = await _org(db_session)
    abandoned_clinic = await _clinic(db_session, org.id, "Abandoned Clinic", "TAX-ABANDON")
    new_clinic = await _clinic(db_session, org.id, "New Clinic Post Expiry", "TAX-POSTEXP")
    db_session.add(
        WhatsappKapsoSettings(
            clinic_id=abandoned_clinic.id,
            kapso_customer_id="cus_abandoned",
            connection_status="pending",
            setup_link_id="link_abandoned",
            setup_link_expires_at=datetime.now(UTC) - timedelta(minutes=5),
        )
    )
    await db_session.commit()

    _mock_live_numbers(monkeypatch, [])
    _mock_onboarding(monkeypatch)

    # Still blocked: the abandoned reservation hasn't been reconciled yet.
    with pytest.raises(KapsoNotConfiguredError, match="capacity exhausted"):
        await KapsoService.onboard_clinic(db_session, new_clinic.id)

    async def fake_list_setup_links(api_key, customer_id):
        assert customer_id == "cus_abandoned"
        return [{"id": "link_abandoned", "status": "expired", "whatsapp_setup_status": "pending"}]

    monkeypatch.setattr(kapso_client, "list_setup_links", fake_list_setup_links)

    reconciled = await KapsoService.reconcile_pending_onboarding(db_session)
    assert reconciled == 1
    assert await KapsoCapacityAdmin.provisioned_or_pending_count(db_session) == 0

    # Now succeeds — the real reconciliation job, not a manual test edit,
    # is what actually released the slot.
    row, url = await KapsoService.onboard_clinic(db_session, new_clinic.id)
    assert row.kapso_customer_id == "cus_new"


@pytest.mark.asyncio
async def test_dropped_webhook_completion_reconciliation_counts_as_connected_not_double(
    db_session: AsyncSession, monkeypatch
) -> None:
    """The OTHER reconciliation outcome: Kapso reports the setup as
    completed but the `phone_number.created` webhook never arrived.
    `_reconcile_completed_without_webhook` attaches the real
    `phone_number_id` directly — once that lands, the row is visible via
    Kapso's own live number list by that id, so the local count must NOT
    also keep counting it as a separate pending reservation (the
    "matched, not double-counted" guarantee under the real recovery path,
    not just the synthetic fixture in
    `test_matched_local_and_provider_record_counts_once_not_twice`)."""
    org = await _org(db_session)
    clinic = await _clinic(db_session, org.id, "Dropped Webhook Clinic", "TAX-DROPPED")
    db_session.add(
        WhatsappKapsoSettings(
            clinic_id=clinic.id,
            kapso_customer_id="cus_dropped",
            connection_status="pending",
            setup_link_id="link_dropped",
            setup_link_expires_at=datetime.now(UTC) - timedelta(minutes=5),
        )
    )
    await db_session.commit()

    async def fake_list_setup_links(api_key, customer_id):
        return [{"id": "link_dropped", "status": "used", "whatsapp_setup_status": "completed"}]

    async def fake_list_phone_numbers(api_key, *, customer_id):
        assert customer_id == "cus_dropped"
        return [
            {
                "id": "recovered_phone_id",
                "phone_number_id": "recovered_phone_id",
                "business_account_id": "BAID_RECOVERED",
                "display_phone_number": "+1 555 0199",
                # Supplied directly so `_on_phone_number_created` skips its
                # own best-effort fetch branch — irrelevant to what this
                # test actually verifies (capacity accounting).
                "verified_name": "Recovered Clinic",
            }
        ]

    async def fake_create_number_webhook(api_key, phone_number_id, *, url, secret_key, events):
        return {"id": "wh_recovered"}

    monkeypatch.setattr(kapso_client, "list_setup_links", fake_list_setup_links)
    monkeypatch.setattr(kapso_client, "list_phone_numbers", fake_list_phone_numbers)
    monkeypatch.setattr(kapso_client, "create_number_webhook", fake_create_number_webhook)

    reconciled = await KapsoService.reconcile_pending_onboarding(db_session)
    assert reconciled == 1

    # The live number list now reports this same number (what a real
    # Kapso account would show post-recovery) — the local row also has
    # phone_number_id set, so it must be excluded from the local-pending
    # count and counted exactly once via the live source.
    _mock_live_numbers(monkeypatch, [_number("recovered_phone_id")])
    assert await KapsoCapacityAdmin.provisioned_or_pending_count(db_session) == 1
