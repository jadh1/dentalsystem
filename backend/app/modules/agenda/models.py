"""Agenda models — appointments + linked treatments + cabinets."""

from __future__ import annotations

from datetime import datetime
from typing import TYPE_CHECKING
from uuid import uuid4

from sqlalchemy import (
    DDL,
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    column,
    event,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import UUID, ExcludeConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database import Base, TimestampMixin

# Canonical status set. Mirrored in the frontend composable
# ``useAppointmentStatus.ts`` and kept in sync via a parity test.
APPOINTMENT_STATUSES: tuple[str, ...] = (
    "scheduled",
    "confirmed",
    "checked_in",
    "in_treatment",
    "completed",
    "cancelled",
    "no_show",
)

# Terminal statuses don't compete for slot exclusivity — a finished visit
# shouldn't block a brand-new booking at the same nominal professional/
# cabinet/time (ag_0004, issue referenced there). Both booking-conflict
# exclusion constraints below (ag_0007) use this same exemption; it's the
# one deliberate deviation from the literal "status != 'cancelled'" spec
# this fix started from — using it instead avoids regressing ag_0004.
TERMINAL_APPOINTMENT_STATUSES: tuple[str, ...] = ("cancelled", "completed", "no_show")
_ACTIVE_STATUS_WHERE = (
    "status NOT IN (" + ", ".join(f"'{s}'" for s in TERMINAL_APPOINTMENT_STATUSES) + ")"
)

if TYPE_CHECKING:
    from app.core.auth.models import Clinic, User
    from app.modules.patients.models import Patient


class Cabinet(Base, TimestampMixin):
    """Cabinet (physical scheduling slot) belonging to a clinic.

    Fase B.2 chunk 3 promoted cabinets from a JSONB column on
    ``clinic.cabinets`` to their own table with referential integrity.
    """

    __tablename__ = "cabinets"

    id: Mapped[UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid4)
    clinic_id: Mapped[UUID] = mapped_column(
        ForeignKey("clinics.id", ondelete="CASCADE"), index=True
    )
    name: Mapped[str] = mapped_column(String(50))
    color: Mapped[str] = mapped_column(String(7))  # Hex color
    display_order: Mapped[int] = mapped_column(Integer, default=0)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)

    clinic: Mapped[Clinic] = relationship(back_populates="cabinets")

    __table_args__ = (
        Index(
            "uq_cabinet_clinic_name",
            "clinic_id",
            "name",
            unique=True,
        ),
    )


class Appointment(Base, TimestampMixin):
    """Appointment entity."""

    __tablename__ = "appointments"

    id: Mapped[UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid4)
    clinic_id: Mapped[UUID] = mapped_column(ForeignKey("clinics.id"), index=True)
    patient_id: Mapped[UUID | None] = mapped_column(ForeignKey("patients.id"))
    professional_id: Mapped[UUID] = mapped_column(ForeignKey("users.id"))
    # Denormalized cabinet name (kept in sync on Cabinet rename). The
    # authoritative reference is ``cabinet_id`` — the string lets
    # legacy filters keep working during the frontend migration.
    # Both are nullable: a booked appointment may exist without a cabinet
    # decision until the patient arrives. The cabinet is assigned on the
    # kanban board when transitioning to ``in_treatment``.
    cabinet: Mapped[str | None] = mapped_column(String(50), nullable=True)
    cabinet_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("cabinets.id"), index=True, nullable=True
    )
    # When / by whom the current cabinet was last assigned. Denormalized
    # from ``appointment_cabinet_events``; kept in sync by
    # :meth:`AppointmentService.assign_cabinet`.
    cabinet_assigned_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    cabinet_assigned_by: Mapped[UUID | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    start_time: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    end_time: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    treatment_type: Mapped[str | None] = mapped_column(String(100))
    status: Mapped[str] = mapped_column(String(20), default="scheduled")
    # Timestamp of the latest status transition. Denormalized so the
    # calendar can render "waiting 12 min" without joining the history
    # table on every card. Kept in sync by ``AppointmentService.transition``.
    current_status_since: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    color: Mapped[str | None] = mapped_column(String(7))
    # GitHub #88/#89 (DF-87/DF-88): incremented exactly once per genuine
    # reschedule (a real start_time change) by AppointmentService
    # .update_appointment — never for a field-only edit. The one shared
    # identity notifications needs for the reminder dedup_key (so
    # moving A -> B -> back to A doesn't collide with the key A had
    # before) and for the ICS SEQUENCE on calendar invites (RFC 5545
    # §3.8.7.4 requires it to strictly increase on every real change).
    revision: Mapped[int] = mapped_column(Integer, default=0, server_default="0")

    clinic: Mapped[Clinic] = relationship(back_populates="appointments")
    # No ``back_populates`` — patients is foundational and cannot
    # reference consumer modules. The relationship stays
    # one-directional (Appointment → Patient).
    patient: Mapped[Patient | None] = relationship()
    professional: Mapped[User] = relationship(foreign_keys=[professional_id])
    cabinet_assigner: Mapped[User | None] = relationship(foreign_keys=[cabinet_assigned_by])
    cabinet_ref: Mapped[Cabinet | None] = relationship()

    # ``treatments`` is installed by treatment_plan's AppointmentTreatment
    # backref (#337): the link table is plan-owned (its planned-item FK is
    # NOT NULL), and this direction of the dependency is the undeclarable
    # one (#309). Agenda reads it duck-typed; eager loading goes through
    # the planned-work provider.

    status_events: Mapped[list[AppointmentStatusEvent]] = relationship(
        back_populates="appointment",
        cascade="all, delete-orphan",
        order_by="AppointmentStatusEvent.changed_at",
    )

    cabinet_events: Mapped[list[AppointmentCabinetEvent]] = relationship(
        back_populates="appointment",
        cascade="all, delete-orphan",
        order_by="AppointmentCabinetEvent.changed_at",
    )

    __table_args__ = (
        # idx_appointment_slot (ag_0001/ag_0004) is gone as of ag_0007 —
        # the two EXCLUDE constraints below fully subsume it: any two rows
        # sharing a start_time have a trivially-overlapping range, so exact
        # matches are still caught, plus now true overlaps and NULL-cabinet
        # collisions are too (see module CLAUDE.md "Booking conflicts").
        CheckConstraint(
            "status IN (" + ", ".join(f"'{s}'" for s in APPOINTMENT_STATUSES) + ")",
            name="ck_appointment_status_valid",
        ),
        CheckConstraint(
            "end_time > start_time",
            name="ck_appointment_end_after_start",
        ),
        # Professional-level conflict guard — deliberately GLOBAL (no
        # clinic_id in the key). A practitioner physically cannot be in two
        # places at once, so this also closes cross-clinic double-booking
        # for a professional who belongs to more than one clinic (ADR 0043).
        # professional_id is NOT NULL at the column level (confirmed against
        # the live schema, ag_0001) so no "IS NOT NULL" guard is needed here.
        ExcludeConstraint(
            (column("professional_id"), "="),
            (
                func.tstzrange(column("start_time"), column("end_time"), text("'[)'")),
                "&&",
            ),
            where=text(_ACTIVE_STATUS_WHERE),
            using="gist",
            name="excl_appointment_professional_overlap",
        ),
        # Room-level conflict guard — scoped per clinic (cabinets are a
        # clinic-specific physical resource, unlike professionals). Rows
        # with cabinet_id IS NULL (the deferred-assignment default, #51)
        # are exempt here by design: the professional-level constraint
        # above is the NULL-independent backstop for those.
        ExcludeConstraint(
            (column("clinic_id"), "="),
            (column("cabinet_id"), "="),
            (
                func.tstzrange(column("start_time"), column("end_time"), text("'[)'")),
                "&&",
            ),
            where=text(_ACTIVE_STATUS_WHERE + " AND cabinet_id IS NOT NULL"),
            using="gist",
            name="excl_appointment_cabinet_overlap",
        ),
    )


# The two EXCLUDE constraints above need btree_gist (it supplies the `=`
# GiST operator class for plain equality columns alongside the range
# `&&`). The real DB gets it from the ag_0007 migration; this hook covers
# ``Base.metadata.create_all()`` instead, which is how the test suite
# builds its schema (``tests/conftest.py`` — no Alembic involved) and
# otherwise never runs that extension's migration at all.
event.listen(
    Appointment.__table__,
    "before_create",
    DDL("CREATE EXTENSION IF NOT EXISTS btree_gist"),
)


class AppointmentStatusEvent(Base):
    """Append-only audit trail for appointment status transitions.

    One row per transition. ``from_status`` is NULL only for the synthetic
    "created" event (first row for each appointment). ``changed_by`` is
    nullable to tolerate backfill rows from the initial migration where
    the acting user cannot be recovered.
    """

    __tablename__ = "appointment_status_events"

    id: Mapped[UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid4)
    clinic_id: Mapped[UUID] = mapped_column(ForeignKey("clinics.id"), index=True)
    appointment_id: Mapped[UUID] = mapped_column(
        ForeignKey("appointments.id", ondelete="CASCADE"), index=True
    )
    from_status: Mapped[str | None] = mapped_column(String(20), nullable=True)
    to_status: Mapped[str] = mapped_column(String(20))
    changed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    changed_by: Mapped[UUID | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    note: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    appointment: Mapped[Appointment] = relationship(back_populates="status_events")
    actor: Mapped[User | None] = relationship()

    __table_args__ = (
        Index(
            "ix_appointment_status_events_appointment_changed_at",
            "appointment_id",
            "changed_at",
        ),
    )


class AppointmentCabinetEvent(Base):
    """Append-only audit trail for cabinet assignments.

    Kept separate from ``appointment_status_events`` so analytics queries
    stay simple (one event table per concern). ``from_cabinet_id`` is NULL
    on the very first assignment; ``to_cabinet_id`` is NULL on an unassign.
    """

    __tablename__ = "appointment_cabinet_events"

    id: Mapped[UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid4)
    clinic_id: Mapped[UUID] = mapped_column(ForeignKey("clinics.id"), index=True)
    appointment_id: Mapped[UUID] = mapped_column(
        ForeignKey("appointments.id", ondelete="CASCADE"), index=True
    )
    from_cabinet_id: Mapped[UUID | None] = mapped_column(ForeignKey("cabinets.id"), nullable=True)
    to_cabinet_id: Mapped[UUID | None] = mapped_column(ForeignKey("cabinets.id"), nullable=True)
    changed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    changed_by: Mapped[UUID | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    note: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    appointment: Mapped[Appointment] = relationship(back_populates="cabinet_events")
    actor: Mapped[User | None] = relationship(foreign_keys=[changed_by])
    from_cabinet: Mapped[Cabinet | None] = relationship(foreign_keys=[from_cabinet_id])
    to_cabinet: Mapped[Cabinet | None] = relationship(foreign_keys=[to_cabinet_id])

    __table_args__ = (
        Index(
            "ix_appointment_cabinet_events_appointment_changed_at",
            "appointment_id",
            "changed_at",
        ),
    )
