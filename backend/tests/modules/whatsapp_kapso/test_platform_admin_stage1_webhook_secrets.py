"""Platform administration foundation, Stage 1: per-clinic webhook secret
isolation (2026-12-10).

Root cause closed: ``_on_phone_number_created`` previously registered
every centrally-managed clinic's message webhook with the single shared
``KAPSO_WEBHOOK_SECRET``, and ``resolve_credentials``/``verify_signature``
only ever read that same shared constant for a centrally-managed row —
confirmed by direct reading, not assumed from the approved design
document (whose own claim of "zero change needed to resolve_credentials"
turned out to be stale against the actual current code — a real finding
from this stage's own Stage 0 reconciliation, not a given).

Kapso's own HTTP API is always mocked — none of this talks to a real
Kapso account, and nothing here mutates a live webhook registration.
"""

from __future__ import annotations

import asyncio
import hashlib
import hmac

import pytest

from app.config import settings
from app.database import async_session_maker
from app.modules.whatsapp_kapso import client as kapso_client
from app.modules.whatsapp_kapso.models import WhatsappKapsoSettings
from app.modules.whatsapp_kapso.service import KapsoNotConfiguredError, KapsoService


@pytest.fixture(autouse=True)
def _central_config(monkeypatch):
    monkeypatch.setattr(settings, "KAPSO_API_KEY", "central-api-key")
    monkeypatch.setattr(settings, "KAPSO_WEBHOOK_SECRET", "central-shared-secret")
    monkeypatch.setattr(settings, "KAPSO_WEBHOOK_BASE_URL", "https://backend.example.com")


def _mock_create_number_webhook(monkeypatch, *, delay: float = 0.0):
    calls: list[dict] = []

    async def fake(api_key, phone_number_id, *, url, secret_key, events):
        if delay:
            await asyncio.sleep(delay)
        calls.append({"phone_number_id": phone_number_id, "secret_key": secret_key})
        return {"id": f"wh_{len(calls)}"}

    monkeypatch.setattr(kapso_client, "create_number_webhook", fake)
    return calls


async def _centrally_managed_row(db_session, clinic_id, *, phone_number_id=None, webhook_id=None):
    row = WhatsappKapsoSettings(
        clinic_id=clinic_id,
        kapso_customer_id=f"cus_{clinic_id}",
        connection_status="pending",
        phone_number_id=phone_number_id,
        webhook_id=webhook_id,
    )
    db_session.add(row)
    await db_session.commit()
    return row


def _sign(secret: str, body: bytes) -> str:
    return hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()


# --------------------------------------------------------------------------- #
# Generation: a unique, real secret per clinic — never the shared constant
# --------------------------------------------------------------------------- #


@pytest.mark.asyncio
async def test_generated_secret_differs_from_shared_constant(db_session, test_clinic, monkeypatch):
    calls = _mock_create_number_webhook(monkeypatch)
    row = await _centrally_managed_row(db_session, test_clinic.id)

    await KapsoService._on_phone_number_created(
        db_session, row, {"phone_number_id": "PNID-1", "business_account_id": "BAID-1"}
    )
    await db_session.commit()

    assert len(calls) == 1
    assert calls[0]["secret_key"] != "central-shared-secret"
    assert row.webhook_id == "wh_1"
    assert row.webhook_secret_encrypted is not None


@pytest.mark.asyncio
async def test_two_clinics_get_two_different_secrets(db_session, test_clinic, monkeypatch):
    from uuid import uuid4

    from app.core.auth.models import Clinic

    calls = _mock_create_number_webhook(monkeypatch)
    other = Clinic(
        id=uuid4(), name="Other Clinic WPA1", tax_id="TAX-WPA1-01", address={}, settings={}
    )
    db_session.add(other)
    await db_session.commit()

    row_a = await _centrally_managed_row(db_session, test_clinic.id)
    row_b = await _centrally_managed_row(db_session, other.id)

    await KapsoService._on_phone_number_created(
        db_session, row_a, {"phone_number_id": "PNID-A", "business_account_id": "BAID-A"}
    )
    await db_session.commit()
    await KapsoService._on_phone_number_created(
        db_session, row_b, {"phone_number_id": "PNID-B", "business_account_id": "BAID-B"}
    )
    await db_session.commit()

    assert calls[0]["secret_key"] != calls[1]["secret_key"]


# --------------------------------------------------------------------------- #
# Idempotency: a duplicate/retried completion event never re-registers
# --------------------------------------------------------------------------- #


@pytest.mark.asyncio
async def test_duplicate_completion_event_does_not_re_register_or_regenerate(
    db_session, test_clinic, monkeypatch
):
    calls = _mock_create_number_webhook(monkeypatch)
    row = await _centrally_managed_row(db_session, test_clinic.id)
    payload = {"phone_number_id": "PNID-DUP", "business_account_id": "BAID-DUP"}

    await KapsoService._on_phone_number_created(db_session, row, payload)
    await db_session.commit()
    first_secret = row.webhook_secret_encrypted
    first_webhook_id = row.webhook_id

    # A second, duplicate/retried completion event for the exact same row.
    await KapsoService._on_phone_number_created(db_session, row, payload)
    await db_session.commit()

    assert len(calls) == 1, "create_number_webhook must only be called once"
    assert row.webhook_secret_encrypted == first_secret
    assert row.webhook_id == first_webhook_id


@pytest.mark.asyncio
async def test_concurrent_completion_events_for_the_same_clinic_register_exactly_once(
    db_session, test_clinic, monkeypatch
):
    """Two staged platform events for the same clinic (e.g. a genuine
    duplicate delivery under a different event id) processed
    concurrently by two separate sessions — the row-level FOR UPDATE
    re-lock-and-recheck must serialize them so exactly one real
    registration (and one secret) happens, never two different secrets
    racing to be "the" one Kapso actually has."""
    calls = _mock_create_number_webhook(monkeypatch, delay=0.15)

    async with async_session_maker() as setup_db:
        row = WhatsappKapsoSettings(
            clinic_id=test_clinic.id,
            kapso_customer_id=f"cus_{test_clinic.id}",
            connection_status="pending",
        )
        setup_db.add(row)
        await setup_db.commit()
        row_id = row.id

    payload = {"phone_number_id": "PNID-RACE", "business_account_id": "BAID-RACE"}

    async def _attempt():
        async with async_session_maker() as db:
            from sqlalchemy import select

            own_row = (
                await db.execute(
                    select(WhatsappKapsoSettings).where(WhatsappKapsoSettings.id == row_id)
                )
            ).scalar_one()
            await KapsoService._on_phone_number_created(db, own_row, payload)
            await db.commit()

    await asyncio.gather(_attempt(), _attempt())

    assert len(calls) == 1, "exactly one real registration must happen, never two"

    async with async_session_maker() as verify_db:
        from sqlalchemy import select

        final = (
            await verify_db.execute(
                select(WhatsappKapsoSettings).where(WhatsappKapsoSettings.id == row_id)
            )
        ).scalar_one()
        assert final.webhook_id == "wh_1"
        from app.core.email.encryption import decrypt_password

        assert decrypt_password(final.webhook_secret_encrypted) == calls[0]["secret_key"]


# --------------------------------------------------------------------------- #
# resolve_credentials / verify_signature: per-clinic secret used, never the
# shared one once set; existing (pre-fix) rows keep working via fallback
# --------------------------------------------------------------------------- #


@pytest.mark.asyncio
async def test_resolve_credentials_prefers_per_clinic_secret_when_set(db_session, test_clinic):
    from app.core.email.encryption import encrypt_password

    row = WhatsappKapsoSettings(
        clinic_id=test_clinic.id,
        kapso_customer_id="cus_pref",
        phone_number_id="PNID-PREF",
        webhook_secret_encrypted=encrypt_password("my-own-clinic-secret"),
    )
    _, webhook_secret = KapsoService.resolve_credentials(row)
    assert webhook_secret == "my-own-clinic-secret"
    assert webhook_secret != "central-shared-secret"


@pytest.mark.asyncio
async def test_resolve_credentials_falls_back_to_shared_secret_for_legacy_rows(test_clinic):
    """Preserve the existing, working production connection: a row
    connected before this fix (no per-clinic secret stored at all) must
    keep verifying successfully against the shared constant — never
    silently broken by this change."""
    row = WhatsappKapsoSettings(
        clinic_id=test_clinic.id,
        kapso_customer_id="cus_legacy",
        phone_number_id="PNID-LEGACY",
        webhook_secret_encrypted=None,
    )
    _, webhook_secret = KapsoService.resolve_credentials(row)
    assert webhook_secret == "central-shared-secret"


@pytest.mark.asyncio
async def test_verify_signature_rejects_a_different_clinics_secret(db_session, test_clinic):
    """Cross-clinic webhook authentication must be impossible: a
    signature computed with clinic A's own secret must not verify
    against clinic B's settings row."""
    from uuid import uuid4

    from app.core.auth.models import Clinic
    from app.core.email.encryption import encrypt_password

    other = Clinic(
        id=uuid4(), name="Other Clinic WPA2", tax_id="TAX-WPA2-01", address={}, settings={}
    )
    db_session.add(other)
    await db_session.commit()

    row_a = WhatsappKapsoSettings(
        clinic_id=test_clinic.id,
        kapso_customer_id="cus_a",
        phone_number_id="PNID-A2",
        webhook_secret_encrypted=encrypt_password("secret-a"),
    )
    row_b = WhatsappKapsoSettings(
        clinic_id=other.id,
        kapso_customer_id="cus_b",
        phone_number_id="PNID-B2",
        webhook_secret_encrypted=encrypt_password("secret-b"),
    )
    body = b'{"message": {"id": "wamid.1"}}'
    signature_from_a = _sign("secret-a", body)

    assert KapsoService.verify_signature(row_a, body, signature_from_a) is True
    assert KapsoService.verify_signature(row_b, body, signature_from_a) is False


# --------------------------------------------------------------------------- #
# Disconnect/reconnect: bookkeeping resets so a fresh secret is issued
# --------------------------------------------------------------------------- #


@pytest.mark.asyncio
async def test_disconnect_clears_webhook_bookkeeping_so_reconnect_gets_a_fresh_secret(
    db_session, test_clinic, monkeypatch
):
    calls = _mock_create_number_webhook(monkeypatch)
    row = await _centrally_managed_row(db_session, test_clinic.id)
    await KapsoService._on_phone_number_created(
        db_session, row, {"phone_number_id": "PNID-FIRST", "business_account_id": "BAID-FIRST"}
    )
    await db_session.commit()
    first_secret_key = calls[0]["secret_key"]

    await KapsoService.disconnect_centrally_managed(db_session, test_clinic.id)
    await db_session.refresh(row)
    assert row.webhook_id is None
    assert row.webhook_secret_encrypted is None

    # Reconnect: a fresh number, a fresh webhook, a fresh secret — not
    # skipped by the idempotency guard above.
    await KapsoService._on_phone_number_created(
        db_session, row, {"phone_number_id": "PNID-SECOND", "business_account_id": "BAID-SECOND"}
    )
    await db_session.commit()

    assert len(calls) == 2
    assert calls[1]["secret_key"] != first_secret_key
    assert row.webhook_id == "wh_2"


# --------------------------------------------------------------------------- #
# Rotation and the migration-strategy inventory
# --------------------------------------------------------------------------- #


@pytest.mark.asyncio
async def test_rotate_centrally_managed_webhook_secret(db_session, test_clinic, monkeypatch):
    calls = _mock_create_number_webhook(monkeypatch)
    row = await _centrally_managed_row(db_session, test_clinic.id)
    await KapsoService._on_phone_number_created(
        db_session, row, {"phone_number_id": "PNID-ROT", "business_account_id": "BAID-ROT"}
    )
    await db_session.commit()
    old_secret = calls[0]["secret_key"]

    update_calls: list[dict] = []

    async def fake_update(api_key, phone_number_id, webhook_id, *, secret_key):
        update_calls.append(
            {"phone_number_id": phone_number_id, "webhook_id": webhook_id, "secret_key": secret_key}
        )
        return {"id": webhook_id}

    monkeypatch.setattr(kapso_client, "update_number_webhook", fake_update)

    await KapsoService.rotate_centrally_managed_webhook_secret(db_session, test_clinic.id)

    assert len(update_calls) == 1
    assert update_calls[0]["phone_number_id"] == "PNID-ROT"
    assert update_calls[0]["webhook_id"] == "wh_1"
    new_secret = update_calls[0]["secret_key"]
    assert new_secret != old_secret

    # verify_signature now validates against the NEW secret and rejects
    # a signature computed with the OLD one.
    await db_session.refresh(row)
    body = b"payload"
    assert KapsoService.verify_signature(row, body, _sign(new_secret, body)) is True
    assert KapsoService.verify_signature(row, body, _sign(old_secret, body)) is False


@pytest.mark.asyncio
async def test_rotate_requires_an_existing_registration(db_session, test_clinic):
    # Never connected — no phone_number_id/webhook_id at all.
    await _centrally_managed_row(db_session, test_clinic.id)
    with pytest.raises(ValueError):
        await KapsoService.rotate_centrally_managed_webhook_secret(db_session, test_clinic.id)


@pytest.mark.asyncio
async def test_rotate_rejects_a_self_managed_clinic(db_session, test_clinic):
    from app.core.email.encryption import encrypt_password

    row = WhatsappKapsoSettings(
        clinic_id=test_clinic.id,
        api_key_encrypted=encrypt_password("own-key"),
        webhook_secret_encrypted=encrypt_password("own-secret"),
        phone_number_id="PNID-SELF",
    )
    db_session.add(row)
    await db_session.commit()
    with pytest.raises(KapsoNotConfiguredError):
        await KapsoService.rotate_centrally_managed_webhook_secret(db_session, test_clinic.id)


@pytest.mark.asyncio
async def test_list_clinics_needing_webhook_secret_rotation(db_session, test_clinic, monkeypatch):
    from uuid import uuid4

    from app.core.auth.models import Clinic
    from app.core.email.encryption import encrypt_password

    # A legacy centrally-managed, connected clinic with no per-clinic
    # secret yet — must be listed.
    legacy = WhatsappKapsoSettings(
        clinic_id=test_clinic.id,
        kapso_customer_id="cus_legacy_list",
        phone_number_id="PNID-LEGACY-LIST",
        webhook_id="wh_legacy",
        webhook_secret_encrypted=None,
    )
    db_session.add(legacy)

    # A clinic already fixed (has its own secret) — must NOT be listed.
    fixed_clinic = Clinic(
        id=uuid4(), name="Fixed Clinic WPA", tax_id="TAX-WPA3-01", address={}, settings={}
    )
    db_session.add(fixed_clinic)
    await db_session.flush()
    fixed = WhatsappKapsoSettings(
        clinic_id=fixed_clinic.id,
        kapso_customer_id="cus_fixed",
        phone_number_id="PNID-FIXED",
        webhook_id="wh_fixed",
        webhook_secret_encrypted=encrypt_password("already-isolated"),
    )
    db_session.add(fixed)

    # A self-managed clinic — must NOT be listed (not centrally managed).
    self_managed_clinic = Clinic(
        id=uuid4(), name="Self Managed WPA", tax_id="TAX-WPA3-02", address={}, settings={}
    )
    db_session.add(self_managed_clinic)
    await db_session.flush()
    self_managed = WhatsappKapsoSettings(
        clinic_id=self_managed_clinic.id,
        api_key_encrypted=encrypt_password("k"),
        webhook_secret_encrypted=encrypt_password("s"),
        phone_number_id="PNID-SM",
    )
    db_session.add(self_managed)

    # A centrally-managed clinic still pending (never connected a
    # number, no webhook registered) — must NOT be listed.
    pending_clinic = Clinic(
        id=uuid4(), name="Pending WPA", tax_id="TAX-WPA3-03", address={}, settings={}
    )
    db_session.add(pending_clinic)
    await db_session.flush()
    pending = WhatsappKapsoSettings(
        clinic_id=pending_clinic.id, kapso_customer_id="cus_pending_list"
    )
    db_session.add(pending)

    await db_session.commit()

    needing_rotation = await KapsoService.list_clinics_needing_webhook_secret_rotation(db_session)
    assert needing_rotation == [test_clinic.id]


# --------------------------------------------------------------------------- #
# Secrets never leak through clinic-facing API responses
# --------------------------------------------------------------------------- #


@pytest.mark.asyncio
async def test_generated_secret_never_appears_in_settings_or_connection_responses(
    client, auth_headers, db_session, test_clinic, monkeypatch
):
    calls = _mock_create_number_webhook(monkeypatch)
    row = await _centrally_managed_row(db_session, test_clinic.id)
    await KapsoService._on_phone_number_created(
        db_session, row, {"phone_number_id": "PNID-LEAK-CHECK", "business_account_id": "BAID-LEAK"}
    )
    await db_session.commit()
    secret = calls[0]["secret_key"]

    for path in ("/api/v1/whatsapp_kapso/settings", "/api/v1/whatsapp_kapso/connection"):
        resp = await client.get(path, headers=auth_headers)
        assert resp.status_code == 200
        assert secret not in resp.text
        assert "wh_1" not in resp.text  # webhook_id itself is also never exposed
