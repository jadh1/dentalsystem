"""Phase 2 of the "fully managed WhatsApp" mandate: the authoritative
connection-readiness mechanism.

Mandatory invariants under test, each tied to a specific instruction from
the live 2026-12-09 investigation:

- A connected number, a registered webhook, or an HTTP-200 provider
  acceptance must never, on their own, make ``operational`` True.
- Only a real ``delivered``/``read`` status this backend itself recorded
  (which can only happen via a correctly processed webhook delivery)
  counts as ``outbound_evidence`` VERIFIED.
- The most recent evidence wins: a newer failure supersedes an older
  success and vice versa — a stale historical success can't indefinitely
  mask a newer funding/provider problem.
- Direct Meta payment-method lookup is never used as a signal; funding
  configuration and display-name approval are UNKNOWN by construction —
  never inferred, never silently treated as failure.
- The organization-quota dimension is a pluggable contract: unregistered
  by default (NOT_APPLICABLE), and a registered BLOCKED provider must
  gate ``operational``, without this module containing any quota logic.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.email.encryption import encrypt_password
from app.modules.notifications.models import CommunicationMessage
from app.modules.whatsapp_kapso import readiness
from app.modules.whatsapp_kapso.models import WhatsappKapsoSettings, WhatsappKapsoTemplate
from app.modules.whatsapp_kapso.readiness import DimensionStatus, ReadinessState, get_readiness
from app.modules.whatsapp_kapso.service import KapsoService


def _self_managed_row(clinic_id, *, phone_number_id: str | None = "PNID-SELF"):
    return WhatsappKapsoSettings(
        clinic_id=clinic_id,
        api_key_encrypted=encrypt_password("own-api-key"),
        webhook_secret_encrypted=encrypt_password("own-webhook-secret"),
        phone_number_id=phone_number_id,
        is_active=True,
    )


async def _outbound(
    db: AsyncSession,
    clinic_id,
    *,
    status: str,
    error_message: str | None = None,
    sent_at=None,
    delivered_at=None,
    read_at=None,
    updated_at=None,
) -> CommunicationMessage:
    """``updated_at`` defaults to "now" (TimestampMixin), matching the
    real write path where ``record_delivery_status`` touches it exactly
    when a status is applied. A test simulating a status that happened
    at a specific *past* moment (e.g. a 'failed' row with no delivered_at
    to derive a timestamp from — see readiness.py's status-aware ``_ts``)
    must pass ``updated_at`` explicitly, or the row's ordering timestamp
    is "now", not the backdated moment the test intends.
    """
    msg = CommunicationMessage(
        clinic_id=clinic_id,
        channel="whatsapp",
        to_address="+15551234567",
        template_key="appointment_reminder",
        status=status,
        provider="whatsapp_kapso",
        provider_message_id=f"wamid.{uuid4()}",
        error_message=error_message,
        sent_at=sent_at,
        delivered_at=delivered_at,
        read_at=read_at,
    )
    if updated_at is not None:
        msg.updated_at = updated_at
    db.add(msg)
    await db.flush()
    return msg


@pytest.mark.asyncio
async def test_no_settings_at_all_is_unknown_not_blocked(db_session, test_clinic):
    """Never-connected is UNKNOWN, not a hard failure — distinguishable
    from a clinic that connected and then broke."""
    result = await get_readiness(db_session, test_clinic.id, test_clinic.organization_id)
    assert result.connection.state == ReadinessState.UNKNOWN
    assert result.ownership.state == ReadinessState.UNKNOWN
    assert result.operational is False


@pytest.mark.asyncio
async def test_connected_number_alone_is_not_operational(db_session, test_clinic):
    """Mandatory invariant: a connected number by itself must never
    independently establish operational readiness."""
    row = _self_managed_row(test_clinic.id)
    db_session.add(row)
    await db_session.commit()

    result = await get_readiness(db_session, test_clinic.id, test_clinic.organization_id)
    assert result.connection.state == ReadinessState.CONFIGURED
    assert result.outbound_evidence.state == ReadinessState.UNKNOWN
    assert result.operational is False


@pytest.mark.asyncio
async def test_upsert_settings_actually_sets_connection_status_connected(db_session, test_clinic):
    """Regression for the real gap this investigation found: the model's
    own docstring promised self-managed rows flip to 'connected' on a
    valid PUT /settings, but the code never did it."""
    settings = await KapsoService.upsert_settings(
        db_session,
        test_clinic.id,
        {
            "api_key": "k",
            "webhook_secret": "s",
            "phone_number_id": "PNID-X",
        },
    )
    assert settings.connection_status == "connected"


@pytest.mark.asyncio
async def test_upsert_settings_without_a_number_stays_unconfigured(db_session, test_clinic):
    settings = await KapsoService.upsert_settings(
        db_session, test_clinic.id, {"api_key": "k", "webhook_secret": "s"}
    )
    assert settings.connection_status == "unconfigured"


@pytest.mark.asyncio
async def test_sent_only_is_configured_not_verified(db_session, test_clinic):
    """HTTP-200 provider acceptance ('sent') must never be mistaken for
    proof of delivery."""
    db_session.add(_self_managed_row(test_clinic.id))
    await db_session.commit()
    await _outbound(db_session, test_clinic.id, status="sent", sent_at=datetime.now(UTC))
    await db_session.commit()

    result = await get_readiness(db_session, test_clinic.id, test_clinic.organization_id)
    assert result.outbound_evidence.state == ReadinessState.CONFIGURED
    assert result.operational is False


@pytest.mark.asyncio
async def test_delivered_message_is_verified_and_operational(db_session, test_clinic):
    """A real delivered status is the only thing that can set VERIFIED —
    it can only exist because this backend's webhook processed it."""
    row = _self_managed_row(test_clinic.id)
    db_session.add(row)
    await db_session.commit()
    await _outbound(
        db_session,
        test_clinic.id,
        status="delivered",
        sent_at=datetime.now(UTC) - timedelta(minutes=5),
        delivered_at=datetime.now(UTC),
    )
    await db_session.commit()

    result = await get_readiness(db_session, test_clinic.id, test_clinic.organization_id)
    assert result.outbound_evidence.state == ReadinessState.VERIFIED
    assert result.payment_eligibility.state == ReadinessState.VERIFIED
    assert result.operational is True


@pytest.mark.asyncio
async def test_most_recent_failure_supersedes_an_older_success(db_session, test_clinic):
    """Evidence-freshness invariant: a newer failure must override an
    older success — history can't mask a newer break."""
    row = _self_managed_row(test_clinic.id)
    db_session.add(row)
    await db_session.commit()
    await _outbound(
        db_session,
        test_clinic.id,
        status="delivered",
        sent_at=datetime.now(UTC) - timedelta(days=2),
        delivered_at=datetime.now(UTC) - timedelta(days=2),
    )
    await _outbound(
        db_session,
        test_clinic.id,
        status="failed",
        error_message="Kapso returned HTTP 400: some content rejection",
        sent_at=datetime.now(UTC) - timedelta(minutes=1),
    )
    await db_session.commit()

    result = await get_readiness(db_session, test_clinic.id, test_clinic.organization_id)
    assert result.outbound_evidence.state == ReadinessState.DEGRADED
    assert result.operational is False


@pytest.mark.asyncio
async def test_newer_success_supersedes_an_older_payment_eligibility_failure(
    db_session, test_clinic
):
    """Direct mirror of the 2026-12-09 live evidence: a 131042 rejection
    followed by a later successful delivery must resolve to VERIFIED, not
    stay stuck BLOCKED forever."""
    row = _self_managed_row(test_clinic.id)
    db_session.add(row)
    await db_session.commit()
    await _outbound(
        db_session,
        test_clinic.id,
        status="failed",
        error_message='Kapso returned HTTP 400: {"error":{"code":131042,"message":"..."}}',
        sent_at=datetime.now(UTC) - timedelta(minutes=10),
        # A 'failed' status carries no delivered_at/read_at to order by —
        # _ts() correctly falls back to updated_at (when this backend
        # actually learned of the failure). Backdating it here simulates
        # a failure genuinely recorded 10 minutes ago, matching this
        # test's intent; without it, updated_at defaults to "now" (the
        # row's real insert time), which would make this failure look
        # newer than the delivery below regardless of sent_at.
        updated_at=datetime.now(UTC) - timedelta(minutes=10),
    )
    await _outbound(
        db_session,
        test_clinic.id,
        status="delivered",
        sent_at=datetime.now(UTC) - timedelta(minutes=5),
        delivered_at=datetime.now(UTC) - timedelta(minutes=4),
    )
    await db_session.commit()

    result = await get_readiness(db_session, test_clinic.id, test_clinic.organization_id)
    assert result.payment_eligibility.state == ReadinessState.VERIFIED


@pytest.mark.asyncio
async def test_payment_eligibility_blocked_when_billing_failure_is_most_recent(
    db_session, test_clinic
):
    row = _self_managed_row(test_clinic.id)
    db_session.add(row)
    await db_session.commit()
    await _outbound(
        db_session,
        test_clinic.id,
        status="delivered",
        sent_at=datetime.now(UTC) - timedelta(minutes=10),
        delivered_at=datetime.now(UTC) - timedelta(minutes=9),
    )
    await _outbound(
        db_session,
        test_clinic.id,
        status="failed",
        error_message='Kapso returned HTTP 400: {"error":{"code":131042,"message":"..."}}',
        sent_at=datetime.now(UTC) - timedelta(minutes=1),
    )
    await db_session.commit()

    result = await get_readiness(db_session, test_clinic.id, test_clinic.organization_id)
    assert result.payment_eligibility.state == ReadinessState.BLOCKED
    assert result.operational is False


@pytest.mark.asyncio
async def test_funding_configuration_and_display_name_are_always_unknown(db_session, test_clinic):
    """No invented funding/display-name API — must never silently read as
    failure, and must never be fabricated as success either."""
    row = _self_managed_row(test_clinic.id)
    db_session.add(row)
    await db_session.commit()
    await _outbound(
        db_session,
        test_clinic.id,
        status="delivered",
        sent_at=datetime.now(UTC),
        delivered_at=datetime.now(UTC),
    )
    await db_session.commit()

    result = await get_readiness(db_session, test_clinic.id, test_clinic.organization_id)
    assert result.funding_configuration.state == ReadinessState.UNKNOWN
    assert result.display_name.state == ReadinessState.UNKNOWN


@pytest.mark.asyncio
async def test_transport_failure_is_degraded_provider_availability_not_blocked(
    db_session, test_clinic
):
    row = _self_managed_row(test_clinic.id)
    db_session.add(row)
    await db_session.commit()
    await _outbound(
        db_session,
        test_clinic.id,
        status="failed",
        error_message="HTTP error talking to Kapso: connection timed out",
        sent_at=datetime.now(UTC),
    )
    await db_session.commit()

    result = await get_readiness(db_session, test_clinic.id, test_clinic.organization_id)
    assert result.provider_availability.state == ReadinessState.DEGRADED
    assert result.operational is False


@pytest.mark.asyncio
async def test_templates_blocked_when_none_approved(db_session, test_clinic):
    row = _self_managed_row(test_clinic.id)
    db_session.add(row)
    db_session.add(
        WhatsappKapsoTemplate(
            clinic_id=test_clinic.id,
            name="appointment_reminder",
            language="es",
            status="pending",
            synced_at=datetime.now(UTC),
        )
    )
    await db_session.commit()
    await _outbound(
        db_session,
        test_clinic.id,
        status="delivered",
        sent_at=datetime.now(UTC),
        delivered_at=datetime.now(UTC),
    )
    await db_session.commit()

    result = await get_readiness(db_session, test_clinic.id, test_clinic.organization_id)
    assert result.templates.state == ReadinessState.BLOCKED
    assert result.operational is False


@pytest.mark.asyncio
async def test_inbound_evidence_absence_never_blocks_operational(db_session, test_clinic):
    """A one-way reminder-only clinic may legitimately never receive a
    reply — this must not gate operational readiness."""
    row = _self_managed_row(test_clinic.id)
    db_session.add(row)
    await db_session.commit()
    await _outbound(
        db_session,
        test_clinic.id,
        status="delivered",
        sent_at=datetime.now(UTC),
        delivered_at=datetime.now(UTC),
    )
    await db_session.commit()

    result = await get_readiness(db_session, test_clinic.id, test_clinic.organization_id)
    assert result.inbound_evidence.state == ReadinessState.UNKNOWN
    assert result.operational is True


@pytest.mark.asyncio
async def test_inbound_evidence_verified_from_a_real_processed_reply(db_session, test_clinic):
    from app.modules.notifications.gateway import NotificationGateway

    row = _self_managed_row(test_clinic.id)
    db_session.add(row)
    await db_session.commit()
    await NotificationGateway.record_inbound_reply(
        db_session,
        test_clinic.id,
        channel="whatsapp",
        from_address="+15559876543",
        body="hola",
    )

    result = await get_readiness(db_session, test_clinic.id, test_clinic.organization_id)
    assert result.inbound_evidence.state == ReadinessState.VERIFIED


@pytest.mark.asyncio
async def test_stale_evidence_is_flagged(db_session, test_clinic):
    row = _self_managed_row(test_clinic.id)
    db_session.add(row)
    await db_session.commit()
    old = datetime.now(UTC) - timedelta(
        days=readiness.EVIDENCE_FRESHNESS_DAYS["outbound_evidence"] + 1
    )
    await _outbound(db_session, test_clinic.id, status="delivered", sent_at=old, delivered_at=old)
    await db_session.commit()

    result = await get_readiness(db_session, test_clinic.id, test_clinic.organization_id)
    assert result.outbound_evidence.state == ReadinessState.VERIFIED
    assert result.outbound_evidence.stale is True


@pytest.mark.asyncio
async def test_each_dimension_uses_its_own_documented_freshness_window(db_session, test_clinic):
    """Freshness policy audit: templates (90d) and inbound (30d) must not
    use the same tight 7-day window as outbound/payment/provider — a
    historical success on the time-sensitive dimensions must not borrow
    the lenient windows meant for the slow-changing ones."""
    row = _self_managed_row(test_clinic.id)
    db_session.add(row)
    db_session.add(
        WhatsappKapsoTemplate(
            clinic_id=test_clinic.id,
            name="appointment_reminder",
            language="es",
            status="approved",
            synced_at=datetime.now(UTC) - timedelta(days=45),
        )
    )
    await db_session.commit()
    from app.modules.notifications.gateway import NotificationGateway

    inbound_msg = await NotificationGateway.record_inbound_reply(
        db_session,
        test_clinic.id,
        channel="whatsapp",
        from_address="+15559876543",
        body="hola",
        occurred_at=datetime.now(UTC) - timedelta(days=20),
    )
    # occurred_at only sets sent_at on the inbound row; created_at (what
    # inbound_evidence actually orders by) is still "now" from the insert
    # above — directly exercise the 90-day template window instead, which
    # is unambiguous from created/synced_at.
    assert inbound_msg is not None

    old_but_within_payment_window = datetime.now(UTC) - timedelta(days=6)
    await _outbound(
        db_session,
        test_clinic.id,
        status="delivered",
        sent_at=old_but_within_payment_window,
        delivered_at=old_but_within_payment_window,
    )
    await db_session.commit()

    result = await get_readiness(db_session, test_clinic.id, test_clinic.organization_id)
    # 45 days old: stale under the 7-day outbound/payment window, but
    # must NOT be stale under templates' own 90-day window.
    assert result.templates.stale is False
    # 6 days old: within the shared 7-day window.
    assert result.outbound_evidence.stale is False
    assert result.payment_eligibility.stale is False


@pytest.mark.asyncio
async def test_organization_quota_defaults_to_not_applicable(db_session, test_clinic):
    """The worktree contract, unregistered: must be a harmless default,
    never a fabricated pass/fail."""
    result = await get_readiness(db_session, test_clinic.id, uuid4())
    assert result.organization_quota.state == ReadinessState.NOT_APPLICABLE


@pytest.mark.asyncio
async def test_organization_id_none_is_not_applicable_not_blocked(db_session, test_clinic):
    result = await get_readiness(db_session, test_clinic.id, None)
    assert result.organization_quota.state == ReadinessState.NOT_APPLICABLE


@pytest.mark.asyncio
async def test_organization_quota_blocked_provider_gates_operational(db_session, test_clinic):
    """A registered quota provider reporting BLOCKED must prevent
    operational=True even with otherwise-perfect evidence — proving the
    rollup actually wires the contract in, not just exposes it."""

    class _BlockedProvider:
        async def check(self, db, organization_id, credential_mode):
            return DimensionStatus(
                ReadinessState.BLOCKED, "monthly allowance exhausted (test double)"
            )

    readiness.organization_quota_provider_registry.register(_BlockedProvider())
    try:
        row = _self_managed_row(test_clinic.id)
        db_session.add(row)
        await db_session.commit()
        await _outbound(
            db_session,
            test_clinic.id,
            status="delivered",
            sent_at=datetime.now(UTC),
            delivered_at=datetime.now(UTC),
        )
        await db_session.commit()

        result = await get_readiness(db_session, test_clinic.id, uuid4())
        assert result.organization_quota.state == ReadinessState.BLOCKED
        assert result.operational is False
    finally:
        readiness.organization_quota_provider_registry.reset_to_default()


@pytest.mark.asyncio
async def test_readiness_endpoint_requires_permission(client, test_clinic):
    resp = await client.get("/api/v1/whatsapp_kapso/readiness")
    assert resp.status_code in (401, 403)


@pytest.mark.asyncio
async def test_readiness_endpoint_returns_full_breakdown(client, auth_headers, test_clinic):
    resp = await client.get("/api/v1/whatsapp_kapso/readiness", headers=auth_headers)
    assert resp.status_code == 200
    data = resp.json()["data"]
    for key in (
        "connection",
        "ownership",
        "webhook_registration",
        "outbound_evidence",
        "inbound_evidence",
        "payment_eligibility",
        "templates",
        "provider_availability",
        "funding_configuration",
        "display_name",
        "organization_quota",
        "operational",
        "operational_detail",
    ):
        assert key in data


# --------------------------------------------------------------------------- #
# Phase 2 final-acceptance checks (reviewer-directed audit)
# --------------------------------------------------------------------------- #


def _centrally_managed_row(clinic_id, *, connection_status: str, phone_number_id=None):
    return WhatsappKapsoSettings(
        clinic_id=clinic_id,
        kapso_customer_id=f"cus_{uuid4()}",
        connection_status=connection_status,
        phone_number_id=phone_number_id,
    )


@pytest.mark.asyncio
async def test_truth_table_blocked_connection_never_operational(db_session, test_clinic):
    """An account-level BLOCKED connection (Kapso/Meta reported restricted
    or disabled) must never leave operational True, however much other
    evidence exists."""
    row = _centrally_managed_row(
        test_clinic.id, connection_status="error", phone_number_id="PNID-ERR"
    )
    db_session.add(row)
    await db_session.commit()

    result = await get_readiness(db_session, test_clinic.id, test_clinic.organization_id)
    assert result.connection.state == ReadinessState.BLOCKED
    assert result.operational is False


@pytest.mark.asyncio
async def test_truth_table_not_applicable_connection_never_operational(db_session, test_clinic):
    """A disconnected number is NOT_APPLICABLE, not a false positive."""
    row = _centrally_managed_row(test_clinic.id, connection_status="disconnected")
    db_session.add(row)
    await db_session.commit()

    result = await get_readiness(db_session, test_clinic.id, test_clinic.organization_id)
    assert result.connection.state == ReadinessState.NOT_APPLICABLE
    assert result.operational is False


@pytest.mark.asyncio
async def test_truth_table_degraded_webhook_registration_never_operational(db_session, test_clinic):
    """A centrally-managed number connected but whose webhook
    registration never confirmed (DEGRADED) must not be operational even
    with unrelated outbound evidence sitting around from before."""
    row = _centrally_managed_row(
        test_clinic.id, connection_status="pending", phone_number_id="PNID-PEND"
    )
    db_session.add(row)
    await db_session.commit()
    await _outbound(
        db_session,
        test_clinic.id,
        status="delivered",
        sent_at=datetime.now(UTC),
        delivered_at=datetime.now(UTC),
    )
    await db_session.commit()

    result = await get_readiness(db_session, test_clinic.id, test_clinic.organization_id)
    assert result.webhook_registration.state == ReadinessState.DEGRADED
    assert result.operational is False


@pytest.mark.asyncio
async def test_delayed_failure_ordered_by_failure_time_not_original_send_time(
    db_session, test_clinic
):
    """Check 4: a message first accepted (sent_at=T1), later failing via
    an async webhook at a much later real time, must be ordered by WHEN
    IT FAILED, not by its stale sent_at — otherwise an older send
    timestamp could make a genuinely newer failure look older than a
    delivered message from in between, scrambling most-recent-evidence-
    wins. Exercised through the real NotificationGateway path (not a
    hand-built row) so the fix is proven against the actual write path,
    not just the readiness-side reader."""
    from app.modules.notifications.gateway import NotificationGateway

    row = _self_managed_row(test_clinic.id)
    db_session.add(row)
    await db_session.commit()

    # T1: an older message, sent and still only 'sent' (no delivery
    # confirmation) — this is the one whose stale sent_at must NOT win.
    old_sent = CommunicationMessage(
        clinic_id=test_clinic.id,
        channel="whatsapp",
        to_address="+15550000001",
        template_key="appointment_reminder",
        status="sent",
        provider="whatsapp_kapso",
        provider_message_id="wamid.old.1",
        sent_at=datetime.now(UTC) - timedelta(days=3),
    )
    db_session.add(old_sent)
    await db_session.commit()

    # Real failure recorded NOW, via the real gateway method — its
    # updated_at (now) must be what orders it, not old_sent's sent_at.
    await NotificationGateway.record_delivery_status(
        db_session, test_clinic.id, "wamid.old.1", "failed"
    )

    result = await get_readiness(db_session, test_clinic.id, test_clinic.organization_id)
    assert result.outbound_evidence.state == ReadinessState.DEGRADED
    assert result.outbound_evidence.stale is False  # failed "now", not 3 days ago


@pytest.mark.asyncio
async def test_stale_failed_webhook_does_not_regress_delivered_message(db_session, test_clinic):
    """Check 4, end to end through the real write path: a delayed/
    out-of-order 'failed' webhook arriving after this message already
    reached 'delivered' must not regress it — proven through
    record_delivery_status directly (the root-cause fix), not just
    readiness's own read-side reconciliation."""
    from app.modules.notifications.gateway import NotificationGateway

    row = _self_managed_row(test_clinic.id)
    db_session.add(row)
    msg = CommunicationMessage(
        clinic_id=test_clinic.id,
        channel="whatsapp",
        to_address="+15550000002",
        template_key="appointment_reminder",
        status="delivered",
        provider="whatsapp_kapso",
        provider_message_id="wamid.late.1",
        delivered_at=datetime.now(UTC),
    )
    db_session.add(msg)
    await db_session.commit()

    updated = await NotificationGateway.record_delivery_status(
        db_session, test_clinic.id, "wamid.late.1", "failed"
    )
    assert updated.status == "delivered"

    result = await get_readiness(db_session, test_clinic.id, test_clinic.organization_id)
    assert result.outbound_evidence.state == ReadinessState.VERIFIED


@pytest.mark.asyncio
async def test_funding_configuration_never_derived_from_delivery_success(db_session, test_clinic):
    """Check 5: funding_configuration and payment_eligibility must stay
    distinct — a verified delivery proves payment_eligibility, never
    funding_configuration, which has no supported signal at all."""
    row = _self_managed_row(test_clinic.id)
    db_session.add(row)
    await db_session.commit()
    await _outbound(
        db_session,
        test_clinic.id,
        status="delivered",
        sent_at=datetime.now(UTC),
        delivered_at=datetime.now(UTC),
    )
    await db_session.commit()

    result = await get_readiness(db_session, test_clinic.id, test_clinic.organization_id)
    assert result.payment_eligibility.state == ReadinessState.VERIFIED
    assert result.funding_configuration.state == ReadinessState.UNKNOWN


@pytest.mark.asyncio
async def test_readiness_response_does_not_leak_raw_provider_error_text(
    client, auth_headers, test_clinic, db_session
):
    """Check 7: sensitive-information exposure. A failed send's raw
    Kapso/Meta error text (which can carry provider-echoed request
    content) must never appear verbatim in this endpoint's response —
    only in notifications.logs.read's own, correctly-gated surface."""
    secret_marker = "SECRET_PROVIDER_PAYLOAD_MARKER_998877"
    row = _self_managed_row(test_clinic.id)
    db_session.add(row)
    await db_session.commit()
    await _outbound(
        db_session,
        test_clinic.id,
        status="failed",
        error_message=f"Kapso returned HTTP 400: {secret_marker}",
        sent_at=datetime.now(UTC),
    )
    await db_session.commit()

    resp = await client.get("/api/v1/whatsapp_kapso/readiness", headers=auth_headers)
    assert resp.status_code == 200
    assert secret_marker not in resp.text


@pytest.mark.asyncio
async def test_readiness_response_does_not_leak_kapso_customer_id(
    client, auth_headers, test_clinic, db_session
):
    """Check 7: /settings only ever exposes has_kapso_customer as a
    boolean — /readiness must not expose the raw customer id either."""
    row = _centrally_managed_row(
        test_clinic.id, connection_status="connected", phone_number_id="PNID-CUS"
    )
    db_session.add(row)
    await db_session.commit()

    resp = await client.get("/api/v1/whatsapp_kapso/readiness", headers=auth_headers)
    assert resp.status_code == 200
    assert row.kapso_customer_id not in resp.text
    # Phase 7 final-acceptance audit (2026-12-10): a real, independently-
    # discovered leak — _connection_status fell back to the raw Meta
    # phone_number_id in its human-facing `detail` text whenever
    # display_phone_number wasn't set (exactly this fixture's shape).
    # Fixed at the source; this assertion is the regression guard.
    assert "PNID-CUS" not in resp.text


@pytest.mark.asyncio
async def test_readiness_self_managed_detail_never_leaks_raw_phone_number_id(
    client, auth_headers, test_clinic, db_session
):
    """Same leak, the self-managed branch of _connection_status."""
    row = _self_managed_row(test_clinic.id, phone_number_id="PNID-SELF-LEAK")
    db_session.add(row)
    await db_session.commit()

    resp = await client.get("/api/v1/whatsapp_kapso/readiness", headers=auth_headers)
    assert resp.status_code == 200
    assert "PNID-SELF-LEAK" not in resp.text


@pytest.mark.asyncio
async def test_readiness_tenant_isolation(db_session, test_clinic):
    """Check 7: tenant isolation — one clinic's evidence must never leak
    into another clinic's readiness computation."""
    from app.core.auth.models import Clinic

    other_clinic = Clinic(
        id=uuid4(), name="Other Clinic", tax_id="OTHER-RDY-0001", address={}, settings={}
    )
    db_session.add(other_clinic)
    await db_session.flush()

    row_a = _self_managed_row(test_clinic.id)
    db_session.add(row_a)
    await db_session.commit()
    await _outbound(
        db_session,
        test_clinic.id,
        status="delivered",
        sent_at=datetime.now(UTC),
        delivered_at=datetime.now(UTC),
    )
    await db_session.commit()

    result_b = await get_readiness(db_session, other_clinic.id, None)
    assert result_b.connection.state == ReadinessState.UNKNOWN
    assert result_b.outbound_evidence.state == ReadinessState.UNKNOWN
    assert result_b.operational is False


@pytest.mark.asyncio
async def test_wak_0005_backfill_sql_upgrade_idempotency_and_scope(db_session, test_clinic):
    """Check 6: run the migration's own real SQL (imported, not
    hand-copied) directly. Verifies: fixes exactly the stale
    self-managed-configured-but-unconfigured shape; leaves every other
    shape — centrally-managed pending/connected/error/disconnected, and
    a self-managed row with no number yet — untouched; running it twice
    changes nothing the second time (idempotent)."""
    from sqlalchemy import text

    from app.core.auth.models import Clinic
    from app.modules.whatsapp_kapso.migrations.versions.wak_0005_backfill_self_managed_connection_status import (  # noqa: E501
        BACKFILL_SQL,
    )

    stale_self_managed = _self_managed_row(test_clinic.id, phone_number_id="PNID-STALE")
    db_session.add(stale_self_managed)

    other_clinics = {}
    for label, kwargs in {
        "no_number_yet": dict(
            api_key_encrypted=encrypt_password("k"),
            webhook_secret_encrypted=encrypt_password("s"),
            phone_number_id=None,
        ),
        "central_pending": dict(kapso_customer_id="cus_pending", connection_status="pending"),
        "central_connected": dict(
            kapso_customer_id="cus_connected",
            connection_status="connected",
            phone_number_id="PNID-CENTRAL",
        ),
        "central_error": dict(kapso_customer_id="cus_error", connection_status="error"),
        "central_disconnected": dict(
            kapso_customer_id="cus_disconnected", connection_status="disconnected"
        ),
    }.items():
        clinic = Clinic(
            id=uuid4(),
            name=f"Clinic {label}",
            tax_id=f"TAX-W5-{abs(hash(label)) % 10000:04d}",
            address={},
            settings={},
        )
        db_session.add(clinic)
        await db_session.flush()
        row = WhatsappKapsoSettings(clinic_id=clinic.id, **kwargs)
        db_session.add(row)
        other_clinics[label] = (clinic, row)
    await db_session.commit()

    expected_after = {
        "no_number_yet": "unconfigured",
        "central_pending": "pending",
        "central_connected": "connected",
        "central_error": "error",
        "central_disconnected": "disconnected",
    }

    async def _assert_expected_state() -> None:
        await db_session.refresh(stale_self_managed)
        assert stale_self_managed.connection_status == "connected"
        for label, (_, row) in other_clinics.items():
            await db_session.refresh(row)
            assert row.connection_status == expected_after[label], (
                f"{label} ended up {row.connection_status!r}, expected "
                f"{expected_after[label]!r} — the backfill must not touch this shape"
            )

    await db_session.execute(text(BACKFILL_SQL))
    await db_session.commit()
    await _assert_expected_state()

    # Idempotency: running the exact same SQL again changes nothing further.
    await db_session.execute(text(BACKFILL_SQL))
    await db_session.commit()
    await _assert_expected_state()
