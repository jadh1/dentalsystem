"""Duplicate-match + advisory-lock guard in PatientService.create_patient.

PatientService.create_patient is the one authoritative chokepoint every
patient-creation path in the app already calls (manual creation, lead
conversion, CSV import, migration_import's patient mapper). Before this,
it performed zero duplicate detection and had no concurrency guard, so
two concurrent requests creating "the same patient" raced straight
through. This fixes it once, at the shared chokepoint.

``clinic``/``other_clinic`` use ``settings={"country": "ES"}`` because
every phone number below is Spanish-shaped (``+34...``) — a clinic with
no configured country would fall back to "LB" (see
``core/auth/router.py``), under which a bare, un-"+"-prefixed Spanish
local number like the legacy-format test's ``"600 11 12 22"`` would not
parse as valid and the lenient normalizer would just return it
unchanged, breaking that test's premise.
"""

from __future__ import annotations

import asyncio
from datetime import date
from uuid import uuid4

import pytest
import pytest_asyncio
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth.models import Clinic
from app.core.events import event_bus
from app.database import async_session_maker
from app.modules.patients.service import DuplicatePatientError, PatientService


@pytest_asyncio.fixture
async def clinic(db_session: AsyncSession) -> Clinic:
    clinic = Clinic(
        id=uuid4(),
        name="Dup Protection Clinic",
        tax_id=f"B{uuid4().int % 10**8:08d}",
        address={},
        settings={"country": "ES"},
    )
    db_session.add(clinic)
    await db_session.commit()
    return clinic


@pytest_asyncio.fixture
async def other_clinic(db_session: AsyncSession) -> Clinic:
    clinic = Clinic(
        id=uuid4(),
        name="Other Dup Protection Clinic",
        tax_id=f"B{uuid4().int % 10**8:08d}",
        address={},
        settings={"country": "ES"},
    )
    db_session.add(clinic)
    await db_session.commit()
    return clinic


@pytest_asyncio.fixture
async def clinic_id(clinic: Clinic):
    return clinic.id


async def test_create_patient_raises_on_phone_and_name_match(db_session, clinic):
    await PatientService.create_patient(
        db_session,
        clinic.id,
        {"first_name": "Ana", "last_name": "Garcia", "phone": "+34600111222"},
    )
    with pytest.raises(DuplicatePatientError) as exc:
        await PatientService.create_patient(
            db_session,
            clinic.id,
            {"first_name": "Ana", "last_name": "Garcia", "phone": "+34600111222"},
        )
    assert exc.value.match.matched_on == "phone+name"


async def test_same_phone_different_name_is_not_a_duplicate(db_session, clinic):
    """Family members sharing a phone must both be creatable."""
    await PatientService.create_patient(
        db_session,
        clinic.id,
        {"first_name": "Ana", "last_name": "Garcia", "phone": "+34600111222"},
    )
    patient = await PatientService.create_patient(
        db_session,
        clinic.id,
        {"first_name": "Luis", "last_name": "Garcia", "phone": "+34600111222"},
    )
    assert patient.id is not None


async def test_phone_match_against_a_legacy_unnormalized_stored_number(db_session, clinic):
    """Existing records written before this work may not be in E.164 — the
    matcher must still find them, not just newly-normalized rows. Insert
    the "legacy" row directly via the ORM, bypassing create_patient
    entirely — calling create_patient here would normalize the phone on
    the way in (per this task's own new behavior) and defeat the point
    of the test, which is to prove the matcher tolerates a genuinely
    unnormalized stored value such as those already in production."""
    from app.modules.patients.models import Patient

    legacy = Patient(
        clinic_id=clinic.id, first_name="Ana", last_name="Garcia", phone="600 11 12 22"
    )
    db_session.add(legacy)
    await db_session.flush()
    with pytest.raises(DuplicatePatientError) as exc:
        await PatientService.create_patient(
            db_session,
            clinic.id,
            {
                "first_name": "Ana",
                "last_name": "Garcia",
                "phone": "+34600111222",  # same number, E.164
            },
        )
    assert exc.value.match.patient_id == legacy.id


async def test_create_patient_raises_on_email_and_date_of_birth_match(db_session, clinic):
    """Tier 2: email + date_of_birth match on their own, independent of
    phone or name — a different name and a different phone on each side
    must not stop this tier from catching the match (and must not
    accidentally exercise tier 3 instead)."""
    await PatientService.create_patient(
        db_session,
        clinic.id,
        {
            "first_name": "Ana",
            "last_name": "Garcia",
            "phone": "+34600111222",
            "email": "ana@example.com",
            "date_of_birth": date(1990, 5, 1),
        },
    )
    with pytest.raises(DuplicatePatientError) as exc:
        await PatientService.create_patient(
            db_session,
            clinic.id,
            {
                "first_name": "Eva",
                "last_name": "Lopez",
                "phone": "+34699999999",
                "email": "Ana@Example.com",  # case-insensitive match
                "date_of_birth": date(1990, 5, 1),
            },
        )
    assert exc.value.match.matched_on == "email+date_of_birth"


async def test_same_email_different_date_of_birth_is_not_a_duplicate(db_session, clinic):
    """Tier 2 requires both email AND date_of_birth to match. A shared
    email with a different date_of_birth must not itself flag a
    duplicate — and the differing name/phone used here must not trip
    tier 3 either, which is what actually proves tier 2 is the gate."""
    await PatientService.create_patient(
        db_session,
        clinic.id,
        {
            "first_name": "Ana",
            "last_name": "Garcia",
            "phone": "+34600111222",
            "email": "shared@example.com",
            "date_of_birth": date(1990, 5, 1),
        },
    )
    patient = await PatientService.create_patient(
        db_session,
        clinic.id,
        {
            "first_name": "Eva",
            "last_name": "Lopez",
            "phone": "+34699999999",
            "email": "shared@example.com",
            "date_of_birth": date(1985, 1, 1),
        },
    )
    assert patient.id is not None


async def test_differing_national_id_overrides_a_phone_and_name_match(db_session, clinic):
    """An explicit, differing national_id on both sides is evidence of two
    distinct people — must not be flagged a duplicate despite matching
    phone+name."""
    await PatientService.create_patient(
        db_session,
        clinic.id,
        {
            "first_name": "Ana",
            "last_name": "Garcia",
            "phone": "+34600111222",
            "national_id": "11111111A",
        },
    )
    patient = await PatientService.create_patient(
        db_session,
        clinic.id,
        {
            "first_name": "Ana",
            "last_name": "Garcia",
            "phone": "+34600111222",
            "national_id": "22222222B",
        },
    )
    assert patient.id is not None


async def test_allow_duplicate_bypasses_the_check_and_payload_carries_the_override(
    db_session, clinic, monkeypatch
):
    """This module cannot import activity_journal (DAG direction — patients
    is foundational), so the end-to-end "a row actually lands in
    ActivityJournalEntry with the right actor" proof lives in Task 13
    (full HTTP stack, every module's handlers really registered), not
    here. This test only proves the half patients/service.py owns: the
    published event payload carries exactly what that listener needs."""
    existing = await PatientService.create_patient(
        db_session,
        clinic.id,
        {"first_name": "Ana", "last_name": "Garcia", "phone": "+34600111222"},
    )
    actor_id = uuid4()
    published: dict = {}
    original_publish = event_bus.publish

    async def _capture(event_type, data, **kwargs):
        published.update(data)
        return await original_publish(event_type, data, **kwargs)

    monkeypatch.setattr(event_bus, "publish", _capture)

    patient = await PatientService.create_patient(
        db_session,
        clinic.id,
        {"first_name": "Ana", "last_name": "Garcia", "phone": "+34600111222"},
        allow_duplicate=True,
        created_by_user_id=actor_id,
    )

    assert patient.id is not None
    assert published["user_id"] == str(actor_id)
    assert published["duplicate_override_of"] == str(existing.id)
    assert published["duplicate_override_matched_on"] == "phone+name"


async def test_duplicate_match_is_clinic_scoped(db_session, clinic, other_clinic):
    await PatientService.create_patient(
        db_session,
        clinic.id,
        {"first_name": "Ana", "last_name": "Garcia", "phone": "+34600111222"},
    )
    patient = await PatientService.create_patient(
        db_session,
        other_clinic.id,
        {"first_name": "Ana", "last_name": "Garcia", "phone": "+34600111222"},
    )
    assert patient.id is not None


async def test_concurrent_identical_creates_yield_exactly_one_success(clinic_id):
    """Real independent connections, same shape as
    test_admin_lockout_concurrency.py — not asserted by inspection."""

    async def _create():
        async with async_session_maker() as db:
            try:
                p = await PatientService.create_patient(
                    db,
                    clinic_id,
                    {"first_name": "Ana", "last_name": "Garcia", "phone": "+34600111222"},
                )
                await db.commit()
                return ("created", p.id)
            except DuplicatePatientError:
                return ("duplicate", None)

    results = await asyncio.gather(_create(), _create())
    outcomes = [r[0] for r in results]
    assert outcomes.count("created") == 1
    assert outcomes.count("duplicate") == 1
