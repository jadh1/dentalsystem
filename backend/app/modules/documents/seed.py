"""Demo data seed for the documents module.

Only invoked by ``backend/scripts/seed_demo.py`` and only when the
``documents`` module is ``installed`` in ``core_module``. Lives inside
the module so uninstalling documents also removes this seed code.

Seeded rows are metadata only -- no PDF is actually rendered to disk
(that needs WeasyPrint + real storage writes, out of scope for a data
seed). Rows marked ``generated`` carry a synthetic ``file_path`` so the
list/filter UI has something to show; clicking Download on one of
those 404s cleanly (the file genuinely doesn't exist) rather than
crashing -- a known, acceptable seed-script limitation.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.patients.models import Patient

from .models import DocumentStatus, DocumentType, GeneratedDocument

_PLAN = [
    # (patient_index, document_type, title, status, days_ago)
    (
        0,
        DocumentType.PRESCRIPTION,
        "Prescription - Amoxicillin 500mg",
        DocumentStatus.GENERATED,
        60,
    ),
    (
        1,
        DocumentType.MEDICAL_CERTIFICATE,
        "Fitness for dental surgery",
        DocumentStatus.GENERATED,
        45,
    ),
    (2, DocumentType.REFERRAL, "Referral to oral surgeon", DocumentStatus.GENERATED, 40),
    (3, DocumentType.RADIOLOGY_REQUEST, "Panoramic X-ray request", DocumentStatus.GENERATED, 35),
    (4, DocumentType.PRESCRIPTION, "Prescription - Ibuprofen 400mg", DocumentStatus.GENERATED, 20),
    (
        5,
        DocumentType.MEDICAL_CERTIFICATE,
        "Post-extraction rest certificate",
        DocumentStatus.DRAFT,
        2,
    ),
    (6, DocumentType.REFERRAL, "Referral to orthodontist", DocumentStatus.GENERATED, 15),
    (7, DocumentType.RADIOLOGY_REQUEST, "Periapical X-ray request", DocumentStatus.DRAFT, 1),
]


async def seed_documents_demo(
    db: AsyncSession,
    clinic_id: UUID,
    dentist_id: UUID,
) -> dict[str, int]:
    """Seed a spread of generated documents (one per type, plus two
    drafts) across patients.

    Returns ``{"documents": n}``.
    """
    stats = {"documents": 0}
    now = datetime.now(UTC)

    patients_res = await db.execute(
        select(Patient).where(Patient.clinic_id == clinic_id).order_by(Patient.created_at)
    )
    patients = list(patients_res.scalars().all())
    if len(patients) < 8:
        return stats

    for patient_idx, doc_type, title, status, days_ago in _PLAN:
        patient = patients[patient_idx]
        created_at = now - timedelta(days=days_ago)
        is_generated = status == DocumentStatus.GENERATED
        db.add(
            GeneratedDocument(
                clinic_id=clinic_id,
                patient_id=patient.id,
                document_type=doc_type.value,
                title=title,
                status=status.value,
                content={
                    "summary": title,
                    "patient_name": f"{patient.first_name} {patient.last_name}",
                },
                file_path=(
                    f"documents/{clinic_id}/demo-{patient.id}-{doc_type.value}.pdf"
                    if is_generated
                    else None
                ),
                created_by=dentist_id,
                created_at=created_at,
                updated_at=created_at,
            )
        )
        stats["documents"] += 1

    await db.flush()
    return stats
