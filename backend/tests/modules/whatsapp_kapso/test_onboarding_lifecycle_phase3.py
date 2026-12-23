"""Phase 3 of the "fully managed WhatsApp" mandate: onboarding lifecycle.

Kapso's own HTTP API is always mocked (monkeypatched on ``client``) — none
of this talks to a real Kapso account.

Covers the genuinely new, documentation-confirmed capabilities this phase
added: a validated ``connection_type`` choice between Kapso's only two
real setup-link connection types (``dedicated`` | ``coexistence`` — there
is no third "migration" type, confirmed against Kapso's own docs), setup-
link expiry tracking, and the abandoned/expired-session reconciliation job
— including proving it deliberately stops short of the one reconciliation
outcome ("completed on Kapso but the webhook never arrived") this
investigation could not safely implement without an unconfirmed identifier
mapping.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from app.config import settings
from app.modules.whatsapp_kapso import client as kapso_client
from app.modules.whatsapp_kapso.models import WhatsappKapsoSettings
from app.modules.whatsapp_kapso.service import KapsoService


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


def _patch_onboarding(monkeypatch, *, setup_link_id="link_1", expires_at="2026-12-20T00:00:00Z"):
    async def fake_list_customers(api_key, *, external_customer_id):
        return None

    async def fake_create_customer(api_key, *, name, external_customer_id):
        return {"id": "cus_phase3"}

    captured = {}

    async def fake_create_setup_link(api_key, customer_id, **kw):
        captured["allowed_connection_types"] = kw.get("allowed_connection_types")
        return {
            "id": setup_link_id,
            "url": "https://setup.kapso.ai/s/phase3",
            "expires_at": expires_at,
        }

    monkeypatch.setattr(kapso_client, "list_customers", fake_list_customers)
    monkeypatch.setattr(kapso_client, "create_customer", fake_create_customer)
    monkeypatch.setattr(kapso_client, "create_setup_link", fake_create_setup_link)
    return captured


# --------------------------------------------------------------------------- #
# connection_type validation + wiring
# --------------------------------------------------------------------------- #


@pytest.mark.asyncio
async def test_invalid_connection_type_rejected(db_session, test_clinic, monkeypatch):
    _patch_onboarding(monkeypatch)
    with pytest.raises(ValueError, match="connection_type"):
        await KapsoService.onboard_clinic(db_session, test_clinic.id, connection_type="migration")


@pytest.mark.asyncio
async def test_default_connection_type_is_dedicated(db_session, test_clinic, monkeypatch):
    captured = _patch_onboarding(monkeypatch)
    row, _ = await KapsoService.onboard_clinic(db_session, test_clinic.id)
    assert row.connection_type == "dedicated"
    assert captured["allowed_connection_types"] == ["dedicated"]


@pytest.mark.asyncio
async def test_coexistence_connection_type_passed_through(db_session, test_clinic, monkeypatch):
    """The real, documented capability this phase adds: an existing
    WhatsApp Business App number can coexist with the API, not just the
    dedicated/API-only path onboard_clinic previously hardcoded."""
    captured = _patch_onboarding(monkeypatch)
    row, _ = await KapsoService.onboard_clinic(
        db_session, test_clinic.id, connection_type="coexistence"
    )
    assert row.connection_type == "coexistence"
    assert captured["allowed_connection_types"] == ["coexistence"]


@pytest.mark.asyncio
@pytest.mark.parametrize("connection_type", ["dedicated", "coexistence"])
async def test_setup_link_always_requests_partner_managed_billing(
    db_session, test_clinic, monkeypatch, connection_type
):
    """Final-acceptance check 3: centralized funding must be explicitly
    requested on every setup link, regardless of connection_type, and
    must never silently fall back to customer_managed (the Kapso
    default when this is omitted) — the entire point of centrally-
    managed onboarding is that a clinic never pays Meta directly."""

    async def fake_list_customers(api_key, *, external_customer_id):
        return None

    async def fake_create_customer(api_key, *, name, external_customer_id):
        return {"id": "cus_billing_check"}

    captured = {}

    async def fake_create_setup_link(api_key, customer_id, **kw):
        captured["meta_billing_mode"] = kw.get("meta_billing_mode")
        return {"id": "link_billing", "url": "https://setup.kapso.ai/s/billing"}

    monkeypatch.setattr(kapso_client, "list_customers", fake_list_customers)
    monkeypatch.setattr(kapso_client, "create_customer", fake_create_customer)
    monkeypatch.setattr(kapso_client, "create_setup_link", fake_create_setup_link)

    await KapsoService.onboard_clinic(db_session, test_clinic.id, connection_type=connection_type)
    assert captured["meta_billing_mode"] == "partner_managed"


@pytest.mark.asyncio
async def test_setup_link_id_and_expiry_are_tracked(db_session, test_clinic, monkeypatch):
    _patch_onboarding(monkeypatch, setup_link_id="link_xyz", expires_at="2026-12-25T10:00:00Z")
    row, _ = await KapsoService.onboard_clinic(db_session, test_clinic.id)
    assert row.setup_link_id == "link_xyz"
    assert row.setup_link_expires_at == datetime(2026, 12, 25, 10, 0, 0, tzinfo=UTC)


@pytest.mark.asyncio
async def test_retry_after_expired_resets_to_pending(db_session, test_clinic, monkeypatch):
    """A clinic whose previous link expired must not get stuck — a fresh
    onboard_clinic call (same Kapso customer, never recreated) flips
    connection_status back to 'pending', not left on 'expired' forever."""
    row = WhatsappKapsoSettings(
        clinic_id=test_clinic.id,
        kapso_customer_id="cus_already_exists",
        connection_status="expired",
    )
    db_session.add(row)
    await db_session.commit()
    _patch_onboarding(monkeypatch)

    refreshed, _ = await KapsoService.onboard_clinic(db_session, test_clinic.id)
    assert refreshed.connection_status == "pending"


# --------------------------------------------------------------------------- #
# reconcile_pending_onboarding
# --------------------------------------------------------------------------- #


async def _pending_row(db_session, test_clinic, *, setup_link_id="link_r", expires_at=None):
    row = WhatsappKapsoSettings(
        clinic_id=test_clinic.id,
        kapso_customer_id="cus_pending",
        connection_status="pending",
        setup_link_id=setup_link_id,
        setup_link_expires_at=expires_at or (datetime.now(UTC) - timedelta(minutes=1)),
    )
    db_session.add(row)
    await db_session.commit()
    return row


@pytest.mark.asyncio
async def test_reconcile_marks_expired_link_as_expired(db_session, test_clinic, monkeypatch):
    row = await _pending_row(db_session, test_clinic)

    async def fake_list_setup_links(api_key, customer_id):
        return [{"id": "link_r", "status": "expired", "whatsapp_setup_status": "pending"}]

    monkeypatch.setattr(kapso_client, "list_setup_links", fake_list_setup_links)

    reconciled = await KapsoService.reconcile_pending_onboarding(db_session)
    assert reconciled == 1
    await db_session.refresh(row)
    assert row.connection_status == "expired"
    assert row.setup_link_id is None
    assert row.setup_link_expires_at is None


@pytest.mark.asyncio
async def test_reconcile_marks_failed_setup_as_expired(db_session, test_clinic, monkeypatch):
    row = await _pending_row(db_session, test_clinic)

    async def fake_list_setup_links(api_key, customer_id):
        return [{"id": "link_r", "status": "used", "whatsapp_setup_status": "failed"}]

    monkeypatch.setattr(kapso_client, "list_setup_links", fake_list_setup_links)

    reconciled = await KapsoService.reconcile_pending_onboarding(db_session)
    assert reconciled == 1
    await db_session.refresh(row)
    assert row.connection_status == "expired"


@pytest.mark.asyncio
async def test_reconcile_leaves_still_pending_link_untouched(db_session, test_clinic, monkeypatch):
    row = await _pending_row(db_session, test_clinic)

    async def fake_list_setup_links(api_key, customer_id):
        return [{"id": "link_r", "status": "active", "whatsapp_setup_status": "processing"}]

    monkeypatch.setattr(kapso_client, "list_setup_links", fake_list_setup_links)

    reconciled = await KapsoService.reconcile_pending_onboarding(db_session)
    assert reconciled == 0
    await db_session.refresh(row)
    assert row.connection_status == "pending"
    assert row.setup_link_id == "link_r"


def _mock_create_number_webhook(monkeypatch):
    calls = {"count": 0}

    async def fake_create_number_webhook(api_key, phone_number_id, **kw):
        calls["count"] += 1
        return {"id": "wh_reconciled"}

    monkeypatch.setattr(kapso_client, "create_number_webhook", fake_create_number_webhook)
    return calls


@pytest.mark.asyncio
async def test_reconcile_recovers_completed_setup_missing_its_webhook(
    db_session, test_clinic, monkeypatch
):
    """The real identifier-mapping safety this phase's investigation
    confirmed: GET /whatsapp/phone_numbers?customer_id=... returns the
    real Meta phone_number_id (confirmed via Kapso's own API reference —
    documented explicitly as the same id webhooks/messaging use, distinct
    from internal_id / provisioned_phone_number.id). A dropped webhook is
    now recovered through the exact same authoritative onboarding path
    (_on_phone_number_created) a real webhook would have used."""
    row = await _pending_row(db_session, test_clinic)
    webhook_calls = _mock_create_number_webhook(monkeypatch)

    async def fake_list_setup_links(api_key, customer_id):
        return [{"id": "link_r", "status": "used", "whatsapp_setup_status": "completed"}]

    async def fake_list_phone_numbers(api_key, *, customer_id):
        assert customer_id == "cus_pending"
        return [
            {
                "id": "PNID-RECOVERED",
                "business_account_id": "BAID-RECOVERED",
                "name": "Front desk line",
                "display_phone_number": "+1 555 0199",
                "verified_name": "Acme Dental",
            }
        ]

    monkeypatch.setattr(kapso_client, "list_setup_links", fake_list_setup_links)
    monkeypatch.setattr(kapso_client, "list_phone_numbers", fake_list_phone_numbers)

    reconciled = await KapsoService.reconcile_pending_onboarding(db_session)
    assert reconciled == 1
    await db_session.refresh(row)
    assert row.connection_status == "connected"
    assert row.phone_number_id == "PNID-RECOVERED"
    assert row.business_account_id == "BAID-RECOVERED"
    # Phase 7 fix: must read the dedicated ``display_phone_number`` field,
    # never ``name`` (that's this number's own internal label on Kapso's
    # side, confirmed via Kapso's documented schema — asserting a
    # deliberately different value above would catch a regression back
    # to the old, wrong field).
    assert row.display_phone_number == "+1 555 0199"
    assert row.verified_business_name == "Acme Dental"
    assert row.setup_link_id is None
    assert row.setup_link_expires_at is None
    assert webhook_calls["count"] == 1


@pytest.mark.asyncio
async def test_reconcile_completed_but_number_not_yet_visible_leaves_pending(
    db_session, test_clinic, monkeypatch
):
    """Missing completion case: Kapso's own 'completed' flag can
    momentarily lead its phone-number listing — must not error or
    misapply, just retry next tick."""
    row = await _pending_row(db_session, test_clinic)
    _mock_create_number_webhook(monkeypatch)

    async def fake_list_setup_links(api_key, customer_id):
        return [{"id": "link_r", "status": "used", "whatsapp_setup_status": "completed"}]

    async def fake_list_phone_numbers(api_key, *, customer_id):
        return []

    monkeypatch.setattr(kapso_client, "list_setup_links", fake_list_setup_links)
    monkeypatch.setattr(kapso_client, "list_phone_numbers", fake_list_phone_numbers)

    reconciled = await KapsoService.reconcile_pending_onboarding(db_session)
    assert reconciled == 0
    await db_session.refresh(row)
    assert row.connection_status == "pending"
    assert row.phone_number_id is None


@pytest.mark.asyncio
async def test_reconcile_duplicated_tick_is_idempotent(db_session, test_clinic, monkeypatch):
    """Duplicated completion case: running reconciliation twice in a row
    (e.g. two scheduler ticks overlapping, or a retry) must apply the
    recovery exactly once — the second run observes phone_number_id
    already set and skips."""
    row = await _pending_row(db_session, test_clinic)
    webhook_calls = _mock_create_number_webhook(monkeypatch)

    async def fake_list_setup_links(api_key, customer_id):
        return [{"id": "link_r", "status": "used", "whatsapp_setup_status": "completed"}]

    async def fake_list_phone_numbers(api_key, *, customer_id):
        return [{"id": "PNID-DUP", "business_account_id": "BAID-DUP", "name": "+1 555 0101"}]

    monkeypatch.setattr(kapso_client, "list_setup_links", fake_list_setup_links)
    monkeypatch.setattr(kapso_client, "list_phone_numbers", fake_list_phone_numbers)

    first = await KapsoService.reconcile_pending_onboarding(db_session)
    second = await KapsoService.reconcile_pending_onboarding(db_session)
    assert first == 1
    assert second == 0
    await db_session.refresh(row)
    assert row.phone_number_id == "PNID-DUP"
    assert webhook_calls["count"] == 1


@pytest.mark.asyncio
async def test_reconcile_out_of_order_real_webhook_wins_the_race(
    db_session, test_clinic, monkeypatch
):
    """Out-of-order case: a real webhook applies _on_phone_number_created
    BEFORE this tick's lock-and-recheck runs (simulating the race window
    between the tick's initial scan and its per-row lock). Reconciliation
    must detect the already-applied state and skip, never double-apply
    or overwrite with a second (possibly different) source."""
    row = await _pending_row(db_session, test_clinic)
    webhook_calls = _mock_create_number_webhook(monkeypatch)

    async def fake_list_setup_links(api_key, customer_id):
        return [{"id": "link_r", "status": "used", "whatsapp_setup_status": "completed"}]

    async def fake_list_phone_numbers(api_key, *, customer_id):
        # If this is reached, the race-detection check failed to skip.
        raise AssertionError("must not call Kapso once the row is already connected")

    monkeypatch.setattr(kapso_client, "list_setup_links", fake_list_setup_links)
    monkeypatch.setattr(kapso_client, "list_phone_numbers", fake_list_phone_numbers)

    # Simulate the real webhook winning the race, applied directly
    # through the same authoritative path, between the scan and the lock.
    await KapsoService._on_phone_number_created(
        db_session,
        row,
        {
            "phone_number_id": "PNID-REALWEBHOOK",
            "business_account_id": "BAID-REALWEBHOOK",
            "display_phone_number": "+1 555 0102",
        },
    )
    await db_session.commit()

    reconciled = await KapsoService.reconcile_pending_onboarding(db_session)
    assert reconciled == 0
    await db_session.refresh(row)
    assert row.phone_number_id == "PNID-REALWEBHOOK"
    assert webhook_calls["count"] == 1  # only the "real webhook" call, not a second one


@pytest.mark.asyncio
async def test_reconcile_multiple_numbers_for_one_customer_is_not_auto_resolved(
    db_session, test_clinic, monkeypatch, caplog
):
    """Genuinely anomalous under this architecture's one-number-per-
    customer assumption — must investigate, never guess which number."""
    row = await _pending_row(db_session, test_clinic)
    _mock_create_number_webhook(monkeypatch)

    async def fake_list_setup_links(api_key, customer_id):
        return [{"id": "link_r", "status": "used", "whatsapp_setup_status": "completed"}]

    async def fake_list_phone_numbers(api_key, *, customer_id):
        return [
            {"id": "PNID-A", "business_account_id": "BAID-A", "name": "a"},
            {"id": "PNID-B", "business_account_id": "BAID-B", "name": "b"},
        ]

    monkeypatch.setattr(kapso_client, "list_setup_links", fake_list_setup_links)
    monkeypatch.setattr(kapso_client, "list_phone_numbers", fake_list_phone_numbers)

    import logging

    with caplog.at_level(logging.ERROR):
        reconciled = await KapsoService.reconcile_pending_onboarding(db_session)
    assert reconciled == 0
    await db_session.refresh(row)
    assert row.phone_number_id is None
    assert row.connection_status == "pending"
    assert any("expected exactly one" in r.message for r in caplog.records)


@pytest.mark.asyncio
async def test_reconcile_cross_tenant_collision_is_not_silently_applied(
    db_session, test_clinic, monkeypatch
):
    """Security re-verification: recovering a number that collides with
    ANOTHER clinic's already-owned phone_number_id must still trip the
    existing cross-organization collision guard, not bypass it."""
    from uuid import uuid4

    from app.core.auth.models import Clinic

    other_clinic = Clinic(
        id=uuid4(), name="Other Clinic", tax_id="OTHER-RCL-0001", address={}, settings={}
    )
    db_session.add(other_clinic)
    await db_session.flush()
    db_session.add(
        WhatsappKapsoSettings(
            clinic_id=other_clinic.id,
            kapso_customer_id="cus_other",
            connection_status="connected",
            phone_number_id="PNID-TAKEN",
        )
    )
    await db_session.commit()

    row = await _pending_row(db_session, test_clinic)
    _mock_create_number_webhook(monkeypatch)

    async def fake_list_setup_links(api_key, customer_id):
        return [{"id": "link_r", "status": "used", "whatsapp_setup_status": "completed"}]

    async def fake_list_phone_numbers(api_key, *, customer_id):
        return [{"id": "PNID-TAKEN", "business_account_id": "BAID-X", "name": "x"}]

    monkeypatch.setattr(kapso_client, "list_setup_links", fake_list_setup_links)
    monkeypatch.setattr(kapso_client, "list_phone_numbers", fake_list_phone_numbers)

    reconciled = await KapsoService.reconcile_pending_onboarding(db_session)
    assert reconciled == 0
    await db_session.refresh(row)
    assert row.phone_number_id is None
    assert row.connection_status == "pending"


@pytest.mark.asyncio
async def test_reconcile_not_yet_due_is_skipped(db_session, test_clinic, monkeypatch):
    """A link within its window must never be polled at all — the whole
    point of filtering in SQL by setup_link_expires_at, not just skipping
    in Python after an unnecessary API round-trip."""
    row = await _pending_row(
        db_session, test_clinic, expires_at=datetime.now(UTC) + timedelta(days=5)
    )

    called = False

    async def fake_list_setup_links(api_key, customer_id):
        nonlocal called
        called = True
        return []

    monkeypatch.setattr(kapso_client, "list_setup_links", fake_list_setup_links)

    reconciled = await KapsoService.reconcile_pending_onboarding(db_session)
    assert reconciled == 0
    assert called is False
    await db_session.refresh(row)
    assert row.connection_status == "pending"


@pytest.mark.asyncio
async def test_reconcile_no_rows_returns_zero(db_session):
    assert await KapsoService.reconcile_pending_onboarding(db_session) == 0


@pytest.mark.asyncio
async def test_reconcile_without_central_api_key_is_a_noop(db_session, test_clinic, monkeypatch):
    monkeypatch.setattr(settings, "KAPSO_API_KEY", "")
    await _pending_row(db_session, test_clinic)
    assert await KapsoService.reconcile_pending_onboarding(db_session) == 0


@pytest.mark.asyncio
async def test_reconcile_unknown_setup_link_id_is_left_alone(db_session, test_clinic, monkeypatch):
    """If Kapso's listing doesn't contain the tracked link id at all
    (e.g. it rotated off a paginated listing), do nothing rather than
    guess."""
    row = await _pending_row(db_session, test_clinic, setup_link_id="link_missing")

    async def fake_list_setup_links(api_key, customer_id):
        return [{"id": "some_other_link", "status": "active", "whatsapp_setup_status": "pending"}]

    monkeypatch.setattr(kapso_client, "list_setup_links", fake_list_setup_links)

    reconciled = await KapsoService.reconcile_pending_onboarding(db_session)
    assert reconciled == 0
    await db_session.refresh(row)
    assert row.connection_status == "pending"


@pytest.mark.asyncio
async def test_reconcile_transport_error_skips_that_clinic_not_the_whole_tick(
    db_session, test_clinic, monkeypatch
):
    row = await _pending_row(db_session, test_clinic)

    async def fake_list_setup_links(api_key, customer_id):
        raise kapso_client.KapsoError("transport failure")

    monkeypatch.setattr(kapso_client, "list_setup_links", fake_list_setup_links)

    reconciled = await KapsoService.reconcile_pending_onboarding(db_session)
    assert reconciled == 0
    await db_session.refresh(row)
    assert row.connection_status == "pending"


@pytest.mark.asyncio
async def test_phone_number_created_clears_setup_link_tracking(db_session, test_clinic):
    """Once a webhook actually completes onboarding, the tracked setup
    link is cleared — the reconciliation job never needs to consider an
    already-connected row again."""
    row = WhatsappKapsoSettings(
        clinic_id=test_clinic.id,
        kapso_customer_id="cus_x",
        connection_status="pending",
        setup_link_id="link_done",
        setup_link_expires_at=datetime.now(UTC) + timedelta(days=1),
    )
    db_session.add(row)
    await db_session.commit()

    async def fake_create_number_webhook(api_key, phone_number_id, **kw):
        return {"id": "wh_1"}

    import app.modules.whatsapp_kapso.service as service_module

    original = kapso_client.create_number_webhook
    kapso_client.create_number_webhook = fake_create_number_webhook
    try:
        await service_module.KapsoService._on_phone_number_created(
            db_session,
            row,
            {
                "phone_number_id": "PNID-NEW",
                "business_account_id": "BAID-NEW",
                "display_phone_number": "+1 555 0100",
            },
        )
    finally:
        kapso_client.create_number_webhook = original

    assert row.connection_status == "connected"
    assert row.setup_link_id is None
    assert row.setup_link_expires_at is None


# --------------------------------------------------------------------------- #
# HTTP contract
# --------------------------------------------------------------------------- #


@pytest.mark.asyncio
async def test_onboard_endpoint_rejects_invalid_connection_type(
    client, auth_headers, test_clinic, monkeypatch
):
    resp = await client.post(
        "/api/v1/whatsapp_kapso/onboard",
        json={"connection_type": "migration"},
        headers=auth_headers,
    )
    assert resp.status_code == 400


@pytest.mark.asyncio
async def test_onboard_endpoint_accepts_coexistence(client, auth_headers, test_clinic, monkeypatch):
    _patch_onboarding(monkeypatch)
    resp = await client.post(
        "/api/v1/whatsapp_kapso/onboard",
        json={"connection_type": "coexistence"},
        headers=auth_headers,
    )
    assert resp.status_code == 200
    data = resp.json()["data"]
    assert data["connection_type"] == "coexistence"
    assert data["connection_status"] == "pending"
