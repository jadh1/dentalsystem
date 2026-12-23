"""Shared Dentisflow-owned WhatsApp sender (GitHub #389, approved 2026-12-23).

Covers the full mechanism end to end, with Kapso's own HTTP API always
mocked: platform-number registration + the activation/emergency-disable
kill switch, clinic contractual authorization + active toggle + migration
to a dedicated number, the adapter's three-gate send decision (dedicated
number always wins; shared-sender send requires the global flag, the
platform number's own enabled flag, and an authorized+active
participation all at once; patient opt-in is a hard, independent gate;
template-kind sends are refused, never silently stripped of disclosure),
mandatory disclosure on session-kind sends, webhook resolution/signature/
staging for the shared number, context_id-based reply attribution vs.
quarantine (never a guess), the daily message-limit guard, and tenant
isolation across two independent clinics sharing one platform number.

Nothing here purchases Kapso capacity, submits a template, or sends a
real message — every provider call is mocked.
"""

from __future__ import annotations

import hashlib
import hmac
import json
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.core.auth.models import (
    Clinic,
    Organization,
    PlatformMembership,
    Role,
    User,
)
from app.core.auth.service import create_access_token, hash_password
from app.modules.notifications.channels import Channel, OutboundMessage, SendStatus
from app.modules.notifications.models import CommunicationMessage
from app.modules.notifications.service import NotificationService
from app.modules.patients.models import Patient
from app.modules.whatsapp_kapso import client as kapso_client
from app.modules.whatsapp_kapso import shared_sender, template_registry
from app.modules.whatsapp_kapso.adapter import KapsoAdapter
from app.modules.whatsapp_kapso.models import (
    WhatsappKapsoPlatformNumber,
    WhatsappSharedSenderInboundEvent,
    WhatsappSharedSenderParticipation,
)

WEBHOOK = "/api/v1/whatsapp_kapso/webhook"


# --------------------------------------------------------------------------- #
# Fixtures / helpers
# --------------------------------------------------------------------------- #


@pytest.fixture(autouse=True)
def _shared_sender_enabled(monkeypatch):
    """Every test in this file exercises the mechanism itself — flip the
    global authorization gate on for the duration of the test. A
    dedicated test below (`test_global_flag_off_blocks_even_a_fully_
    configured_clinic`) explicitly turns it back off to prove the gate
    actually does something."""
    monkeypatch.setattr(settings, "WHATSAPP_KAPSO_SHARED_SENDER_ENABLED", True)
    monkeypatch.setattr(settings, "KAPSO_API_KEY", "central-api-key")


async def _org(db: AsyncSession, name: str = "Shared Sender Test Org") -> Organization:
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


async def _patient(db: AsyncSession, clinic_id, phone: str = "+34600111222") -> Patient:
    patient = Patient(
        id=uuid4(),
        clinic_id=clinic_id,
        first_name="Ana",
        last_name="Test",
        phone=phone,
    )
    db.add(patient)
    await db.flush()
    return patient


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


async def _platform_number(
    db: AsyncSession, *, enabled: bool = True, purpose: str = "production_shared"
) -> WhatsappKapsoPlatformNumber:
    actor = await _user(db, f"number-admin-{uuid4().hex[:8]}@example.com")
    await db.commit()
    row = await shared_sender.KapsoPlatformNumberAdmin.register_number(
        db,
        phone_number_id=f"PNID-{uuid4().hex[:8]}",
        business_account_id="BAID",
        display_phone_number="+1 555 0100",
        webhook_secret="platform-webhook-secret",
        purpose=purpose,
        actor_user_id=actor.id,
    )
    if enabled:
        row = await shared_sender.KapsoPlatformNumberAdmin.set_enabled(
            db, row.id, enabled=True, actor_user_id=actor.id
        )
    return row


async def _authorize_and_activate(
    db: AsyncSession, clinic_id, platform_number_id, *, disclosure_name: str | None = None
) -> WhatsappSharedSenderParticipation:
    actor = await _user(db, f"authorizer-{uuid4().hex[:8]}@example.com")
    await db.commit()
    await shared_sender.SharedSenderParticipationAdmin.authorize(
        db,
        clinic_id,
        platform_number_id,
        actor_user_id=actor.id,
        disclosure_name=disclosure_name,
    )
    return await shared_sender.SharedSenderParticipationAdmin.set_active(
        db, clinic_id, is_active=True
    )


async def _opt_in_patient(db: AsyncSession, clinic_id, patient_id) -> None:
    await NotificationService.update_patient_preferences(
        db, clinic_id, patient_id, {"whatsapp_shared_sender_opt_in": True}
    )


def _msg(clinic_id, patient_id, *, kind="session", body="Hello", **kw) -> OutboundMessage:
    base = dict(
        channel=Channel.WHATSAPP,
        to_address="+34600111222",
        clinic_id=clinic_id,
        patient_id=patient_id,
        template_key="appointment_reminder",
        locale="en",
        context={},
        message_kind=kind,
        body_text=body,
    )
    base.update(kw)
    return OutboundMessage(**base)


# --------------------------------------------------------------------------- #
# Platform-number admin: register + enable/disable (kill switch).
# --------------------------------------------------------------------------- #


@pytest.mark.asyncio
async def test_register_number_defaults_to_disabled(db_session):
    actor = await _user(db_session, "register-test@example.com")
    await db_session.commit()
    row = await shared_sender.KapsoPlatformNumberAdmin.register_number(
        db_session,
        phone_number_id="PNID-1",
        business_account_id="BAID",
        display_phone_number="+1 555 0100",
        webhook_secret="s3cr3t",
        purpose="production_shared",
        actor_user_id=actor.id,
    )
    assert row.is_enabled is False
    assert row.purpose == "production_shared"


@pytest.mark.asyncio
async def test_cannot_register_two_numbers_with_the_same_purpose(db_session):
    actor = await _user(db_session, "duplicate-test@example.com")
    await db_session.commit()
    await shared_sender.KapsoPlatformNumberAdmin.register_number(
        db_session,
        phone_number_id="PNID-1",
        business_account_id=None,
        display_phone_number=None,
        webhook_secret="s3cr3t",
        purpose="production_shared",
        actor_user_id=actor.id,
    )
    with pytest.raises(ValueError, match="already exists"):
        await shared_sender.KapsoPlatformNumberAdmin.register_number(
            db_session,
            phone_number_id="PNID-2",
            business_account_id=None,
            display_phone_number=None,
            webhook_secret="s3cr3t",
            purpose="production_shared",
            actor_user_id=actor.id,
        )


@pytest.mark.asyncio
async def test_qa_and_production_shared_numbers_are_independent(db_session):
    """The pre-existing QA number must never collide with a future real
    shared number — different `purpose` values are independent rows."""
    qa = await _platform_number(db_session, purpose="qa")
    shared = await _platform_number(db_session, purpose="production_shared")
    assert qa.id != shared.id
    assert qa.phone_number_id != shared.phone_number_id


@pytest.mark.asyncio
async def test_emergency_disable_takes_effect_immediately(db_session):
    row = await _platform_number(db_session, enabled=True)
    assert row.is_enabled is True
    actor = await _user(db_session, "disable-test@example.com")
    await db_session.commit()

    disabled = await shared_sender.KapsoPlatformNumberAdmin.set_enabled(
        db_session, row.id, enabled=False, actor_user_id=actor.id, reason="incident #1"
    )
    assert disabled.is_enabled is False
    assert disabled.disabled_reason == "incident #1"
    assert disabled.disabled_at is not None


# --------------------------------------------------------------------------- #
# Clinic participation: authorize, activate, migrate.
# --------------------------------------------------------------------------- #


@pytest.mark.asyncio
async def test_participation_cannot_activate_without_contractual_authorization(db_session):
    org = await _org(db_session)
    clinic = await _clinic(db_session, org.id, "Clinic A", "TAX-A")
    platform_number = await _platform_number(db_session)

    # No authorize() call at all — set_active must refuse.
    row = WhatsappSharedSenderParticipation(
        clinic_id=clinic.id, platform_number_id=platform_number.id
    )
    db_session.add(row)
    await db_session.commit()

    with pytest.raises(ValueError, match="not contractually authorized"):
        await shared_sender.SharedSenderParticipationAdmin.set_active(
            db_session, clinic.id, is_active=True
        )


@pytest.mark.asyncio
async def test_authorize_is_idempotent_and_updates_disclosure_name(db_session):
    org = await _org(db_session)
    clinic = await _clinic(db_session, org.id, "Clinic A", "TAX-A")
    platform_number = await _platform_number(db_session)
    actor = await _user(db_session, "authorize-idempotent@example.com")
    await db_session.commit()

    first = await shared_sender.SharedSenderParticipationAdmin.authorize(
        db_session,
        clinic.id,
        platform_number.id,
        actor_user_id=actor.id,
        disclosure_name="Clinic A",
    )
    second = await shared_sender.SharedSenderParticipationAdmin.authorize(
        db_session,
        clinic.id,
        platform_number.id,
        actor_user_id=actor.id,
        disclosure_name="Clinic A (corrected)",
    )
    assert first.id == second.id
    assert second.disclosure_name == "Clinic A (corrected)"


@pytest.mark.asyncio
async def test_migrate_to_dedicated_deactivates_but_preserves_history(db_session):
    org = await _org(db_session)
    clinic = await _clinic(db_session, org.id, "Clinic A", "TAX-A")
    platform_number = await _platform_number(db_session)
    await _authorize_and_activate(db_session, clinic.id, platform_number.id)

    migrated = await shared_sender.SharedSenderParticipationAdmin.migrate_to_dedicated(
        db_session, clinic.id
    )
    assert migrated.is_active is False
    assert migrated.migrated_to_dedicated_at is not None
    # Preserved, not deleted — contractual authorization history stays.
    assert migrated.contractually_authorized is True


@pytest.mark.asyncio
async def test_migrating_one_clinic_never_affects_another(db_session):
    org = await _org(db_session)
    clinic_a = await _clinic(db_session, org.id, "Clinic A", "TAX-A")
    clinic_b = await _clinic(db_session, org.id, "Clinic B", "TAX-B")
    platform_number = await _platform_number(db_session)
    await _authorize_and_activate(db_session, clinic_a.id, platform_number.id)
    await _authorize_and_activate(db_session, clinic_b.id, platform_number.id)

    await shared_sender.SharedSenderParticipationAdmin.migrate_to_dedicated(db_session, clinic_a.id)

    b = await shared_sender.SharedSenderParticipationAdmin.get_participation(
        db_session, clinic_b.id
    )
    assert b.is_active is True
    assert b.migrated_to_dedicated_at is None


# --------------------------------------------------------------------------- #
# Adapter: the three-gate decision, dedicated-always-wins, patient opt-in,
# disclosure, template refusal, daily limit.
# --------------------------------------------------------------------------- #


@pytest.mark.asyncio
async def test_dedicated_number_always_wins_over_shared_participation(db_session, monkeypatch):
    from app.core.email.encryption import encrypt_password
    from app.modules.whatsapp_kapso.models import WhatsappKapsoSettings

    org = await _org(db_session)
    clinic = await _clinic(db_session, org.id, "Clinic A", "TAX-A")
    patient = await _patient(db_session, clinic.id)
    await _opt_in_patient(db_session, clinic.id, patient.id)

    platform_number = await _platform_number(db_session)
    await _authorize_and_activate(db_session, clinic.id, platform_number.id)

    dedicated = WhatsappKapsoSettings(
        clinic_id=clinic.id,
        api_key_encrypted=encrypt_password("clinic-api-key"),
        phone_number_id="DEDICATED-PNID",
        webhook_secret_encrypted=encrypt_password("secret"),
        is_active=True,
    )
    db_session.add(dedicated)
    await db_session.commit()

    captured = {}

    async def fake_send(api_key, pnid, payload):
        captured["pnid"] = pnid
        return {"messages": [{"id": "wamid.dedicated"}]}

    monkeypatch.setattr(kapso_client, "send_message", fake_send)
    res = await KapsoAdapter().send(
        db_session, _msg(clinic.id, patient.id, kind="session", body="hi")
    )
    assert res.status == SendStatus.SENT
    assert captured["pnid"] == "DEDICATED-PNID"


@pytest.mark.asyncio
async def test_shared_send_requires_patient_opt_in(db_session):
    org = await _org(db_session)
    clinic = await _clinic(db_session, org.id, "Clinic A", "TAX-A")
    patient = await _patient(db_session, clinic.id)
    # Deliberately NOT opted in.
    platform_number = await _platform_number(db_session)
    await _authorize_and_activate(db_session, clinic.id, platform_number.id)

    res = await KapsoAdapter().send(db_session, _msg(clinic.id, patient.id))
    assert res.status == SendStatus.FAILED
    assert "opted" in res.error_message


@pytest.mark.asyncio
async def test_shared_send_never_applies_to_a_staff_recipient(db_session):
    org = await _org(db_session)
    clinic = await _clinic(db_session, org.id, "Clinic A", "TAX-A")
    platform_number = await _platform_number(db_session)
    await _authorize_and_activate(db_session, clinic.id, platform_number.id)

    msg = _msg(clinic.id, None, kind="session")
    msg.user_id = uuid4()
    res = await KapsoAdapter().send(db_session, msg)
    assert res.status == SendStatus.FAILED
    assert "non-patient" in res.error_message


@pytest.mark.asyncio
async def test_global_flag_off_blocks_even_a_fully_configured_clinic(db_session, monkeypatch):
    monkeypatch.setattr(settings, "WHATSAPP_KAPSO_SHARED_SENDER_ENABLED", False)
    org = await _org(db_session)
    clinic = await _clinic(db_session, org.id, "Clinic A", "TAX-A")
    patient = await _patient(db_session, clinic.id)
    await _opt_in_patient(db_session, clinic.id, patient.id)
    platform_number = await _platform_number(db_session)
    await _authorize_and_activate(db_session, clinic.id, platform_number.id)

    assert await KapsoAdapter().supports(db_session, clinic.id) is False
    res = await KapsoAdapter().send(db_session, _msg(clinic.id, patient.id))
    assert res.status == SendStatus.FAILED


@pytest.mark.asyncio
async def test_disabled_platform_number_blocks_sending_even_if_clinic_is_authorized(db_session):
    org = await _org(db_session)
    clinic = await _clinic(db_session, org.id, "Clinic A", "TAX-A")
    patient = await _patient(db_session, clinic.id)
    await _opt_in_patient(db_session, clinic.id, patient.id)
    platform_number = await _platform_number(db_session, enabled=False)
    await _authorize_and_activate(db_session, clinic.id, platform_number.id)

    res = await KapsoAdapter().send(db_session, _msg(clinic.id, patient.id))
    assert res.status == SendStatus.FAILED


@pytest.mark.asyncio
async def test_unauthorized_clinic_cannot_send_even_with_an_enabled_number(db_session):
    org = await _org(db_session)
    clinic = await _clinic(db_session, org.id, "Clinic A", "TAX-A")
    patient = await _patient(db_session, clinic.id)
    await _opt_in_patient(db_session, clinic.id, patient.id)
    await _platform_number(db_session, enabled=True)
    # No authorize()/activate() call for this clinic at all.

    res = await KapsoAdapter().send(db_session, _msg(clinic.id, patient.id))
    assert res.status == SendStatus.FAILED
    assert "not configured" in res.error_message


@pytest.mark.asyncio
async def test_session_send_includes_mandatory_disclosure(db_session, monkeypatch):
    org = await _org(db_session)
    clinic = await _clinic(db_session, org.id, "Acme Dental", "TAX-A")
    patient = await _patient(db_session, clinic.id)
    await _opt_in_patient(db_session, clinic.id, patient.id)
    platform_number = await _platform_number(db_session)
    await _authorize_and_activate(
        db_session, clinic.id, platform_number.id, disclosure_name="Acme Dental"
    )

    captured = {}

    async def fake_send(api_key, pnid, payload):
        captured["payload"] = payload
        captured["pnid"] = pnid
        return {"messages": [{"id": "wamid.shared"}]}

    monkeypatch.setattr(kapso_client, "send_message", fake_send)
    res = await KapsoAdapter().send(
        db_session,
        _msg(clinic.id, patient.id, kind="session", body="Your appointment is tomorrow."),
    )
    assert res.status == SendStatus.SENT
    assert captured["pnid"] == platform_number.phone_number_id
    body = captured["payload"]["text"]["body"]
    assert "Dentisflow" in body
    assert "Acme Dental" in body
    assert "Your appointment is tomorrow." in body


@pytest.mark.asyncio
async def test_template_kind_send_is_refused_with_the_accurate_reason_when_nothing_is_approved_yet(
    db_session,
):
    """Corrected 2026-12-23 (GitHub #389 reconciliation): the refusal
    itself is still correct when no template has been provisioned+
    approved against the platform number's own WABA yet — but the REASON
    is now accurate (no approved template on this WABA), not the earlier,
    imprecise "disclosure can't be added" framing (disclosure was never
    actually blocked — see test_template_kind_send_succeeds_once_a_
    template_is_approved below for the positive case)."""
    org = await _org(db_session)
    clinic = await _clinic(db_session, org.id, "Clinic A", "TAX-A")
    patient = await _patient(db_session, clinic.id)
    await _opt_in_patient(db_session, clinic.id, patient.id)
    platform_number = await _platform_number(db_session)
    await _authorize_and_activate(db_session, clinic.id, platform_number.id)

    res = await KapsoAdapter().send(db_session, _msg(clinic.id, patient.id, kind="template"))
    assert res.status == SendStatus.FAILED
    assert "no approved shared-sender template" in res.error_message
    assert "disclosure" not in res.error_message.lower()


@pytest.mark.asyncio
async def test_template_kind_send_succeeds_once_a_template_is_approved_on_the_platform_waba(
    db_session, monkeypatch
):
    """The positive case proving the GitHub #389 reconciliation finding:
    once a template is approved against the platform number's own WABA,
    a template-kind shared-sender send succeeds, and the mandatory
    disclosure is carried via the EXISTING registry's own clinic_name
    parameter value — no new template body, no new submission content."""
    org = await _org(db_session)
    clinic = await _clinic(db_session, org.id, "Acme Dental", "TAX-A")
    patient = await _patient(db_session, clinic.id)
    await _opt_in_patient(db_session, clinic.id, patient.id)
    platform_number = await _platform_number(db_session)
    await _authorize_and_activate(
        db_session, clinic.id, platform_number.id, disclosure_name="Acme Dental"
    )

    await shared_sender.SharedSenderTemplateAdmin._upsert_cache(
        db_session,
        platform_number.id,
        name="appointment_reminder",
        language="en_US",
        status="approved",
        category="UTILITY",
        provider_template_id="meta-template-123",
        rejection_reason=None,
        registry_notification_type="appointment_reminder",
        registry_version=1,
    )

    captured = {}

    async def fake_send(api_key, pnid, payload):
        captured["payload"] = payload
        captured["pnid"] = pnid
        return {"messages": [{"id": "wamid.shared-template"}]}

    monkeypatch.setattr(kapso_client, "send_message", fake_send)
    res = await KapsoAdapter().send(
        db_session,
        _msg(
            clinic.id,
            patient.id,
            kind="template",
            context={
                "patient_name": "Ana",
                "clinic_name": "Acme Dental",
                "appointment_date": "2026-12-24",
            },
        ),
    )
    assert res.status == SendStatus.SENT
    assert captured["pnid"] == platform_number.phone_number_id
    assert captured["payload"]["type"] == "template"
    assert captured["payload"]["template"]["name"] == "appointment_reminder"
    components = captured["payload"]["template"]["components"]
    body_component = next(c for c in components if c["type"] == "body")
    clinic_name_param = next(
        p for p in body_component["parameters"] if p.get("parameter_name") == "clinic_name"
    )
    assert clinic_name_param["text"] == "Dentisflow, on behalf of Acme Dental"


@pytest.mark.asyncio
async def test_daily_message_limit_blocks_further_sends(db_session, monkeypatch):
    org = await _org(db_session)
    clinic = await _clinic(db_session, org.id, "Clinic A", "TAX-A")
    patient = await _patient(db_session, clinic.id)
    await _opt_in_patient(db_session, clinic.id, patient.id)
    platform_number = await _platform_number(db_session)
    platform_number.daily_message_limit = 1
    await db_session.commit()
    await _authorize_and_activate(db_session, clinic.id, platform_number.id)

    async def fake_send(api_key, pnid, payload):
        return {"messages": [{"id": "wamid.1"}]}

    monkeypatch.setattr(kapso_client, "send_message", fake_send)
    first = await KapsoAdapter().send(db_session, _msg(clinic.id, patient.id))
    assert first.status == SendStatus.SENT

    second = await KapsoAdapter().send(db_session, _msg(clinic.id, patient.id))
    assert second.status == SendStatus.FAILED
    assert "limit" in second.error_message


@pytest.mark.asyncio
async def test_daily_message_count_resets_on_a_new_day(db_session):
    platform_number = await _platform_number(db_session)
    platform_number.daily_message_limit = 1
    platform_number.daily_message_count = 1
    platform_number.daily_count_date = datetime.now(UTC).date() - timedelta(days=1)
    await db_session.commit()

    allowed = await shared_sender.SharedSenderLimitGuard.check_and_reserve(
        db_session, platform_number
    )
    assert allowed is True
    assert platform_number.daily_message_count == 1
    assert platform_number.daily_count_date == datetime.now(UTC).date()


# --------------------------------------------------------------------------- #
# Platform-number template provisioning/sync (GitHub #389 reconciliation).
# --------------------------------------------------------------------------- #


@pytest.mark.asyncio
async def test_provision_creates_every_type_and_locale_against_the_platform_waba(
    db_session, monkeypatch
):
    platform_number = await _platform_number(db_session)

    created_calls = []

    async def fake_list_templates(api_key, business_account_id):
        return []

    async def fake_create(api_key, business_account_id, **kw):
        created_calls.append((kw["name"], kw["language"]))
        return {"id": f"tpl_{len(created_calls)}", "status": "PENDING", "category": kw["category"]}

    monkeypatch.setattr(kapso_client, "list_templates", fake_list_templates)
    monkeypatch.setattr(kapso_client, "create_message_template", fake_create)

    results = await shared_sender.SharedSenderTemplateAdmin.provision_templates(
        db_session, platform_number.id
    )
    expected_count = len(template_registry.TEMPLATE_REGISTRY) * len(
        template_registry.SUPPORTED_LOCALES
    )
    assert len(results) == expected_count
    assert all(outcome == "created" for outcome in results.values())
    assert len(created_calls) == expected_count


@pytest.mark.asyncio
async def test_resolve_or_create_on_waba_adopts_an_existing_matching_template(
    db_session, monkeypatch
):
    """Exercises the refactored shared core directly (GitHub #389
    reconciliation) — the same function both the clinic-scoped and
    platform-number-scoped provisioning paths now call, for exactly one
    (spec, locale) pair, mirroring how test_template_provisioning.py's own
    equivalent clinic test calls ``KapsoService._provision_one`` directly
    rather than the full multi-pair sweep."""
    spec = template_registry.get_spec("welcome")
    meta_language = template_registry.LOCALE_TO_META_LANGUAGE["en"]

    async def fake_list_templates(api_key, business_account_id):
        return [
            {
                "id": "tpl_existing",
                "name": "welcome",
                "language": meta_language,
                "status": "APPROVED",
                "category": "UTILITY",
                "components": [{"type": "BODY", "text": spec.bodies["en"]}],
            }
        ]

    create_called = False

    async def fake_create(*a, **kw):
        nonlocal create_called
        create_called = True
        raise AssertionError("should not create — an adoptable match already exists")

    monkeypatch.setattr(kapso_client, "list_templates", fake_list_templates)
    monkeypatch.setattr(kapso_client, "create_message_template", fake_create)

    from app.modules.whatsapp_kapso.service import KapsoService

    outcome, raw = await KapsoService._resolve_or_create_on_waba(
        "api-key", "SHARED-BAID", spec, "en", meta_language, spec.bodies["en"]
    )
    assert outcome == "adopted"
    assert raw["id"] == "tpl_existing"
    assert create_called is False


@pytest.mark.asyncio
async def test_resolve_or_create_on_waba_detects_conflict_and_never_overwrites(
    db_session, monkeypatch
):
    spec = template_registry.get_spec("welcome")
    meta_language = template_registry.LOCALE_TO_META_LANGUAGE["en"]

    async def fake_list_templates(api_key, business_account_id):
        return [
            {
                "id": "tpl_conflict",
                "name": "welcome",
                "language": meta_language,
                "status": "APPROVED",
                "category": "UTILITY",
                "components": [{"type": "BODY", "text": "Completely different hand-written body"}],
            }
        ]

    async def fake_create(*a, **kw):
        raise AssertionError(
            "should not create — a conflicting template already occupies this slot"
        )

    monkeypatch.setattr(kapso_client, "list_templates", fake_list_templates)
    monkeypatch.setattr(kapso_client, "create_message_template", fake_create)

    from app.modules.whatsapp_kapso.service import KapsoService

    outcome, raw = await KapsoService._resolve_or_create_on_waba(
        "api-key", "SHARED-BAID", spec, "en", meta_language, spec.bodies["en"]
    )
    assert outcome == "conflict"
    assert raw is None


@pytest.mark.asyncio
async def test_provision_adopts_an_already_cached_registry_version_with_zero_api_calls(
    db_session, monkeypatch
):
    """The full-sweep fast path: once every (type, locale) pair is already
    cached at the current registry version, provisioning again makes zero
    API calls at all — proven by making both fakes raise unconditionally."""
    platform_number = await _platform_number(db_session)

    async def fail_list_templates(*a, **kw):
        raise AssertionError("must not call Kapso at all — everything is already cached")

    async def fail_create(*a, **kw):
        raise AssertionError("must not call Kapso at all — everything is already cached")

    monkeypatch.setattr(kapso_client, "list_templates", fail_list_templates)
    monkeypatch.setattr(kapso_client, "create_message_template", fail_create)

    for spec in template_registry.TEMPLATE_REGISTRY:
        for locale in template_registry.SUPPORTED_LOCALES:
            meta_language = template_registry.LOCALE_TO_META_LANGUAGE[locale]
            await shared_sender.SharedSenderTemplateAdmin._upsert_cache(
                db_session,
                platform_number.id,
                name=spec.notification_type,
                language=meta_language,
                status="approved",
                category=spec.category,
                provider_template_id="tpl_x",
                rejection_reason=None,
                registry_notification_type=spec.notification_type,
                registry_version=spec.version,
            )

    results = await shared_sender.SharedSenderTemplateAdmin.provision_templates(
        db_session, platform_number.id
    )
    assert all(outcome == "adopted" for outcome in results.values())


@pytest.mark.asyncio
async def test_sync_templates_updates_cached_status_from_meta(db_session, monkeypatch):
    platform_number = await _platform_number(db_session)
    await shared_sender.SharedSenderTemplateAdmin._upsert_cache(
        db_session,
        platform_number.id,
        name="welcome",
        language="en_US",
        status="pending",
        category="UTILITY",
        provider_template_id="tpl_1",
        rejection_reason=None,
        registry_notification_type="welcome",
        registry_version=1,
    )

    async def fake_list_templates(api_key, business_account_id):
        return [
            {"name": "welcome", "language": "en_US", "status": "APPROVED", "category": "UTILITY"}
        ]

    monkeypatch.setattr(kapso_client, "list_templates", fake_list_templates)
    rows = await shared_sender.SharedSenderTemplateAdmin.sync_templates(
        db_session, platform_number.id
    )

    assert len(rows) == 1
    assert rows[0].status == "approved"


@pytest.mark.asyncio
async def test_get_active_template_only_matches_approved_status(db_session):
    platform_number = await _platform_number(db_session)
    await shared_sender.SharedSenderTemplateAdmin._upsert_cache(
        db_session,
        platform_number.id,
        name="welcome",
        language="en_US",
        status="pending",
        category="UTILITY",
        provider_template_id="tpl_1",
        rejection_reason=None,
        registry_notification_type="welcome",
        registry_version=1,
    )

    found = await shared_sender.SharedSenderTemplateAdmin.get_active_template(
        db_session, platform_number.id, "welcome", "en"
    )
    assert found is None  # still pending, not approved — never usable yet


# --------------------------------------------------------------------------- #
# Webhook: shared-number resolution, signature verification, staging.
# --------------------------------------------------------------------------- #


def _signed(secret: str, raw: bytes) -> str:
    return hmac.new(secret.encode(), raw, hashlib.sha256).hexdigest()


@pytest.mark.asyncio
async def test_webhook_falls_through_to_shared_number_when_no_dedicated_settings_match(
    db_session, client
):
    platform_number = await _platform_number(db_session)
    body = {
        "phone_number_id": platform_number.phone_number_id,
        "message": {"id": "wamid.in1", "from": "+34600111222", "text": {"body": "hi"}},
    }
    raw = json.dumps(body).encode()
    sig = _signed("platform-webhook-secret", raw)

    resp = await client.post(
        WEBHOOK,
        content=raw,
        headers={"X-Webhook-Signature": sig, "Content-Type": "application/json"},
    )
    assert resp.status_code == 200

    staged = (
        await db_session.execute(
            select(WhatsappSharedSenderInboundEvent).where(
                WhatsappSharedSenderInboundEvent.platform_number_id == platform_number.id
            )
        )
    ).scalar_one_or_none()
    assert staged is not None
    assert staged.from_address == "+34600111222"
    assert staged.status == "pending"


@pytest.mark.asyncio
async def test_webhook_rejects_invalid_signature_for_shared_number(db_session, client):
    platform_number = await _platform_number(db_session)
    body = {"phone_number_id": platform_number.phone_number_id, "message": {"id": "x"}}
    raw = json.dumps(body).encode()

    resp = await client.post(
        WEBHOOK,
        content=raw,
        headers={"X-Webhook-Signature": "deadbeef", "Content-Type": "application/json"},
    )
    assert resp.status_code == 401


@pytest.mark.asyncio
async def test_webhook_for_an_unknown_number_is_accepted_and_ignored(client):
    body = {"phone_number_id": "totally-unknown-pnid", "message": {"id": "x"}}
    resp = await client.post(WEBHOOK, content=json.dumps(body).encode())
    assert resp.status_code == 200


# --------------------------------------------------------------------------- #
# Attribution + quarantine.
# --------------------------------------------------------------------------- #


@pytest.mark.asyncio
async def test_reply_with_matching_context_id_is_attributed_not_guessed(db_session):
    org = await _org(db_session)
    clinic = await _clinic(db_session, org.id, "Clinic A", "TAX-A")
    patient = await _patient(db_session, clinic.id)
    platform_number = await _platform_number(db_session)

    outbound = CommunicationMessage(
        id=uuid4(),
        clinic_id=clinic.id,
        patient_id=patient.id,
        channel="whatsapp",
        direction="outbound",
        status="sent",
        provider_message_id="wamid.outbound1",
        to_address="+34600111222",
        template_key="appointment_reminder",
    )
    db_session.add(outbound)
    await db_session.commit()

    event = WhatsappSharedSenderInboundEvent(
        platform_number_id=platform_number.id,
        raw_body=json.dumps(
            {
                "message": {
                    "id": "wamid.reply1",
                    "from": "+34600111222",
                    "text": {"body": "Yes, confirmed"},
                    "context": {"id": "wamid.outbound1"},
                }
            }
        ).encode(),
        headers={},
        from_address="+34600111222",
        context_id="wamid.outbound1",
        received_at=datetime.now(UTC),
    )
    db_session.add(event)
    await db_session.commit()

    processed = await shared_sender.process_staged_events(db_session)
    assert processed == 1

    await db_session.refresh(event)
    assert event.status == "done"
    assert event.resolved_clinic_id == clinic.id
    assert event.resolved_patient_id == patient.id
    assert event.resolution_method == "context_id"

    reply = (
        await db_session.execute(
            select(CommunicationMessage).where(
                CommunicationMessage.provider_message_id == "wamid.reply1"
            )
        )
    ).scalar_one_or_none()
    assert reply is not None
    assert reply.clinic_id == clinic.id
    assert reply.direction == "inbound"


@pytest.mark.asyncio
async def test_reply_with_no_context_id_is_quarantined_never_guessed(db_session):
    platform_number = await _platform_number(db_session)
    event = WhatsappSharedSenderInboundEvent(
        platform_number_id=platform_number.id,
        raw_body=json.dumps(
            {"message": {"id": "wamid.reply2", "from": "+34600111222", "text": {"body": "hey"}}}
        ).encode(),
        headers={},
        from_address="+34600111222",
        context_id=None,
        received_at=datetime.now(UTC),
    )
    db_session.add(event)
    await db_session.commit()

    await shared_sender.process_staged_events(db_session)

    await db_session.refresh(event)
    assert event.status == "quarantined"
    assert event.resolved_clinic_id is None
    assert "context_id" in event.quarantine_reason


@pytest.mark.asyncio
async def test_reply_with_unmatched_context_id_is_quarantined_never_guessed(db_session):
    platform_number = await _platform_number(db_session)
    event = WhatsappSharedSenderInboundEvent(
        platform_number_id=platform_number.id,
        raw_body=json.dumps(
            {
                "message": {
                    "id": "wamid.reply3",
                    "from": "+34600111222",
                    "text": {"body": "hey"},
                    "context": {"id": "wamid.nonexistent"},
                }
            }
        ).encode(),
        headers={},
        from_address="+34600111222",
        context_id="wamid.nonexistent",
        received_at=datetime.now(UTC),
    )
    db_session.add(event)
    await db_session.commit()

    await shared_sender.process_staged_events(db_session)

    await db_session.refresh(event)
    assert event.status == "quarantined"
    assert event.resolved_clinic_id is None


@pytest.mark.asyncio
async def test_attribution_never_crosses_clinics_sharing_one_platform_number(db_session):
    """The core tenant-isolation proof: two clinics' outbound messages on
    the SAME shared number must never be cross-attributed — context_id
    is globally unique (Meta's wamid), so this is deterministic, not
    probabilistic."""
    org = await _org(db_session)
    clinic_a = await _clinic(db_session, org.id, "Clinic A", "TAX-A")
    clinic_b = await _clinic(db_session, org.id, "Clinic B", "TAX-B")
    patient_a = await _patient(db_session, clinic_a.id, phone="+34600111222")
    patient_b = await _patient(db_session, clinic_b.id, phone="+34600111222")
    platform_number = await _platform_number(db_session)

    db_session.add(
        CommunicationMessage(
            id=uuid4(),
            clinic_id=clinic_a.id,
            patient_id=patient_a.id,
            channel="whatsapp",
            direction="outbound",
            status="sent",
            provider_message_id="wamid.a1",
            to_address="+34600111222",
            template_key="appointment_reminder",
        )
    )
    db_session.add(
        CommunicationMessage(
            id=uuid4(),
            clinic_id=clinic_b.id,
            patient_id=patient_b.id,
            channel="whatsapp",
            direction="outbound",
            status="sent",
            provider_message_id="wamid.b1",
            to_address="+34600111222",
            template_key="appointment_reminder",
        )
    )
    await db_session.commit()

    event = WhatsappSharedSenderInboundEvent(
        platform_number_id=platform_number.id,
        raw_body=json.dumps(
            {
                "message": {
                    "id": "wamid.replyA",
                    "from": "+34600111222",
                    "text": {"body": "yes"},
                    "context": {"id": "wamid.a1"},
                }
            }
        ).encode(),
        headers={},
        from_address="+34600111222",
        context_id="wamid.a1",
        received_at=datetime.now(UTC),
    )
    db_session.add(event)
    await db_session.commit()

    await shared_sender.process_staged_events(db_session)
    await db_session.refresh(event)
    assert event.resolved_clinic_id == clinic_a.id
    assert event.resolved_clinic_id != clinic_b.id


# --------------------------------------------------------------------------- #
# Secure action links.
# --------------------------------------------------------------------------- #


def test_action_link_round_trips(monkeypatch):
    monkeypatch.setattr(
        settings,
        "WHATSAPP_KAPSO_SHARED_ACTION_SECRET_KEY",
        "test-secret-key-at-least-32-bytes-long!!",
    )
    clinic_id = uuid4()
    patient_id = uuid4()
    resource_id = uuid4()
    token = shared_sender.generate_action_link_token(
        clinic_id=clinic_id,
        patient_id=patient_id,
        action="confirm_appointment",
        resource_id=resource_id,
    )
    payload = shared_sender.decode_action_link_token(token)
    assert payload is not None
    assert payload["clinic_id"] == str(clinic_id)
    assert payload["patient_id"] == str(patient_id)
    assert payload["action"] == "confirm_appointment"
    assert payload["resource_id"] == str(resource_id)


def test_tampered_action_link_is_rejected(monkeypatch):
    monkeypatch.setattr(
        settings,
        "WHATSAPP_KAPSO_SHARED_ACTION_SECRET_KEY",
        "test-secret-key-at-least-32-bytes-long!!",
    )
    token = shared_sender.generate_action_link_token(
        clinic_id=uuid4(), patient_id=uuid4(), action="confirm_appointment", resource_id=uuid4()
    )
    tampered = token[:-4] + ("A" if token[-4] != "A" else "B") + token[-3:]
    assert shared_sender.decode_action_link_token(tampered) is None


def test_expired_action_link_is_rejected(monkeypatch):
    import jwt

    monkeypatch.setattr(
        settings,
        "WHATSAPP_KAPSO_SHARED_ACTION_SECRET_KEY",
        "test-secret-key-at-least-32-bytes-long!!",
    )
    payload = {
        "clinic_id": str(uuid4()),
        "patient_id": str(uuid4()),
        "action": "confirm_appointment",
        "resource_id": str(uuid4()),
        "jti": "x",
        "exp": int((datetime.now(UTC) - timedelta(hours=1)).timestamp()),
    }
    token = jwt.encode(
        payload, "test-secret-key-at-least-32-bytes-long!!", algorithm=settings.ALGORITHM
    )
    assert shared_sender.decode_action_link_token(token) is None


# --------------------------------------------------------------------------- #
# HTTP permission gating.
# --------------------------------------------------------------------------- #


@pytest.mark.asyncio
async def test_platform_admin_role_can_register_and_enable_a_number(db_session, client):
    user = await _user(db_session, "shared-sender-admin@example.com")
    await _platform_member(db_session, user.id, "platform_admin")
    await db_session.commit()
    headers = _headers(user)

    resp = await client.post(
        "/api/v1/whatsapp_kapso/platform/shared-sender/numbers",
        json={
            "phone_number_id": "PNID-HTTP",
            "webhook_secret": "s3cr3t",
            "purpose": "production_shared",
        },
        headers=headers,
    )
    assert resp.status_code == 201
    number_id = resp.json()["data"]["id"]

    resp2 = await client.put(
        f"/api/v1/whatsapp_kapso/platform/shared-sender/numbers/{number_id}/enabled",
        json={"enabled": True},
        headers=headers,
    )
    assert resp2.status_code == 200
    assert resp2.json()["data"]["is_enabled"] is True


@pytest.mark.asyncio
async def test_clinic_admin_role_never_grants_shared_sender_platform_access(
    db_session, test_clinic, auth_headers, client
):
    resp = await client.post(
        "/api/v1/whatsapp_kapso/platform/shared-sender/numbers",
        json={
            "phone_number_id": "PNID-DENIED",
            "webhook_secret": "s3cr3t",
            "purpose": "production_shared",
        },
        headers=auth_headers,
    )
    assert resp.status_code == 403


@pytest.mark.asyncio
async def test_clinic_can_read_its_own_participation(db_session, test_clinic, auth_headers, client):
    platform_number = await _platform_number(db_session)
    await _authorize_and_activate(db_session, test_clinic.id, platform_number.id)

    resp = await client.get(
        "/api/v1/whatsapp_kapso/shared-sender/participation", headers=auth_headers
    )
    assert resp.status_code == 200
    assert resp.json()["data"]["is_active"] is True


@pytest.mark.asyncio
async def test_clinic_can_request_migration_to_dedicated(
    db_session, test_clinic, auth_headers, client
):
    platform_number = await _platform_number(db_session)
    await _authorize_and_activate(db_session, test_clinic.id, platform_number.id)

    resp = await client.post(
        "/api/v1/whatsapp_kapso/shared-sender/migrate-to-dedicated", headers=auth_headers
    )
    assert resp.status_code == 200
    assert resp.json()["data"]["is_active"] is False
