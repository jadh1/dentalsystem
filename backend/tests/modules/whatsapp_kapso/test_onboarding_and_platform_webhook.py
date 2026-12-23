"""Central onboarding lifecycle + platform webhook processing.

Kapso's own HTTP API is always mocked (monkeypatched on `client`) — none of
this talks to a real Kapso account. Covers: idempotent customer creation,
crash-recovery reconciliation, concurrent/repeated onboarding requests,
disconnection/reconnection, unknown-customer handling, duplicate webhook
delivery, out-of-order events, and the cross-organization number-collision
guard.
"""

import hashlib
import hmac
import json
import uuid
from datetime import UTC, datetime

import pytest
from sqlalchemy import func, select

from app.config import settings
from app.core.auth.models import Clinic
from app.modules.whatsapp_kapso import client as kapso_client
from app.modules.whatsapp_kapso.models import WhatsappKapsoPlatformEvent, WhatsappKapsoSettings
from app.modules.whatsapp_kapso.service import KapsoNotConfiguredError, KapsoService


@pytest.fixture(autouse=True)
def _central_config(monkeypatch):
    monkeypatch.setattr(settings, "KAPSO_API_KEY", "central-api-key")
    monkeypatch.setattr(settings, "KAPSO_WEBHOOK_SECRET", "central-webhook-secret")
    monkeypatch.setattr(settings, "KAPSO_WEBHOOK_BASE_URL", "https://backend.example.com")
    monkeypatch.setattr(settings, "ENVIRONMENT", "test")

    # GitHub #389 capacity-gate reconciliation: onboard_clinic now checks
    # Kapso's own live, project-wide number list before creating a new
    # customer. None of this file's tests are about capacity — default to
    # "nothing provisioned yet" so every pre-existing onboarding test keeps
    # its original behavior; capacity itself has its own dedicated test
    # file (test_platform_admin_capacity.py).
    async def _no_numbers_provisioned(api_key):
        return []

    monkeypatch.setattr(kapso_client, "list_all_phone_numbers", _no_numbers_provisioned)


# --------------------------------------------------------------------------- #
# onboard_clinic
# --------------------------------------------------------------------------- #


@pytest.mark.asyncio
async def test_onboard_creates_new_customer_when_none_exists(db_session, test_clinic, monkeypatch):
    calls = {"list": 0, "create": 0, "setup_link": 0}

    async def fake_list_customers(api_key, *, external_customer_id):
        calls["list"] += 1
        assert external_customer_id == f"test:{test_clinic.id}"
        return None

    async def fake_create_customer(api_key, *, name, external_customer_id):
        calls["create"] += 1
        return {"id": "cus_new"}

    async def fake_create_setup_link(api_key, customer_id, **kw):
        calls["setup_link"] += 1
        assert customer_id == "cus_new"
        return {
            "id": "link_abc",
            "url": "https://setup.kapso.ai/s/abc",
            "expires_at": "2026-12-20T00:00:00Z",
        }

    monkeypatch.setattr(kapso_client, "list_customers", fake_list_customers)
    monkeypatch.setattr(kapso_client, "create_customer", fake_create_customer)
    monkeypatch.setattr(kapso_client, "create_setup_link", fake_create_setup_link)

    row, url = await KapsoService.onboard_clinic(db_session, test_clinic.id)
    assert url == "https://setup.kapso.ai/s/abc"
    assert row.kapso_customer_id == "cus_new"
    assert row.connection_status == "pending"
    assert calls == {"list": 1, "create": 1, "setup_link": 1}


@pytest.mark.asyncio
async def test_onboard_reconciles_existing_kapso_customer_without_recreating(
    db_session, test_clinic, monkeypatch
):
    """Partial-failure recovery: a prior attempt's Kapso-side create
    succeeded but our own commit never landed. The next call must find
    the existing customer by external_customer_id, not create a second
    one."""
    create_called = False

    async def fake_list_customers(api_key, *, external_customer_id):
        return {"id": "cus_recovered"}

    async def fake_create_customer(*a, **kw):
        nonlocal create_called
        create_called = True
        raise AssertionError("must not create a second customer")

    async def fake_create_setup_link(api_key, customer_id, **kw):
        assert customer_id == "cus_recovered"
        return {
            "id": "link_recovered",
            "url": "https://setup.kapso.ai/s/recovered",
            "expires_at": "2026-12-20T00:00:00Z",
        }

    monkeypatch.setattr(kapso_client, "list_customers", fake_list_customers)
    monkeypatch.setattr(kapso_client, "create_customer", fake_create_customer)
    monkeypatch.setattr(kapso_client, "create_setup_link", fake_create_setup_link)

    row, url = await KapsoService.onboard_clinic(db_session, test_clinic.id)
    assert row.kapso_customer_id == "cus_recovered"
    assert create_called is False


@pytest.mark.asyncio
async def test_onboard_repeated_request_is_idempotent(db_session, test_clinic, monkeypatch):
    """A clinic admin re-clicking "Connect WhatsApp" (link expired, tab
    closed) must never recreate the Kapso customer — only issue a fresh
    setup link."""
    db_session.add(
        WhatsappKapsoSettings(
            clinic_id=test_clinic.id,
            kapso_customer_id="cus_already_pending",
            connection_status="pending",
        )
    )
    await db_session.commit()

    async def fail_list(*a, **kw):
        raise AssertionError("must not search for a customer that's already known locally")

    async def fail_create(*a, **kw):
        raise AssertionError("must not create a second customer")

    async def fake_create_setup_link(api_key, customer_id, **kw):
        assert customer_id == "cus_already_pending"
        return {
            "id": "link_second",
            "url": "https://setup.kapso.ai/s/second-link",
            "expires_at": "2026-12-20T00:00:00Z",
        }

    monkeypatch.setattr(kapso_client, "list_customers", fail_list)
    monkeypatch.setattr(kapso_client, "create_customer", fail_create)
    monkeypatch.setattr(kapso_client, "create_setup_link", fake_create_setup_link)

    row, url = await KapsoService.onboard_clinic(db_session, test_clinic.id)
    assert url == "https://setup.kapso.ai/s/second-link"


@pytest.mark.asyncio
async def test_onboard_rejects_self_managed_clinic(db_session, test_clinic):
    from app.core.email.encryption import encrypt_password

    db_session.add(
        WhatsappKapsoSettings(
            clinic_id=test_clinic.id,
            api_key_encrypted=encrypt_password("own-key"),
            webhook_secret_encrypted=encrypt_password("own-secret"),
            phone_number_id="OWN_PNID",
        )
    )
    await db_session.commit()
    with pytest.raises(KapsoNotConfiguredError):
        await KapsoService.onboard_clinic(db_session, test_clinic.id)


@pytest.mark.asyncio
async def test_onboard_rejects_already_connected_clinic(db_session, test_clinic):
    db_session.add(
        WhatsappKapsoSettings(
            clinic_id=test_clinic.id,
            kapso_customer_id="cus_connected",
            connection_status="connected",
            phone_number_id="PNID",
        )
    )
    await db_session.commit()
    with pytest.raises(KapsoNotConfiguredError):
        await KapsoService.onboard_clinic(db_session, test_clinic.id)


@pytest.mark.asyncio
async def test_onboard_requires_central_api_key(db_session, test_clinic, monkeypatch):
    monkeypatch.setattr(settings, "KAPSO_API_KEY", "")
    with pytest.raises(KapsoNotConfiguredError):
        await KapsoService.onboard_clinic(db_session, test_clinic.id)


@pytest.mark.asyncio
async def test_disconnect_centrally_managed_clears_number_and_keeps_customer(
    db_session, test_clinic
):
    row = WhatsappKapsoSettings(
        clinic_id=test_clinic.id,
        kapso_customer_id="cus_to_disconnect",
        connection_status="connected",
        phone_number_id="PNID",
        business_account_id="BAID",
        is_active=True,
        is_verified=True,
    )
    db_session.add(row)
    await db_session.commit()

    updated = await KapsoService.disconnect_centrally_managed(db_session, test_clinic.id)
    assert updated.connection_status == "disconnected"
    assert updated.phone_number_id is None
    assert updated.is_active is False
    assert updated.is_verified is False
    # The customer itself is preserved for reconnection — never cleared.
    assert updated.kapso_customer_id == "cus_to_disconnect"


@pytest.mark.asyncio
async def test_disconnect_rejects_non_central_clinic(db_session, test_clinic):
    with pytest.raises(KapsoNotConfiguredError):
        await KapsoService.disconnect_centrally_managed(db_session, test_clinic.id)


# --------------------------------------------------------------------------- #
# Platform webhook: signature, staging, idempotency
# --------------------------------------------------------------------------- #


def _sign(body: bytes) -> str:
    return hmac.new(b"central-webhook-secret", body, hashlib.sha256).hexdigest()


def _event(event_type: str, customer_id: str = "cus_abc", **extra) -> bytes:
    payload = {
        "id": f"wae_{uuid.uuid4().hex}",
        "event": event_type,
        "occurred_at": datetime.now(UTC).isoformat(),
        "customer": {"id": customer_id},
        **extra,
    }
    return json.dumps(payload).encode()


def test_verify_platform_signature_accepts_correct_and_rejects_forged():
    body = _event("whatsapp.phone_number.created")
    assert KapsoService.verify_platform_signature(body, _sign(body)) is True
    assert KapsoService.verify_platform_signature(body, "0" * 64) is False
    assert KapsoService.verify_platform_signature(body, "") is False


@pytest.mark.asyncio
async def test_stage_platform_event_persists_new_event(db_session):
    body = _event("whatsapp.phone_number.created")
    event = await KapsoService.stage_platform_event(
        db_session, body, {"Content-Type": "application/json"}
    )
    await db_session.commit()
    assert event is not None
    assert event.status == "pending"
    assert event.event_type == "whatsapp.phone_number.created"


@pytest.mark.asyncio
async def test_stage_platform_event_duplicate_delivery_is_a_noop(db_session):
    body = _event("whatsapp.phone_number.created")
    first = await KapsoService.stage_platform_event(db_session, body, {})
    await db_session.commit()
    second = await KapsoService.stage_platform_event(db_session, body, {})
    await db_session.commit()

    assert first is not None
    assert second is None
    count = (
        await db_session.execute(select(func.count()).select_from(WhatsappKapsoPlatformEvent))
    ).scalar()
    assert count == 1


@pytest.mark.asyncio
async def test_stage_platform_event_malformed_json_returns_none(db_session):
    event = await KapsoService.stage_platform_event(db_session, b"not json", {})
    assert event is None


# --------------------------------------------------------------------------- #
# Platform webhook: processing / dispatch
# --------------------------------------------------------------------------- #


@pytest.mark.asyncio
async def test_phone_number_created_auto_registers_webhook_and_connects(
    db_session, test_clinic, monkeypatch
):
    db_session.add(
        WhatsappKapsoSettings(
            clinic_id=test_clinic.id, kapso_customer_id="cus_abc", connection_status="pending"
        )
    )
    await db_session.commit()

    captured = {}

    async def fake_create_number_webhook(api_key, phone_number_id, *, url, secret_key, events):
        captured["phone_number_id"] = phone_number_id
        captured["url"] = url
        captured["events"] = events
        return {"id": "wh_1"}

    monkeypatch.setattr(kapso_client, "create_number_webhook", fake_create_number_webhook)

    body = _event(
        "whatsapp.phone_number.created",
        customer_id="cus_abc",
        phone_number_id="PNID_NEW",
        business_account_id="BAID_NEW",
        display_phone_number="+1 555 0100",
    )
    await KapsoService.stage_platform_event(db_session, body, {})
    await db_session.commit()

    processed = await KapsoService.process_staged_platform_events(db_session)
    assert processed == 1

    row = await KapsoService.get_settings(db_session, test_clinic.id)
    assert row.phone_number_id == "PNID_NEW"
    assert row.business_account_id == "BAID_NEW"
    assert row.connection_status == "connected"
    assert captured["phone_number_id"] == "PNID_NEW"
    assert captured["url"] == "https://backend.example.com/api/v1/whatsapp_kapso/webhook"
    assert "whatsapp.message.received" in captured["events"]

    event = (await db_session.execute(select(WhatsappKapsoPlatformEvent))).scalar_one()
    assert event.status == "done"
    assert event.clinic_id == test_clinic.id


@pytest.mark.asyncio
async def test_unknown_customer_is_staged_but_not_applied_anywhere(db_session):
    """An event referencing a customer Dentisflow never onboarded (e.g.
    created directly on Kapso's dashboard) must be durably recorded for
    operator reconciliation, never silently dropped, and never crash
    processing of other due events."""
    body = _event("whatsapp.phone_number.created", customer_id="cus_never_seen")
    await KapsoService.stage_platform_event(db_session, body, {})
    await db_session.commit()

    processed = await KapsoService.process_staged_platform_events(db_session)
    assert processed == 1

    event = (await db_session.execute(select(WhatsappKapsoPlatformEvent))).scalar_one()
    assert event.status == "done"
    assert event.clinic_id is None


@pytest.mark.asyncio
async def test_phone_number_created_rejects_cross_organization_collision(
    db_session, test_clinic, monkeypatch
):
    other_clinic = Clinic(
        id=uuid.uuid4(), name="Other Clinic", tax_id="OTHER-0003", address={}, settings={}
    )
    db_session.add(other_clinic)
    await db_session.flush()
    db_session.add(
        WhatsappKapsoSettings(
            clinic_id=other_clinic.id,
            kapso_customer_id="cus_other",
            connection_status="connected",
            phone_number_id="ALREADY_OWNED",
        )
    )
    db_session.add(
        WhatsappKapsoSettings(
            clinic_id=test_clinic.id, kapso_customer_id="cus_abc", connection_status="pending"
        )
    )
    await db_session.commit()

    async def fail_webhook(*a, **kw):
        raise AssertionError("must not register a webhook for a rejected collision")

    monkeypatch.setattr(kapso_client, "create_number_webhook", fail_webhook)

    body = _event(
        "whatsapp.phone_number.created", customer_id="cus_abc", phone_number_id="ALREADY_OWNED"
    )
    await KapsoService.stage_platform_event(db_session, body, {})
    await db_session.commit()

    processed = await KapsoService.process_staged_platform_events(db_session)
    assert processed == 1

    event = (await db_session.execute(select(WhatsappKapsoPlatformEvent))).scalar_one()
    assert event.status == "failed"
    assert "already owned" in (event.error_message or "")

    row = await KapsoService.get_settings(db_session, test_clinic.id)
    assert row.phone_number_id is None
    assert row.connection_status == "pending"


@pytest.mark.asyncio
async def test_phone_number_disconnected_and_reconnected(db_session, test_clinic):
    db_session.add(
        WhatsappKapsoSettings(
            clinic_id=test_clinic.id,
            kapso_customer_id="cus_abc",
            connection_status="connected",
            phone_number_id="PNID",
            is_active=True,
        )
    )
    await db_session.commit()

    body = _event("whatsapp.phone_number.disconnected", customer_id="cus_abc")
    await KapsoService.stage_platform_event(db_session, body, {})
    await db_session.commit()
    await KapsoService.process_staged_platform_events(db_session)

    row = await KapsoService.get_settings(db_session, test_clinic.id)
    assert row.connection_status == "disconnected"
    assert row.is_active is False

    body2 = _event("whatsapp.phone_number.reconnected", customer_id="cus_abc")
    await KapsoService.stage_platform_event(db_session, body2, {})
    await db_session.commit()
    await KapsoService.process_staged_platform_events(db_session)

    row = await KapsoService.get_settings(db_session, test_clinic.id)
    assert row.connection_status == "connected"
    assert row.is_active is True


@pytest.mark.asyncio
async def test_account_restricted_marks_error_without_disabling(db_session, test_clinic):
    """A restriction is a degraded-capability warning, not necessarily a
    full outage — confirmed distinct from account.disabled below, which
    also flips is_active off."""
    db_session.add(
        WhatsappKapsoSettings(
            clinic_id=test_clinic.id,
            kapso_customer_id="cus_abc",
            connection_status="connected",
            phone_number_id="PNID",
            is_active=True,
        )
    )
    await db_session.commit()

    body = _event("whatsapp.account.restricted", customer_id="cus_abc")
    await KapsoService.stage_platform_event(db_session, body, {})
    await db_session.commit()
    await KapsoService.process_staged_platform_events(db_session)

    row = await KapsoService.get_settings(db_session, test_clinic.id)
    assert row.connection_status == "error"
    assert row.is_active is True


@pytest.mark.asyncio
async def test_account_disabled_marks_error_and_inactive(db_session, test_clinic):
    db_session.add(
        WhatsappKapsoSettings(
            clinic_id=test_clinic.id,
            kapso_customer_id="cus_abc",
            connection_status="connected",
            phone_number_id="PNID",
            is_active=True,
        )
    )
    await db_session.commit()

    body = _event("whatsapp.account.disabled", customer_id="cus_abc")
    await KapsoService.stage_platform_event(db_session, body, {})
    await db_session.commit()
    await KapsoService.process_staged_platform_events(db_session)

    row = await KapsoService.get_settings(db_session, test_clinic.id)
    assert row.connection_status == "error"
    assert row.is_active is False


@pytest.mark.asyncio
async def test_out_of_order_events_do_not_crash_processing(db_session, test_clinic, monkeypatch):
    """A reconnected event arriving before the clinic ever had a number
    (out-of-order delivery) must not crash the tick — the reconnect
    handler only flips flags on an existing row, it never requires a
    phone_number_id to already be set."""
    db_session.add(
        WhatsappKapsoSettings(
            clinic_id=test_clinic.id, kapso_customer_id="cus_abc", connection_status="pending"
        )
    )
    await db_session.commit()

    body = _event("whatsapp.phone_number.reconnected", customer_id="cus_abc")
    await KapsoService.stage_platform_event(db_session, body, {})
    await db_session.commit()

    processed = await KapsoService.process_staged_platform_events(db_session)
    assert processed == 1
    event = (await db_session.execute(select(WhatsappKapsoPlatformEvent))).scalar_one()
    assert event.status == "done"
