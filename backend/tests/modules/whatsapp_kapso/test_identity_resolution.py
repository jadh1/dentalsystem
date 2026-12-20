"""BSUID-aware identity resolution for phone-optional inbound payloads."""

from __future__ import annotations

import json
from uuid import uuid4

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


# --------------------------------------------------------------------------- #
# Shared phone numbers must never be misattributed (GitHub #119, DF-116).
# Full staged-event -> processor integration, not just the unit-level
# resolver tests in test_notifications_gateway.py.
# --------------------------------------------------------------------------- #
def _inbound_item(wamid: str, from_phone: str, body: str) -> dict:
    return {
        "message": {
            "id": wamid,
            "from": from_phone,
            "type": "text",
            "text": {"body": body},
            "kapso": {"direction": "inbound", "content": body},
        }
    }


async def _sibling_patient(db_session: AsyncSession, clinic_id, *, phone, first_name):
    from app.modules.patients.models import Patient

    patient = Patient(
        id=uuid4(),
        clinic_id=clinic_id,
        first_name=first_name,
        last_name="Family",
        phone=phone,
    )
    db_session.add(patient)
    await db_session.commit()
    return patient


@pytest.mark.asyncio
async def test_shared_exact_phone_number_lands_unassigned_not_misattributed(
    db_session: AsyncSession, test_patient
):
    """Two family members sharing one WhatsApp number: an inbound reply
    must land with patient_id=None and both candidates recorded — never
    arbitrarily attached to whichever row the old `scalar_one_or_none()`
    happened to raise on (it would have crashed the whole tick)."""
    sibling = await _sibling_patient(
        db_session, test_patient.clinic_id, phone=test_patient.phone, first_name="Sibling"
    )

    item = _inbound_item("wamid.df116.shared", test_patient.phone, "hola de la familia")
    raw = json.dumps(item).encode()
    event = await KapsoService.stage_event(db_session, test_patient.clinic_id, raw, {})
    await db_session.commit()

    processed = await KapsoService.process_staged_events(db_session)
    assert processed == 1
    await db_session.refresh(event)
    assert event.status == "done"  # never crashes on the shared number

    msg = (
        await db_session.execute(
            select(CommunicationMessage).where(
                CommunicationMessage.dedup_key == "wamid.df116.shared"
            )
        )
    ).scalar_one()
    assert msg.patient_id is None
    assert set(msg.ambiguous_candidate_ids) == {str(test_patient.id), str(sibling.id)}


@pytest.mark.asyncio
async def test_differently_formatted_suffix_collision_lands_unassigned(
    db_session: AsyncSession, test_clinic
):
    """Two distinct, differently-formatted numbers that only collide on
    their last 9 digits — the old `.first()` with no ORDER BY picked one
    arbitrarily. Must land unassigned with both candidates instead."""
    from app.modules.patients.models import Patient

    a = Patient(
        id=uuid4(),
        clinic_id=test_clinic.id,
        first_name="A",
        last_name="Suffix",
        phone="+34600111222",
    )
    b = Patient(
        id=uuid4(),
        clinic_id=test_clinic.id,
        first_name="B",
        last_name="Suffix",
        phone="0034600111222",
    )
    db_session.add_all([a, b])
    await db_session.commit()

    item = _inbound_item("wamid.df116.suffix", "600111222", "hola")
    raw = json.dumps(item).encode()
    await KapsoService.stage_event(db_session, test_clinic.id, raw, {})
    await db_session.commit()
    await KapsoService.process_staged_events(db_session)

    msg = (
        await db_session.execute(
            select(CommunicationMessage).where(
                CommunicationMessage.dedup_key == "wamid.df116.suffix"
            )
        )
    ).scalar_one()
    assert msg.patient_id is None
    assert set(msg.ambiguous_candidate_ids) == {str(a.id), str(b.id)}


@pytest.mark.asyncio
async def test_stop_from_shared_number_never_opts_out_an_arbitrary_sibling(
    db_session: AsyncSession, test_patient
):
    """Respect address-level opt-out without selecting a patient
    arbitrarily (#119's own acceptance criterion): a STOP from a shared
    number must be recorded as an opt-out keyword, but must not flip
    `do_not_contact` on either sibling until a human resolves it."""
    sibling = await _sibling_patient(
        db_session, test_patient.clinic_id, phone=test_patient.phone, first_name="Sibling"
    )

    item = _inbound_item("wamid.df116.stop", test_patient.phone, "STOP")
    raw = json.dumps(item).encode()
    await KapsoService.stage_event(db_session, test_patient.clinic_id, raw, {})
    await db_session.commit()
    await KapsoService.process_staged_events(db_session)

    msg = (
        await db_session.execute(
            select(CommunicationMessage).where(CommunicationMessage.dedup_key == "wamid.df116.stop")
        )
    ).scalar_one()
    assert msg.is_opt_out_keyword is True
    assert msg.patient_id is None

    await db_session.refresh(test_patient)
    await db_session.refresh(sibling)
    assert test_patient.do_not_contact is False
    assert sibling.do_not_contact is False


@pytest.mark.asyncio
async def test_shared_number_resolution_never_leaks_across_clinics(
    db_session: AsyncSession, test_patient
):
    """A same-number patient in a DIFFERENT clinic must never appear as a
    candidate, and must not affect this clinic's own (here, unambiguous)
    resolution."""
    from app.core.auth.models import Clinic

    other_clinic = Clinic(
        id=uuid4(),
        name="Other Clinic DF116 Kapso",
        tax_id="B77777771",
        address={"street": "Otra", "city": "Madrid"},
        settings={"slot_duration_min": 15},
    )
    db_session.add(other_clinic)
    await db_session.commit()
    await _sibling_patient(
        db_session, other_clinic.id, phone=test_patient.phone, first_name="StrangerOtherClinic"
    )

    item = _inbound_item("wamid.df116.crossclinic", test_patient.phone, "hola")
    raw = json.dumps(item).encode()
    await KapsoService.stage_event(db_session, test_patient.clinic_id, raw, {})
    await db_session.commit()
    await KapsoService.process_staged_events(db_session)

    msg = (
        await db_session.execute(
            select(CommunicationMessage).where(
                CommunicationMessage.dedup_key == "wamid.df116.crossclinic"
            )
        )
    ).scalar_one()
    assert msg.patient_id == test_patient.id  # unambiguous within this clinic
