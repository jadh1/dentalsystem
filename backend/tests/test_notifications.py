"""Tests for the notifications module."""

import asyncio
import re
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

import pytest
import pytest_asyncio
from httpx import AsyncClient
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth.models import Clinic
from app.database import async_session_maker
from app.modules.notifications.channels import (
    AdapterResult,
    Channel,
    SendStatus,
    channel_registry,
)
from app.modules.notifications.gateway import NotificationGateway
from app.modules.notifications.models import (
    NOTIFICATION_TYPES,
    PATIENT_NOTIFICATION_TYPES,
    ClinicNotificationSettings,
    NotificationPreference,
    NotificationTemplate,
    NotificationType,
)
from app.modules.notifications.service import NotificationService
from app.modules.patients.models import Patient


@pytest_asyncio.fixture
async def whatsapp_channel():
    """A fake connected WhatsApp adapter, so 'whatsapp' is available."""

    class FakeWhatsApp:
        channel = Channel.WHATSAPP
        adapter_name = "fake_whatsapp_api_test"

        async def supports(self, db, clinic_id):  # noqa: ARG002
            return True

        async def send(self, db, msg):  # noqa: ARG002
            return AdapterResult(
                status=SendStatus.SENT, provider="fake_whatsapp", provider_message_id="wamid.api"
            )

    adapter = FakeWhatsApp()
    channel_registry.register(adapter)
    yield adapter
    channel_registry.unregister("fake_whatsapp_api_test")


@pytest.mark.asyncio
async def test_available_channels_email_only_by_default(
    client: AsyncClient, auth_headers: dict, test_clinic
):
    """#207: without a configured vendor channel only email is available —
    the WhatsApp conversation card gates on this list."""
    response = await client.get("/api/v1/notifications/channels", headers=auth_headers)
    assert response.status_code == 200, response.text
    available = response.json()["data"]["available"]
    assert "email" in available
    assert "whatsapp" not in available


@pytest.mark.asyncio
async def test_get_clinic_settings(
    client: AsyncClient, auth_headers: dict, db_session: AsyncSession, test_clinic
):
    """Test getting clinic notification settings."""
    response = await client.get(
        "/api/v1/notifications/settings",
        headers=auth_headers,
    )

    assert response.status_code == 200
    data = response.json()["data"]

    # Should have default settings
    assert "settings" in data
    assert "appointment_confirmation" in data["settings"]
    assert data["settings"]["appointment_confirmation"]["enabled"] is True


@pytest.mark.asyncio
async def test_update_clinic_settings(
    client: AsyncClient, auth_headers: dict, db_session: AsyncSession, test_clinic
):
    """Test updating clinic notification settings."""
    update_data = {
        "settings": {
            "appointment_confirmation": {"auto_send": False},
            "welcome": {"enabled": False},
        }
    }

    response = await client.put(
        "/api/v1/notifications/settings",
        json=update_data,
        headers=auth_headers,
    )

    assert response.status_code == 200
    data = response.json()["data"]

    # Check updated values
    assert data["settings"]["appointment_confirmation"]["auto_send"] is False
    assert data["settings"]["welcome"]["enabled"] is False


@pytest.mark.asyncio
async def test_get_patient_preferences(
    client: AsyncClient, auth_headers: dict, db_session: AsyncSession, test_patient
):
    """Test getting patient notification preferences."""
    response = await client.get(
        f"/api/v1/notifications/preferences/patient/{test_patient.id}",
        headers=auth_headers,
    )

    assert response.status_code == 200
    data = response.json()["data"]

    # Should have default preferences
    assert data["email_enabled"] is True
    assert "preferences" in data


@pytest.mark.asyncio
async def test_patient_endpoints_of_an_unknown_or_foreign_patient_answer_404(
    client: AsyncClient, auth_headers: dict, db_session: AsyncSession, test_clinic
):
    """The GET creates the row on first read and a reply writes a message row:
    an unknown id hit the patients FK (500), and another clinic's patient got
    a row in this clinic."""
    other = Clinic(id=uuid4(), name="Other", tax_id="B99999999", address={}, settings={})
    db_session.add(other)
    await db_session.flush()
    foreign = Patient(id=uuid4(), clinic_id=other.id, first_name="Ana", last_name="Ruiz")
    db_session.add(foreign)
    await db_session.commit()

    for patient_id in (uuid4(), foreign.id):
        url = f"/api/v1/notifications/preferences/patient/{patient_id}"
        assert (await client.get(url, headers=auth_headers)).status_code == 404
        put = await client.put(url, json={"email_enabled": False}, headers=auth_headers)
        assert put.status_code == 404
        reply = await client.post(
            f"/api/v1/notifications/conversations/{patient_id}/reply",
            json={"channel": "whatsapp", "body": "Hola"},
            headers=auth_headers,
        )
        assert reply.status_code == 404, reply.text

    rows = await db_session.scalar(
        select(func.count())
        .select_from(NotificationPreference)
        .where(NotificationPreference.patient_id == foreign.id)
    )
    assert rows == 0


@pytest.mark.asyncio
async def test_concurrent_first_reads_share_one_preferences_row(
    db_session: AsyncSession, test_clinic, test_patient
):
    """Two first reads race on uq_notification_pref_clinic_patient; the loser
    used to raise IntegrityError (500) instead of reading the winner's row."""
    await db_session.commit()

    async def first_read():
        async with async_session_maker() as db:
            prefs = await NotificationService.get_or_create_patient_preferences(
                db, test_clinic.id, test_patient.id
            )
            return prefs.id

    ids = await asyncio.gather(*(first_read() for _ in range(4)))
    assert len(set(ids)) == 1


@pytest.mark.asyncio
async def test_update_patient_preferences(
    client: AsyncClient, auth_headers: dict, db_session: AsyncSession, test_patient
):
    """Test updating patient notification preferences."""
    update_data = {
        "email_enabled": False,
        "preferences": {"appointment_confirmation": True, "appointment_reminder": False},
    }

    response = await client.put(
        f"/api/v1/notifications/preferences/patient/{test_patient.id}",
        json=update_data,
        headers=auth_headers,
    )

    assert response.status_code == 200
    data = response.json()["data"]

    assert data["email_enabled"] is False
    assert data["preferences"]["appointment_reminder"] is False


@pytest.mark.asyncio
async def test_a_misspelt_notification_type_is_rejected_not_stored(
    client: AsyncClient, auth_headers: dict, test_patient
):
    """An absent key reads as consent, so a stored ``recal_reminder: false``
    answered 200 and never blocked a recall reminder (#683)."""
    url = f"/api/v1/notifications/preferences/patient/{test_patient.id}"
    for key in ("recal_reminder", "Recall_Reminder"):
        response = await client.put(url, json={"preferences": {key: False}}, headers=auth_headers)
        assert response.status_code == 422, (key, response.text)

    stored = (await client.get(url, headers=auth_headers)).json()["data"]["preferences"]
    assert "recal_reminder" not in stored and "Recall_Reminder" not in stored


@pytest.mark.asyncio
async def test_a_per_type_opt_out_keeps_the_other_recorded_choices(
    client: AsyncClient, auth_headers: dict, db_session: AsyncSession, test_clinic, test_patient
):
    """A PUT used to replace the whole dict: recording one opt-out discarded
    the others. And the opt-out it records is the one the gate reads."""
    url = f"/api/v1/notifications/preferences/patient/{test_patient.id}"
    first = {"preferences": {"budget_reminder": False}}
    assert (await client.put(url, json=first, headers=auth_headers)).status_code == 200
    second = {"preferences": {"recall_reminder": False}}
    response = await client.put(url, json=second, headers=auth_headers)
    assert response.status_code == 200

    stored = response.json()["data"]["preferences"]
    assert stored["budget_reminder"] is False
    assert stored["recall_reminder"] is False
    assert stored["appointment_reminder"] is True

    for notification_type in ("budget_reminder", "recall_reminder"):
        verdict = await NotificationService.should_send_notification(
            db_session, test_clinic.id, notification_type, test_patient.id
        )
        assert verdict == (False, f"patient_opted_out_of_{notification_type}")


@pytest.mark.asyncio
@pytest.mark.parametrize("force_send", [False, True])
async def test_a_per_type_opt_out_holds_on_a_forced_send(
    db_session: AsyncSession, test_clinic, test_patient, force_send
):
    """The reminder cron and staff sends pass force_send, which skipped the
    whole preference check: an appointment_reminder opt-out never applied.
    Like do_not_contact and the channel toggles, it now blocks both."""
    await NotificationService.update_patient_preferences(
        db_session,
        test_clinic.id,
        test_patient.id,
        {"preferences": {"appointment_reminder": False}},
    )

    msg = await NotificationGateway.enqueue(
        db_session,
        test_clinic.id,
        "appointment_reminder",
        context={},
        patient_id=test_patient.id,
        force_send=force_send,
    )
    assert msg.status == "skipped"
    assert msg.error_message == "patient_opted_out_of_appointment_reminder"


# Enqueued types that are not notifications a patient opts out of. A
# conversation reply answers a message the patient sent, inside the 24h
# session window; the channel toggles and do_not_contact still gate it.
NOT_OPT_OUTABLE = {"reply"}

# ``enqueue(db, clinic_id, "type", ...)``: the type as the third positional.
_POSITIONAL_TYPE = re.compile(r'NotificationGateway\.enqueue\(\s*[\w.]+,\s*[\w.]+,\s*"([a-z_]+)"')


def test_every_enqueued_type_is_in_the_vocabulary():
    """Every type the backend enqueues, by keyword or positionally, is in
    the vocabulary; every patient-facing type has a key a patient can opt
    out of, and the clinic defaults cover the same patient-facing set.

    Staff-only types (``STAFF_NOTIFICATION_TYPES`` — e.g.
    ``copilot_morning_digest``, which has no patient recipient at all;
    see notifications/handlers.py's on_copilot_digest_requested) are in
    the overall vocabulary but deliberately absent from every one of
    these patient-facing surfaces.
    """
    app_root = Path(__file__).resolve().parents[1] / "app"
    used = set()
    for path in app_root.rglob("*.py"):
        source = path.read_text()
        used |= set(re.findall(r'notification_type="([a-z_]+)"', source))
        used |= set(_POSITIONAL_TYPE.findall(source))
    assert NOT_OPT_OUTABLE <= used, "an allowlisted type is no longer enqueued; drop it"
    used -= NOT_OPT_OUTABLE
    assert used, "found no enqueue call sites; the pattern is stale"
    assert used <= set(NOTIFICATION_TYPES), used - set(NOTIFICATION_TYPES)

    clinic_defaults = ClinicNotificationSettings.__table__.c.settings.default.arg(None)
    assert set(clinic_defaults) == set(PATIENT_NOTIFICATION_TYPES)

    # The settings page and the patient card both render this list; a type
    # missing from it has no switch, so the patient cannot opt out of it.
    composable = (
        app_root / "modules/notifications/frontend/composables/useNotificationSettings.ts"
    ).read_text()
    assert set(re.findall(r"key: '([a-z_]+)'", composable)) == set(PATIENT_NOTIFICATION_TYPES)

    # whatsapp_kapso's POST /templates/map still answers 422 for a type
    # outside the vocabulary — enforced at the schema level
    # (TemplateMapRequest.notification_type: NotificationType), not by a
    # frontend-held copy of the list. Phase 7 (doctor-facing connection
    # experience, 2026-12-10) removed KapsoSettingsPage.vue's own manual
    # notification-type -> template-name mapper entirely (no replacement
    # surface — mapping is admin/API-only now), so there is no longer a
    # frontend `NOTIFICATION_TYPES` array to cross-check here.
    from app.modules.whatsapp_kapso.schemas import KapsoTemplateMapRequest

    assert KapsoTemplateMapRequest.model_fields["notification_type"].annotation is NotificationType


@pytest.mark.asyncio
async def test_a_misspelt_type_is_rejected_on_the_send_side(
    client: AsyncClient, auth_headers: dict, test_patient
):
    """A type outside the vocabulary has no template, so it used to queue,
    answer success, and fail only at dispatch with "Template not found"."""
    from pydantic import ValidationError

    from app.modules.notifications.tools import SendNotificationArgs

    response = await client.post(
        "/api/v1/notifications/send",
        json={"notification_type": "recal_reminder", "patient_id": str(test_patient.id)},
        headers=auth_headers,
    )
    assert response.status_code == 422

    with pytest.raises(ValidationError):
        SendNotificationArgs(patient_id=test_patient.id, notification_type="recal_reminder")
    schema = SendNotificationArgs.model_json_schema()["properties"]["notification_type"]
    # Patient-facing types only: this tool always targets a specific
    # patient, which staff-only types (e.g. copilot_morning_digest) never
    # have.
    assert set(schema["enum"]) == set(PATIENT_NOTIFICATION_TYPES)


@pytest.mark.asyncio
async def test_list_email_logs(client: AsyncClient, auth_headers: dict, test_clinic):
    """Test listing email logs."""
    response = await client.get(
        "/api/v1/notifications/logs",
        headers=auth_headers,
    )

    assert response.status_code == 200
    data = response.json()

    assert "data" in data
    assert "total" in data


@pytest.mark.asyncio
async def test_list_templates(client: AsyncClient, auth_headers: dict, test_clinic):
    """Test listing email templates."""
    response = await client.get(
        "/api/v1/notifications/templates",
        headers=auth_headers,
    )

    assert response.status_code == 200
    data = response.json()

    assert "data" in data
    assert "total" in data


@pytest.mark.asyncio
async def test_test_email_endpoint(client: AsyncClient, auth_headers: dict, test_clinic):
    """Test the test email endpoint."""
    response = await client.post(
        "/api/v1/notifications/test",
        json={"to_email": "test@example.com"},
        headers=auth_headers,
    )

    assert response.status_code == 200
    data = response.json()["data"]

    # In test mode, should use console provider
    assert data["provider"] == "console"
    assert data["success"] is True


@pytest.mark.asyncio
async def test_test_email_endpoint_rejects_malformed_address(
    client: AsyncClient, auth_headers: dict, test_clinic
):
    """A malformed to_email must be rejected at the schema boundary, not reach SMTPProvider."""
    response = await client.post(
        "/api/v1/notifications/test",
        json={"to_email": "not-an-email"},
        headers=auth_headers,
    )

    assert response.status_code == 422


@pytest.mark.asyncio
async def test_smtp_test_endpoint_rejects_malformed_addresses(
    client: AsyncClient, auth_headers: dict, test_clinic
):
    """Malformed from_email/to_email must be rejected at the schema boundary."""
    response = await client.post(
        "/api/v1/notifications/smtp-settings/test",
        json={
            "host": "smtp.example.com",
            "from_email": "not-an-email",
            "to_email": "also-not-an-email",
        },
        headers=auth_headers,
    )

    assert response.status_code == 422


@pytest.mark.asyncio
async def test_should_send_notification(db_session: AsyncSession, test_clinic):
    """Test the should_send_notification check."""
    # Without any settings, should return True for auto_send types
    should_send, reason = await NotificationService.should_send_notification(
        db_session,
        test_clinic.id,
        "appointment_confirmation",
    )

    # With default settings, should send
    assert reason in ["ok", "disabled_at_clinic_level", "manual_send_required"]


@pytest.mark.asyncio
async def test_manual_send_requires_patient_email(
    client: AsyncClient, auth_headers: dict, db_session: AsyncSession, test_clinic
):
    """Test that manual send requires a patient with email."""
    response = await client.post(
        "/api/v1/notifications/send",
        json={
            "notification_type": "welcome",
            # No patient_id provided
        },
        headers=auth_headers,
    )

    # Should fail because no recipient can be determined
    assert response.status_code == 400


@pytest.mark.asyncio
async def test_create_custom_template(client: AsyncClient, auth_headers: dict, test_clinic):
    """Test creating a custom email template."""
    template_data = {
        "template_key": "custom_test",
        "locale": "es",
        "subject": "Test Subject",
        "body_html": "<html><body>Test</body></html>",
        "description": "Test template",
    }

    response = await client.post(
        "/api/v1/notifications/templates",
        json=template_data,
        headers=auth_headers,
    )

    assert response.status_code == 201
    data = response.json()["data"]

    assert data["template_key"] == "custom_test"
    assert data["is_system"] is False


@pytest.mark.asyncio
async def test_create_template_colliding_with_an_inactive_one_is_409_not_500(
    client: AsyncClient, auth_headers: dict, test_clinic
):
    """GitHub #383/#384 (Schemathesis): the duplicate pre-check in
    ``create_template`` only matches ``is_active=True`` rows (via
    ``get_template``), but the DB's own unique constraint on
    (clinic_id, template_key, locale, channel) covers inactive rows
    too. A second create for the same tuple used to sail past the
    pre-check, then crash with a raw 500 (UniqueViolationError) at the
    DB. It must now answer the same 409 the active-collision case
    already did.
    """
    dup = {
        "template_key": "dup_inactive_test",
        "locale": "es",
        "channel": "email",
        "subject": "Subject",
        "body_html": "<html><body>Body</body></html>",
        "is_active": False,
    }
    first = await client.post("/api/v1/notifications/templates", json=dup, headers=auth_headers)
    assert first.status_code == 201, first.text

    second = await client.post("/api/v1/notifications/templates", json=dup, headers=auth_headers)
    assert second.status_code == 409, second.text


@pytest.mark.asyncio
async def test_list_templates_shows_all_22_email_keys_with_zero_db_rows(
    client: AsyncClient, auth_headers: dict, test_clinic
):
    """Communications Repair Program, Stage 1 regression guard.

    Before this fix, ``GET /templates`` only ever queried
    ``notification_templates`` -- with zero email rows (true for every
    fresh clinic, including this test's own), the admin UI showed
    nothing at all for the 22 real, file-based system templates. No
    override is created anywhere in this test; the catalog must still
    be complete.
    """
    response = await client.get(
        "/api/v1/notifications/templates",
        params={"locale": "en", "page_size": 100},
        headers=auth_headers,
    )
    assert response.status_code == 200
    body = response.json()
    assert body["total"] == 22
    for entry in body["data"]:
        assert entry["source"] == "file"
        assert entry["id"] is None
        assert entry["is_system"] is True
        assert entry["subject"], f"{entry['template_key']} has no resolved subject"
        assert entry["body_html"], f"{entry['template_key']} has no resolved body"


@pytest.mark.asyncio
async def test_editing_an_override_persists_and_is_reflected_in_the_catalog(
    client: AsyncClient, auth_headers: dict, test_clinic
):
    """Stage 1 acceptance review: no existing test exercised PUT on a
    real override end to end (create -> edit -> confirm both the direct
    GET and the list/catalog resolve the edited content, not the
    original)."""
    create_resp = await client.post(
        "/api/v1/notifications/templates",
        json={
            "template_key": "staff_task_created",
            "locale": "en",
            "subject": "Original subject",
            "body_html": (
                "<p>Original body {{ task_title }} {{ task_details }} "
                "{{ assignee_name }} {{ due_date }} {{ priority }}</p>"
            ),
        },
        headers=auth_headers,
    )
    assert create_resp.status_code == 201
    template_id = create_resp.json()["data"]["id"]

    update_resp = await client.put(
        f"/api/v1/notifications/templates/{template_id}",
        json={
            "subject": "Edited subject",
            "body_html": (
                "<p>Edited body {{ task_title }} {{ task_details }} "
                "{{ assignee_name }} {{ due_date }} {{ priority }}</p>"
            ),
        },
        headers=auth_headers,
    )
    assert update_resp.status_code == 200
    assert update_resp.json()["data"]["subject"] == "Edited subject"

    get_resp = await client.get(
        f"/api/v1/notifications/templates/{template_id}", headers=auth_headers
    )
    assert "Edited body" in get_resp.json()["data"]["body_html"]

    list_resp = await client.get(
        "/api/v1/notifications/templates",
        params={"locale": "en", "page_size": 100},
        headers=auth_headers,
    )
    listed = next(e for e in list_resp.json()["data"] if e["template_key"] == "staff_task_created")
    assert listed["source"] == "override"
    assert listed["subject"] == "Edited subject"


@pytest.mark.asyncio
async def test_template_override_is_isolated_across_clinics(
    client: AsyncClient, auth_headers: dict, test_clinic, db_session: AsyncSession
):
    """Stage 1 acceptance review: no existing test exercised cross-tenant
    isolation for email template overrides specifically. Clinic B's own
    override must never be visible, editable, or deletable through
    clinic A's session, and clinic A's own list must never include it."""
    from uuid import uuid4

    from app.core.auth.models import Clinic

    other_clinic = Clinic(
        id=uuid4(),
        name="Other Clinic",
        tax_id="B99999999",
        address={"street": "x", "city": "y"},
        settings={},
    )
    db_session.add(other_clinic)
    await db_session.commit()

    from app.modules.notifications.models import NotificationTemplate

    other_override = NotificationTemplate(
        clinic_id=other_clinic.id,
        channel="email",
        template_key="staff_task_created",
        locale="en",
        subject="Other clinic's own subject",
        body_html="<p>Other clinic's own body</p>",
        is_system=False,
        is_active=True,
    )
    db_session.add(other_override)
    await db_session.commit()
    await db_session.refresh(other_override)

    # Not visible through the authenticated clinic's own list.
    list_resp = await client.get(
        "/api/v1/notifications/templates",
        params={"locale": "en", "page_size": 100},
        headers=auth_headers,
    )
    listed = next(e for e in list_resp.json()["data"] if e["template_key"] == "staff_task_created")
    assert listed["source"] == "file"  # the real file default, not the other clinic's override

    # Not directly readable, editable, or deletable by id either.
    get_resp = await client.get(
        f"/api/v1/notifications/templates/{other_override.id}", headers=auth_headers
    )
    assert get_resp.status_code == 404

    put_resp = await client.put(
        f"/api/v1/notifications/templates/{other_override.id}",
        json={"subject": "Hijacked"},
        headers=auth_headers,
    )
    assert put_resp.status_code == 404

    delete_resp = await client.delete(
        f"/api/v1/notifications/templates/{other_override.id}", headers=auth_headers
    )
    assert delete_resp.status_code == 404


@pytest.mark.asyncio
async def test_override_survives_a_system_default_change_then_delete_restores_the_current_default(
    client: AsyncClient, auth_headers: dict, test_clinic, db_session: AsyncSession, tmp_path
):
    """Stage 1 final evidence reconciliation. The original acceptance
    review verified "overrides survive a system-default change" only by
    construction (separate storage, no shared mutable state) -- this
    proves it end to end with a real file change, and separately proves
    deletion + restoration-to-the-current-default directly (not merely
    inferred from "cannot delete a system template", a different
    guarantee). The file change happens in an isolated tmp_path root
    that shadows only en/welcome.html for the duration of this test --
    base.html/_macros.html still resolve from the real templates/email/
    via the second loader in the chain, and nothing under the real
    directory is ever written to.
    """
    from jinja2 import ChoiceLoader, FileSystemLoader

    from app.core.email.service import TEMPLATES_DIR, email_service
    from app.modules.notifications.models import NotificationTemplate
    from app.modules.notifications.service import NotificationService

    email_service._initialize()
    original_loader = email_service._jinja_env.loader

    locale_dir = tmp_path / "en"
    locale_dir.mkdir()
    welcome_path = locale_dir / "welcome.html"
    welcome_path.write_text(
        '{% extends "base.html" %}\n'
        "{% block title %}System V1{% endblock %}\n"
        "{% block content %}<p>SYSTEM_DEFAULT_V1 {{ patient_name }}</p>{% endblock %}\n"
    )
    email_service._jinja_env.loader = ChoiceLoader(
        [FileSystemLoader(str(tmp_path)), FileSystemLoader(str(TEMPLATES_DIR))]
    )
    try:
        no_override_clinic = Clinic(
            id=uuid4(), name="No Override Clinic", tax_id="B88888888", address={}, settings={}
        )
        db_session.add(no_override_clinic)
        await db_session.commit()

        override = NotificationTemplate(
            clinic_id=test_clinic.id,
            channel="email",
            template_key="welcome",
            locale="en",
            subject="Clinic override subject",
            body_html="<p>CLINIC_OVERRIDE {{ patient_name }}</p>",
            is_system=False,
            is_active=True,
        )
        db_session.add(override)
        await db_session.commit()
        await db_session.refresh(override)

        async def _welcome_entry_for(clinic_id):
            catalog, _total = await NotificationService.list_templates(
                db_session, clinic_id, locale="en", page_size=100
            )
            return next(e for e in catalog if e["template_key"] == "welcome")

        # Before any system change: the overriding clinic sees its own
        # content; the other clinic (no override) sees system V1.
        before_with = await _welcome_entry_for(test_clinic.id)
        assert before_with["source"] == "override"
        assert "CLINIC_OVERRIDE" in before_with["body_html"]

        before_without = await _welcome_entry_for(no_override_clinic.id)
        assert before_without["source"] == "file"
        assert "SYSTEM_DEFAULT_V1" in before_without["body_html"]

        # "Change the system default" -- rewrite the isolated file only.
        welcome_path.write_text(
            '{% extends "base.html" %}\n'
            "{% block title %}System V2{% endblock %}\n"
            "{% block content %}<p>SYSTEM_DEFAULT_V2 {{ patient_name }}</p>{% endblock %}\n"
        )

        # The override is completely unaffected by the system change.
        after_with = await _welcome_entry_for(test_clinic.id)
        assert after_with["source"] == "override"
        assert "CLINIC_OVERRIDE" in after_with["body_html"]

        # The clinic without an override now gets V2, not a stale V1 --
        # and crucially never gets the other clinic's override either
        # (the cross-tenant leakage check this section also requires).
        after_without = await _welcome_entry_for(no_override_clinic.id)
        assert after_without["source"] == "file"
        assert "SYSTEM_DEFAULT_V2" in after_without["body_html"]
        assert "SYSTEM_DEFAULT_V1" not in after_without["body_html"]
        assert "CLINIC_OVERRIDE" not in after_without["body_html"]

        # Delete the override through the real endpoint and confirm
        # restoration to the CURRENT default (V2), not the original (V1)
        # -- the exact "deletion + restoration" requirement, proven
        # directly rather than inferred from a different guarantee.
        delete_resp = await client.delete(
            f"/api/v1/notifications/templates/{override.id}", headers=auth_headers
        )
        assert delete_resp.status_code == 204

        after_delete = await _welcome_entry_for(test_clinic.id)
        assert after_delete["source"] == "file"
        assert "SYSTEM_DEFAULT_V2" in after_delete["body_html"]
        assert "CLINIC_OVERRIDE" not in after_delete["body_html"]

        get_resp = await client.get(
            f"/api/v1/notifications/templates/{override.id}", headers=auth_headers
        )
        assert get_resp.status_code == 404
    finally:
        email_service._jinja_env.loader = original_loader


@pytest.mark.asyncio
async def test_activating_an_override_missing_a_required_variable_is_rejected(
    client: AsyncClient, auth_headers: dict, test_clinic
):
    """``welcome``/en genuinely needs ``patient_name`` and ``clinic_name``
    (confirmed via EmailService.required_variables) -- an override that
    drops both must not be allowed to go active."""
    response = await client.post(
        "/api/v1/notifications/templates",
        json={
            "template_key": "welcome",
            "locale": "en",
            "subject": "Welcome!",
            "body_html": "<p>Hi there, welcome aboard.</p>",
            "is_active": True,
        },
        headers=auth_headers,
    )
    assert response.status_code == 400
    assert "patient_name" in response.json()["message"]
    assert "clinic_name" in response.json()["message"]


@pytest.mark.asyncio
async def test_cannot_delete_system_template(
    client: AsyncClient, auth_headers: dict, db_session: AsyncSession, test_clinic
):
    """Test that system templates cannot be deleted."""
    # First create a system template in DB
    from uuid import uuid4

    system_template = NotificationTemplate(
        id=uuid4(),
        clinic_id=None,
        template_key="system_test",
        locale="es",
        subject="System Template",
        body_html="<p>System</p>",
        is_system=True,
    )
    db_session.add(system_template)
    await db_session.commit()
    await db_session.refresh(system_template)

    # Try to delete
    response = await client.delete(
        f"/api/v1/notifications/templates/{system_template.id}",
        headers=auth_headers,
    )

    assert response.status_code == 403


# ---------------------------------------------------------------------------
# Event handlers queue on the publisher's session (issue #183)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_creating_a_patient_queues_the_welcome_message(
    client: AsyncClient, auth_headers: dict, db_session: AsyncSession, test_clinic
):
    """The handler used to re-read the patient from its own session, in a
    task racing the request's commit. The row was invisible there, so it
    returned early and the welcome message was never queued."""
    from sqlalchemy import select

    from app.modules.notifications.models import CommunicationMessage

    res = await client.post(
        "/api/v1/patients",
        headers=auth_headers,
        json={
            "first_name": "Nuevo",
            "last_name": "Paciente",
            "email": "nuevo@paciente.example.com",
        },
    )
    assert res.status_code == 201, res.text

    queued = (
        (
            await db_session.execute(
                select(CommunicationMessage).where(
                    CommunicationMessage.to_address == "nuevo@paciente.example.com"
                )
            )
        )
        .scalars()
        .all()
    )
    assert len(queued) == 1
    assert queued[0].template_key == "welcome"
    assert queued[0].status in ("queued", "skipped")


@pytest.mark.asyncio
async def test_nothing_is_queued_when_the_request_rolls_back(
    client: AsyncClient, auth_headers: dict, db_session: AsyncSession, test_clinic
):
    """No welcome message for a patient that was never created."""
    from sqlalchemy import select

    from app.modules.notifications.models import CommunicationMessage
    from app.modules.patients.service import PatientService

    await PatientService.create_patient(
        db_session,
        test_clinic.id,
        {"first_name": "Fantasma", "last_name": "Nunca", "email": "fantasma@paciente.example.com"},
    )
    await db_session.rollback()

    queued = await db_session.scalar(
        select(CommunicationMessage.id).where(
            CommunicationMessage.to_address == "fantasma@paciente.example.com"
        )
    )
    assert queued is None


# ---------------------------------------------------------------------------
# #287 — clinic preferred channel + manual channels (settings API)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_settings_response_includes_channel_fields(
    client: AsyncClient, auth_headers: dict, test_clinic
):
    """GET returns the new clinic-wide channel fields + computed
    available_channels (email only while no WhatsApp adapter is connected)."""
    response = await client.get("/api/v1/notifications/settings", headers=auth_headers)

    assert response.status_code == 200
    data = response.json()["data"]
    assert data["preferred_channel"] == "email"
    assert data["fallback_enabled"] is True
    assert data["manual_channels"] == ["email"]
    assert "email" in data["available_channels"]
    assert "whatsapp" not in data["available_channels"]
    # new types present in the per-type defaults
    for key in ("invoice_sent", "budget_reminder", "recall_reminder"):
        assert key in data["settings"]
    assert data["settings"]["invoice_sent"]["auto_send"] is False
    assert data["settings"]["budget_reminder"]["auto_send"] is True


@pytest.mark.asyncio
async def test_settings_put_preferred_whatsapp_not_available_is_422(
    client: AsyncClient, auth_headers: dict, test_clinic
):
    """Preferred channel must be available for this clinic (Kapso connected)."""
    response = await client.put(
        "/api/v1/notifications/settings",
        json={"preferred_channel": "whatsapp"},
        headers=auth_headers,
    )
    assert response.status_code == 422


@pytest.mark.asyncio
async def test_settings_put_manual_channel_not_available_is_422(
    client: AsyncClient, auth_headers: dict, test_clinic
):
    response = await client.put(
        "/api/v1/notifications/settings",
        json={"manual_channels": ["whatsapp"]},
        headers=auth_headers,
    )
    assert response.status_code == 422


@pytest.mark.asyncio
async def test_settings_put_inserts_preferred_into_manual_channels(
    client: AsyncClient, auth_headers: dict, test_clinic, whatsapp_channel
):
    """Server keeps the invariant preferred ∈ manual_channels when the
    client omits it, so staff can resend on the preferred wire."""
    response = await client.put(
        "/api/v1/notifications/settings",
        json={"preferred_channel": "whatsapp", "manual_channels": ["email"]},
        headers=auth_headers,
    )

    assert response.status_code == 200
    data = response.json()["data"]
    assert data["preferred_channel"] == "whatsapp"
    assert set(data["manual_channels"]) == {"whatsapp", "email"}
    assert "whatsapp" in data["available_channels"]

    # persisted — a plain GET returns the same values
    response = await client.get("/api/v1/notifications/settings", headers=auth_headers)
    data = response.json()["data"]
    assert data["preferred_channel"] == "whatsapp"
    assert set(data["manual_channels"]) == {"whatsapp", "email"}


@pytest.mark.asyncio
async def test_new_preference_rows_default_whatsapp_enabled(
    client: AsyncClient, auth_headers: dict, test_patient
):
    """Bug 11: WhatsApp is opt-out like email — new rows default enabled."""
    response = await client.get(
        f"/api/v1/notifications/preferences/patient/{test_patient.id}",
        headers=auth_headers,
    )
    assert response.status_code == 200
    assert response.json()["data"]["whatsapp_enabled"] is True


# ---------------------------------------------------------------------------
# #287 — manual send with explicit channels
# ---------------------------------------------------------------------------


async def _phone_only_patient(db_session: AsyncSession, clinic_id):
    from uuid import uuid4

    from app.modules.patients.models import Patient

    patient = Patient(
        id=uuid4(),
        clinic_id=clinic_id,
        first_name="Solo",
        last_name="Telefono",
        phone="+34600000001",
    )
    db_session.add(patient)
    await db_session.commit()
    return patient


@pytest.mark.asyncio
async def test_manual_send_whatsapp_phone_only_patient_is_not_400(
    client: AsyncClient,
    auth_headers: dict,
    db_session: AsyncSession,
    test_clinic,
    whatsapp_channel,
):
    """A phone-only patient must not 400 on a WhatsApp send. Without an
    approved HSM the outbox row is an explicit skip on the WhatsApp wire."""
    patient = await _phone_only_patient(db_session, test_clinic.id)
    # clinic prefers WhatsApp so the skip row is labeled with that channel
    put = await client.put(
        "/api/v1/notifications/settings",
        json={"preferred_channel": "whatsapp"},
        headers=auth_headers,
    )
    assert put.status_code == 200

    response = await client.post(
        "/api/v1/notifications/send",
        json={
            "notification_type": "welcome",
            "patient_id": str(patient.id),
            "channels": ["whatsapp"],
        },
        headers=auth_headers,
    )

    assert response.status_code == 200
    data = response.json()["data"]
    assert data["success"] is False  # no approved HSM → explicit skip, not 400
    assert data["log_id"] is not None

    from sqlalchemy import select

    from app.modules.notifications.models import CommunicationMessage

    row = (
        await db_session.execute(
            select(CommunicationMessage).where(CommunicationMessage.id == data["log_id"])
        )
    ).scalar_one()
    assert row.status == "skipped"
    assert row.error_message == "no_viable_channel"
    assert row.channel == "whatsapp"


@pytest.mark.asyncio
async def test_manual_send_whatsapp_with_approved_hsm_queues(
    client: AsyncClient,
    auth_headers: dict,
    db_session: AsyncSession,
    test_clinic,
    whatsapp_channel,
):
    """With Kapso connected and an approved HSM, the same phone-only send
    queues a WhatsApp message addressed to the patient's phone."""
    patient = await _phone_only_patient(db_session, test_clinic.id)
    db_session.add(
        NotificationTemplate(
            clinic_id=test_clinic.id,
            channel="whatsapp",
            template_key="welcome",
            # Matches notifications.service.DEFAULT_COMMUNICATION_LOCALE
            # ("en", corrected 2026-12-19) — test_clinic sets no explicit
            # communication_language.
            locale="en",
            provider_template_name="hsm_welcome",
            provider_template_status="approved",
            is_system=False,
        )
    )
    await db_session.commit()

    response = await client.post(
        "/api/v1/notifications/send",
        json={
            "notification_type": "welcome",
            "patient_id": str(patient.id),
            "channels": ["whatsapp"],
        },
        headers=auth_headers,
    )

    assert response.status_code == 200
    data = response.json()["data"]
    assert data["success"] is True

    from sqlalchemy import select

    from app.modules.notifications.models import CommunicationMessage

    row = (
        await db_session.execute(
            select(CommunicationMessage).where(CommunicationMessage.id == data["log_id"])
        )
    ).scalar_one()
    assert row.status == "queued"
    assert row.channel == "whatsapp"
    assert row.to_address == patient.phone


@pytest.mark.asyncio
async def test_manual_send_without_channels_keeps_email_behaviour(
    client: AsyncClient,
    auth_headers: dict,
    db_session: AsyncSession,
    test_clinic,
):
    """Legacy path: no channels field ⇒ email recipient still required."""
    patient = await _phone_only_patient(db_session, test_clinic.id)

    response = await client.post(
        "/api/v1/notifications/send",
        json={"notification_type": "welcome", "patient_id": str(patient.id)},
        headers=auth_headers,
    )
    assert response.status_code == 400


# ============================================================================
# GitHub #52 (DF-51 · B25): explicit scheduled_at + cancellation
# ============================================================================


@pytest.mark.asyncio
async def test_manual_send_with_scheduled_at_queues_for_the_future_not_now(
    client: AsyncClient, auth_headers: dict, db_session: AsyncSession, test_patient
):
    response = await client.post(
        "/api/v1/notifications/send",
        json={
            "notification_type": "welcome",
            "patient_id": str(test_patient.id),
            "scheduled_at": "2030-06-15T10:00:00Z",
        },
        headers=auth_headers,
    )
    assert response.status_code == 200
    data = response.json()["data"]
    assert data["success"] is True
    assert data["scheduled_at"] is not None
    assert data["scheduled_at"].startswith("2030-06-15T10:00:00")

    from app.modules.notifications.models import CommunicationMessage

    row = (
        await db_session.execute(
            select(CommunicationMessage).where(CommunicationMessage.id == data["log_id"])
        )
    ).scalar_one()
    assert row.status == "queued"
    assert row.next_attempt_at == datetime(2030, 6, 15, 10, 0, tzinfo=UTC)


@pytest.mark.asyncio
async def test_manual_send_without_scheduled_at_reports_no_schedule(
    client: AsyncClient, auth_headers: dict, test_patient
):
    """The existing "send now" contract is unaffected -- scheduled_at is
    None in the response, matching every caller before this change."""
    response = await client.post(
        "/api/v1/notifications/send",
        json={"notification_type": "welcome", "patient_id": str(test_patient.id)},
        headers=auth_headers,
    )
    assert response.status_code == 200
    data = response.json()["data"]
    assert data["success"] is True
    assert data["scheduled_at"] is None


@pytest.mark.asyncio
async def test_cancel_scheduled_endpoint_cancels_a_queued_message(
    client: AsyncClient, auth_headers: dict, test_patient
):
    send = await client.post(
        "/api/v1/notifications/send",
        json={
            "notification_type": "welcome",
            "patient_id": str(test_patient.id),
            "scheduled_at": "2030-06-15T10:00:00Z",
        },
        headers=auth_headers,
    )
    log_id = send.json()["data"]["log_id"]

    response = await client.post(
        f"/api/v1/notifications/logs/{log_id}/cancel-scheduled",
        headers=auth_headers,
    )
    assert response.status_code == 200
    data = response.json()["data"]
    assert data["status"] == "skipped"
    assert data["error_message"] == "cancelled_before_send"


@pytest.mark.asyncio
async def test_cancel_scheduled_endpoint_404s_for_unknown_message(
    client: AsyncClient, auth_headers: dict, test_clinic
):
    response = await client.post(
        f"/api/v1/notifications/logs/{uuid4()}/cancel-scheduled",
        headers=auth_headers,
    )
    assert response.status_code == 404


@pytest.mark.asyncio
async def test_cancel_scheduled_endpoint_409s_for_an_already_sent_message(
    client: AsyncClient, auth_headers: dict, db_session: AsyncSession, test_patient
):
    send = await client.post(
        "/api/v1/notifications/send",
        json={"notification_type": "welcome", "patient_id": str(test_patient.id)},
        headers=auth_headers,
    )
    log_id = send.json()["data"]["log_id"]

    from app.modules.notifications.models import CommunicationMessage

    row = (
        await db_session.execute(
            select(CommunicationMessage).where(CommunicationMessage.id == log_id)
        )
    ).scalar_one()
    row.status = "sent"
    await db_session.commit()

    response = await client.post(
        f"/api/v1/notifications/logs/{log_id}/cancel-scheduled",
        headers=auth_headers,
    )
    assert response.status_code == 409


# ============================================================================
# GitHub #54 (DF-53 · B33): per-notification-type channel routing
# ============================================================================


@pytest.mark.asyncio
async def test_settings_put_channel_order_rejects_sms(
    client: AsyncClient, auth_headers: dict, test_clinic
):
    response = await client.put(
        "/api/v1/notifications/settings",
        json={"settings": {"invoice_sent": {"channel_order": ["sms", "email"]}}},
        headers=auth_headers,
    )
    assert response.status_code == 422


@pytest.mark.asyncio
async def test_settings_put_channel_order_rejects_an_unavailable_channel(
    client: AsyncClient, auth_headers: dict, test_clinic
):
    """whatsapp isn't connected for this clinic -- same 422 convention as
    preferred_channel/manual_channels above."""
    response = await client.put(
        "/api/v1/notifications/settings",
        json={"settings": {"invoice_sent": {"channel_order": ["whatsapp"]}}},
        headers=auth_headers,
    )
    assert response.status_code == 422


@pytest.mark.asyncio
async def test_settings_put_channel_order_accepts_email_and_preserves_other_keys(
    client: AsyncClient, auth_headers: dict, test_clinic
):
    """Setting channel_order for one type must not clobber that type's
    other settings (auto_send/enabled) -- the existing per-type merge."""
    response = await client.put(
        "/api/v1/notifications/settings",
        json={"settings": {"invoice_sent": {"channel_order": ["email"]}}},
        headers=auth_headers,
    )
    assert response.status_code == 200
    data = response.json()["data"]
    assert data["settings"]["invoice_sent"]["channel_order"] == ["email"]
    assert "auto_send" in data["settings"]["invoice_sent"]


@pytest.mark.asyncio
async def test_manual_send_routes_through_the_per_type_channel_override(
    client: AsyncClient, auth_headers: dict, db_session: AsyncSession, test_clinic, whatsapp_channel
):
    """End-to-end via the real HTTP settings + send endpoints: the
    clinic's own default is email, but invoice_sent is overridden to
    whatsapp -- confirms #54 is reachable from the actual API surface,
    not just the gateway function directly."""
    patient = await _phone_only_patient(db_session, test_clinic.id)

    from app.modules.notifications.models import NotificationTemplate

    db_session.add(
        NotificationTemplate(
            clinic_id=test_clinic.id,
            channel="whatsapp",
            template_key="invoice_sent",
            locale="en",
            provider_template_name="hsm_invoice",
            provider_template_status="approved",
            is_system=False,
        )
    )
    await db_session.commit()

    settings_put = await client.put(
        "/api/v1/notifications/settings",
        json={"settings": {"invoice_sent": {"channel_order": ["whatsapp"]}}},
        headers=auth_headers,
    )
    assert settings_put.status_code == 200

    response = await client.post(
        "/api/v1/notifications/send",
        json={"notification_type": "invoice_sent", "patient_id": str(patient.id)},
        headers=auth_headers,
    )
    assert response.status_code == 200
    data = response.json()["data"]
    assert data["success"] is True

    from app.modules.notifications.models import CommunicationMessage

    row = (
        await db_session.execute(
            select(CommunicationMessage).where(CommunicationMessage.id == data["log_id"])
        )
    ).scalar_one()
    assert row.channel == "whatsapp"
