"""BSUID-aware identity resolution for phone-optional inbound payloads."""

from __future__ import annotations

import json

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.notifications.models import CommunicationMessage
from app.modules.whatsapp_kapso.models import WhatsappContactIdentity
from app.modules.whatsapp_kapso.service import KapsoService


@pytest.mark.asyncio
async def test_bsuid_only_payload_creates_unlinked_identity_row(
    db_session: AsyncSession, test_patient
):
    payload = {
        "message": {
            "id": "wamid.bsuid.1",
            # no "from" — phone omitted per Kapso's documented BSUID shape
            "from_user_id": "bsuid-abc123",
            "type": "text",
            "text": {"body": "hi from username-only contact"},
            "kapso": {"direction": "inbound"},
        }
    }
    raw = json.dumps(payload).encode()
    event = await KapsoService.stage_event(db_session, test_patient.clinic_id, raw, {})
    await db_session.commit()

    processed = await KapsoService.process_staged_events(db_session)
    assert processed == 1
    await db_session.refresh(event)
    assert event.status == "done"  # never rejected for a missing phone

    identity = (
        await db_session.execute(
            select(WhatsappContactIdentity).where(
                WhatsappContactIdentity.clinic_id == test_patient.clinic_id,
                WhatsappContactIdentity.business_scoped_user_id == "bsuid-abc123",
            )
        )
    ).scalar_one()
    assert identity.patient_id is None  # unlinked, never auto-merged

    msg = (
        await db_session.execute(
            select(CommunicationMessage).where(CommunicationMessage.dedup_key == "wamid.bsuid.1")
        )
    ).scalar_one()
    assert msg.patient_id is None
    assert msg.to_address == "bsuid-abc123"


@pytest.mark.asyncio
async def test_phone_and_bsuid_both_present_prefers_phone_path(
    db_session: AsyncSession, test_patient
):
    """When a phone IS present, the existing proven phone-matching path is
    used unchanged — the identity table only matters when phone is absent."""
    payload = {
        "message": {
            "id": "wamid.bsuid.2",
            "from": test_patient.phone,
            "from_user_id": "bsuid-def456",
            "type": "text",
            "text": {"body": "hi, identified both ways"},
            "kapso": {"direction": "inbound"},
        }
    }
    raw = json.dumps(payload).encode()
    event = await KapsoService.stage_event(db_session, test_patient.clinic_id, raw, {})
    await db_session.commit()
    await KapsoService.process_staged_events(db_session)
    await db_session.refresh(event)
    assert event.status == "done"

    msg = (
        await db_session.execute(
            select(CommunicationMessage).where(CommunicationMessage.dedup_key == "wamid.bsuid.2")
        )
    ).scalar_one()
    assert msg.patient_id == test_patient.id
    assert msg.to_address == test_patient.phone


@pytest.mark.asyncio
async def test_identity_changed_event_does_not_auto_merge_patients(
    db_session: AsyncSession, test_patient
):
    """The reconciliation event links identifiers to each other — it must
    never attach a patient_id on its own."""
    payload = {
        "type": "whatsapp.contact.identity_changed",
        "data": {"business_scoped_user_id": "bsuid-ghi789", "phone_number": test_patient.phone},
    }
    raw = json.dumps(payload).encode()
    event = await KapsoService.stage_event(db_session, test_patient.clinic_id, raw, {})
    await db_session.commit()
    await KapsoService.process_staged_events(db_session)
    await db_session.refresh(event)
    assert event.status == "done"

    identity = (
        await db_session.execute(
            select(WhatsappContactIdentity).where(
                WhatsappContactIdentity.clinic_id == test_patient.clinic_id,
                WhatsappContactIdentity.business_scoped_user_id == "bsuid-ghi789",
            )
        )
    ).scalar_one()
    assert identity.phone_number == test_patient.phone
    assert identity.patient_id is None  # linking identifiers != merging patients
