"""calendar_sync models.

``CalendarConnection`` is one staff member's personal link to an external
calendar (Google or Microsoft), scoped ``(clinic_id, user_id, provider)`` —
mirrors ``schedules.ProfessionalWeeklySchedule``'s ``(clinic_id, user_id)``
precedent, extended with ``provider`` because the same person can connect
both Google and Outlook at once. OAuth accounts are personal, not
clinic-shared, so this is keyed by the staff member, not the clinic alone.

``CalendarEventMapping`` is both the outbox queue row and the audit record
for syncing one appointment to one connection — same double-duty split as
``integrations.models.WebhookDelivery`` / ``notifications.models.
CommunicationMessage`` (chosen over a separate outbox table: there is
exactly one row per (appointment, connection) pair to track, never a
one-to-many fan-out needing its own queue identity).

Tokens are Fernet-encrypted at rest via the project-wide
``app.core.email.encryption`` util — never a bespoke encryption scheme.
Tables live on this module's own Alembic branch (``calendar_sync``) so
uninstall drops them cleanly.
"""

from __future__ import annotations

from datetime import datetime
from typing import TYPE_CHECKING
from uuid import uuid4

from sqlalchemy import (
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database import Base, TimestampMixin

if TYPE_CHECKING:
    from app.core.auth.models import Clinic, User

# Honest status enum (mirrors the whatsapp_kapso/telephony "only show
# connected after a real provider call succeeded" pattern):
#   not_configured — projected, never stored: either no row exists yet, or
#                    the instance has no GOOGLE_*/MICROSOFT_* client
#                    credentials configured (see router.get_settings).
#   connected      — tokens stored AND a live "list calendars" call
#                    succeeded at connect time (or the most recent sync).
#   error          — tokens stored but the last provider call failed
#                    (expired/revoked grant, scope problem, transport
#                    error, ...); last_error carries the detail.
#   disconnected   — the staff member explicitly disconnected; row kept
#                    for audit, tokens cleared.
CALENDAR_CONNECTION_STATUSES: tuple[str, ...] = ("connected", "error", "disconnected")

CALENDAR_SYNC_STATUSES: tuple[str, ...] = ("pending", "synced", "failed", "skipped")

PROVIDERS: tuple[str, ...] = ("google", "microsoft")


class CalendarConnection(Base, TimestampMixin):
    """One staff member's personal Google/Microsoft calendar connection."""

    __tablename__ = "calendar_connections"

    id: Mapped[UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid4)
    clinic_id: Mapped[UUID] = mapped_column(ForeignKey("clinics.id"), index=True)
    user_id: Mapped[UUID] = mapped_column(ForeignKey("users.id"), index=True)

    provider: Mapped[str] = mapped_column(String(20))  # "google" | "microsoft"
    status: Mapped[str] = mapped_column(String(20), default="error")

    access_token_encrypted: Mapped[str] = mapped_column(Text)
    refresh_token_encrypted: Mapped[str] = mapped_column(Text)
    token_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), default=None)

    # Which calendar on the provider side events get written to (e.g.
    # Google's "primary" or a specific calendarId; Graph's default
    # calendar id). Resolved from the provider at connect time.
    external_calendar_id: Mapped[str | None] = mapped_column(String(255), default=None)

    # GitHub #110 (DF-109): set ONLY by a real successful appointment
    # write in `_dispatch_one` — never by `complete_connect`'s own OAuth
    # success (that's `last_connected_at` below). Before this split, a
    # staff member simply re-authenticating (no appointment ever synced
    # since) made this look like recent appointment-sync activity.
    last_synced_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), default=None)
    # When the OAuth connect/reconnect flow last completed successfully
    # (token exchange + a live "list calendars" call both succeeded) —
    # transport/authentication evidence only, distinct from
    # `last_synced_at`'s "an appointment actually reached the provider".
    last_connected_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), default=None
    )
    last_error: Mapped[str | None] = mapped_column(Text, default=None)

    clinic: Mapped[Clinic] = relationship(foreign_keys=[clinic_id])
    user: Mapped[User] = relationship(foreign_keys=[user_id])

    __table_args__ = (
        UniqueConstraint(
            "clinic_id", "user_id", "provider", name="uq_calendar_connection_user_provider"
        ),
        Index("idx_calendar_connections_clinic", "clinic_id"),
        Index("idx_calendar_connections_user", "user_id"),
    )


class CalendarEventMapping(Base, TimestampMixin):
    """Outbox row + audit record: syncing one appointment to one connection.

    One-way (Dentisflow → external) only — see
    ``docs/adr/0045-calendar-sync-one-way.md``. ``external_event_id`` is
    null until the first successful ``create_event`` call.
    """

    __tablename__ = "calendar_event_mappings"

    id: Mapped[UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid4)
    # Cross-module FK — legal because `agenda` is in this module's
    # `manifest.depends`.
    appointment_id: Mapped[UUID] = mapped_column(ForeignKey("appointments.id"), index=True)
    connection_id: Mapped[UUID] = mapped_column(ForeignKey("calendar_connections.id"), index=True)
    # Denormalized for tenant-scoped queries/audit without a join, same as
    # WebhookDelivery.clinic_id.
    clinic_id: Mapped[UUID] = mapped_column(ForeignKey("clinics.id"), index=True)

    external_event_id: Mapped[str | None] = mapped_column(String(255), default=None)
    # Phase 2 closure (calendar-selection-change gap): the
    # external_calendar_id the connection pointed at when
    # external_event_id was created. Compared against the connection's
    # *current* external_calendar_id on every dispatch tick — if they
    # differ, the event above belongs to a calendar this connection no
    # longer syncs to, so it must be deleted there and a fresh one
    # created against the new calendar, never updated in place (which
    # would target the new calendar with an event id that belongs to
    # the old one). NULL until the first successful create.
    synced_calendar_id: Mapped[str | None] = mapped_column(String(255), default=None)
    sync_status: Mapped[str] = mapped_column(String(20), default="pending")
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    max_attempts: Mapped[int] = mapped_column(Integer, default=5)
    last_attempt_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), default=None)
    last_error: Mapped[str | None] = mapped_column(Text, default=None)

    connection: Mapped[CalendarConnection] = relationship(foreign_keys=[connection_id])
    clinic: Mapped[Clinic] = relationship(foreign_keys=[clinic_id])

    __table_args__ = (
        UniqueConstraint(
            "appointment_id", "connection_id", name="uq_calendar_event_mapping_appt_connection"
        ),
        Index("idx_calendar_event_mappings_clinic", "clinic_id"),
        Index("idx_calendar_event_mappings_connection", "connection_id"),
        Index(
            "idx_calendar_event_mappings_poll",
            "sync_status",
            "updated_at",
        ),
    )
