"""Demo data seed for the staff_attendance module.

Only invoked by ``backend/scripts/seed_demo.py`` and only when the
``staff_attendance`` module is ``installed`` in ``core_module``. Lives
inside the module so uninstalling staff_attendance also removes this
seed code.

Reuses ``AttendanceService.clock`` for every punch (not a raw insert):
it owns the alternation guard and publishes ``staff_attendance.clocked``,
which ``activity_journal`` (when installed) picks up for free.
"""

from __future__ import annotations

from datetime import UTC, datetime, time, timedelta
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from .service import AttendanceService

# (hour, minute) baseline in/out per role — slightly different shifts,
# mirroring the schedules module's demo week.
_SHIFTS = {
    "dentist": (time(9, 0), time(18, 0)),
    "hygienist": (time(9, 0), time(17, 0)),
    "assistant": (time(8, 45), time(17, 30)),
    "receptionist": (time(8, 30), time(19, 0)),
}


def _combine(day, t: time) -> datetime:
    return datetime.combine(day, t, tzinfo=UTC)


async def seed_staff_attendance_demo(
    db: AsyncSession,
    clinic_id: UUID,
    admin_id: UUID,
    dentist_id: UUID,
    hygienist_id: UUID,
    assistant_id: UUID,
    receptionist_id: UUID,
) -> dict[str, int]:
    """Clock-in/out pairs for 4 staff over the last 3 working weeks.

    Returns ``{"events": N, "days": N}`` — the admin doesn't punch a
    clock (same convention as the schedules demo, which only staffs
    clinical/front-desk roles).
    """
    users = {
        "dentist": dentist_id,
        "hygienist": hygienist_id,
        "assistant": assistant_id,
        "receptionist": receptionist_id,
    }
    today = datetime.now(UTC).date()
    stats = {"events": 0, "days": 0}

    # Walk back 21 calendar days, skip weekends -> ~15 working days.
    workdays = []
    for offset in range(21, 0, -1):
        day = today - timedelta(days=offset)
        if day.weekday() < 5:
            workdays.append(day)

    for day_idx, day in enumerate(workdays):
        stats["days"] += 1
        for role, user_id in users.items():
            in_time, out_time = _SHIFTS[role]

            # One late arrival: the assistant, roughly a week ago.
            if role == "assistant" and day_idx == len(workdays) - 6:
                in_time = time(in_time.hour, 40)

            await AttendanceService.clock(
                db,
                clinic_id,
                user_id,
                "in",
                created_by=user_id,
                at=_combine(day, in_time),
            )
            stats["events"] += 1

            # One missing clock-out: the receptionist, on the most recent
            # working day (left in a hurry — the "status" view should show
            # them still clocked in). Must be the LAST workday in the loop:
            # any day after an unclosed "in" would try to clock "in" again
            # and hit the service's same-kind alternation guard (409).
            if role == "receptionist" and day_idx == len(workdays) - 1:
                continue

            await AttendanceService.clock(
                db,
                clinic_id,
                user_id,
                "out",
                created_by=user_id,
                at=_combine(day, out_time),
            )
            stats["events"] += 1

    return stats
