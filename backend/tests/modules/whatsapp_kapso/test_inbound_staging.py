"""Durable inbound webhook staging (Phase A) + the processor job (Phase B)."""

from __future__ import annotations

import hashlib
import hmac
import json
from uuid import uuid4

import pytest
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth.models import Clinic
from app.core.email.encryption import encrypt_password
from app.modules.notifications.models import CommunicationMessage
from app.modules.whatsapp_kapso.models import WhatsappKapsoInboundEvent, WhatsappKapsoSettings
from app.modules.whatsapp_kapso.service import KapsoService

WEBHOOK = "/api/v1/whatsapp_kapso/webhook"


async def _second_clinic(db: AsyncSession) -> Clinic:
    clinic = Clinic(
        id=uuid4(),
        name="Second Test Clinic",
        tax_id="B87654321",
        address={"street": "Other St", "city": "Barcelona"},
        settings={"slot_duration_min": 15},
    )
    db.add(clinic)
    await db.commit()
    return clinic


async def _settings(db, clinic_id, *, pnid, secret):
    row = WhatsappKapsoSettings(
        clinic_id=clinic_id,
        api_key_encrypted=encrypt_password("k"),
        phone_number_id=pnid,
        webhook_secret_encrypted=encrypt_password(secret),
        is_active=True,
    )
    db.add(row)
    await db.commit()
    return row


def _signed(payload: dict, secret: str) -> tuple[bytes, str]:
    raw = json.dumps(payload).encode()
    sig = hmac.new(secret.encode(), raw, hashlib.sha256).hexdigest()
    return raw, sig


async def _staged_rows(db: AsyncSession, clinic_id) -> list[WhatsappKapsoInboundEvent]:
    return (
        (
            await db.execute(
                select(WhatsappKapsoInboundEvent).where(
                    WhatsappKapsoInboundEvent.clinic_id == clinic_id
                )
            )
        )
        .scalars()
        .all()
    )


@pytest.mark.asyncio
async def test_webhook_stages_event_and_returns_200(
    client: AsyncClient, db_session: AsyncSession, test_patient
):
    await _settings(db_session, test_patient.clinic_id, pnid="STAGE1", secret="s1")
    payload = {
        "phone_number_id": "STAGE1",
        "message": {
            "id": "wamid.stage.1",
            "from": test_patient.phone,
            "type": "text",
            "text": {"body": "hola"},
            "kapso": {"direction": "inbound", "content": "hola"},
        },
    }
    raw, sig = _signed(payload, "s1")
    resp = await client.post(WEBHOOK, content=raw, headers={"X-Webhook-Signature": sig})
    assert resp.status_code == 200

    rows = await _staged_rows(db_session, test_patient.clinic_id)
    assert len(rows) == 1
    assert rows[0].raw_body == raw
    # Post-cutover the webhook only ever stages — "done" would mean a
    # scheduler tick happened to race in between the POST and this
    # assertion (possible under a real scheduler, not under this client).
    assert rows[0].status in ("pending", "done")


@pytest.mark.asyncio
async def test_invalid_signature_returns_401_not_staged(
    client: AsyncClient, db_session: AsyncSession, test_clinic
):
    await _settings(db_session, test_clinic.id, pnid="STAGE2", secret="realsecret")
    payload = {
        "phone_number_id": "STAGE2",
        "message": {"id": "x", "kapso": {"direction": "inbound"}},
    }
    raw = json.dumps(payload).encode()
    resp = await client.post(WEBHOOK, content=raw, headers={"X-Webhook-Signature": "deadbeef"})
    assert resp.status_code == 401

    rows = await _staged_rows(db_session, test_clinic.id)
    assert rows == []


@pytest.mark.asyncio
async def test_db_unavailable_at_request_time_surfaces_5xx(
    client: AsyncClient, db_session: AsyncSession, test_clinic, monkeypatch
):
    """A genuine inability to receive the event must surface as a failure —
    letting Kapso's own retry (+10s/+40s) absorb a transient outage is the
    correct behavior, not swallowing it into a fake 200."""
    await _settings(db_session, test_clinic.id, pnid="STAGE3", secret="s3")

    async def _boom(*args, **kwargs):
        raise RuntimeError("database unavailable")

    monkeypatch.setattr(KapsoService, "stage_event", _boom)

    payload = {
        "phone_number_id": "STAGE3",
        "message": {"id": "x", "kapso": {"direction": "inbound"}},
    }
    raw, sig = _signed(payload, "s3")
    # The test client re-raises an unhandled exception rather than turning
    # it into a response (ASGI servers like Uvicorn do that translation in
    # production) — what matters here, at our own code's boundary, is that
    # nothing catches this and returns a fake 200.
    with pytest.raises(RuntimeError, match="database unavailable"):
        await client.post(WEBHOOK, content=raw, headers={"X-Webhook-Signature": sig})

    rows = await _staged_rows(db_session, test_clinic.id)
    assert rows == []


@pytest.mark.asyncio
async def test_processor_picks_up_staged_row_and_marks_done(db_session: AsyncSession, test_patient):
    settings = await _settings(db_session, test_patient.clinic_id, pnid="STAGE4", secret="s4")
    payload = {
        "phone_number_id": settings.phone_number_id,
        "message": {
            "id": "wamid.stage.4",
            "from": test_patient.phone,
            "type": "text",
            "text": {"body": "proc me"},
            "kapso": {"direction": "inbound", "content": "proc me"},
        },
    }
    raw = json.dumps(payload).encode()
    event = await KapsoService.stage_event(db_session, test_patient.clinic_id, raw, {})
    await db_session.commit()

    processed = await KapsoService.process_staged_events(db_session)
    assert processed == 1

    await db_session.refresh(event)
    assert event.status == "done"
    assert event.processed_at is not None

    msg = (
        await db_session.execute(
            select(CommunicationMessage).where(CommunicationMessage.dedup_key == "wamid.stage.4")
        )
    ).scalar_one()
    assert msg.patient_id == test_patient.id


@pytest.mark.asyncio
async def test_processor_down_leaves_rows_safely_pending(db_session: AsyncSession, test_patient):
    raw = json.dumps({"phone_number_id": "whatever", "message": {}}).encode()
    event = await KapsoService.stage_event(db_session, test_patient.clinic_id, raw, {})
    await db_session.commit()

    # No tick run — the row must still be exactly where staging left it.
    await db_session.refresh(event)
    assert event.status == "pending"
    assert event.attempts == 0


@pytest.mark.asyncio
async def test_poisoned_row_isolated_marked_failed_with_attempts_incremented(
    db_session: AsyncSession, test_patient, monkeypatch
):
    other_clinic = await _second_clinic(db_session)
    raw = json.dumps({"message": {"id": "ok", "kapso": {"direction": "inbound"}}}).encode()
    good_event = await KapsoService.stage_event(db_session, other_clinic.id, raw, {})
    bad_event = await KapsoService.stage_event(db_session, test_patient.clinic_id, raw, {})
    await db_session.commit()

    real_process_item = KapsoService._process_item

    async def _poisoned(db, clinic_id, item, headers):
        if clinic_id == test_patient.clinic_id:
            raise RuntimeError("boom")
        return await real_process_item(db, clinic_id, item, headers)

    monkeypatch.setattr(KapsoService, "_process_item", staticmethod(_poisoned))

    processed = await KapsoService.process_staged_events(db_session)
    assert processed == 2

    await db_session.refresh(good_event)
    await db_session.refresh(bad_event)
    assert good_event.status == "done"
    assert bad_event.status == "failed"
    assert bad_event.attempts == 1
    assert "boom" in (bad_event.error_message or "")
