"""Demo data seed for the staff_tasks module.

Only invoked by ``backend/scripts/seed_demo.py`` and only when the
``staff_tasks`` module is ``installed`` in ``core_module``. Lives
inside the module so uninstalling staff_tasks also removes this seed
code.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from .models import StaffTask

# (title, details, status, priority, assignee_key, due_days_from_now, completed_days_ago)
# assignee_key indexes into the (admin, dentist, hygienist, assistant,
# receptionist) tuple passed in. due_days_from_now negative = overdue.
_TASKS = (
    (
        "Order autoclave sterilization pouches",
        "Running low in cabinet 2.",
        "open",
        "high",
        "assistant",
        -2,
        None,
    ),
    (
        "Confirm tomorrow's implant surgery with lab",
        "Need the surgical guide confirmed.",
        "claimed",
        "high",
        "assistant",
        1,
        None,
    ),
    (
        "Call back patient about insurance pre-authorization",
        None,
        "open",
        "normal",
        "receptionist",
        0,
        None,
    ),
    (
        "Update recall list for December hygiene visits",
        None,
        "open",
        "normal",
        "receptionist",
        3,
        None,
    ),
    (
        "Prepare consent forms for new patients this week",
        None,
        "done",
        "normal",
        "assistant",
        -5,
        4,
    ),
    (
        "Review X-ray backlog from the weekend",
        "Three pending from Saturday's walk-ins.",
        "claimed",
        "high",
        "dentist",
        -1,
        None,
    ),
    ("Restock composite resin shades A1/A2/A3", None, "open", "low", "assistant", 5, None),
    ("Clean and calibrate the digital scanner", None, "done", "normal", "assistant", -10, 9),
    (
        "Follow up with patient who cancelled twice",
        "3rd no-show risk — call before rebooking.",
        "open",
        "normal",
        "receptionist",
        -3,
        None,
    ),
    ("Verify equipment maintenance schedule for Q1", None, "cancelled", "low", "admin", -15, None),
    ("Train new hygienist on digital charting", None, "claimed", "normal", "hygienist", 7, None),
    ("Submit monthly supply reorder", None, "done", "normal", "admin", -7, 6),
    (
        "Prepare patient education materials for ortho consults",
        None,
        "open",
        "low",
        "dentist",
        10,
        None,
    ),
    ("Double-check lab order pickup for Thursday", None, "open", "high", "assistant", 2, None),
)


async def seed_staff_tasks_demo(
    db: AsyncSession,
    clinic_id: UUID,
    admin_id: UUID,
    dentist_id: UUID,
    hygienist_id: UUID,
    assistant_id: UUID,
    receptionist_id: UUID,
) -> dict[str, int]:
    """Create ~14 tasks spread across statuses and the 5 demo staff.

    Returns ``{"open": N, "claimed": N, "done": N, "cancelled": N, "total": N}``.
    """
    assignees = {
        "admin": admin_id,
        "dentist": dentist_id,
        "hygienist": hygienist_id,
        "assistant": assistant_id,
        "receptionist": receptionist_id,
    }
    now = datetime.now(UTC)
    stats = {"open": 0, "claimed": 0, "done": 0, "cancelled": 0, "total": 0}

    for i, (
        title,
        details,
        status,
        priority,
        assignee_key,
        due_offset,
        completed_days_ago,
    ) in enumerate(_TASKS):
        assignee_id = assignees[assignee_key]
        created_at = now - timedelta(days=max(abs(due_offset), completed_days_ago or 0) + 3 + i % 4)
        completed_at = now - timedelta(days=completed_days_ago) if completed_days_ago else None

        db.add(
            StaffTask(
                clinic_id=clinic_id,
                title=title,
                details=details,
                status=status,
                priority=priority,
                assignee_id=assignee_id,
                created_by=admin_id,
                due_date=(now + timedelta(days=due_offset)).date(),
                completed_at=completed_at,
                created_at=created_at,
                updated_at=completed_at or created_at,
            )
        )
        stats[status] += 1
        stats["total"] += 1

    await db.flush()
    return stats
