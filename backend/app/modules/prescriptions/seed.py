"""Demo data seed for the prescriptions module.

Only invoked by ``backend/scripts/seed_demo.py`` and only when the
``prescriptions`` module is ``installed`` in ``core_module``. Lives
inside the module so uninstalling prescriptions also removes this seed
code.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.patients.models import Patient

from .models import PrescriberProfile, Prescription, PrescriptionItem, PrescriptionTemplate

_TEMPLATES = [
    (
        "Post-extraction (Amoxicillin + Ibuprofen)",
        [
            {
                "medication_name": "Amoxicillin",
                "dosage": "500mg",
                "unit": "capsule",
                "route": "oral",
                "frequency": "every 8 hours",
                "duration": "7 days",
                "instructions": "Take with food. Complete the full course.",
            },
            {
                "medication_name": "Ibuprofen",
                "dosage": "400mg",
                "unit": "tablet",
                "route": "oral",
                "frequency": "every 8 hours as needed",
                "duration": "5 days",
                "instructions": "Take with food for pain.",
            },
        ],
    ),
    (
        "Chlorhexidine rinse",
        [
            {
                "medication_name": "Chlorhexidine gluconate 0.12%",
                "dosage": "15mL",
                "unit": "mL",
                "route": "oral rinse",
                "frequency": "twice daily",
                "duration": "14 days",
                "instructions": "Rinse for 30 seconds and spit. Do not swallow.",
            },
        ],
    ),
    (
        "Mild pain (Ibuprofen only)",
        [
            {
                "medication_name": "Ibuprofen",
                "dosage": "400mg",
                "unit": "tablet",
                "route": "oral",
                "frequency": "every 8 hours as needed",
                "duration": "3 days",
                "instructions": "Take with food.",
            },
        ],
    ),
]

_PRESCRIPTION_PLAN = [
    # (patient_index, template_index, days_ago, status)
    (0, 0, 85, "issued"),
    (1, 1, 70, "issued"),
    (2, 2, 60, "issued"),
    (3, 0, 55, "issued"),
    (4, 2, 40, "issued"),
    (5, 1, 30, "issued"),
    (6, 0, 20, "issued"),
    (7, 2, 10, "issued"),
    (8, 1, 3, "issued"),
    (9, 0, 0, "draft"),
]


async def seed_prescriptions_demo(
    db: AsyncSession,
    clinic_id: UUID,
    dentist_id: UUID,
) -> dict[str, int]:
    """Seed a prescriber profile, a few favorite templates, and a spread
    of issued (+ one draft) prescriptions across patients.

    Returns ``{"profiles": n, "templates": n, "prescriptions": n,
    "items": n}``.
    """
    stats = {"profiles": 0, "templates": 0, "prescriptions": 0, "items": 0}
    now = datetime.now(UTC)

    patients_res = await db.execute(
        select(Patient).where(Patient.clinic_id == clinic_id).order_by(Patient.created_at)
    )
    patients = list(patients_res.scalars().all())
    if len(patients) < 10:
        return stats

    db.add(
        PrescriberProfile(
            clinic_id=clinic_id,
            user_id=dentist_id,
            license_number="COL-48213",
        )
    )
    await db.flush()
    stats["profiles"] = 1

    template_ids: list[list[dict]] = []
    for name, items in _TEMPLATES:
        db.add(PrescriptionTemplate(clinic_id=clinic_id, name=name, items=items))
        template_ids.append(items)
        stats["templates"] += 1
    await db.flush()

    for patient_idx, template_idx, days_ago, status in _PRESCRIPTION_PLAN:
        patient = patients[patient_idx]
        items = template_ids[template_idx]
        issued_at = now - timedelta(days=days_ago) if status == "issued" else None

        prescription = Prescription(
            clinic_id=clinic_id,
            patient_id=patient.id,
            prescriber_id=dentist_id,
            status=status,
            issued_at=issued_at,
            locale="en",
            prescriber_name="Dr. Sarah Mitchell" if status == "issued" else None,
            license_number="COL-48213" if status == "issued" else None,
        )
        db.add(prescription)
        await db.flush()
        stats["prescriptions"] += 1

        for sort_order, item in enumerate(items):
            db.add(
                PrescriptionItem(
                    clinic_id=clinic_id,
                    prescription_id=prescription.id,
                    medication_name=item["medication_name"],
                    dosage=item["dosage"],
                    unit=item["unit"],
                    route=item["route"],
                    frequency=item["frequency"],
                    duration=item["duration"],
                    instructions=item["instructions"],
                    sort_order=sort_order,
                )
            )
            stats["items"] += 1

    await db.flush()
    return stats
