"""Demo data for the clinical reference lists (allergies, medications,
diseases, surgeries) plus a handful of interaction/contraindication
flags, so a fresh demo clinic shows what the feature is for instead of
four empty tabs.

Idempotent the same way ``medication_catalog.seed`` is: skips any name
that already exists for the clinic (case-insensitive), so it is safe to
run more than once.
"""

from __future__ import annotations

from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from .models import (
    ReferenceAllergy,
    ReferenceContraindication,
    ReferenceDisease,
    ReferenceInteraction,
    ReferenceMedication,
    ReferenceSurgery,
)

ALLERGIES = [
    "Penicillin",
    "Latex",
    "Sulfa drugs",
    "Local anaesthetics (lidocaine)",
    "Aspirin / NSAIDs",
    "Iodine",
    "Nickel",
    "Codeine",
]

MEDICATIONS = [
    "Penicillin",
    "Amoxicillin",
    "Warfarin",
    "Aspirin",
    "Ibuprofen",
    "Metronidazole",
    "Alendronate (bisphosphonate)",
    "Insulin",
    "Prednisone (corticosteroid)",
    "Paracetamol",
]

DISEASES = [
    "Diabetes mellitus",
    "Hypertension",
    "Epilepsy",
    "Asthma",
    "Haemophilia",
    "Chronic kidney disease",
    "Osteoporosis",
    "Hepatitis B",
]

SURGERIES = [
    "Appendectomy",
    "Tonsillectomy",
    "Cardiac bypass surgery (CABG)",
    "Hip replacement",
    "Cesarean section",
    "Previous dental extraction complication",
]

# (medication_a, medication_b, risk_note)
INTERACTIONS = [
    (
        "Warfarin",
        "Aspirin",
        "Combined use significantly raises bleeding risk — avoid or monitor INR closely.",
    ),
    (
        "Warfarin",
        "Metronidazole",
        "Metronidazole potentiates warfarin — raises INR and bleeding risk.",
    ),
    (
        "Insulin",
        "Prednisone (corticosteroid)",
        "Corticosteroids raise blood glucose, counteracting insulin — monitor levels closely.",
    ),
]

# (disease, medication, risk_note)
CONTRAINDICATIONS = [
    ("Haemophilia", "Aspirin", "Aspirin impairs clotting further — avoid in bleeding disorders."),
    (
        "Chronic kidney disease",
        "Ibuprofen",
        "NSAIDs are nephrotoxic — avoid or use the lowest effective dose under medical supervision.",
    ),
    (
        "Asthma",
        "Aspirin",
        "Risk of aspirin-exacerbated respiratory disease (bronchospasm) in asthmatic patients.",
    ),
    (
        "Osteoporosis",
        "Alendronate (bisphosphonate)",
        "Bisphosphonate therapy raises the risk of medication-related osteonecrosis of the jaw after extractions — plan invasive dental work carefully.",
    ),
]


async def _seed_names(
    db: AsyncSession, model, clinic_id: UUID, names: list[str]
) -> dict[str, UUID]:
    """Create any missing rows and return a name->id map covering all of them."""
    existing_rows = (
        await db.execute(select(model.id, model.name).where(model.clinic_id == clinic_id))
    ).all()
    by_name = {name.strip().lower(): row_id for row_id, name in existing_rows}

    for name in names:
        key = name.strip().lower()
        if key in by_name:
            continue
        row = model(clinic_id=clinic_id, name=name)
        db.add(row)
        await db.flush()
        by_name[key] = row.id

    return by_name


async def seed_medical_reference_demo(db: AsyncSession, clinic_id: UUID) -> dict:
    """Seed the four reference lists plus demo interactions/contraindications.
    Idempotent: skips names and pairs that already exist. Returns a summary.
    """
    await _seed_names(db, ReferenceAllergy, clinic_id, ALLERGIES)
    med_ids = await _seed_names(db, ReferenceMedication, clinic_id, MEDICATIONS)
    disease_ids = await _seed_names(db, ReferenceDisease, clinic_id, DISEASES)
    await _seed_names(db, ReferenceSurgery, clinic_id, SURGERIES)

    existing_interactions = {
        (row.medication_a_id, row.medication_b_id)
        for row in (
            await db.execute(
                select(
                    ReferenceInteraction.medication_a_id, ReferenceInteraction.medication_b_id
                ).where(ReferenceInteraction.clinic_id == clinic_id)
            )
        ).all()
    }
    interactions_created = 0
    for med_a_name, med_b_name, risk_note in INTERACTIONS:
        a, b = med_ids[med_a_name.strip().lower()], med_ids[med_b_name.strip().lower()]
        a, b = sorted([str(a), str(b)])
        if (a, b) in existing_interactions:
            continue
        db.add(
            ReferenceInteraction(
                clinic_id=clinic_id, medication_a_id=a, medication_b_id=b, risk_note=risk_note
            )
        )
        interactions_created += 1
    if interactions_created:
        await db.flush()

    existing_contraindications = {
        (row.disease_id, row.medication_id)
        for row in (
            await db.execute(
                select(
                    ReferenceContraindication.disease_id, ReferenceContraindication.medication_id
                ).where(ReferenceContraindication.clinic_id == clinic_id)
            )
        ).all()
    }
    contraindications_created = 0
    for disease_name, med_name, risk_note in CONTRAINDICATIONS:
        disease_id = disease_ids[disease_name.strip().lower()]
        med_id = med_ids[med_name.strip().lower()]
        if (disease_id, med_id) in existing_contraindications:
            continue
        db.add(
            ReferenceContraindication(
                clinic_id=clinic_id,
                disease_id=disease_id,
                medication_id=med_id,
                risk_note=risk_note,
            )
        )
        contraindications_created += 1
    if contraindications_created:
        await db.flush()

    return {
        "allergies": len(ALLERGIES),
        "medications": len(MEDICATIONS),
        "diseases": len(DISEASES),
        "surgeries": len(SURGERIES),
        "interactions_created": interactions_created,
        "contraindications_created": contraindications_created,
    }
