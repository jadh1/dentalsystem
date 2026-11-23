"""whatsapp_kapso models — per-clinic Kapso credentials + template cache.

Secrets (api key, webhook secret) are Fernet-encrypted at rest via the
project-wide ``app.core.email.encryption`` util. Tables live on the module's
own Alembic branch so uninstall drops them cleanly.
"""

from datetime import datetime
from typing import TYPE_CHECKING
from uuid import uuid4

from sqlalchemy import (
    Boolean,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    LargeBinary,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database import Base, TimestampMixin

if TYPE_CHECKING:
    from app.core.auth.models import Clinic
    from app.modules.patients.models import Patient


class WhatsappKapsoSettings(Base, TimestampMixin):
    """Per-clinic Kapso connection: credentials + connected number."""

    __tablename__ = "whatsapp_kapso_settings"

    id: Mapped[UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid4)
    clinic_id: Mapped[UUID] = mapped_column(ForeignKey("clinics.id"), unique=True, index=True)

    api_key_encrypted: Mapped[str] = mapped_column(Text)
    # Kapso/Meta phone number id — the tenant key on every webhook event.
    phone_number_id: Mapped[str] = mapped_column(String(64), index=True)
    business_account_id: Mapped[str | None] = mapped_column(String(64), default=None)
    webhook_secret_encrypted: Mapped[str] = mapped_column(Text)
    display_phone_number: Mapped[str | None] = mapped_column(String(32), default=None)

    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    is_verified: Mapped[bool] = mapped_column(Boolean, default=False)
    last_verified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), default=None)
    last_template_sync_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), default=None
    )

    clinic: Mapped["Clinic"] = relationship(foreign_keys=[clinic_id])

    __table_args__ = (
        Index("idx_whatsapp_kapso_settings_clinic", "clinic_id"),
        Index("idx_whatsapp_kapso_settings_phone_number_id", "phone_number_id"),
    )


class WhatsappKapsoTemplate(Base, TimestampMixin):
    """Cache of the clinic's Meta templates synced from Kapso (for the picker)."""

    __tablename__ = "whatsapp_kapso_templates"

    id: Mapped[UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid4)
    clinic_id: Mapped[UUID] = mapped_column(ForeignKey("clinics.id"), index=True)

    name: Mapped[str] = mapped_column(String(200))
    language: Mapped[str] = mapped_column(String(10))
    status: Mapped[str] = mapped_column(String(20))  # approved | pending | rejected
    category: Mapped[str | None] = mapped_column(String(50), default=None)
    synced_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), default=None)

    clinic: Mapped["Clinic"] = relationship(foreign_keys=[clinic_id])

    __table_args__ = (
        UniqueConstraint("clinic_id", "name", "language", name="uq_whatsapp_kapso_template"),
        Index("idx_whatsapp_kapso_templates_clinic", "clinic_id"),
    )


class WhatsappKapsoInboundEvent(Base, TimestampMixin):
    """Durable staging row for one signature-verified webhook delivery.

    Phase A (the webhook handler) only verifies the signature, resolves the
    clinic and inserts this row — it does no interpretation. Phase B (a
    scheduler job) drains ``pending``/``failed`` rows with per-row
    isolation, mirroring ``notifications.dispatch_outbox``'s poller. A bug
    in interpretation logic flips this row's ``status``/``error_message``;
    it can never turn into a failure response already sent to Kapso.
    """

    __tablename__ = "whatsapp_kapso_inbound_events"

    id: Mapped[UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid4)
    clinic_id: Mapped[UUID] = mapped_column(ForeignKey("clinics.id"), index=True)

    # The exact bytes the signature was verified against — never re-derive
    # from a parsed/re-serialized copy.
    raw_body: Mapped[bytes] = mapped_column(LargeBinary)
    # X-Idempotency-Key / X-Webhook-Batch / X-Batch-Size, whatever Kapso
    # sent — captured once so the processor never needs the original
    # request object.
    headers: Mapped[dict] = mapped_column(JSONB)

    status: Mapped[str] = mapped_column(
        String(20), default="pending", server_default="pending", index=False
    )  # pending | processing | done | failed
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    max_attempts: Mapped[int] = mapped_column(Integer, default=5)
    error_message: Mapped[str | None] = mapped_column(Text, default=None)

    received_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    processed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), default=None)

    clinic: Mapped["Clinic"] = relationship(foreign_keys=[clinic_id])

    __table_args__ = (
        Index("idx_whatsapp_kapso_inbound_events_clinic", "clinic_id"),
        Index(
            "idx_whatsapp_kapso_inbound_events_poll",
            "status",
            "received_at",
            postgresql_where=text("status IN ('pending', 'failed')"),
        ),
    )


class WhatsappContactIdentity(Base, TimestampMixin):
    """One known identifier for a WhatsApp contact, scoped to a clinic.

    A contact can accumulate independent identifiers over time — phone
    number, Business-Scoped User ID, username — per Kapso's own
    ``whatsapp.contact.identity_changed`` event. Modeled as a table (not a
    single column on an existing row) so all three can resolve to one
    patient without two different patients ever being silently merged
    because they happen to share one identifier: each identifier type has
    its own partial-unique index, and ``patient_id`` stays nullable
    (unlinked) until an explicit, separate action links it — identical to
    how an unmatched phone number is already recorded today.
    """

    __tablename__ = "whatsapp_contact_identities"

    id: Mapped[UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid4)
    clinic_id: Mapped[UUID] = mapped_column(ForeignKey("clinics.id"), index=True)
    patient_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("patients.id"), index=True, default=None
    )

    phone_number: Mapped[str | None] = mapped_column(String(32), default=None)
    business_scoped_user_id: Mapped[str | None] = mapped_column(String(128), default=None)
    username: Mapped[str | None] = mapped_column(String(128), default=None)

    clinic: Mapped["Clinic"] = relationship(foreign_keys=[clinic_id])
    patient: Mapped["Patient | None"] = relationship(foreign_keys=[patient_id])

    __table_args__ = (
        Index("idx_whatsapp_contact_identities_clinic", "clinic_id"),
        Index("idx_whatsapp_contact_identities_patient", "patient_id"),
        Index(
            "uq_whatsapp_contact_identities_phone",
            "clinic_id",
            "phone_number",
            unique=True,
            postgresql_where=text("phone_number IS NOT NULL"),
        ),
        Index(
            "uq_whatsapp_contact_identities_bsuid",
            "clinic_id",
            "business_scoped_user_id",
            unique=True,
            postgresql_where=text("business_scoped_user_id IS NOT NULL"),
        ),
        Index(
            "uq_whatsapp_contact_identities_username",
            "clinic_id",
            "username",
            unique=True,
            postgresql_where=text("username IS NOT NULL"),
        ),
    )
