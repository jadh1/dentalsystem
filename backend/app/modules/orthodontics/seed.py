"""Demo data seed for the orthodontics module.

Only invoked by ``backend/scripts/seed_demo.py`` and only when the
``orthodontics`` module is ``installed`` in ``core_module``. Lives
inside the module so uninstalling orthodontics also removes this seed
code.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.patients.models import Patient

from .models import OrthoCase, OrthoControl, OrthoSettings


async def seed_orthodontics_demo(
    db: AsyncSession,
    clinic_id: UUID,
    dentist_id: UUID,
) -> dict[str, int]:
    """Seed one clinic-level settings row + a few cases (active/paused/
    finished) with control history, so every case status and the
    controls timeline have something to show.

    Returns ``{"cases": n, "controls": n, "settings": 0|1}``.
    """
    stats = {"cases": 0, "controls": 0, "settings": 0}
    now = datetime.now(UTC)

    patients_res = await db.execute(
        select(Patient).where(Patient.clinic_id == clinic_id).order_by(Patient.created_at)
    )
    patients = list(patients_res.scalars().all())
    if len(patients) < 8:
        return stats

    db.add(
        OrthoSettings(
            clinic_id=clinic_id,
            wires=[
                "0.014 NiTi",
                "0.016 NiTi",
                "0.016x0.022 NiTi",
                "0.018x0.025 NiTi",
                "0.019x0.025 SS",
            ],
            procedures=[
                "wire_change",
                "ligature_change",
                "ipr",
                "elastics_check",
                "bracket_rebond",
                "aligner_check",
            ],
        )
    )
    await db.flush()
    stats["settings"] = 1

    cases_data = [
        {
            "patient": patients[1],
            "appliance_type": "self_ligating",
            "status": "active",
            "start_date": (now - timedelta(days=240)).date(),
            "estimated_months": 18,
            "diagnosis_notes": "Class II malocclusion, moderate crowding upper arch.",
            "current_upper_wire": "0.016x0.022 NiTi",
            "current_lower_wire": "0.016 NiTi",
            "controls": [
                ("0.014 NiTi", "0.014 NiTi", ["wire_change"], "good", 210),
                ("0.016 NiTi", "0.014 NiTi", ["wire_change", "ligature_change"], "fair", 150),
                ("0.016 NiTi", "0.016 NiTi", ["ligature_change"], "good", 90),
                ("0.016x0.022 NiTi", "0.016 NiTi", ["wire_change", "elastics_check"], "good", 30),
            ],
        },
        {
            "patient": patients[4],
            "appliance_type": "aligners",
            "status": "paused",
            "start_date": (now - timedelta(days=150)).date(),
            "estimated_months": 14,
            "diagnosis_notes": "Mild anterior crowding, aligner therapy.",
            "current_upper_wire": None,
            "current_lower_wire": None,
            "status_note": "Paused -- patient requested a break for financial reasons.",
            "controls": [
                (None, None, ["aligner_check"], "good", 90),
                (None, None, ["aligner_check"], "fair", 60),
            ],
        },
        {
            "patient": patients[7],
            "appliance_type": "brackets_metal",
            "status": "finished",
            "start_date": (now - timedelta(days=560)).date(),
            "estimated_months": 16,
            "diagnosis_notes": "Severe crowding both arches, extraction case.",
            "current_upper_wire": "0.019x0.025 SS",
            "current_lower_wire": "0.019x0.025 SS",
            "finished_at": now - timedelta(days=20),
            "status_note": "Treatment completed. Retainers delivered.",
            "controls": [
                ("0.014 NiTi", "0.014 NiTi", ["wire_change"], "good", 500),
                ("0.016 NiTi", "0.016 NiTi", ["wire_change", "ligature_change"], "good", 420),
                ("0.016x0.022 NiTi", "0.016x0.022 NiTi", ["wire_change"], "fair", 300),
                ("0.019x0.025 SS", "0.019x0.025 SS", ["wire_change", "ipr"], "good", 150),
                ("0.019x0.025 SS", "0.019x0.025 SS", ["bracket_rebond"], "good", 40),
            ],
        },
    ]

    for case_data in cases_data:
        case = OrthoCase(
            clinic_id=clinic_id,
            patient_id=case_data["patient"].id,
            professional_id=dentist_id,
            appliance_type=case_data["appliance_type"],
            status=case_data["status"],
            start_date=case_data["start_date"],
            estimated_months=case_data["estimated_months"],
            diagnosis_notes=case_data["diagnosis_notes"],
            current_upper_wire=case_data["current_upper_wire"],
            current_lower_wire=case_data["current_lower_wire"],
            finished_at=case_data.get("finished_at"),
            status_note=case_data.get("status_note"),
        )
        db.add(case)
        await db.flush()
        stats["cases"] += 1

        for upper, lower, procedures, hygiene, days_ago in case_data["controls"]:
            db.add(
                OrthoControl(
                    clinic_id=clinic_id,
                    case_id=case.id,
                    performed_at=now - timedelta(days=days_ago),
                    performed_by=dentist_id,
                    upper_wire=upper,
                    lower_wire=lower,
                    procedures=procedures,
                    hygiene=hygiene,
                    notes=None,
                    next_control_weeks=4,
                )
            )
            stats["controls"] += 1

    await db.flush()
    return stats
