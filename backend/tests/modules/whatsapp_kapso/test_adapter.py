"""KapsoAdapter unit tests (Kapso HTTP mocked)."""

from uuid import uuid4

import pytest

from app.core.auth.models import Organization
from app.core.email.encryption import encrypt_password
from app.modules.notifications.channels import Channel, OutboundMessage, SendStatus
from app.modules.whatsapp_kapso import client as kapso_client
from app.modules.whatsapp_kapso.adapter import KapsoAdapter
from app.modules.whatsapp_kapso.models import WhatsappKapsoSettings


async def _give_organization(db, clinic):
    """``test_clinic`` (conftest.py) is built with no ``Organization`` at
    all — a deliberate, documented gap in the *test fixture* only (real
    clinics are never without one, migration 0011). The adapter's
    organization-integrity fail-closed check (platform administration
    foundation, Stage 3) correctly refuses to send for a clinic with no
    ``organization_id`` — a real send test needs a realistic, org-backed
    clinic to actually exercise the send path, not the fail-closed one."""
    org = Organization(id=uuid4(), name="Adapter Test Org")
    db.add(org)
    await db.flush()
    clinic.organization_id = org.id
    await db.commit()
    return org


async def _settings(db, clinic_id):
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


def _msg(clinic_id, *, kind="template", **kw):
    base = dict(
        channel=Channel.WHATSAPP,
        to_address="+34600111222",
        clinic_id=clinic_id,
        template_key="appointment_reminder",
        locale="es",
        context={"patient_name": "Ana"},
        message_kind=kind,
    )
    base.update(kw)
    return OutboundMessage(**base)


@pytest.mark.asyncio
async def test_template_send_returns_wamid(db_session, test_clinic, monkeypatch):
    await _give_organization(db_session, test_clinic)
    await _settings(db_session, test_clinic.id)
    captured = {}

    async def fake_send(api_key, pnid, payload):
        captured["payload"] = payload
        return {"messages": [{"id": "wamid.abc"}]}

    monkeypatch.setattr(kapso_client, "send_message", fake_send)
    res = await KapsoAdapter().send(
        db_session, _msg(test_clinic.id, provider_template_name="recordatorio")
    )
    assert res.status == SendStatus.SENT
    assert res.provider_message_id == "wamid.abc"
    assert captured["payload"]["type"] == "template"
    assert captured["payload"]["template"]["name"] == "recordatorio"


@pytest.mark.asyncio
async def test_session_text_send(db_session, test_clinic, monkeypatch):
    await _give_organization(db_session, test_clinic)
    await _settings(db_session, test_clinic.id)

    async def fake_send(api_key, pnid, payload):
        assert payload["type"] == "text"
        assert payload["text"]["body"] == "Hola, le confirmo"
        return {"messages": [{"id": "wamid.txt"}]}

    monkeypatch.setattr(kapso_client, "send_message", fake_send)
    res = await KapsoAdapter().send(
        db_session, _msg(test_clinic.id, kind="session", body_text="Hola, le confirmo")
    )
    assert res.status == SendStatus.SENT


@pytest.mark.asyncio
async def test_kapso_error_maps_to_failed(db_session, test_clinic, monkeypatch):
    await _give_organization(db_session, test_clinic)
    await _settings(db_session, test_clinic.id)

    async def boom(*a, **k):
        raise kapso_client.KapsoError("Kapso returned HTTP 422: code 131047 outside window")

    monkeypatch.setattr(kapso_client, "send_message", boom)
    res = await KapsoAdapter().send(
        db_session, _msg(test_clinic.id, kind="session", body_text="late")
    )
    assert res.status == SendStatus.FAILED
    assert "131047" in res.error_message


@pytest.mark.asyncio
async def test_template_send_formats_merged_money_parameter(db_session, test_clinic, monkeypatch):
    """CUR-07 (financial architecture program F4): WhatsApp HSM params are
    plain ``str(v)`` substitutions with no Jinja filter chain to catch an
    unformatted number — unlike email. budget_sent's ``total`` must arrive
    as a real formatted currency string, not a bare Python float/str."""
    from decimal import Decimal

    from app.core.utils.currency import format_currency

    await _give_organization(db_session, test_clinic)
    await _settings(db_session, test_clinic.id)
    captured = {}

    async def fake_send(api_key, pnid, payload):
        captured["payload"] = payload
        return {"messages": [{"id": "wamid.money"}]}

    monkeypatch.setattr(kapso_client, "send_message", fake_send)
    msg = _msg(
        test_clinic.id,
        template_key="budget_sent",
        context={"patient_name": "Ana", "budget_number": "PRES-0001", "total": 350.0},
        provider_template_name="budget_sent",
    )
    res = await KapsoAdapter().send(db_session, msg)
    assert res.status == SendStatus.SENT

    params = {
        p["parameter_name"]: p["text"]
        for p in captured["payload"]["template"]["components"][0]["parameters"]
    }
    expected = format_currency(Decimal("350.0"), "USD", locale="es")
    assert params["total"] == expected
    assert params["total"] != "350.0", "a bare, unformatted float must never reach the patient"


@pytest.mark.asyncio
async def test_template_send_formats_bare_amount_parameter_without_symbol(
    db_session, test_clinic, monkeypatch
):
    """payment_recorded's own template already carries a separate
    ``{{currency}}`` placeholder alongside ``{{amount}}`` -- amount must
    be a plain, precision-correct number, not re-prefixed with a symbol
    (which would read "$50.00 USD", duplicating the currency)."""
    from app.core.utils.currency import format_currency_amount

    await _give_organization(db_session, test_clinic)
    await _settings(db_session, test_clinic.id)
    captured = {}

    async def fake_send(api_key, pnid, payload):
        captured["payload"] = payload
        return {"messages": [{"id": "wamid.amount"}]}

    monkeypatch.setattr(kapso_client, "send_message", fake_send)
    msg = _msg(
        test_clinic.id,
        template_key="payment_recorded",
        context={"patient_name": "Ana", "amount": "50.00", "currency": "USD"},
        provider_template_name="payment_recorded",
    )
    res = await KapsoAdapter().send(db_session, msg)
    assert res.status == SendStatus.SENT

    params = {
        p["parameter_name"]: p["text"]
        for p in captured["payload"]["template"]["components"][0]["parameters"]
    }
    assert params["amount"] == format_currency_amount(50.0, "USD", locale="es")
    assert "$" not in params["amount"] and "USD" not in params["amount"]
    assert params["currency"] == "USD"


@pytest.mark.asyncio
async def test_supports_requires_active_settings(db_session, test_clinic):
    adapter = KapsoAdapter()
    assert await adapter.supports(db_session, test_clinic.id) is False
    await _settings(db_session, test_clinic.id)
    assert await adapter.supports(db_session, test_clinic.id) is True
