"""Phase 7 of the "fully managed WhatsApp" mandate: the doctor-facing,
clinic-safe connection experience.

Mandatory invariants under test:

- ``derive_doctor_facing_status`` never surfaces a provider/internal
  problem (payment, templates, transport, dead-lettered events, account
  restriction) as something the clinic must act on — only an expired
  authorization window does (``action_required``).
- The ``/connection`` response — and every endpoint that returns the
  same contract — never carries a raw provider identifier, credential,
  or technical diagnostic.
- The quota contract is honest: ``available`` is only true once a real
  organization-quota provider is registered; numeric fields stay
  ``None`` otherwise, never a fabricated allowance.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest

from app.core.email.encryption import encrypt_password
from app.modules.whatsapp_kapso.models import WhatsappKapsoSettings
from app.modules.whatsapp_kapso.readiness import (
    DimensionStatus,
    DoctorFacingStatus,
    ReadinessState,
    WhatsappReadiness,
    derive_doctor_facing_status,
)
from app.modules.whatsapp_kapso.service import KapsoService

_UNKNOWN = DimensionStatus(ReadinessState.UNKNOWN, "")


def _readiness(**overrides) -> WhatsappReadiness:
    base = WhatsappReadiness(
        clinic_id=uuid4(),
        connection=_UNKNOWN,
        ownership=_UNKNOWN,
        webhook_registration=_UNKNOWN,
        outbound_evidence=_UNKNOWN,
        inbound_evidence=_UNKNOWN,
        payment_eligibility=_UNKNOWN,
        templates=_UNKNOWN,
        provider_availability=_UNKNOWN,
        funding_configuration=_UNKNOWN,
        display_name=_UNKNOWN,
        organization_quota=DimensionStatus(ReadinessState.NOT_APPLICABLE, ""),
        event_processing_health=DimensionStatus(ReadinessState.VERIFIED, ""),
        operational=False,
        operational_detail="",
    )
    return replace(base, **overrides)


def _central_row(
    *, connection_status: str, phone_number_id: str | None = None, setup_link_expires_at=None
) -> WhatsappKapsoSettings:
    return WhatsappKapsoSettings(
        clinic_id=uuid4(),
        kapso_customer_id=f"cus_{uuid4()}",
        connection_status=connection_status,
        phone_number_id=phone_number_id,
        setup_link_expires_at=setup_link_expires_at,
    )


def test_no_settings_at_all_is_not_connected():
    assert derive_doctor_facing_status(_readiness(), None) == DoctorFacingStatus.NOT_CONNECTED


def test_pending_within_window_is_awaiting_authorization():
    row = _central_row(
        connection_status="pending",
        setup_link_expires_at=datetime.now(UTC) + timedelta(days=1),
    )
    assert (
        derive_doctor_facing_status(_readiness(), row) == DoctorFacingStatus.AWAITING_AUTHORIZATION
    )


def test_pending_past_expiry_is_action_required():
    row = _central_row(
        connection_status="pending",
        setup_link_expires_at=datetime.now(UTC) - timedelta(hours=1),
    )
    assert derive_doctor_facing_status(_readiness(), row) == DoctorFacingStatus.ACTION_REQUIRED


def test_pending_with_dead_lettered_event_is_processing_issue_not_action_required():
    """A dead-lettered platform event (Phase 6) while pending is never the
    clinic's fault, even if the setup link also happens to be expired —
    the internal-failure framing must win."""
    row = _central_row(
        connection_status="pending",
        setup_link_expires_at=datetime.now(UTC) - timedelta(hours=1),
    )
    readiness = _readiness(
        event_processing_health=DimensionStatus(ReadinessState.BLOCKED, "1 platform event failed")
    )
    assert derive_doctor_facing_status(readiness, row) == DoctorFacingStatus.PROCESSING_ISSUE


def test_connected_and_operational():
    row = _central_row(connection_status="connected", phone_number_id="PNID-1")
    readiness = _readiness(operational=True)
    assert derive_doctor_facing_status(readiness, row) == DoctorFacingStatus.OPERATIONAL


def test_connected_but_never_sent_anything_is_preparing():
    row = _central_row(connection_status="connected", phone_number_id="PNID-1")
    assert derive_doctor_facing_status(_readiness(), row) == DoctorFacingStatus.CONNECTED_PREPARING


@pytest.mark.parametrize(
    "blocked_dimension",
    ["templates", "payment_eligibility"],
)
def test_connected_with_an_internal_blocker_is_limited_never_action_required(blocked_dimension):
    """Mandatory Phase 7 invariant (section J): a doctor must never be
    told to fix a template mapping or add a payment card — these always
    map to LIMITED, never ACTION_REQUIRED."""
    row = _central_row(connection_status="connected", phone_number_id="PNID-1")
    readiness = _readiness(**{blocked_dimension: DimensionStatus(ReadinessState.BLOCKED, "x")})
    assert derive_doctor_facing_status(readiness, row) == DoctorFacingStatus.LIMITED


def test_connected_with_transport_failure_is_temporarily_unavailable():
    row = _central_row(connection_status="connected", phone_number_id="PNID-1")
    readiness = _readiness(
        provider_availability=DimensionStatus(ReadinessState.DEGRADED, "transport")
    )
    assert derive_doctor_facing_status(readiness, row) == DoctorFacingStatus.TEMPORARILY_UNAVAILABLE


def test_connected_with_dead_lettered_event_is_temporarily_unavailable():
    row = _central_row(connection_status="connected", phone_number_id="PNID-1")
    readiness = _readiness(event_processing_health=DimensionStatus(ReadinessState.BLOCKED, "x"))
    assert derive_doctor_facing_status(readiness, row) == DoctorFacingStatus.TEMPORARILY_UNAVAILABLE


def test_connected_with_unconfirmed_webhook_is_temporarily_unavailable():
    """Final-acceptance audit (2026-12-10) finding: without this branch,
    an unconfirmed webhook registration fell through to the catch-all
    CONNECTED_PREPARING — misleadingly reading as "just needs a few more
    minutes" for a condition that may never self-resolve, and that
    section J forbids ever asking the doctor to fix directly."""
    row = _central_row(connection_status="connected", phone_number_id="PNID-1")
    readiness = _readiness(
        webhook_registration=DimensionStatus(ReadinessState.DEGRADED, "not confirmed")
    )
    assert derive_doctor_facing_status(readiness, row) == DoctorFacingStatus.TEMPORARILY_UNAVAILABLE


def test_account_error_is_temporarily_unavailable_never_action_required():
    row = _central_row(connection_status="error")
    assert (
        derive_doctor_facing_status(_readiness(), row) == DoctorFacingStatus.TEMPORARILY_UNAVAILABLE
    )


def test_disconnected_is_disconnected():
    row = _central_row(connection_status="disconnected")
    assert derive_doctor_facing_status(_readiness(), row) == DoctorFacingStatus.DISCONNECTED


def test_self_managed_without_number_is_not_connected():
    row = WhatsappKapsoSettings(
        clinic_id=uuid4(),
        api_key_encrypted=encrypt_password("k"),
        webhook_secret_encrypted=encrypt_password("s"),
    )
    assert derive_doctor_facing_status(_readiness(), row) == DoctorFacingStatus.NOT_CONNECTED


def test_self_managed_with_number_follows_operational_rollup():
    row = WhatsappKapsoSettings(
        clinic_id=uuid4(),
        api_key_encrypted=encrypt_password("k"),
        webhook_secret_encrypted=encrypt_password("s"),
        phone_number_id="PNID-SELF",
    )
    assert derive_doctor_facing_status(_readiness(operational=True), row) == (
        DoctorFacingStatus.OPERATIONAL
    )
    assert derive_doctor_facing_status(_readiness(operational=False), row) == (
        DoctorFacingStatus.LIMITED
    )


@pytest.mark.asyncio
async def test_quota_response_reflects_real_numbers_for_a_centrally_managed_clinic(
    db_session, test_clinic
):
    """Platform administration foundation, Stage 4: the quota contract is
    now backed by real numbers for a centrally-managed connection — no
    longer hardcoded to always-False (the Phase 7 placeholder this test
    originally proved), and never fabricated for a self-managed one,
    which has no allowance concept at all."""
    from app.core.auth.models import Organization
    from app.modules.whatsapp_kapso.router import _quota_response

    org = Organization(id=uuid4(), name="Quota Response Test Org")
    db_session.add(org)
    await db_session.flush()
    test_clinic.organization_id = org.id
    await db_session.commit()

    central_row = WhatsappKapsoSettings(
        clinic_id=test_clinic.id,
        kapso_customer_id="cus_quota_resp",
        connection_status="connected",
        phone_number_id="PNID-QUOTA",
    )
    available = await _quota_response(db_session, org.id, central_row)
    assert available.available is True
    assert available.allowance == 200  # the platform default, never sent against yet
    assert available.used == 0
    assert available.remaining == 200
    assert available.reset_at is not None

    self_managed_row = WhatsappKapsoSettings(
        clinic_id=test_clinic.id,
        api_key_encrypted=encrypt_password("k"),
        webhook_secret_encrypted=encrypt_password("s"),
        phone_number_id="PNID-SELF",
    )
    unavailable = await _quota_response(db_session, org.id, self_managed_row)
    assert unavailable.available is False
    assert unavailable.allowance is None

    no_org = await _quota_response(db_session, None, central_row)
    assert no_org.available is False


@pytest.mark.asyncio
async def test_connection_endpoint_never_leaks_raw_identifiers(
    client, auth_headers, test_clinic, db_session
):
    row = WhatsappKapsoSettings(
        clinic_id=test_clinic.id,
        kapso_customer_id="cus_secret_marker",
        connection_status="connected",
        phone_number_id="PNID-SECRET-MARKER",
        business_account_id="BAID-SECRET-MARKER",
        display_phone_number="+1 555 0100",
        verified_business_name="Acme Dental",
    )
    db_session.add(row)
    await db_session.commit()

    resp = await client.get("/api/v1/whatsapp_kapso/connection", headers=auth_headers)
    assert resp.status_code == 200
    assert "PNID-SECRET-MARKER" not in resp.text
    assert "BAID-SECRET-MARKER" not in resp.text
    assert "cus_secret_marker" not in resp.text
    body = resp.json()["data"]
    assert body["business_name"] == "Acme Dental"
    assert body["display_phone_number"] == "+1 555 0100"
    assert body["quota"]["available"] is False
    assert body["quota"]["allowance"] is None


@pytest.mark.asyncio
async def test_connection_endpoint_not_connected(client, auth_headers, test_clinic, db_session):
    resp = await client.get("/api/v1/whatsapp_kapso/connection", headers=auth_headers)
    assert resp.status_code == 200
    body = resp.json()["data"]
    assert body["status"] == "not_connected"
    assert body["can_disconnect"] is False


@pytest.mark.asyncio
async def test_disconnect_endpoint_returns_connection_contract_not_raw_settings(
    client, auth_headers, test_clinic, db_session
):
    row = WhatsappKapsoSettings(
        clinic_id=test_clinic.id,
        kapso_customer_id="cus_disc_marker",
        connection_status="connected",
        phone_number_id="PNID-DISC-MARKER",
    )
    db_session.add(row)
    await db_session.commit()

    resp = await client.post("/api/v1/whatsapp_kapso/onboard/disconnect", headers=auth_headers)
    assert resp.status_code == 200
    assert "PNID-DISC-MARKER" not in resp.text
    body = resp.json()["data"]
    assert body["status"] == "disconnected"
    assert "phone_number_id" not in body


@pytest.mark.asyncio
async def test_assisted_onboarding_request_is_recorded_and_never_automates_anything(
    client, auth_headers, test_clinic, db_session
):
    resp = await client.post(
        "/api/v1/whatsapp_kapso/assisted-onboarding-request", headers=auth_headers
    )
    assert resp.status_code == 200
    assert resp.json()["data"]["requested_at"] is not None

    row = await KapsoService.get_settings(db_session, test_clinic.id)
    assert row is not None
    assert row.assisted_onboarding_requested_at is not None
    # Nothing automated: still unconfigured, no customer/number created.
    assert row.credential_mode == "unconfigured"
    assert row.kapso_customer_id is None
    assert row.phone_number_id is None


@pytest.mark.asyncio
async def test_assisted_onboarding_request_tenant_isolation(
    client, auth_headers, test_clinic, db_session
):
    from app.core.auth.models import Clinic

    other = Clinic(
        id=uuid4(), name="Other Clinic P7", tax_id="TAX-P7-0001", address={}, settings={}
    )
    db_session.add(other)
    await db_session.commit()

    await client.post("/api/v1/whatsapp_kapso/assisted-onboarding-request", headers=auth_headers)

    other_row = await KapsoService.get_settings(db_session, other.id)
    assert other_row is None


@pytest.mark.asyncio
async def test_assisted_onboarding_request_is_idempotent_and_updates_timestamp(
    client, auth_headers, test_clinic, db_session
):
    """Calling it twice must not create a second row or error — it's a
    plain upsert of the timestamp, safe to retry (e.g. a doctor clicking
    the button twice)."""
    first = await client.post(
        "/api/v1/whatsapp_kapso/assisted-onboarding-request", headers=auth_headers
    )
    assert first.status_code == 200
    second = await client.post(
        "/api/v1/whatsapp_kapso/assisted-onboarding-request", headers=auth_headers
    )
    assert second.status_code == 200
    assert second.json()["data"]["requested_at"] >= first.json()["data"]["requested_at"]

    row = await KapsoService.get_settings(db_session, test_clinic.id)
    assert row is not None
    assert row.credential_mode == "unconfigured"


@pytest.mark.asyncio
async def test_legacy_settings_endpoint_no_longer_exposes_raw_identifiers(
    client, auth_headers, test_clinic, db_session
):
    """Phase 7 final-acceptance audit (2026-12-10): the old
    ``KapsoSettingsPage.vue`` is gone and nothing in the frontend calls
    ``GET/PUT /settings`` any more (confirmed by a full-codebase grep) —
    but the endpoint itself is still reachable by anyone holding
    ``whatsapp_kapso.settings.read``, so the raw identifiers must be
    gone from its *response*, not just unused by the UI. Data
    minimization, not new RBAC: has_phone_number/has_business_account
    replace the raw values, mirroring the existing has_api_key/
    has_webhook_secret convention.
    """
    row = WhatsappKapsoSettings(
        clinic_id=test_clinic.id,
        kapso_customer_id="cus_legacy_marker",
        connection_status="connected",
        phone_number_id="PNID-LEGACY-MARKER",
        business_account_id="BAID-LEGACY-MARKER",
        display_phone_number="+1 555 0177",
    )
    db_session.add(row)
    await db_session.commit()

    resp = await client.get("/api/v1/whatsapp_kapso/settings", headers=auth_headers)
    assert resp.status_code == 200
    assert "PNID-LEGACY-MARKER" not in resp.text
    assert "BAID-LEGACY-MARKER" not in resp.text
    assert "cus_legacy_marker" not in resp.text
    body = resp.json()["data"]
    assert body["has_phone_number"] is True
    assert body["has_business_account"] is True
    assert body["display_phone_number"] == "+1 555 0177"
    assert "phone_number_id" not in body
    assert "business_account_id" not in body
