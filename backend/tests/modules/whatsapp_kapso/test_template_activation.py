"""Phase 5 of the "fully managed WhatsApp" mandate: approval-driven
activation + scheduled approval reconciliation.

The real, pre-existing gate this phase plugs into — confirmed by reading
``notifications/gateway.py`` directly, not assumed — is
``NotificationTemplate.provider_template_status == "approved"``
(the channel-resolution check that decides whether a WhatsApp send is
actually attempted for a notification type). "Activation" is therefore
proven here by checking THAT exact field, through the exact write path
(``NotificationService.upsert_provider_template``) the pre-existing
``POST /templates/map`` admin action already uses — never a second,
competing mechanism.
"""

from __future__ import annotations

from datetime import UTC, datetime

import pytest

from app.core.email.encryption import encrypt_password
from app.modules.notifications.service import NotificationService
from app.modules.whatsapp_kapso import client as kapso_client
from app.modules.whatsapp_kapso import template_registry
from app.modules.whatsapp_kapso.models import WhatsappKapsoSettings, WhatsappKapsoTemplate
from app.modules.whatsapp_kapso.service import KapsoService


def _self_managed_row(clinic_id, *, business_account_id="BAID-1", phone_number_id="PNID-1"):
    return WhatsappKapsoSettings(
        clinic_id=clinic_id,
        api_key_encrypted=encrypt_password("own-api-key"),
        webhook_secret_encrypted=encrypt_password("own-secret"),
        phone_number_id=phone_number_id,
        business_account_id=business_account_id,
        is_active=True,
    )


def _registry_template_row(clinic_id, *, status="pending", notification_type="welcome"):
    return WhatsappKapsoTemplate(
        clinic_id=clinic_id,
        name=notification_type,
        language="en_US",
        status=status,
        category="UTILITY",
        synced_at=datetime.now(UTC),
        provider_template_id="tpl_abc",
        registry_notification_type=notification_type,
        registry_version=1,
    )


@pytest.mark.asyncio
async def test_no_registry_managed_templates_is_a_noop(db_session, test_clinic, monkeypatch):
    db_session.add(_self_managed_row(test_clinic.id))
    await db_session.commit()

    async def fail_list_templates(*a, **kw):
        raise AssertionError("must not call Kapso when there is nothing registry-managed")

    monkeypatch.setattr(kapso_client, "list_templates", fail_list_templates)

    processed = await KapsoService.sync_and_activate_registry_templates(db_session)
    assert processed == 0


@pytest.mark.asyncio
async def test_newly_approved_template_activates_whatsapp_for_the_notification_type(
    db_session, test_clinic, monkeypatch
):
    """The core Phase 5 behavior: a template that just became approved on
    Meta's side must make a real send for that notification type
    actually viable - verified against the real gateway-facing field,
    not an internal implementation detail."""
    db_session.add(_self_managed_row(test_clinic.id))
    db_session.add(_registry_template_row(test_clinic.id, status="pending"))
    await db_session.commit()

    async def fake_list_templates(api_key, business_account_id):
        return [
            {
                "id": "tpl_abc",
                "name": "welcome",
                "language": "en_US",
                "status": "APPROVED",
                "category": "UTILITY",
            }
        ]

    monkeypatch.setattr(kapso_client, "list_templates", fake_list_templates)

    processed = await KapsoService.sync_and_activate_registry_templates(db_session)
    assert processed == 1

    tmpl = await NotificationService.get_template(
        db_session, test_clinic.id, "welcome", "en", channel="whatsapp"
    )
    assert tmpl is not None
    assert tmpl.provider_template_status == "approved"
    assert tmpl.provider_template_name == "welcome"
    assert tmpl.is_active is True


@pytest.mark.asyncio
async def test_a_revoked_approval_deactivates_automatically(db_session, test_clinic, monkeypatch):
    """The other direction, explicitly required: a previously-approved
    template Meta later reverts must stop WhatsApp being offered for
    that type, automatically, with no new gateway code - the same field
    this phase writes is the only thing the gateway ever reads."""
    db_session.add(_self_managed_row(test_clinic.id))
    db_session.add(_registry_template_row(test_clinic.id, status="approved"))
    await db_session.commit()
    await NotificationService.upsert_provider_template(
        db_session,
        test_clinic.id,
        template_key="welcome",
        locale="en",
        provider_template_name="welcome",
        provider_template_status="approved",
        channel="whatsapp",
    )

    async def fake_list_templates(api_key, business_account_id):
        return [
            {
                "id": "tpl_abc",
                "name": "welcome",
                "language": "en_US",
                "status": "REJECTED",
                "category": "UTILITY",
            }
        ]

    monkeypatch.setattr(kapso_client, "list_templates", fake_list_templates)

    await KapsoService.sync_and_activate_registry_templates(db_session)

    tmpl = await NotificationService.get_template(
        db_session, test_clinic.id, "welcome", "en", channel="whatsapp"
    )
    assert tmpl.provider_template_status == "rejected"


@pytest.mark.asyncio
async def test_multiple_registry_templates_for_one_clinic_all_activate(
    db_session, test_clinic, monkeypatch
):
    db_session.add(_self_managed_row(test_clinic.id))
    db_session.add(_registry_template_row(test_clinic.id, notification_type="welcome"))
    db_session.add(
        _registry_template_row(test_clinic.id, notification_type="appointment_confirmation")
    )
    await db_session.commit()

    async def fake_list_templates(api_key, business_account_id):
        return [
            {
                "id": "tpl_abc",
                "name": "welcome",
                "language": "en_US",
                "status": "APPROVED",
                "category": "UTILITY",
            },
            {
                "id": "tpl_def",
                "name": "appointment_confirmation",
                "language": "en_US",
                "status": "APPROVED",
                "category": "UTILITY",
            },
        ]

    monkeypatch.setattr(kapso_client, "list_templates", fake_list_templates)

    await KapsoService.sync_and_activate_registry_templates(db_session)

    welcome = await NotificationService.get_template(
        db_session, test_clinic.id, "welcome", "en", channel="whatsapp"
    )
    confirmation = await NotificationService.get_template(
        db_session, test_clinic.id, "appointment_confirmation", "en", channel="whatsapp"
    )
    assert welcome.provider_template_status == "approved"
    assert confirmation.provider_template_status == "approved"


@pytest.mark.asyncio
async def test_sync_failure_for_one_clinic_does_not_block_another(db_session, monkeypatch):
    """Isolation under the scheduled sweep: one clinic's transport
    failure must not prevent other clinics from being reconciled.

    ``db_session`` is unused directly — depended on only to trigger the
    schema-creation fixture before this test opens its own independent
    sessions via ``async_session_maker`` (two real, separately-committed
    clinics are needed here, which the single-clinic ``test_clinic``
    fixture doesn't provide)."""
    from uuid import uuid4

    from app.core.auth.models import Clinic
    from app.database import async_session_maker

    async with async_session_maker() as db:
        broken_clinic = Clinic(
            id=uuid4(), name="Broken Clinic", tax_id="TAX-BROKEN-01", address={}, settings={}
        )
        healthy_clinic = Clinic(
            id=uuid4(), name="Healthy Clinic", tax_id="TAX-HEALTHY-01", address={}, settings={}
        )
        db.add_all([broken_clinic, healthy_clinic])
        await db.flush()
        db.add_all(
            [
                _self_managed_row(
                    broken_clinic.id, business_account_id="BAID-BROKEN", phone_number_id="PNID-B"
                ),
                _registry_template_row(broken_clinic.id),
                _self_managed_row(
                    healthy_clinic.id, business_account_id="BAID-HEALTHY", phone_number_id="PNID-H"
                ),
                _registry_template_row(healthy_clinic.id),
            ]
        )
        await db.commit()

        async def flaky_list_templates(api_key, business_account_id):
            if business_account_id == "BAID-BROKEN":
                raise kapso_client.KapsoError("simulated outage")
            return [
                {
                    "id": "tpl_abc",
                    "name": "welcome",
                    "language": "en_US",
                    "status": "APPROVED",
                    "category": "UTILITY",
                }
            ]

        monkeypatch.setattr(kapso_client, "list_templates", flaky_list_templates)

        processed = await KapsoService.sync_and_activate_registry_templates(db)
        assert processed == 1  # only the healthy clinic counted as processed

        healthy_tmpl = await NotificationService.get_template(
            db, healthy_clinic.id, "welcome", "en", channel="whatsapp"
        )
        assert healthy_tmpl.provider_template_status == "approved"

        broken_tmpl = await NotificationService.get_template(
            db, broken_clinic.id, "welcome", "en", channel="whatsapp"
        )
        assert broken_tmpl is None  # never reached activation at all


@pytest.mark.asyncio
async def test_unsupported_language_is_skipped_not_crashed(db_session, test_clinic, monkeypatch):
    """Defensive: a registry-managed row somehow carrying a language
    outside the three this phase supports must be skipped cleanly, never
    raise."""
    db_session.add(_self_managed_row(test_clinic.id))
    row = _registry_template_row(test_clinic.id)
    row.language = "de"  # not in META_LANGUAGE_TO_LOCALE
    db_session.add(row)
    await db_session.commit()

    async def fake_list_templates(api_key, business_account_id):
        return []

    monkeypatch.setattr(kapso_client, "list_templates", fake_list_templates)

    processed = await KapsoService.sync_and_activate_registry_templates(db_session)
    assert processed == 1  # the clinic was still processed, just nothing to activate

    tmpl = await NotificationService.get_template(
        db_session, test_clinic.id, "welcome", "de", channel="whatsapp"
    )
    assert tmpl is None


def test_meta_language_to_locale_is_the_exact_inverse():
    for locale, meta_language in template_registry.LOCALE_TO_META_LANGUAGE.items():
        assert template_registry.META_LANGUAGE_TO_LOCALE[meta_language] == locale


# --------------------------------------------------------------------------- #
# map_template's own pre-existing locale/language mismatch (found as a
# direct byproduct of building Phase 5's activation logic). Never
# previously tested at all - these are the first tests for map_template.
# --------------------------------------------------------------------------- #


@pytest.mark.asyncio
async def test_map_template_english_locale_resolves_the_real_approved_status(
    db_session, test_clinic
):
    """The actual bug: 'en' (our internal code) vs 'en_US' (what Meta/
    WhatsappKapsoTemplate.language actually stores) never matched before
    this fix, so mapping an English template always wrote status=
    'pending' regardless of its real, possibly-approved status."""
    db_session.add(_self_managed_row(test_clinic.id))
    db_session.add(
        WhatsappKapsoTemplate(
            clinic_id=test_clinic.id,
            name="welcome",
            language="en_US",
            status="approved",
            category="UTILITY",
            synced_at=datetime.now(UTC),
        )
    )
    await db_session.commit()

    await KapsoService.map_template(
        db_session,
        test_clinic.id,
        notification_type="welcome",
        locale="en",
        template_name="welcome",
    )

    tmpl = await NotificationService.get_template(
        db_session, test_clinic.id, "welcome", "en", channel="whatsapp"
    )
    assert tmpl.provider_template_status == "approved"


@pytest.mark.asyncio
async def test_map_template_spanish_locale_still_works_unchanged(db_session, test_clinic):
    """Regression guard: Spanish's code happens to be identical in both
    systems ('es' == 'es') - confirms the fix's fallback-to-unchanged
    path doesn't disturb what already worked."""
    db_session.add(_self_managed_row(test_clinic.id))
    db_session.add(
        WhatsappKapsoTemplate(
            clinic_id=test_clinic.id,
            name="welcome",
            language="es",
            status="approved",
            category="UTILITY",
            synced_at=datetime.now(UTC),
        )
    )
    await db_session.commit()

    await KapsoService.map_template(
        db_session,
        test_clinic.id,
        notification_type="welcome",
        locale="es",
        template_name="welcome",
    )

    tmpl = await NotificationService.get_template(
        db_session, test_clinic.id, "welcome", "es", channel="whatsapp"
    )
    assert tmpl.provider_template_status == "approved"


@pytest.mark.asyncio
async def test_map_template_endpoint_english_resolves_approved_status(
    client, auth_headers, test_clinic, db_session
):
    """Same fix, through the real HTTP endpoint admins actually use."""
    db_session.add(_self_managed_row(test_clinic.id))
    db_session.add(
        WhatsappKapsoTemplate(
            clinic_id=test_clinic.id,
            name="welcome",
            language="en_US",
            status="approved",
            category="UTILITY",
            synced_at=datetime.now(UTC),
        )
    )
    await db_session.commit()

    resp = await client.post(
        "/api/v1/whatsapp_kapso/templates/map",
        json={"notification_type": "welcome", "locale": "en", "template_name": "welcome"},
        headers=auth_headers,
    )
    assert resp.status_code == 204

    tmpl = await NotificationService.get_template(
        db_session, test_clinic.id, "welcome", "en", channel="whatsapp"
    )
    assert tmpl.provider_template_status == "approved"
