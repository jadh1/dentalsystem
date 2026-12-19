"""Phase 6 of the "fully managed WhatsApp" mandate: monitoring.

Closes the one visibility gap explicitly flagged (not built) during
Phases 1/2: a staged ``WhatsappKapsoInboundEvent``/``WhatsappKapsoPlatformEvent``
row that exhausts ``max_attempts`` is correctly never retried again by
``process_staged_platform_events``/the inbound poller, but nothing
surfaced that fact anywhere — a clinic could sit silently stuck with a
dead-lettered ``phone_number.created`` webhook for up to 30 days before
the existing Phase 3 reconciliation sweep happened to notice.

This is read-only detection/visibility, wired into two existing,
already-authoritative surfaces (never a new, competing mechanism):
``readiness.get_readiness`` (a new, deliberately non-gating
``event_processing_health`` dimension) and ``integration_health``'s
free-form ``counts`` dict. No alerting/escalation is implemented here —
that needs platform RBAC to know who to notify, the dedicated
whatsapp-platform-admin worktree's exclusive territory.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from uuid import uuid4

import pytest

from app.core.email.encryption import encrypt_password
from app.modules.whatsapp_kapso.integration_health import whatsapp_integration_health
from app.modules.whatsapp_kapso.models import (
    WhatsappKapsoInboundEvent,
    WhatsappKapsoPlatformEvent,
    WhatsappKapsoSettings,
)
from app.modules.whatsapp_kapso.readiness import ReadinessState, get_readiness
from app.modules.whatsapp_kapso.service import KapsoService


def _inbound_event(clinic_id, *, status: str, attempts: int, max_attempts: int = 5):
    return WhatsappKapsoInboundEvent(
        clinic_id=clinic_id,
        raw_body=json.dumps({"message": {"text": {"body": "x"}}}).encode(),
        headers={},
        status=status,
        attempts=attempts,
        max_attempts=max_attempts,
        received_at=datetime.now(UTC),
    )


def _platform_event(clinic_id, *, event_id: str, status: str, attempts: int, max_attempts: int = 5):
    return WhatsappKapsoPlatformEvent(
        kapso_event_id=event_id,
        event_type="whatsapp.phone_number.created",
        clinic_id=clinic_id,
        raw_body=json.dumps({"id": event_id, "event": "whatsapp.phone_number.created"}).encode(),
        headers={},
        status=status,
        attempts=attempts,
        max_attempts=max_attempts,
        received_at=datetime.now(UTC),
    )


@pytest.mark.asyncio
async def test_count_dead_lettered_events_only_counts_exhausted_failed_rows(
    db_session, test_clinic
):
    """A 'failed' row that still has retries left (attempts < max_attempts)
    is not dead-lettered — it will be picked up again by the existing
    poller. Only attempts >= max_attempts is permanent."""
    db_session.add_all(
        [
            _inbound_event(test_clinic.id, status="failed", attempts=5, max_attempts=5),  # dead
            _inbound_event(
                test_clinic.id, status="failed", attempts=2, max_attempts=5
            ),  # retryable
            _inbound_event(test_clinic.id, status="done", attempts=1, max_attempts=5),  # succeeded
            _platform_event(
                test_clinic.id, event_id="evt-dead", status="failed", attempts=5, max_attempts=5
            ),  # dead
            _platform_event(
                test_clinic.id, event_id="evt-retry", status="failed", attempts=1, max_attempts=5
            ),  # retryable
        ]
    )
    await db_session.commit()

    counts = await KapsoService.count_dead_lettered_events(db_session, test_clinic.id)
    assert counts == {"dead_lettered_inbound_events": 1, "dead_lettered_platform_events": 1}


@pytest.mark.asyncio
async def test_count_dead_lettered_events_is_zero_with_no_rows(db_session, test_clinic):
    counts = await KapsoService.count_dead_lettered_events(db_session, test_clinic.id)
    assert counts == {"dead_lettered_inbound_events": 0, "dead_lettered_platform_events": 0}


@pytest.mark.asyncio
async def test_count_dead_lettered_events_tenant_isolation(db_session, test_clinic):
    from app.core.auth.models import Clinic

    other = Clinic(
        id=uuid4(), name="Other Clinic P6", tax_id="TAX-P6-0001", address={}, settings={}
    )
    db_session.add(other)
    await db_session.flush()
    db_session.add(_inbound_event(other.id, status="failed", attempts=5, max_attempts=5))
    await db_session.commit()

    counts = await KapsoService.count_dead_lettered_events(db_session, test_clinic.id)
    assert counts["dead_lettered_inbound_events"] == 0


@pytest.mark.asyncio
async def test_event_processing_health_verified_when_nothing_dead_lettered(db_session, test_clinic):
    result = await get_readiness(db_session, test_clinic.id, test_clinic.organization_id)
    assert result.event_processing_health.state == ReadinessState.VERIFIED


@pytest.mark.asyncio
async def test_event_processing_health_blocked_and_reports_counts_in_detail(
    db_session, test_clinic
):
    db_session.add_all(
        [
            _inbound_event(test_clinic.id, status="failed", attempts=5, max_attempts=5),
            _platform_event(
                test_clinic.id, event_id="evt-dead-2", status="failed", attempts=5, max_attempts=5
            ),
        ]
    )
    await db_session.commit()

    result = await get_readiness(db_session, test_clinic.id, test_clinic.organization_id)
    assert result.event_processing_health.state == ReadinessState.BLOCKED
    assert "1 onboarding/account platform event" in result.event_processing_health.detail
    assert "1 inbound message event" in result.event_processing_health.detail


@pytest.mark.asyncio
async def test_event_processing_health_does_not_gate_operational(db_session, test_clinic):
    """Mandatory Phase 6 invariant: a dead-lettered event must never by
    itself flip an otherwise-healthy clinic to non-operational — see
    readiness.py's _rollup, deliberately unchanged by this dimension."""
    from app.modules.notifications.models import CommunicationMessage
    from app.modules.whatsapp_kapso.models import WhatsappKapsoTemplate

    settings = WhatsappKapsoSettings(
        clinic_id=test_clinic.id,
        api_key_encrypted=encrypt_password("k"),
        webhook_secret_encrypted=encrypt_password("s"),
        phone_number_id="PNID-P6-OK",
        is_active=True,
    )
    db_session.add(settings)
    db_session.add(
        WhatsappKapsoTemplate(
            clinic_id=test_clinic.id,
            name="appt_reminder",
            language="en_US",
            category="UTILITY",
            status="approved",
            synced_at=datetime.now(UTC),
        )
    )
    db_session.add(
        CommunicationMessage(
            clinic_id=test_clinic.id,
            channel="whatsapp",
            to_address="+15551234567",
            template_key="appointment_reminder",
            status="delivered",
            provider="whatsapp_kapso",
            provider_message_id=f"wamid.{uuid4()}",
            sent_at=datetime.now(UTC),
            delivered_at=datetime.now(UTC),
        )
    )
    db_session.add(_inbound_event(test_clinic.id, status="failed", attempts=5, max_attempts=5))
    await db_session.commit()

    result = await get_readiness(db_session, test_clinic.id, test_clinic.organization_id)
    assert result.event_processing_health.state == ReadinessState.BLOCKED
    assert result.operational is True, result.operational_detail


@pytest.mark.asyncio
async def test_integration_health_omits_dead_letter_keys_when_zero(db_session, test_clinic):
    """Preserves the pre-Phase-6 ``counts or None`` collapse for a clinic
    with genuinely nothing to report — must not regress to always-present
    zero-value keys."""
    health = await whatsapp_integration_health(db_session, test_clinic.id)
    assert health.counts is None


@pytest.mark.asyncio
async def test_integration_health_merges_nonzero_dead_letter_counts(db_session, test_clinic):
    db_session.add(_inbound_event(test_clinic.id, status="failed", attempts=5, max_attempts=5))
    await db_session.commit()

    health = await whatsapp_integration_health(db_session, test_clinic.id)
    assert health.counts is not None
    assert health.counts["dead_lettered_inbound_events"] == 1


@pytest.mark.asyncio
async def test_integration_health_degrades_an_otherwise_ok_clinic_with_dead_letters(
    db_session, test_clinic
):
    from app.modules.notifications.models import CommunicationMessage
    from app.modules.whatsapp_kapso.models import WhatsappKapsoTemplate

    db_session.add(
        WhatsappKapsoSettings(
            clinic_id=test_clinic.id,
            api_key_encrypted=encrypt_password("k"),
            webhook_secret_encrypted=encrypt_password("s"),
            phone_number_id="PNID-P6-IH",
            is_active=True,
        )
    )
    db_session.add(
        WhatsappKapsoTemplate(
            clinic_id=test_clinic.id,
            name="appt_reminder",
            language="en_US",
            category="UTILITY",
            status="approved",
            synced_at=datetime.now(UTC),
        )
    )
    db_session.add(
        CommunicationMessage(
            clinic_id=test_clinic.id,
            channel="whatsapp",
            to_address="+15551234567",
            template_key="appointment_reminder",
            status="delivered",
            provider="whatsapp_kapso",
            provider_message_id=f"wamid.{uuid4()}",
            sent_at=datetime.now(UTC),
            delivered_at=datetime.now(UTC),
        )
    )
    db_session.add(_inbound_event(test_clinic.id, status="failed", attempts=5, max_attempts=5))
    await db_session.commit()

    health = await whatsapp_integration_health(db_session, test_clinic.id)
    assert health.state == "degraded"


@pytest.mark.asyncio
async def test_integration_health_reports_exhausted_organization_quota(db_session, test_clinic):
    """GitHub #109 (DF-108): whatsapp_integration_health used to call
    get_readiness with organization_id=None unconditionally, which skips
    the organization-quota provider entirely (NOT_APPLICABLE) rather
    than reporting it unavailable — so this unified view could report
    "ok" for a clinic whose organization has fully exhausted its
    centrally-managed WhatsApp allowance, while the dedicated
    /whatsapp_kapso/readiness endpoint (which does resolve the real
    organization) correctly reported the blocker. Every other gate here
    is deliberately healthy, same setup as the dead-letter test above,
    isolating the quota signal as the one and only difference."""
    from uuid import uuid4

    from app.core.auth.models import Organization
    from app.modules.notifications.models import CommunicationMessage
    from app.modules.whatsapp_kapso.models import WhatsappKapsoTemplate, WhatsappOrganizationQuota

    org = Organization(id=uuid4(), name="Quota-Exhausted Org")
    db_session.add(org)
    await db_session.flush()
    test_clinic.organization_id = org.id

    db_session.add(
        WhatsappKapsoSettings(
            clinic_id=test_clinic.id,
            # centrally_managed — a kapso_customer_id, never an
            # api_key_encrypted, is what makes credential_mode
            # "centrally_managed" (the only mode this quota gates).
            kapso_customer_id="kapso_cust_109",
            webhook_secret_encrypted=encrypt_password("s"),
            phone_number_id="PNID-P109-IH",
            connection_status="connected",
            is_active=True,
        )
    )
    db_session.add(
        WhatsappKapsoTemplate(
            clinic_id=test_clinic.id,
            name="appt_reminder",
            language="en_US",
            category="UTILITY",
            status="approved",
            synced_at=datetime.now(UTC),
        )
    )
    db_session.add(
        CommunicationMessage(
            clinic_id=test_clinic.id,
            channel="whatsapp",
            to_address="+15551234567",
            template_key="appointment_reminder",
            status="delivered",
            provider="whatsapp_kapso",
            provider_message_id=f"wamid.{uuid4()}",
            sent_at=datetime.now(UTC),
            delivered_at=datetime.now(UTC),
        )
    )
    db_session.add(
        WhatsappOrganizationQuota(
            organization_id=org.id,
            monthly_allowance_override=3,
            centrally_managed_messages_used=3,
            period_start=datetime.now(UTC).date().replace(day=1),
        )
    )
    await db_session.commit()

    health = await whatsapp_integration_health(db_session, test_clinic.id)

    assert health.state == "degraded"
    assert "organization_quota" in health.detail
    assert "exhausted" in health.detail.lower()


@pytest.mark.asyncio
async def test_readiness_endpoint_exposes_event_processing_health(
    client, auth_headers, test_clinic, db_session
):
    db_session.add(_inbound_event(test_clinic.id, status="failed", attempts=5, max_attempts=5))
    await db_session.commit()

    resp = await client.get("/api/v1/whatsapp_kapso/readiness", headers=auth_headers)
    assert resp.status_code == 200
    body = resp.json()["data"]
    assert body["event_processing_health"]["state"] == "blocked"
    assert body["operational"] is False  # no connection at all in this test — unrelated blocker
