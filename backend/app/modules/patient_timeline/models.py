"""Patient timeline model.

Denormalized audit log of patient-scoped events. Moved from
``app.modules.clinical.models`` in Fase B.3. The backing table
(``patient_timeline``) keeps its name so cross-module FKs continue
to resolve.
"""

from __future__ import annotations

from datetime import datetime
from typing import TYPE_CHECKING
from uuid import uuid4

from sqlalchemy import DateTime, ForeignKey, Index, Integer, String, Text, func
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database import Base

if TYPE_CHECKING:
    from app.core.auth.models import Clinic, User
    from app.modules.patients.models import Patient


class PatientTimeline(Base):
    """Denormalized timeline of patient events for efficient retrieval."""

    __tablename__ = "patient_timeline"

    id: Mapped[UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid4)
    clinic_id: Mapped[UUID] = mapped_column(ForeignKey("clinics.id"), index=True)
    patient_id: Mapped[UUID] = mapped_column(ForeignKey("patients.id"), index=True)
    event_type: Mapped[str] = mapped_column(String(50))
    event_category: Mapped[str] = mapped_column(String(30))
    source_table: Mapped[str] = mapped_column(String(50))
    source_id: Mapped[UUID] = mapped_column(UUID(as_uuid=True))
    title: Mapped[str] = mapped_column(String(200))
    description: Mapped[str | None] = mapped_column(Text)
    event_data: Mapped[dict | None] = mapped_column(JSONB)
    occurred_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    created_by: Mapped[UUID | None] = mapped_column(ForeignKey("users.id"))
    # B15: set only for rows applied through the durable outbox sweep
    # (``TimelineService.process_outbox``). Its partial unique index is
    # what makes re-applying the same outbox row (e.g. after a crash
    # between insert and marking the row done) a no-op rather than a
    # duplicate row — see pt_0002's migration docstring.
    source_outbox_id: Mapped[UUID | None] = mapped_column(UUID(as_uuid=True))

    clinic: Mapped[Clinic] = relationship()
    # No ``back_populates`` — patients is foundational and cannot
    # reference consumer modules. The relationship stays
    # one-directional (PatientTimeline → Patient).
    patient: Mapped[Patient] = relationship()
    created_by_user: Mapped[User | None] = relationship()

    __table_args__ = (
        Index("idx_timeline_patient_date", "patient_id", "occurred_at"),
        Index("idx_timeline_clinic_patient", "clinic_id", "patient_id"),
        Index(
            "ux_timeline_source_outbox_id",
            "source_outbox_id",
            unique=True,
            postgresql_where=source_outbox_id.isnot(None),
        ),
    )


class PatientTimelineOutbox(Base):
    """Durable dispatch outbox for patient_timeline's event handlers (B15).

    A handler enqueues a row here (fast, own-session, same reliability
    contract as before); ``TimelineService.process_outbox`` sweeps
    pending rows (``FOR UPDATE SKIP LOCKED``, per-row commit —
    B15-dep.partial_failure) and applies each to ``patient_timeline``.
    """

    __tablename__ = "patient_timeline_outbox"

    id: Mapped[UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid4)
    clinic_id: Mapped[UUID] = mapped_column(ForeignKey("clinics.id"), index=True)
    event_type: Mapped[str] = mapped_column(String(100))
    payload: Mapped[dict] = mapped_column(JSONB)
    status: Mapped[str] = mapped_column(String(20), default="pending", server_default="pending")
    attempts: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    last_error: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    processed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    __table_args__ = (Index("idx_timeline_outbox_status_created", "status", "created_at"),)
