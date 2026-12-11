"""Central-credential architecture: resolver precedence, DB integrity.

Covers the 2026-12-07 investigation's mandatory regression list: central-
mode resolution, self-managed clinics provably unaffected even when central
vars are also set, missing/invalid configuration, and the DB constraints
that make conflicting credential modes and cross-organization number
ownership impossible rather than merely discouraged.
"""

import uuid

import pytest
from sqlalchemy.exc import IntegrityError

from app.config import settings
from app.core.auth.models import Clinic
from app.core.email.encryption import encrypt_password
from app.modules.whatsapp_kapso.models import WhatsappKapsoSettings
from app.modules.whatsapp_kapso.service import KapsoNotConfiguredError, KapsoService


def _self_managed_row(clinic_id) -> WhatsappKapsoSettings:
    return WhatsappKapsoSettings(
        clinic_id=clinic_id,
        api_key_encrypted=encrypt_password("own-api-key"),
        webhook_secret_encrypted=encrypt_password("own-webhook-secret"),
        phone_number_id="PNID-SELF",
    )


def _centrally_managed_row(clinic_id) -> WhatsappKapsoSettings:
    return WhatsappKapsoSettings(
        clinic_id=clinic_id,
        kapso_customer_id="cus_123",
        connection_status="connected",
        phone_number_id="PNID-CENTRAL",
    )


@pytest.mark.asyncio
async def test_resolve_credentials_self_managed(test_clinic):
    row = _self_managed_row(test_clinic.id)
    api_key, webhook_secret = KapsoService.resolve_credentials(row)
    assert api_key == "own-api-key"
    assert webhook_secret == "own-webhook-secret"


@pytest.mark.asyncio
async def test_resolve_credentials_centrally_managed(test_clinic, monkeypatch):
    monkeypatch.setattr(settings, "KAPSO_API_KEY", "central-api-key")
    monkeypatch.setattr(settings, "KAPSO_WEBHOOK_SECRET", "central-webhook-secret")
    row = _centrally_managed_row(test_clinic.id)
    api_key, webhook_secret = KapsoService.resolve_credentials(row)
    assert api_key == "central-api-key"
    assert webhook_secret == "central-webhook-secret"


@pytest.mark.asyncio
async def test_self_managed_wins_even_when_central_vars_set(test_clinic, monkeypatch):
    """The precedence rule, proven, not just asserted: a self-managed
    clinic must NEVER pick up the central credentials, even when both are
    configured on the deployment at once."""
    monkeypatch.setattr(settings, "KAPSO_API_KEY", "central-api-key")
    monkeypatch.setattr(settings, "KAPSO_WEBHOOK_SECRET", "central-webhook-secret")
    row = _self_managed_row(test_clinic.id)
    api_key, webhook_secret = KapsoService.resolve_credentials(row)
    assert api_key == "own-api-key"
    assert webhook_secret == "own-webhook-secret"


@pytest.mark.asyncio
async def test_resolve_credentials_unconfigured_raises(test_clinic):
    row = WhatsappKapsoSettings(clinic_id=test_clinic.id)
    with pytest.raises(KapsoNotConfiguredError):
        KapsoService.resolve_credentials(row)


@pytest.mark.asyncio
async def test_resolve_credentials_centrally_managed_missing_central_config_raises(
    test_clinic, monkeypatch
):
    monkeypatch.setattr(settings, "KAPSO_API_KEY", "")
    monkeypatch.setattr(settings, "KAPSO_WEBHOOK_SECRET", "")
    row = _centrally_managed_row(test_clinic.id)
    with pytest.raises(KapsoNotConfiguredError):
        KapsoService.resolve_credentials(row)


@pytest.mark.asyncio
async def test_resolve_credentials_centrally_managed_resolves_api_key_with_no_webhook_secret_anywhere(
    test_clinic, monkeypatch
):
    """A missing webhook secret must never block an api_key-only caller
    (sending, template sync/provisioning, connection testing — 4 of this
    function's 5 call sites discard the secret entirely). Only
    ``verify_signature`` actually needs the secret, and it already treats
    a falsy secret as "cannot verify" on its own (found via the
    comprehensive system-wide audit, 2026-12-11: a centrally-managed
    clinic with KAPSO_API_KEY configured but no webhook secret configured
    anywhere — neither a per-clinic one nor the shared
    KAPSO_WEBHOOK_SECRET — could not even send a message, though sending
    has nothing to do with webhook-signature verification)."""
    monkeypatch.setattr(settings, "KAPSO_API_KEY", "central-api-key")
    monkeypatch.setattr(settings, "KAPSO_WEBHOOK_SECRET", "")
    row = _centrally_managed_row(test_clinic.id)
    api_key, webhook_secret = KapsoService.resolve_credentials(row)
    assert api_key == "central-api-key"
    assert not webhook_secret


def test_credential_mode_derivation(test_clinic):
    assert _self_managed_row(test_clinic.id).credential_mode == "self_managed"
    assert _centrally_managed_row(test_clinic.id).credential_mode == "centrally_managed"
    assert WhatsappKapsoSettings(clinic_id=test_clinic.id).credential_mode == "unconfigured"


@pytest.mark.asyncio
async def test_db_rejects_mixed_credential_mode(db_session, test_clinic):
    """The check constraint, not just application logic, makes a mixed
    row impossible — defense in depth against a future code path that
    forgets to enforce this itself."""
    row = WhatsappKapsoSettings(
        clinic_id=test_clinic.id,
        api_key_encrypted=encrypt_password("own-key"),
        kapso_customer_id="cus_should_not_be_allowed",
    )
    db_session.add(row)
    with pytest.raises(IntegrityError):
        await db_session.commit()


@pytest.mark.asyncio
async def test_db_rejects_duplicate_phone_number_id_across_clinics(db_session, test_clinic):
    """Closes the real pre-existing gap found during this investigation:
    phone_number_id previously had no uniqueness constraint at all."""
    other_clinic = Clinic(
        id=uuid.uuid4(), name="Other Clinic", tax_id="OTHER-0001", address={}, settings={}
    )
    db_session.add(other_clinic)
    await db_session.flush()

    db_session.add(
        WhatsappKapsoSettings(
            clinic_id=test_clinic.id,
            api_key_encrypted=encrypt_password("k1"),
            webhook_secret_encrypted=encrypt_password("s1"),
            phone_number_id="SHARED_PNID",
        )
    )
    await db_session.commit()

    db_session.add(
        WhatsappKapsoSettings(
            clinic_id=other_clinic.id,
            api_key_encrypted=encrypt_password("k2"),
            webhook_secret_encrypted=encrypt_password("s2"),
            phone_number_id="SHARED_PNID",
        )
    )
    with pytest.raises(IntegrityError):
        await db_session.commit()


@pytest.mark.asyncio
async def test_db_rejects_duplicate_kapso_customer_id_across_clinics(db_session, test_clinic):
    other_clinic = Clinic(
        id=uuid.uuid4(), name="Other Clinic 2", tax_id="OTHER-0002", address={}, settings={}
    )
    db_session.add(other_clinic)
    await db_session.flush()

    db_session.add(WhatsappKapsoSettings(clinic_id=test_clinic.id, kapso_customer_id="cus_shared"))
    await db_session.commit()

    db_session.add(WhatsappKapsoSettings(clinic_id=other_clinic.id, kapso_customer_id="cus_shared"))
    with pytest.raises(IntegrityError):
        await db_session.commit()


@pytest.mark.asyncio
async def test_pending_central_onboarding_does_not_support_sending(db_session, test_clinic):
    """A centrally-managed clinic defaults is_active=True the moment its
    Kapso customer is created, before a number exists. Confirms the fix:
    _active_settings (and therefore channel resolution) must not claim
    this clinic can send during that pending window."""
    from app.modules.whatsapp_kapso.adapter import KapsoAdapter

    db_session.add(
        WhatsappKapsoSettings(
            clinic_id=test_clinic.id,
            kapso_customer_id="cus_pending",
            connection_status="pending",
            is_active=True,
            phone_number_id=None,
        )
    )
    await db_session.commit()
    assert await KapsoAdapter().supports(db_session, test_clinic.id) is False
