"""Demo data seed for the periodontogram module.

Only invoked by ``backend/scripts/seed_demo.py`` and only when the
``periodontogram`` module is ``installed`` in ``core_module``. Lives
inside the module so uninstalling periodontogram also removes this
seed code.
"""

from __future__ import annotations

import random
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.patients.models import Patient

from .indices import compute_indices
from .models import PeriodontogramSite, PeriodontogramSnapshot, PeriodontogramTooth

# Full permanent dentition minus third molars (28 teeth) -- the common
# "no wisdom teeth charted" adult SEPA exam.
_TOOTH_NUMBERS = [
    11,
    12,
    13,
    14,
    15,
    16,
    17,
    21,
    22,
    23,
    24,
    25,
    26,
    27,
    31,
    32,
    33,
    34,
    35,
    36,
    37,
    41,
    42,
    43,
    44,
    45,
    46,
    47,
]
_SITE_CODES = ("MV", "V", "DV", "ML", "L", "DL")


def _chart(rng: random.Random, severity: str) -> list[dict]:
    """Build a full-arch chart (28 teeth x 6 sites) for one snapshot.

    ``severity`` picks how many teeth get elevated pocket depths:
    "healthy" (0 problem teeth), "mild" (3), "moderate" (6) -- enough
    variety that BoP/PI/CAL/deep-pocket indices differ visibly between
    patients instead of every demo chart looking identical.
    """
    problem_count = {"healthy": 0, "mild": 3, "moderate": 6}[severity]
    problem_teeth = set(rng.sample(_TOOTH_NUMBERS, problem_count)) if problem_count else set()

    teeth = []
    for tooth_number in _TOOTH_NUMBERS:
        is_problem = tooth_number in problem_teeth
        sites = []
        for site_code in _SITE_CODES:
            depth = rng.randint(5, 7) if is_problem and rng.random() < 0.6 else rng.randint(1, 3)
            recession = rng.randint(0, 2) if rng.random() < 0.3 else 0
            sites.append(
                {
                    "site_code": site_code,
                    "probing_depth_mm": depth,
                    "gingival_margin_mm": recession,
                    "bleeding_on_probing": depth >= 5 or rng.random() < 0.1,
                    "plaque": rng.random() < (0.35 if is_problem else 0.15),
                    "suppuration": is_problem and depth >= 6 and rng.random() < 0.2,
                }
            )
        teeth.append(
            {
                "tooth_number": tooth_number,
                "is_present": True,
                "is_implant": False,
                "mobility": 1 if is_problem and rng.random() < 0.3 else 0,
                "prognosis": "fair" if is_problem else "good",
                "furcation_buccal": None,
                "furcation_lingual": None,
                "keratinized_gingiva_mm": rng.randint(2, 6),
                "sites": sites,
            }
        )
    return teeth


async def seed_periodontogram_demo(
    db: AsyncSession,
    clinic_id: UUID,
    dentist_id: UUID,
    hygienist_id: UUID,
) -> dict[str, int]:
    """Seed closed (+ one draft) periodontal snapshots for a spread of
    patients, each with a full-arch chart so BoP/PI/CAL indices and the
    deep-pocket count are all non-trivial.

    Returns ``{"snapshots": n, "teeth": n, "sites": n}``.
    """
    stats = {"snapshots": 0, "teeth": 0, "sites": 0}
    now = datetime.now(UTC)

    patients_res = await db.execute(
        select(Patient).where(Patient.clinic_id == clinic_id).order_by(Patient.created_at)
    )
    patients = list(patients_res.scalars().all())
    if len(patients) < 12:
        return stats

    # One snapshot per patient (the "one draft per patient" partial
    # unique index means this plan must never put two rows on the same
    # patient, draft or not).
    plan = [
        (patients[0], "healthy", 120, "closed", dentist_id),
        (patients[2], "mild", 90, "closed", hygienist_id),
        (patients[5], "moderate", 60, "closed", dentist_id),
        (patients[8], "mild", 30, "closed", hygienist_id),
        (patients[11], "moderate", 0, "draft", dentist_id),
    ]

    for i, (patient, severity, days_ago, status, recorder_id) in enumerate(plan):
        rng = random.Random(1000 + i)
        chart = _chart(rng, severity)
        recorded_at = now - timedelta(days=days_ago)

        indices = None
        if status == "closed":
            indices = compute_indices(
                [
                    SimpleNamespace(
                        tooth_number=t["tooth_number"],
                        is_present=t["is_present"],
                        sites=[SimpleNamespace(**s) for s in t["sites"]],
                    )
                    for t in chart
                ]
            )

        snapshot = PeriodontogramSnapshot(
            clinic_id=clinic_id,
            patient_id=patient.id,
            status=status,
            recorded_at=recorded_at,
            recorded_by=recorder_id,
            closed_at=recorded_at if status == "closed" else None,
            closed_by=recorder_id if status == "closed" else None,
            notes="Routine periodontal charting." if status == "closed" else None,
            indices=indices,
        )
        db.add(snapshot)
        await db.flush()
        stats["snapshots"] += 1

        for t in chart:
            tooth = PeriodontogramTooth(
                snapshot_id=snapshot.id,
                tooth_number=t["tooth_number"],
                is_present=t["is_present"],
                is_implant=t["is_implant"],
                mobility=t["mobility"],
                prognosis=t["prognosis"],
                furcation_buccal=t["furcation_buccal"],
                furcation_lingual=t["furcation_lingual"],
                keratinized_gingiva_mm=t["keratinized_gingiva_mm"],
            )
            db.add(tooth)
            await db.flush()
            stats["teeth"] += 1

            for s in t["sites"]:
                db.add(
                    PeriodontogramSite(
                        snapshot_id=snapshot.id,
                        tooth_id=tooth.id,
                        tooth_number=t["tooth_number"],
                        site_code=s["site_code"],
                        probing_depth_mm=s["probing_depth_mm"],
                        gingival_margin_mm=s["gingival_margin_mm"],
                        bleeding_on_probing=s["bleeding_on_probing"],
                        plaque=s["plaque"],
                        suppuration=s["suppuration"],
                    )
                )
                stats["sites"] += 1

    await db.flush()
    return stats
