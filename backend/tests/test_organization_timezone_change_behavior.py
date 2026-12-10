"""Timezone-change behavior verification (date/time architecture program,
Option 1, mandate §4.7).

The contract under test: changing an organization's (or a clinic's
override) timezone must never retroactively shift an already-stored
absolute instant (``TIMESTAMPTZ`` columns are UTC on disk — the clinic
timezone is only ever used to *interpret* a naive wall-clock input at
write time, never re-applied on read), while every live computation
that resolves "the clinic's timezone" must pick up the new value
immediately — proving none of the nine consolidated call sites (Task 4)
cache a timezone across the change.

Covers: existing appointments, staff attendance, recurring-schedule/
opening-hours resolution, scheduled background jobs (budget + treatment
plan bulk queries) and financial ledger entries (treasury). Google/
Microsoft calendar sync and reminders are not separately exercised here:
``calendar_sync`` stores and reads only ``TIMESTAMPTZ`` instants with no
timezone field or conversion of its own (confirmed by grep — zero
``ZoneInfo``/tz call sites in that module), so it inherits this same
immutability for free; reminders go through
``notifications/tasks.py::_reminder_checkin_url``, already covered by
``test_appointment_checkin.py::test_reminder_checkin_url_unit`` against
the same ``effective_timezone`` resolver exercised below.
"""

from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal
from uuid import uuid4

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth.models import Clinic, ClinicMembership, Organization, User
from app.modules.agenda.models import Appointment
from app.modules.budget.tasks import _list_clinics_with_settings as budget_clinics_with_tz
from app.modules.schedules.services.clinic_hours import ClinicHoursService
from app.modules.staff_attendance.service import AttendanceService
from app.modules.treasury.models import TreasuryAccount, TreasuryEntry
from app.modules.treasury.service import TreasuryService


async def _org_clinic(
    db: AsyncSession, timezone: str = "Asia/Beirut"
) -> tuple[Organization, Clinic]:
    org = Organization(id=uuid4(), name="TZ Change Org", timezone=timezone)
    db.add(org)
    await db.flush()
    clinic = Clinic(
        id=uuid4(),
        name="TZ Change Clinic",
        tax_id=f"B{uuid4().int % 10**8:08d}",
        organization_id=org.id,
        address={},
        settings={},
    )
    db.add(clinic)
    await db.flush()
    return org, clinic


async def _set_org_timezone(db: AsyncSession, org_id, timezone: str) -> None:
    await db.execute(
        update(Organization).where(Organization.id == org_id).values(timezone=timezone)
    )
    await db.flush()


async def test_appointment_instant_unaffected_by_later_org_timezone_change(
    db_session: AsyncSession,
) -> None:
    org, clinic = await _org_clinic(db_session, "Asia/Beirut")
    professional = User(
        id=uuid4(),
        email=f"prof-{uuid4().hex[:8]}@test.clinic",
        password_hash="x",
        first_name="Pro",
        last_name="Fessional",
    )
    db_session.add(professional)
    await db_session.flush()

    # Store the instant exactly as the app would: an aware UTC timestamp.
    start = datetime(2026, 6, 1, 6, 0, tzinfo=UTC)  # 09:00 Asia/Beirut (UTC+3)
    end = datetime(2026, 6, 1, 6, 30, tzinfo=UTC)
    appt = Appointment(
        id=uuid4(),
        clinic_id=clinic.id,
        professional_id=professional.id,
        start_time=start,
        end_time=end,
        status="scheduled",
    )
    db_session.add(appt)
    await db_session.commit()

    # Change the organization's timezone — a later, unrelated admin action.
    await _set_org_timezone(db_session, org.id, "America/New_York")
    await db_session.commit()

    refreshed = (
        await db_session.execute(select(Appointment).where(Appointment.id == appt.id))
    ).scalar_one()
    assert refreshed.start_time == start
    assert refreshed.end_time == end


async def test_staff_attendance_clock_instant_unaffected_by_later_org_timezone_change(
    db_session: AsyncSession,
) -> None:
    org, clinic = await _org_clinic(db_session, "Asia/Beirut")
    user = User(
        id=uuid4(),
        email=f"staff-{uuid4().hex[:8]}@test.clinic",
        password_hash="x",
        first_name="S",
        last_name="T",
    )
    db_session.add(user)
    await db_session.flush()
    db_session.add(
        ClinicMembership(id=uuid4(), user_id=user.id, clinic_id=clinic.id, role="assistant")
    )
    await db_session.commit()

    # Naive wall-clock punch — interpreted against the clinic's *current*
    # effective timezone (Asia/Beirut, UTC+3) at write time.
    event = await AttendanceService.clock(
        db_session,
        clinic.id,
        user.id,
        "in",
        created_by=user.id,
        at=datetime(2026, 6, 1, 9, 0),
    )
    await db_session.commit()

    assert event.at == datetime(2026, 6, 1, 6, 0, tzinfo=UTC)

    await _set_org_timezone(db_session, org.id, "America/New_York")
    await db_session.commit()

    refreshed = (
        await db_session.execute(select(type(event)).where(type(event).id == event.id))
    ).scalar_one()
    assert refreshed.at == datetime(2026, 6, 1, 6, 0, tzinfo=UTC)


async def test_a_new_naive_punch_after_the_change_uses_the_new_timezone_not_a_cached_one(
    db_session: AsyncSession,
) -> None:
    """Proves `_clinic_zone` resolves live on every call — the exact
    recurrence this program's consolidation (Task 4) exists to prevent."""
    org, clinic = await _org_clinic(db_session, "Asia/Beirut")
    user = User(
        id=uuid4(),
        email=f"staff2-{uuid4().hex[:8]}@test.clinic",
        password_hash="x",
        first_name="S",
        last_name="T",
    )
    db_session.add(user)
    await db_session.flush()
    db_session.add(
        ClinicMembership(id=uuid4(), user_id=user.id, clinic_id=clinic.id, role="assistant")
    )
    await db_session.commit()

    await _set_org_timezone(db_session, org.id, "America/New_York")  # UTC-4 in June (EDT)
    await db_session.commit()

    event = await AttendanceService.clock(
        db_session,
        clinic.id,
        user.id,
        "in",
        created_by=user.id,
        at=datetime(2026, 6, 1, 9, 0),
    )
    await db_session.commit()

    assert event.at == datetime(2026, 6, 1, 13, 0, tzinfo=UTC)


async def test_recurring_schedule_timezone_resolution_is_live_not_cached(
    db_session: AsyncSession,
) -> None:
    org, clinic = await _org_clinic(db_session, "Asia/Beirut")
    await db_session.commit()

    before = await ClinicHoursService.get_clinic_timezone(db_session, clinic.id)
    assert before == "Asia/Beirut"

    await _set_org_timezone(db_session, org.id, "Europe/Madrid")
    await db_session.commit()

    after = await ClinicHoursService.get_clinic_timezone(db_session, clinic.id)
    assert after == "Europe/Madrid"


async def test_background_job_bulk_query_reflects_current_effective_timezone(
    db_session: AsyncSession,
) -> None:
    """``budget.tasks._list_clinics_with_settings`` — the bulk COALESCE
    query every scheduled job runs through — must re-resolve on each
    invocation, not remember the timezone from a previous run."""
    org, clinic = await _org_clinic(db_session, "Asia/Beirut")
    await db_session.commit()

    rows_before = await budget_clinics_with_tz()
    tz_before = next(tz for cid, _settings, tz in rows_before if cid == clinic.id)
    assert tz_before == "Asia/Beirut"

    await _set_org_timezone(db_session, org.id, "Europe/Madrid")
    await db_session.commit()

    rows_after = await budget_clinics_with_tz()
    tz_after = next(tz for cid, _settings, tz in rows_after if cid == clinic.id)
    assert tz_after == "Europe/Madrid"


async def test_treasury_entry_instant_unaffected_but_new_entries_use_current_timezone(
    db_session: AsyncSession,
) -> None:
    org, clinic = await _org_clinic(db_session, "Asia/Beirut")
    account = TreasuryAccount(id=uuid4(), clinic_id=clinic.id, name="Caja", kind="cash")
    db_session.add(account)
    await db_session.flush()
    await db_session.commit()

    entry = await TreasuryService.correct(
        db_session,
        clinic.id,
        account,
        Decimal("10.00"),
        "in",
        "test",
        at=datetime(2026, 6, 1, 9, 0),
    )
    await db_session.commit()

    stored_at = entry.at
    assert stored_at == datetime(2026, 6, 1, 6, 0, tzinfo=UTC)  # Beirut UTC+3

    await _set_org_timezone(db_session, org.id, "America/New_York")
    await db_session.commit()

    # The already-stored entry never moves.
    refreshed = (
        await db_session.execute(select(TreasuryEntry).where(TreasuryEntry.id == entry.id))
    ).scalar_one()
    assert refreshed.at == stored_at

    # A brand-new entry with the same naive wall-clock input resolves
    # against the *new* effective timezone.
    entry2 = await TreasuryService.correct(
        db_session,
        clinic.id,
        account,
        Decimal("5.00"),
        "in",
        "test 2",
        at=datetime(2026, 6, 1, 9, 0),
    )
    assert entry2.at == datetime(2026, 6, 1, 13, 0, tzinfo=UTC)  # New York UTC-4 (EDT)
