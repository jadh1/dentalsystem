"""Demo data seed for the imaging_ai module.

Only invoked by ``backend/scripts/seed_demo.py`` and only when the
``imaging_ai`` module is ``installed`` in ``core_module``. Lives inside
the module so uninstalling imaging_ai also removes this seed code.

Deliberately has no dependency on ``imaging_viewer`` (see this module's
CLAUDE.md) — it queries ``media.Document`` rows directly, the same way
the real series picker does. Must run *after* whichever seed indexed
those documents (``imaging_viewer``'s seed, when installed) so there
are DICOM-shaped documents to attach jobs to; if none exist yet this
is a no-op.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.media.models import Document

from .models import (
    JOB_DONE,
    JOB_FAILED,
    JOB_PROPOSED,
    JOB_QUEUED,
    REVIEW_CONFIRMED,
    REVIEW_NA,
    REVIEW_PENDING,
    AiJob,
)

_DONE_RESULT_EXCERPT = (
    "pano v1.3 :: 2 findings — caries (distal, tooth 36, conf 0.82); "
    "bone-loss-flag (tooth 46, conf 0.61). runtime 4.2s"
)


async def seed_imaging_ai_demo(
    db: AsyncSession, clinic_id: UUID, queued_by: UUID
) -> dict[str, int]:
    """Seed a handful of AI jobs over existing DICOM-shaped documents.

    Returns a stats dict for the seed-demo summary.
    """
    stats = {"done_confirmed": 0, "done_pending_review": 0, "failed": 0, "queued": 0, "proposed": 0}

    documents = (
        (
            await db.execute(
                select(Document)
                .where(
                    Document.clinic_id == clinic_id,
                    Document.mime_type == "application/dicom",
                )
                .order_by(Document.created_at)
            )
        )
        .scalars()
        .all()
    )
    if not documents:
        return stats

    now = datetime.now(UTC)

    def _job(
        *,
        document: Document,
        status: str,
        review_status: str,
        queued: UUID | None,
        confirmed: UUID | None,
        confirmed_at: datetime | None,
        log_excerpt: str | None,
        error: str | None,
        created_days_ago: int,
    ) -> AiJob:
        return AiJob(
            id=uuid4(),
            clinic_id=clinic_id,
            patient_id=document.patient_id,
            document_id=document.id,
            series_document_ids=[],
            backend="pano",
            model_id="dental-pano-ai",
            model_version="s3-weights",
            status=status,
            queued_by=queued,
            review_status=review_status,
            confirmed_by=confirmed,
            confirmed_at=confirmed_at,
            log_excerpt=log_excerpt,
            error=error,
            artifact_document_ids=[],
            created_at=now - timedelta(days=created_days_ago),
        )

    doc = documents[0]
    db.add(
        _job(
            document=doc,
            status=JOB_DONE,
            review_status=REVIEW_CONFIRMED,
            queued=queued_by,
            confirmed=queued_by,
            confirmed_at=now - timedelta(days=6),
            log_excerpt=_DONE_RESULT_EXCERPT,
            error=None,
            created_days_ago=7,
        )
    )
    stats["done_confirmed"] += 1

    if len(documents) > 1:
        doc = documents[1]
        db.add(
            _job(
                document=doc,
                status=JOB_DONE,
                review_status=REVIEW_PENDING,
                queued=queued_by,
                confirmed=None,
                confirmed_at=None,
                log_excerpt=_DONE_RESULT_EXCERPT,
                error=None,
                created_days_ago=1,
            )
        )
        stats["done_pending_review"] += 1

    if len(documents) > 2:
        doc = documents[2]
        db.add(
            _job(
                document=doc,
                status=JOB_FAILED,
                review_status=REVIEW_NA,
                queued=queued_by,
                confirmed=None,
                confirmed_at=None,
                log_excerpt="pano v1.3 :: decode error at frame 0",
                error="Unsupported transfer syntax: JPEG2000 (compressed codec not bundled)",
                created_days_ago=3,
            )
        )
        stats["failed"] += 1

    if len(documents) > 3:
        doc = documents[3]
        db.add(
            _job(
                document=doc,
                status=JOB_QUEUED,
                review_status=REVIEW_PENDING,
                queued=queued_by,
                confirmed=None,
                confirmed_at=None,
                log_excerpt=None,
                error=None,
                created_days_ago=0,
            )
        )
        stats["queued"] += 1

    if len(documents) > 4:
        doc = documents[4]
        # A genuinely *proposed* row (unsupervised-agent session) — never
        # goes through `_job()`'s queued-by-a-human shape: queued_by is
        # null by construction until a clinician confirms it.
        db.add(
            AiJob(
                id=uuid4(),
                clinic_id=clinic_id,
                patient_id=doc.patient_id,
                document_id=doc.id,
                series_document_ids=[],
                backend="pano",
                model_id="dental-pano-ai",
                model_version="s3-weights",
                status=JOB_PROPOSED,
                queued_by=None,
                review_status=REVIEW_PENDING,
                confirmed_by=None,
                confirmed_at=None,
                log_excerpt=None,
                error=None,
                artifact_document_ids=[],
                created_at=now,
            )
        )
        stats["proposed"] += 1

    await db.flush()
    return stats
