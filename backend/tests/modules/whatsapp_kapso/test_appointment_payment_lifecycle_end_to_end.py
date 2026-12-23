"""Appointment/payment lifecycle over WhatsApp, truly end-to-end (GitHub
#389 engineering item 4 — "verify appointment reminders, confirmations,
cancellations, rescheduling, and payment notifications end-to-end through
the gateway + adapter").

Unlike ``test_adapter.py`` (calls ``KapsoAdapter.send`` directly) and
``test_template_provisioning.py`` (registry self-validation only), this
file drives the REAL path a live event takes: ``NotificationGateway
.enqueue`` -> ``dispatch_outbox`` -> the REAL ``KapsoAdapter`` -> a mocked
``kapso_client.send_message`` — for every one of the five named lifecycle
types. It proves personalization survives the whole trip and that
``_template_context``'s registry-driven filtering (adapter.py) sends
exactly the declared named parameters on the wire, nothing extra, for
each type independently — not just for one representative type.
"""

from __future__ import annotations

from uuid import uuid4

import pytest

from app.core.auth.models import Organization
from app.core.email.encryption import encrypt_password
from app.modules.notifications.gateway import NotificationGateway
from app.modules.notifications.models import NotificationTemplate
from app.modules.notifications.service import NotificationService
from app.modules.whatsapp_kapso import client as kapso_client
from app.modules.whatsapp_kapso import template_registry
from app.modules.whatsapp_kapso.models import WhatsappKapsoSettings


async def _give_organization(db, clinic):
    org = Organization(id=uuid4(), name="Lifecycle E2E Org")
    db.add(org)
    await db.flush()
    clinic.organization_id = org.id
    await db.commit()
    return org


async def _whatsapp_settings(db, clinic_id):
    s = WhatsappKapsoSettings(
        clinic_id=clinic_id,
        api_key_encrypted=encrypt_password("api-key"),
        phone_number_id="PNID",
        webhook_secret_encrypted=encrypt_password("secret"),
        is_active=True,
    )
    db.add(s)
    await db.commit()
    return s


async def _channel_settings(db, clinic_id):
    settings = await NotificationService.get_or_create_clinic_settings(db, clinic_id)
    settings.preferred_channel = "whatsapp"
    settings.fallback_enabled = False
    settings.manual_channels = ["whatsapp"]
    await db.commit()


async def _approved_template(db, clinic_id, notification_type: str):
    tmpl = NotificationTemplate(
        clinic_id=clinic_id,
        channel="whatsapp",
        template_key=notification_type,
        locale="en",
        provider_template_name=f"{notification_type}_hsm",
        provider_template_status="approved",
        is_system=False,
    )
    db.add(tmpl)
    await db.commit()
    return tmpl


_FULL_CONTEXT = {
    "patient_name": "Jane Smith",
    "professional_name": "Dr. Carter",
    "clinic_name": "Smile Dental Clinic",
    "appointment_date": "2026-12-15",
    "appointment_time": "10:30",
    # Deliberately no decimals — proves real formatting ran (raw
    # passthrough would stay "120", not "120.00") rather than relying on
    # a coincidental match between the raw string and USD's own format.
    "amount": "120",
    "currency": "USD",
    # Deliberately included to prove it's dropped, not forwarded —
    # not declared by ANY of the five specs under test.
    "internal_staff_note": "patient is anxious, use gentle approach",
}


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "notification_type",
    [
        "appointment_confirmation",
        "appointment_reminder",
        "appointment_cancelled",
        "appointment_reschedule",
        "payment_recorded",
    ],
)
async def test_lifecycle_notification_reaches_whatsapp_with_exact_declared_parameters(
    db_session, test_clinic, test_patient, monkeypatch, notification_type
):
    clinic_id = test_patient.clinic_id
    await _give_organization(db_session, test_clinic)
    await _whatsapp_settings(db_session, clinic_id)
    await _channel_settings(db_session, clinic_id)
    await _approved_template(db_session, clinic_id, notification_type)

    captured = {}

    async def fake_send_message(api_key, phone_number_id, payload):
        captured["payload"] = payload
        return {"messages": [{"id": f"wamid.{notification_type}"}]}

    monkeypatch.setattr(kapso_client, "send_message", fake_send_message)

    msg = await NotificationGateway.enqueue(
        db_session,
        clinic_id,
        notification_type,
        context=dict(_FULL_CONTEXT),
        patient_id=test_patient.id,
    )
    assert msg.status == "queued"
    assert msg.channel == "whatsapp"

    attempted = await NotificationGateway.dispatch_outbox(db_session)
    assert attempted == 1

    await db_session.refresh(msg)
    assert msg.status == "sent", msg.error_message

    declared = set(template_registry.parameters_for(notification_type))
    components = captured["payload"]["template"]["components"]
    body_params = next(c for c in components if c["type"] == "body")["parameters"]
    sent_params = {p["parameter_name"] for p in body_params}

    assert sent_params == declared, (
        f"{notification_type}: sent {sent_params}, registry declares {declared}"
    )
    assert "internal_staff_note" not in sent_params

    # Personalization survives the whole trip, not just reaches the filter.
    sent_values = {p["parameter_name"]: p["text"] for p in body_params}
    if "patient_name" in declared:
        assert sent_values["patient_name"] == "Jane Smith"
    if "clinic_name" in declared:
        assert sent_values["clinic_name"] == "Smile Dental Clinic"

    # Money parameters are formatted via the clinic's real currency
    # formatter, never forwarded as a bare raw string.
    if "amount" in declared:
        assert sent_values["amount"] == "120.00"
