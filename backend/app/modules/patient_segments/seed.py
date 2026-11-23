"""Demo data seed for the patient_segments module.

Only invoked by ``backend/scripts/seed_demo.py`` and only when the
``patient_segments`` module is ``installed`` in ``core_module``. Lives
inside the module so uninstalling it also removes this seed code.
"""

from __future__ import annotations

from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.patients.models import Patient

from .models import PatientSegment, PatientSegmentLink

# (name, color, description, member patient-indices)
# Overlap and a couple of patients in zero segments are deliberate --
# the member list and "no segments" empty-state both need coverage.
_SEGMENTS = [
    ("VIP", "#f59e0b", "High-value, long-standing patients.", [0, 1, 4, 9]),
    ("Orthodontic patients", "#6366f1", "Currently in active ortho treatment.", [1, 4, 7]),
    ("Overdue recall", "#ef4444", "Past due for a hygiene recall.", [2, 5, 8, 11]),
    ("New patients 2026", "#10b981", "First visit this year.", [12, 13, 14]),
]


async def seed_patient_segments_demo(
    db: AsyncSession,
    clinic_id: UUID,
) -> dict[str, int]:
    """Seed a handful of realistic segments with overlapping membership.

    Returns ``{"segments": n, "links": n}``.
    """
    stats = {"segments": 0, "links": 0}

    patients_res = await db.execute(
        select(Patient).where(Patient.clinic_id == clinic_id).order_by(Patient.created_at)
    )
    patients = list(patients_res.scalars().all())
    if len(patients) < 15:
        return stats

    for name, color, description, member_indices in _SEGMENTS:
        segment = PatientSegment(
            clinic_id=clinic_id,
            name=name,
            color=color,
            description=description,
        )
        db.add(segment)
        await db.flush()
        stats["segments"] += 1

        for idx in member_indices:
            db.add(
                PatientSegmentLink(
                    clinic_id=clinic_id,
                    segment_id=segment.id,
                    patient_id=patients[idx].id,
                )
            )
            stats["links"] += 1

    await db.flush()
    return stats
