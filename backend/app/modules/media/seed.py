"""Demo data seed for the media module.

Only invoked by ``backend/scripts/seed_demo.py``. ``media`` is
``auto_install=True`` and core-depended-on (treatment_plan,
clinical_notes, patient_timeline all require it), so this seed always
runs -- no ``_module_is_installed`` gate needed, unlike the optional
modules.

Seeds clinical photo / X-ray metadata only -- no real image bytes are
written to the storage backend (local or S3). ``storage_path`` points
at a synthetic key that was never actually uploaded; the thumbnail/
download endpoints will 404 on these rows exactly like a deleted file
would, which is an acceptable seed-script limitation for populating
list/gallery views without a real binary pipeline.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.patients.models import Patient

from .models import Document

# (media_kind, media_category, media_subtype, title, days_ago)
_PLAN = [
    ("xray", "xray", "panoramic", "Panoramic X-ray", 150),
    ("photo", "intraoral", "frontal", "Intraoral frontal", 150),
    ("photo", "intraoral", "occlusal_upper", "Intraoral occlusal upper", 150),
    ("xray", "xray", "bitewing", "Bitewing X-ray", 60),
    ("photo", "extraoral", "smile", "Smile photo", 60),
]


async def seed_media_demo(
    db: AsyncSession,
    clinic_id: UUID,
    dentist_id: UUID,
) -> dict[str, int]:
    """Seed a small photo/X-ray gallery for a spread of patients.

    Returns ``{"documents": n}``.
    """
    stats = {"documents": 0}
    now = datetime.now(UTC)

    patients_res = await db.execute(
        select(Patient).where(Patient.clinic_id == clinic_id).order_by(Patient.created_at)
    )
    patients = list(patients_res.scalars().all())
    if len(patients) < 10:
        return stats

    # Patients 0-4 each get the first (oldest) two gallery items;
    # patients 5-9 each get the newer bitewing + smile photo -- gives
    # every patient in that range at least one item without every
    # patient having an identical five-item gallery.
    for i, patient in enumerate(patients[:10]):
        items = _PLAN[:3] if i < 5 else _PLAN[3:]
        for media_kind, category, subtype, title, days_ago in items:
            captured_at = now - timedelta(days=days_ago)
            db.add(
                Document(
                    clinic_id=clinic_id,
                    patient_id=patient.id,
                    document_type="clinical_photo" if media_kind == "photo" else "xray",
                    title=title,
                    description=None,
                    original_filename=f"{subtype}.jpg",
                    storage_path=f"demo/media/{patient.id}/{subtype}-{int(captured_at.timestamp())}.jpg",
                    mime_type="image/jpeg",
                    file_size=204800,
                    media_kind=media_kind,
                    media_category=category,
                    media_subtype=subtype,
                    captured_at=captured_at,
                    tags=[],
                    uploaded_by=dentist_id,
                    status="active",
                    created_at=captured_at,
                    updated_at=captured_at,
                )
            )
            stats["documents"] += 1

    await db.flush()
    return stats
