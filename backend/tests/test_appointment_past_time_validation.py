"""Past-time scheduling: a hard backend rejection (ordinary API path only).

AppointmentService.reject_if_start_in_past() is the one actual
data-integrity gap this session's UI/scheduling investigation found: no
server-side check existed anywhere before this, and the only guard
(window.confirm() in AppointmentModal.vue) gated the frontend only.

Deliberately NOT wired into AppointmentService.create_appointment() /
update_appointment() themselves — migration_import builds its own dict
and calls create_appointment() directly to backfill historical
appointments, which must keep working. The router is where it's called,
so only the ordinary staff-facing API is affected.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth.models import Clinic
from app.modules.agenda.service import AppointmentService

LIMA = ZoneInfo("America/Lima")  # UTC-5, no DST
TOKYO = ZoneInfo("Asia/Tokyo")  # UTC+9, no DST


async def _clinic(db: AsyncSession, timezone: str) -> UUID:
    clinic = Clinic(
        id=uuid4(),
        name=f"Test Clinic {timezone}",
        tax_id=f"B{uuid4().hex[:8]}",
        timezone=timezone,
        settings={},
    )
    db.add(clinic)
    await db.flush()
    return clinic.id


@pytest.mark.asyncio
async def test_rejects_a_naive_clinic_local_time_already_past(db_session: AsyncSession) -> None:
    clinic_id = await _clinic(db_session, "America/Lima")
    now_lima = datetime.now(UTC).astimezone(LIMA)
    past_naive = (now_lima - timedelta(hours=1)).replace(tzinfo=None)

    with pytest.raises(ValueError, match="past"):
        await AppointmentService.reject_if_start_in_past(db_session, clinic_id, past_naive)


@pytest.mark.asyncio
async def test_allows_a_naive_clinic_local_time_in_the_future(db_session: AsyncSession) -> None:
    clinic_id = await _clinic(db_session, "America/Lima")
    now_lima = datetime.now(UTC).astimezone(LIMA)
    future_naive = (now_lima + timedelta(hours=1)).replace(tzinfo=None)

    await AppointmentService.reject_if_start_in_past(db_session, clinic_id, future_naive)


@pytest.mark.asyncio
async def test_compares_in_the_clinic_timezone_not_server_utc(db_session: AsyncSession) -> None:
    """Same invariant as the Lima tests above, but for a clinic *ahead*
    of UTC (Tokyo, UTC+9) — confirms the offset direction isn't
    hardcoded/accidentally only correct for behind-UTC zones.
    """
    clinic_id = await _clinic(db_session, "Asia/Tokyo")
    now_tokyo = datetime.now(UTC).astimezone(TOKYO)

    future_naive = (now_tokyo + timedelta(hours=1)).replace(tzinfo=None)
    await AppointmentService.reject_if_start_in_past(db_session, clinic_id, future_naive)

    past_naive = (now_tokyo - timedelta(hours=1)).replace(tzinfo=None)
    with pytest.raises(ValueError, match="past"):
        await AppointmentService.reject_if_start_in_past(db_session, clinic_id, past_naive)


@pytest.mark.asyncio
async def test_migration_import_style_direct_service_call_is_unaffected(
    db_session: AsyncSession,
) -> None:
    """migration_import/mappers/appointment.py builds its own dict and
    calls AppointmentService.create_appointment() directly — the
    past-time check must not be reachable from there, since backfilling
    years of historical appointments from another system is exactly the
    legitimate case this must never block.
    """
    from app.core.auth.models import User
    from app.core.auth.service import hash_password
    from app.modules.agenda.models import Cabinet
    from app.modules.patients.models import Patient

    clinic_id = await _clinic(db_session, "America/Lima")
    cabinet = Cabinet(id=uuid4(), clinic_id=clinic_id, name="Room 1", color="#000000")
    patient = Patient(
        id=uuid4(), clinic_id=clinic_id, first_name="Historical", last_name="Patient"
    )
    professional = User(
        id=uuid4(),
        email=f"dentist-{uuid4().hex[:8]}@test.clinic",
        password_hash=hash_password("TestPass1234"),
        first_name="Historical",
        last_name="Dentist",
        is_active=True,
    )
    db_session.add_all([cabinet, patient, professional])
    await db_session.flush()

    long_past = datetime(2015, 1, 1, 10, 0, 0)
    data = {
        "patient_id": patient.id,
        "professional_id": professional.id,
        "start_time": long_past,
        "end_time": long_past + timedelta(minutes=30),
        "cabinet_id": cabinet.id,
    }

    # No AppointmentService.reject_if_start_in_past() call anywhere in
    # create_appointment()'s own body — this must succeed.
    appointment = await AppointmentService.create_appointment(db_session, clinic_id, data)
    assert appointment.id is not None
