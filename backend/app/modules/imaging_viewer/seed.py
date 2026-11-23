"""Demo data seed for the imaging_viewer module.

Only invoked by ``backend/scripts/seed_demo.py`` and only when the
``imaging_viewer`` module is ``installed`` in ``core_module``. Lives
inside the module so uninstalling imaging_viewer also removes this
seed code.

No real DICOM bytes are written to storage — ``Document.storage_path``
points at a synthetic, never-resolved object key. The viewer's PNG
render endpoint will 422 on these rows exactly as it does for any
undecodable file; that's an acceptable tradeoff for a seed script (the
list/detail screens, annotation overlay list and RVG queue are what
this unblocks, not pixel rendering of fabricated bytes).
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.media.models import Document
from app.modules.patients.models import Patient

from .models import ImagingAnnotation, ImagingStudy, RvgImport, RvgLink

# (subtype, modality, months_ago)
_STUDY_SHAPE: list[tuple[str, str, int]] = [
    ("panoramic", "PX", 8),
    ("bitewing", "IO", 5),
    ("periapical", "IO", 3),
    ("panoramic", "PX", 2),
    ("bitewing", "IO", 1),
]


def _study_uid(seed: int) -> str:
    return f"1.2.826.0.1.3680043.8.1055.1.{10_000_000 + seed}"


async def seed_imaging_viewer_demo(
    db: AsyncSession, clinic_id: UUID, uploaded_by: UUID
) -> dict[str, int]:
    """Seed indexed DICOM studies (+ annotations + RVG queue) for a handful
    of demo patients. Returns a stats dict for the seed-demo summary."""
    stats = {
        "studies": 0,
        "annotations": 0,
        "rvg_links": 0,
        "rvg_imports_pending": 0,
        "rvg_imports_approved": 0,
    }

    patients = (
        (
            await db.execute(
                select(Patient)
                .where(Patient.clinic_id == clinic_id)
                .order_by(Patient.created_at)
                .limit(len(_STUDY_SHAPE))
            )
        )
        .scalars()
        .all()
    )
    if not patients:
        return stats

    now = datetime.now(UTC)
    studies: list[ImagingStudy] = []

    for i, patient in enumerate(patients):
        subtype, modality, months_ago = _STUDY_SHAPE[i % len(_STUDY_SHAPE)]
        study_date = now - timedelta(days=months_ago * 30)
        doc = Document(
            id=uuid4(),
            clinic_id=clinic_id,
            patient_id=patient.id,
            document_type="other",  # xray/photo use the media_kind taxonomy instead
            title=f"{subtype.replace('_', ' ').title()} X-ray",
            description=None,
            original_filename=f"{subtype}-{study_date.date().isoformat()}.dcm",
            storage_path=f"demo/imaging/{patient.id}/{subtype}-{i}.dcm",
            mime_type="application/dicom",
            file_size=850_000 + i * 15_000,
            media_kind="xray",
            media_category="xray",
            media_subtype=subtype,
            captured_at=study_date,
            tags=["demo"],
            extra_data={},
            uploaded_by=uploaded_by,
            status="active",
        )
        db.add(doc)
        await db.flush()

        study = ImagingStudy(
            id=uuid4(),
            clinic_id=clinic_id,
            patient_id=patient.id,
            document_id=doc.id,
            study_uid=_study_uid(i),
            modality=modality,
            study_date=study_date,
            dicom_metadata={
                "Modality": modality,
                "BodyPartExamined": "TEETH",
                "Rows": 1536,
                "Columns": 2048,
            },
            status="active",
        )
        db.add(study)
        studies.append(study)
        stats["studies"] += 1

    await db.flush()

    # A ruler + a note annotation on the two most recent studies.
    for study in sorted(studies, key=lambda s: s.study_date or now, reverse=True)[:2]:
        db.add(
            ImagingAnnotation(
                id=uuid4(),
                clinic_id=clinic_id,
                patient_id=study.patient_id,
                study_id=study.id,
                kind="ruler",
                payload={"x1": 0.2, "y1": 0.3, "x2": 0.55, "y2": 0.3},
                spacing_mm=None,
                created_by=uploaded_by,
                status="active",
            )
        )
        db.add(
            ImagingAnnotation(
                id=uuid4(),
                clinic_id=clinic_id,
                patient_id=study.patient_id,
                study_id=study.id,
                kind="note",
                payload={"x": 0.6, "y": 0.4, "text": "Follow up on distal caries"},
                spacing_mm=None,
                created_by=uploaded_by,
                status="active",
            )
        )
        stats["annotations"] += 2

    # RVG auto-import: one approved identity link (further scans from this
    # DICOM PatientID auto-import), one already-approved import tied to an
    # existing study, and two still sitting in the pending review queue.
    first_patient = patients[0]
    db.add(
        RvgLink(
            id=uuid4(),
            clinic_id=clinic_id,
            patient_id=first_patient.id,
            dicom_patient_id=f"DEMO-{first_patient.id.hex[:8].upper()}",
            created_by=uploaded_by,
        )
    )
    stats["rvg_links"] += 1

    db.add(
        RvgImport(
            id=uuid4(),
            clinic_id=clinic_id,
            patient_id=first_patient.id,
            document_id=studies[0].document_id,
            study_id=studies[0].id,
            filename=f"RVG_{studies[0].study_uid[-6:]}.dcm",
            content_hash=f"demo{uuid4().hex}"[:64],
            identity_tags={"PatientID": f"DEMO-{first_patient.id.hex[:8].upper()}"},
            suggested_patient_id=first_patient.id,
            match_score=100,
            match_reason="dicom_patient_id_link",
            status="approved",
        )
    )
    stats["rvg_imports_approved"] += 1

    for i, patient in enumerate(patients[1:3]):
        db.add(
            RvgImport(
                id=uuid4(),
                clinic_id=clinic_id,
                patient_id=None,
                document_id=None,
                study_id=None,
                filename=f"scan_{2000 + i}.dcm",
                content_hash=f"demo{uuid4().hex}"[:64],
                identity_tags={"PatientID": f"UNRESOLVED-{i}"},
                suggested_patient_id=patient.id,
                match_score=55,
                match_reason="name_token_overlap",
                status="pending",
            )
        )
        stats["rvg_imports_pending"] += 1

    await db.flush()
    return stats
