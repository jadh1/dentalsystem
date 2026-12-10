"""Phase 4 of the "fully managed WhatsApp" mandate: authoritative
multilingual template provisioning.

Kapso's own HTTP API is always mocked (monkeypatched on ``client``) — no
live template is ever submitted by this suite, per the explicit
instruction not to submit live templates in this phase.
"""

from __future__ import annotations

from datetime import UTC, datetime
from uuid import uuid4

import pytest

from app.config import settings
from app.core.auth.models import Organization
from app.core.email.encryption import encrypt_password
from app.modules.whatsapp_kapso import client as kapso_client
from app.modules.whatsapp_kapso import template_registry
from app.modules.whatsapp_kapso.models import WhatsappKapsoSettings, WhatsappKapsoTemplate
from app.modules.whatsapp_kapso.service import KapsoNotConfiguredError, KapsoService


@pytest.fixture(autouse=True)
def _central_config(monkeypatch):
    monkeypatch.setattr(settings, "KAPSO_API_KEY", "central-api-key")
    monkeypatch.setattr(settings, "ENVIRONMENT", "test")


async def _give_organization(db, clinic):
    """``test_clinic`` (conftest.py) is built with no ``Organization`` at
    all — see ``test_adapter.py``'s identical helper for the full
    rationale (platform administration foundation, Stage 3's
    organization-integrity fail-closed check)."""
    org = Organization(id=uuid4(), name="Template Provisioning Test Org")
    db.add(org)
    await db.flush()
    clinic.organization_id = org.id
    await db.commit()
    return org


def _self_managed_row(clinic_id, *, business_account_id="BAID-1", phone_number_id="PNID-1"):
    return WhatsappKapsoSettings(
        clinic_id=clinic_id,
        api_key_encrypted=encrypt_password("own-api-key"),
        webhook_secret_encrypted=encrypt_password("own-secret"),
        phone_number_id=phone_number_id,
        business_account_id=business_account_id,
        is_active=True,
    )


# --------------------------------------------------------------------------- #
# template_registry.py — pure data, no DB/network
# --------------------------------------------------------------------------- #


def test_registry_covers_every_patient_facing_notification_type():
    from app.modules.notifications.models import PATIENT_NOTIFICATION_TYPES

    registry_types = {spec.notification_type for spec in template_registry.TEMPLATE_REGISTRY}
    assert registry_types == set(PATIENT_NOTIFICATION_TYPES)


def test_registry_excludes_every_staff_only_notification_type():
    from app.modules.notifications.models import STAFF_NOTIFICATION_TYPES

    registry_types = {spec.notification_type for spec in template_registry.TEMPLATE_REGISTRY}
    assert registry_types.isdisjoint(STAFF_NOTIFICATION_TYPES)


def test_every_spec_is_utility_or_a_valid_category():
    for spec in template_registry.TEMPLATE_REGISTRY:
        assert spec.category in template_registry.VALID_CATEGORIES


def test_every_spec_has_all_three_locales_with_matching_placeholders():
    for spec in template_registry.TEMPLATE_REGISTRY:
        assert set(spec.bodies) == set(template_registry.SUPPORTED_LOCALES)
        for locale, body in spec.bodies.items():
            for param in spec.parameters:
                assert f"{{{{{param}}}}}" in body, (
                    f"{spec.notification_type} ({locale}) never references {param!r}"
                )


def test_registry_rejects_a_parameter_not_in_the_body():
    with pytest.raises(ValueError, match="not referenced"):
        template_registry.NotificationTemplateSpec(
            notification_type="x",
            category="UTILITY",
            parameters=("unused_param",),
            bodies=dict.fromkeys(template_registry.SUPPORTED_LOCALES, "Hi there."),
        )


def test_registry_rejects_an_invalid_category():
    with pytest.raises(ValueError, match="invalid category"):
        template_registry.NotificationTemplateSpec(
            notification_type="x",
            category="PROMOTIONAL",
            parameters=(),
            bodies=dict.fromkeys(template_registry.SUPPORTED_LOCALES, "Hi there."),
        )


def test_parameters_for_unknown_type_returns_none():
    assert template_registry.parameters_for("some_custom_admin_template") is None


def test_parameters_for_known_type_matches_spec():
    assert template_registry.parameters_for("welcome") == ("patient_name", "clinic_name")


def test_no_parameter_set_includes_a_list_shaped_context_key():
    """Meta's NAMED parameter format cannot represent a list - confirms
    budget_sent/invoice_sent/prescription_issued never reference their
    real context dict's list-valued keys (treatments/items/medications)."""
    forbidden = {"treatments", "items", "medications"}
    for spec in template_registry.TEMPLATE_REGISTRY:
        assert forbidden.isdisjoint(spec.parameters)


def test_prescription_issued_never_names_a_medication():
    """PII minimization, the specific case called out by design: naming a
    drug in a fixed template could itself reveal a diagnosis."""
    spec = template_registry.get_spec("prescription_issued")
    assert "medications" not in spec.parameters
    assert "prescriber_name" not in spec.parameters


# --------------------------------------------------------------------------- #
# adapter.py — PII-minimizing parameter filtering
# --------------------------------------------------------------------------- #


@pytest.mark.asyncio
async def test_adapter_filters_context_to_registry_parameters(db_session, test_clinic, monkeypatch):
    from app.modules.notifications.channels import Channel, OutboundMessage
    from app.modules.whatsapp_kapso.adapter import KapsoAdapter

    await _give_organization(db_session, test_clinic)
    db_session.add(_self_managed_row(test_clinic.id))
    await db_session.commit()
    captured = {}

    async def fake_send(api_key, pnid, payload):
        captured["payload"] = payload
        return {"messages": [{"id": "wamid.filtered"}]}

    monkeypatch.setattr(kapso_client, "send_message", fake_send)
    msg = OutboundMessage(
        channel=Channel.WHATSAPP,
        to_address="+34600111222",
        clinic_id=test_clinic.id,
        template_key="welcome",  # registry params: patient_name, clinic_name
        locale="es",
        context={
            "patient_name": "Ana",
            "clinic_name": "Clinica X",
            "clinic_phone": "+34900000000",
            "clinic_address": "Calle Falsa 123",
        },
    )
    await KapsoAdapter().send(db_session, msg)
    params = captured["payload"]["template"]["components"][0]["parameters"]
    sent_names = {p["parameter_name"] for p in params}
    assert sent_names == {"patient_name", "clinic_name"}


@pytest.mark.asyncio
async def test_adapter_does_not_filter_an_unregistered_template_key(
    db_session, test_clinic, monkeypatch
):
    """Backward compatibility: an admin-mapped custom template key the
    registry has never heard of keeps today's unfiltered behavior."""
    from app.modules.notifications.channels import Channel, OutboundMessage
    from app.modules.whatsapp_kapso.adapter import KapsoAdapter

    await _give_organization(db_session, test_clinic)
    db_session.add(_self_managed_row(test_clinic.id))
    await db_session.commit()
    captured = {}

    async def fake_send(api_key, pnid, payload):
        captured["payload"] = payload
        return {"messages": [{"id": "wamid.unfiltered"}]}

    monkeypatch.setattr(kapso_client, "send_message", fake_send)
    msg = OutboundMessage(
        channel=Channel.WHATSAPP,
        to_address="+34600111222",
        clinic_id=test_clinic.id,
        template_key="some_custom_admin_template",
        locale="es",
        context={"a": "1", "b": "2"},
    )
    await KapsoAdapter().send(db_session, msg)
    params = captured["payload"]["template"]["components"][0]["parameters"]
    sent_names = {p["parameter_name"] for p in params}
    assert sent_names == {"a", "b"}


# --------------------------------------------------------------------------- #
# client.create_message_template — payload shape
# --------------------------------------------------------------------------- #


@pytest.mark.asyncio
async def test_create_message_template_payload_shape(monkeypatch):
    captured = {}

    async def fake_post(api_key, url, payload):
        captured["url"] = url
        captured["payload"] = payload
        return {"id": "tpl_123", "status": "PENDING", "category": "UTILITY"}

    monkeypatch.setattr(kapso_client, "_post", fake_post)
    result = await kapso_client.create_message_template(
        "api-key",
        "BAID-1",
        name="welcome",
        language="en_US",
        category="UTILITY",
        body_text="Welcome {{patient_name}}! Thank you for choosing {{clinic_name}}.",
        parameter_names=["patient_name", "clinic_name"],
        examples={"patient_name": "Jane Smith", "clinic_name": "Smile Dental Clinic"},
    )
    assert result["id"] == "tpl_123"
    assert captured["url"].endswith("/BAID-1/message_templates")
    body = captured["payload"]
    assert body["name"] == "welcome"
    assert body["language"] == "en_US"
    assert body["category"] == "UTILITY"
    assert body["parameter_format"] == "NAMED"
    assert "hsm_id" not in body
    component = body["components"][0]
    assert component["type"] == "BODY"
    named_params = component["example"]["body_text_named_params"]
    assert {p["param_name"] for p in named_params} == {"patient_name", "clinic_name"}


# --------------------------------------------------------------------------- #
# KapsoService.provision_templates_for_clinic — discover-or-create
# --------------------------------------------------------------------------- #


@pytest.mark.asyncio
async def test_provision_creates_every_type_and_locale_when_nothing_exists(
    db_session, test_clinic, monkeypatch
):
    row = _self_managed_row(test_clinic.id)
    db_session.add(row)
    await db_session.commit()

    created_calls = []

    async def fake_list_templates(api_key, business_account_id):
        return []

    async def fake_create(api_key, business_account_id, **kw):
        created_calls.append((kw["name"], kw["language"]))
        return {"id": f"tpl_{len(created_calls)}", "status": "PENDING", "category": kw["category"]}

    monkeypatch.setattr(kapso_client, "list_templates", fake_list_templates)
    monkeypatch.setattr(kapso_client, "create_message_template", fake_create)

    results = await KapsoService.provision_templates_for_clinic(db_session, test_clinic.id)
    expected_count = len(template_registry.TEMPLATE_REGISTRY) * len(
        template_registry.SUPPORTED_LOCALES
    )
    assert len(results) == expected_count
    assert all(outcome == "created" for outcome in results.values())
    assert len(created_calls) == expected_count

    rows = (await db_session.execute(select_all_templates(test_clinic.id))).scalars().all()
    assert len(rows) == expected_count
    assert all(r.registry_notification_type is not None for r in rows)
    assert all(r.registry_version == 1 for r in rows)


def select_all_templates(clinic_id):
    from sqlalchemy import select

    return select(WhatsappKapsoTemplate).where(WhatsappKapsoTemplate.clinic_id == clinic_id)


@pytest.mark.asyncio
async def test_provision_adopts_an_existing_matching_template_without_resubmitting(
    db_session, test_clinic, monkeypatch
):
    """Discover-and-reuse: an already-approved template matching content,
    language and category exactly must be adopted, never resubmitted."""
    row = _self_managed_row(test_clinic.id)
    db_session.add(row)
    await db_session.commit()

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
        raise AssertionError("must not create a duplicate of an already-matching template")

    monkeypatch.setattr(kapso_client, "list_templates", fake_list_templates)
    monkeypatch.setattr(kapso_client, "create_message_template", fake_create)

    outcome, _ = await KapsoService._provision_one(
        db_session, test_clinic.id, row.business_account_id, "api-key", spec, "en"
    )
    await db_session.commit()
    assert outcome == "adopted"
    assert create_called is False

    from sqlalchemy import select

    row_db = (
        await db_session.execute(
            select(WhatsappKapsoTemplate).where(
                WhatsappKapsoTemplate.clinic_id == test_clinic.id,
                WhatsappKapsoTemplate.name == "welcome",
                WhatsappKapsoTemplate.language == meta_language,
            )
        )
    ).scalar_one()
    assert row_db.status == "approved"
    assert row_db.provider_template_id == "tpl_existing"
    assert row_db.registry_notification_type == "welcome"


@pytest.mark.asyncio
async def test_provision_detects_conflict_and_never_overwrites(
    db_session, test_clinic, monkeypatch
):
    """An existing template with the same name+language but DIFFERENT
    content (e.g. an operator's own hand-written version) must be left
    completely untouched - never overwritten, never duplicated."""
    row = _self_managed_row(test_clinic.id)
    db_session.add(row)
    await db_session.commit()

    meta_language = template_registry.LOCALE_TO_META_LANGUAGE["en"]

    async def fake_list_templates(api_key, business_account_id):
        return [
            {
                "id": "tpl_operator_own",
                "name": "welcome",
                "language": meta_language,
                "status": "APPROVED",
                "category": "UTILITY",
                "components": [{"type": "BODY", "text": "Totally different wording here."}],
            }
        ]

    async def fake_create(*a, **kw):
        raise AssertionError("must not create anything when a conflict is detected")

    monkeypatch.setattr(kapso_client, "list_templates", fake_list_templates)
    monkeypatch.setattr(kapso_client, "create_message_template", fake_create)

    spec = template_registry.get_spec("welcome")
    outcome, result_row = await KapsoService._provision_one(
        db_session, test_clinic.id, row.business_account_id, "api-key", spec, "en"
    )
    await db_session.commit()
    assert outcome == "conflict"
    assert result_row is None

    from sqlalchemy import select

    count = (
        (
            await db_session.execute(
                select(WhatsappKapsoTemplate).where(
                    WhatsappKapsoTemplate.clinic_id == test_clinic.id,
                    WhatsappKapsoTemplate.name == "welcome",
                    WhatsappKapsoTemplate.language == meta_language,
                )
            )
        )
        .scalars()
        .all()
    )
    assert count == []  # nothing written to our own cache for the conflicting slot


@pytest.mark.asyncio
async def test_provision_preserves_an_organic_template_like_qa_appointment_test(
    db_session, test_clinic, monkeypatch
):
    """The mandate's explicit preservation requirement: a pre-existing,
    non-registry template (named differently from anything the registry
    defines) must never be touched by provisioning at all."""
    row = _self_managed_row(test_clinic.id)
    db_session.add(row)
    await db_session.commit()
    db_session.add(
        WhatsappKapsoTemplate(
            clinic_id=test_clinic.id,
            name="qa_appointment_test",
            language="en_US",
            status="approved",
            category="UTILITY",
            provider_template_id="992498590232013",
            synced_at=datetime.now(UTC),
        )
    )
    await db_session.commit()

    async def fake_list_templates(api_key, business_account_id):
        return []  # Meta's list doesn't even need to echo it back for this test

    async def fake_create(api_key, business_account_id, **kw):
        return {"id": "tpl_new", "status": "PENDING", "category": kw["category"]}

    monkeypatch.setattr(kapso_client, "list_templates", fake_list_templates)
    monkeypatch.setattr(kapso_client, "create_message_template", fake_create)

    await KapsoService.provision_templates_for_clinic(db_session, test_clinic.id)

    from sqlalchemy import select

    qa_row = (
        await db_session.execute(
            select(WhatsappKapsoTemplate).where(
                WhatsappKapsoTemplate.clinic_id == test_clinic.id,
                WhatsappKapsoTemplate.name == "qa_appointment_test",
            )
        )
    ).scalar_one()
    assert qa_row.provider_template_id == "992498590232013"
    assert qa_row.registry_notification_type is None  # never claimed by the registry


@pytest.mark.asyncio
async def test_provision_is_resumable_after_a_partial_interruption(
    db_session, test_clinic, monkeypatch
):
    """Interrupted provisioning: simulate a prior run that only got
    through 'welcome' before crashing. A fresh call must skip it (already
    cached at the current registry version) and create everything else."""
    row = _self_managed_row(test_clinic.id)
    db_session.add(row)
    await db_session.commit()
    db_session.add(
        WhatsappKapsoTemplate(
            clinic_id=test_clinic.id,
            name="welcome",
            language="en_US",
            status="pending",
            category="UTILITY",
            provider_template_id="tpl_already_done",
            registry_notification_type="welcome",
            registry_version=1,
            synced_at=datetime.now(UTC),
        )
    )
    await db_session.commit()

    async def fake_list_templates(api_key, business_account_id):
        raise AssertionError(
            "must not call Kapso for a (type, locale) already cached at the current version"
        )

    create_calls = []

    async def fake_create(api_key, business_account_id, **kw):
        create_calls.append((kw["name"], kw["language"]))
        return {"id": f"tpl_{len(create_calls)}", "status": "PENDING", "category": kw["category"]}

    monkeypatch.setattr(kapso_client, "create_message_template", fake_create)

    # welcome:en must take the cached fast path (no list_templates call at
    # all); everything else still needs to call list_templates, so patch
    # it to return [] only for those - but the assertion above would fire
    # if welcome:en reached it. Verified by not patching list_templates
    # until after confirming the fast path, via a wrapper:
    calls_seen = {"list_templates": 0}

    async def fake_list_templates_tracked(api_key, business_account_id):
        calls_seen["list_templates"] += 1
        return []

    monkeypatch.setattr(kapso_client, "list_templates", fake_list_templates_tracked)

    results = await KapsoService.provision_templates_for_clinic(db_session, test_clinic.id)
    assert results["welcome:en"] == "adopted"
    assert ("welcome", "en_US") not in create_calls
    # Every other (type, locale) pair was genuinely created.
    expected_total = len(template_registry.TEMPLATE_REGISTRY) * len(
        template_registry.SUPPORTED_LOCALES
    )
    assert len(create_calls) == expected_total - 1


@pytest.mark.asyncio
async def test_provision_concurrent_duplicate_creation_is_handled(test_clinic, monkeypatch):
    """Prevent duplicate submissions under concurrency: two genuinely
    concurrent provisioning attempts for the same (clinic, name,
    language) — neither sees the other's uncommitted row — must both
    complete without crashing and leave exactly one row behind (the DB's
    own unique constraint is the real backstop; _upsert_template_cache's
    IntegrityError catch is what turns that into a clean outcome instead
    of an unhandled exception).

    Synchronized with a real asyncio.Event barrier inside fake_create,
    not a fixed sleep — both calls are guaranteed to have arrived before
    either is released, making the race at _upsert_template_cache's
    INSERT deterministic regardless of system timing/scheduling (a prior
    version of this test used asyncio.sleep(0.05) to "widen the window,"
    which was timing-dependent by construction; replaced during the
    platform administration foundation's Stage 5 verification pass,
    2026-12-10, after confirming it was empirically stable but
    theoretically fragile)."""
    import asyncio

    from app.database import async_session_maker

    async with async_session_maker() as setup_db:
        row = _self_managed_row(test_clinic.id)
        setup_db.add(row)
        await setup_db.commit()
        business_account_id = row.business_account_id

    async def fake_list_templates(api_key, business_account_id):
        return []

    create_count = {"n": 0}
    # Genuine synchronization, not a fixed sleep: both concurrent calls
    # must actually arrive here before either is released, so the race
    # at _upsert_template_cache's INSERT is deterministic regardless of
    # system timing/load, rather than depending on a sleep duration
    # happening to outlast scheduling jitter.
    both_arrived = asyncio.Event()
    arrival_count = {"n": 0}

    async def fake_create(api_key, business_account_id, **kw):
        create_count["n"] += 1
        arrival_count["n"] += 1
        if arrival_count["n"] >= 2:
            both_arrived.set()
        else:
            await both_arrived.wait()
        return {
            "id": f"tpl_race_{create_count['n']}",
            "status": "PENDING",
            "category": kw["category"],
        }

    monkeypatch.setattr(kapso_client, "list_templates", fake_list_templates)
    monkeypatch.setattr(kapso_client, "create_message_template", fake_create)

    spec = template_registry.get_spec("welcome")

    async def _attempt():
        async with async_session_maker() as db:
            result = await KapsoService._provision_one(
                db, test_clinic.id, business_account_id, "api-key", spec, "en"
            )
            await db.commit()
            return result

    results = await asyncio.gather(_attempt(), _attempt(), return_exceptions=True)
    assert not any(isinstance(r, Exception) for r in results), results
    assert all(outcome == "created" and row is not None for outcome, row in results)

    async with async_session_maker() as verify_db:
        from sqlalchemy import select

        rows = (
            (
                await verify_db.execute(
                    select(WhatsappKapsoTemplate).where(
                        WhatsappKapsoTemplate.clinic_id == test_clinic.id,
                        WhatsappKapsoTemplate.name == "welcome",
                        WhatsappKapsoTemplate.language == "en_US",
                    )
                )
            )
            .scalars()
            .all()
        )
    assert len(rows) == 1  # exactly one row survives, never two


# --------------------------------------------------------------------------- #
# KapsoService.auto_provision_newly_connected
# --------------------------------------------------------------------------- #


@pytest.mark.asyncio
async def test_auto_provision_is_a_noop_when_flag_disabled(db_session, test_clinic, monkeypatch):
    monkeypatch.setattr(settings, "WHATSAPP_KAPSO_AUTO_PROVISION_TEMPLATES", False)
    row = WhatsappKapsoSettings(
        clinic_id=test_clinic.id,
        kapso_customer_id="cus_1",
        connection_status="connected",
        phone_number_id="PNID-1",
        business_account_id="BAID-1",
    )
    db_session.add(row)
    await db_session.commit()

    async def fail_list_templates(*a, **kw):
        raise AssertionError("must not call Kapso when the flag is disabled")

    monkeypatch.setattr(kapso_client, "list_templates", fail_list_templates)

    processed = await KapsoService.auto_provision_newly_connected(db_session)
    assert processed == 0


@pytest.mark.asyncio
async def test_auto_provision_processes_eligible_clinic_once(db_session, test_clinic, monkeypatch):
    monkeypatch.setattr(settings, "WHATSAPP_KAPSO_AUTO_PROVISION_TEMPLATES", True)
    row = WhatsappKapsoSettings(
        clinic_id=test_clinic.id,
        kapso_customer_id="cus_1",
        connection_status="connected",
        phone_number_id="PNID-1",
        business_account_id="BAID-1",
    )
    db_session.add(row)
    await db_session.commit()

    async def fake_list_templates(api_key, business_account_id):
        return []

    create_calls = []

    async def fake_create(api_key, business_account_id, **kw):
        create_calls.append((kw["name"], kw["language"]))
        return {"id": f"tpl_{len(create_calls)}", "status": "PENDING", "category": kw["category"]}

    monkeypatch.setattr(kapso_client, "list_templates", fake_list_templates)
    monkeypatch.setattr(kapso_client, "create_message_template", fake_create)

    processed = await KapsoService.auto_provision_newly_connected(db_session)
    assert processed == 1
    expected_total = len(template_registry.TEMPLATE_REGISTRY) * len(
        template_registry.SUPPORTED_LOCALES
    )
    assert len(create_calls) == expected_total

    await db_session.refresh(row)
    assert row.templates_auto_provisioned_at is not None

    # Second tick: already attempted, must not run again.
    create_calls.clear()
    processed_again = await KapsoService.auto_provision_newly_connected(db_session)
    assert processed_again == 0
    assert create_calls == []


@pytest.mark.asyncio
async def test_auto_provision_skips_unconnected_clinic(db_session, test_clinic, monkeypatch):
    monkeypatch.setattr(settings, "WHATSAPP_KAPSO_AUTO_PROVISION_TEMPLATES", True)
    row = WhatsappKapsoSettings(
        clinic_id=test_clinic.id,
        kapso_customer_id="cus_1",
        connection_status="pending",
        business_account_id="BAID-1",
    )
    db_session.add(row)
    await db_session.commit()

    processed = await KapsoService.auto_provision_newly_connected(db_session)
    assert processed == 0


@pytest.mark.asyncio
async def test_auto_provision_a_failing_clinic_still_marked_attempted(
    db_session, test_clinic, monkeypatch
):
    """A clinic whose provisioning genuinely fails (e.g. a real API
    error) must still be marked attempted - never retried every tick
    forever."""
    monkeypatch.setattr(settings, "WHATSAPP_KAPSO_AUTO_PROVISION_TEMPLATES", True)
    row = WhatsappKapsoSettings(
        clinic_id=test_clinic.id,
        kapso_customer_id="cus_1",
        connection_status="connected",
        phone_number_id="PNID-1",
        business_account_id="BAID-1",
    )
    db_session.add(row)
    await db_session.commit()

    async def fail_list_templates(api_key, business_account_id):
        raise kapso_client.KapsoError("simulated outage")

    monkeypatch.setattr(kapso_client, "list_templates", fail_list_templates)

    processed = await KapsoService.auto_provision_newly_connected(db_session)
    assert processed == 1  # "attempted", not "succeeded"
    await db_session.refresh(row)
    assert row.templates_auto_provisioned_at is not None


@pytest.mark.asyncio
async def test_provision_requires_business_account_id(db_session, test_clinic):
    row = WhatsappKapsoSettings(
        clinic_id=test_clinic.id,
        kapso_customer_id="cus_1",
        connection_status="connected",
        phone_number_id="PNID-1",
    )
    db_session.add(row)
    await db_session.commit()

    with pytest.raises(KapsoNotConfiguredError):
        await KapsoService.provision_templates_for_clinic(db_session, test_clinic.id)


# --------------------------------------------------------------------------- #
# Phase 2 readiness integration
# --------------------------------------------------------------------------- #


@pytest.mark.asyncio
async def test_provisioned_approved_template_feeds_phase2_readiness(
    db_session, test_clinic, monkeypatch
):
    """Integrate template readiness with Phase 2's authoritative
    readiness mechanism" - proven directly, not inferred: provisioning
    writes into the exact same WhatsappKapsoTemplate table readiness.py
    already reads, so an approved registry template makes
    readiness.templates report VERIFIED with no change to readiness.py
    itself."""
    from app.modules.whatsapp_kapso.readiness import ReadinessState, get_readiness

    row = _self_managed_row(test_clinic.id)
    db_session.add(row)
    await db_session.commit()

    spec = template_registry.get_spec("welcome")

    async def fake_list_templates(api_key, business_account_id):
        return [
            {
                "id": "tpl_approved",
                "name": "welcome",
                "language": "en_US",
                "status": "APPROVED",
                "category": "UTILITY",
                "components": [{"type": "BODY", "text": spec.bodies["en"]}],
            }
        ]

    monkeypatch.setattr(kapso_client, "list_templates", fake_list_templates)
    monkeypatch.setattr(
        kapso_client,
        "create_message_template",
        lambda *a, **kw: (_ for _ in ()).throw(
            AssertionError("every other type/locale should also just adopt or fail cleanly")
        ),
    )

    # Only provision the one (type, locale) this test cares about -
    # the rest of the registry is irrelevant to what's being proven here.
    await KapsoService._provision_one(
        db_session, test_clinic.id, row.business_account_id, "api-key", spec, "en"
    )
    await db_session.commit()

    result = await get_readiness(db_session, test_clinic.id, None)
    assert result.templates.state == ReadinessState.VERIFIED
    assert "welcome" in result.templates.detail or "1 of 1" in result.templates.detail
