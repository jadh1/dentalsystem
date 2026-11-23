"""Demo data seed for the patient_relationships module.

Only invoked by ``backend/scripts/seed_demo.py`` and only when the
``patient_relationships`` module is ``installed`` in ``core_module``.
Lives inside the module so uninstalling it also removes this seed
code.
"""

from __future__ import annotations

from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.patients.models import Patient

from .models import PatientRelationship

# One row per pair -- the inverse label is derived at read time
# (service.py's INVERSE_RELATIONSHIP_TYPE), so inserting both
# directions here would just create a duplicate, not a second fact.
# (patient_index, related_patient_index, relationship_type)
_PAIRS = [
    (0, 1, "spouse"),
    (2, 3, "parent"),
    (4, 5, "sibling"),
    (6, 9, "guardian"),
]


async def seed_patient_relationships_demo(
    db: AsyncSession,
    clinic_id: UUID,
) -> dict[str, int]:
    """Seed a few family links across the demo patients.

    Returns ``{"relationships": n}``.
    """
    stats = {"relationships": 0}

    patients_res = await db.execute(
        select(Patient).where(Patient.clinic_id == clinic_id).order_by(Patient.created_at)
    )
    patients = list(patients_res.scalars().all())
    if len(patients) < 10:
        return stats

    for patient_idx, related_idx, relationship_type in _PAIRS:
        db.add(
            PatientRelationship(
                clinic_id=clinic_id,
                patient_id=patients[patient_idx].id,
                related_patient_id=patients[related_idx].id,
                relationship_type=relationship_type,
            )
        )
        stats["relationships"] += 1

    await db.flush()
    return stats
