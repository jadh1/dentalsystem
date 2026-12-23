"""Notifications module database models (multi-channel).

Generalized from email-only to a channel-agnostic gateway:
- ``NotificationTemplate`` (was ``EmailTemplate``) carries a ``channel`` and,
  for WhatsApp, a Meta/Kapso approved-template name.
- ``CommunicationMessage`` (was ``EmailLog``) is BOTH the outbox queue row
  and the immutable-ish audit record, across every channel.
- ``NotificationPreference`` gains per-channel WhatsApp opt-in + the 24h
  session-window marker.
- ``ClinicChannelSettings`` (new) records which adapter handles which
  channel per clinic (no secrets — those live in the vendor module).
"""

from datetime import date, datetime
from typing import TYPE_CHECKING, Literal, get_args
from uuid import uuid4

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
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


# Every ``notification_type`` the product enqueues. A patient's per-type
# opt-out is keyed by these, and an absent key reads as consent, so a key
# outside this list is an opt-out that silently never applies (#683). The
# write schema is typed with the Literal; ``NOTIFICATION_TYPES`` is the
# membership-test shape, derived so the two cannot drift.
NotificationType = Literal[
    "appointment_confirmation",
    "appointment_reminder",
    "appointment_cancelled",
    "appointment_reschedule",
    "budget_sent",
    "budget_accepted",
    "budget_reminder",
    "invoice_sent",
    "recall_reminder",
    "welcome",
    "prescription_issued",
    "payment_recorded",
    "credit_note_issued",
    "treatment_completed",
    "staff_task_created",
    "lab_order_status_changed",
    "copilot_morning_digest",
    "verifactu_record_rejected",
    "verifactu_cert_expiry",
    "appointment_checked_in",
]
NOTIFICATION_TYPES: tuple[str, ...] = get_args(NotificationType)

# Types whose ``patient_id`` is always None (handlers.py's
# on_copilot_digest_requested: a staff recipient, addressed by email
# directly, with force_send=True — copilot's own digest_enabled +
# recipient-list settings are the real gate). These must never surface as
# a patient opt-out preference, a patient-targeted manual/agent send
# choice, or a clinic-level per-type toggle this module owns — all of
# which assume a patient recipient. ``lab_order_status_changed`` joins
# this set for the same reason: the lab_orders module's own event
# payload/consumers treat a status change as a lab/clinic-staff concern
# (who sent it, whose chairside queue it affects), never a patient-facing
# update (B34, Phase 1 reconciliation D.2).
STAFF_NOTIFICATION_TYPES: tuple[str, ...] = (
    "copilot_morning_digest",
    "staff_task_created",
    "lab_order_status_changed",
    # SUB-H: the two verifactu alert call sites (rejected record, cert
    # expiry) address clinic admins directly by email, same shape as the
    # three above — never a patient.
    "verifactu_record_rejected",
    "verifactu_cert_expiry",
    # GitHub #59: the assigned doctor + reception staff, addressed by
    # recipient_user_id via the staff PUSH channel (B35a-dep.multichannel)
    # — never the patient who just arrived.
    "appointment_checked_in",
)

PATIENT_NOTIFICATION_TYPES: tuple[str, ...] = tuple(
    t for t in NOTIFICATION_TYPES if t not in STAFF_NOTIFICATION_TYPES
)
PatientNotificationType = Literal[*PATIENT_NOTIFICATION_TYPES]


def default_type_preferences() -> dict[str, bool]:
    """Every patient-facing type opted in: the stored record of what the
    patient was asked. Staff-only types (see ``STAFF_NOTIFICATION_TYPES``)
    are deliberately excluded — a patient cannot opt in or out of a
    notification they never receive."""
    return dict.fromkeys(PATIENT_NOTIFICATION_TYPES, True)


class NotificationTemplate(Base, TimestampMixin):
    """Customizable notification template, per channel.

    Templates can be system-level (clinic_id=None) or per-clinic. For
    ``channel='email'`` the ``subject``/``body_html`` are used; for
    ``channel='whatsapp'`` the ``provider_template_name`` (a Meta-approved
    HSM) is used and ``variables`` holds the ordered substitution list.
    """

    __tablename__ = "notification_templates"

    id: Mapped[UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid4)
    clinic_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("clinics.id"), index=True, default=None
    )  # NULL = system template

    # Identification
    channel: Mapped[str] = mapped_column(String(20), default="email", index=True)
    template_key: Mapped[str] = mapped_column(String(100), index=True)
    locale: Mapped[str] = mapped_column(String(5), default="es")  # es, en

    # Email content (ignored for non-email channels)
    subject: Mapped[str | None] = mapped_column(String(255), default=None)
    body_html: Mapped[str | None] = mapped_column(Text, default=None)
    body_text: Mapped[str | None] = mapped_column(Text, default=None)

    # WhatsApp / provider-template content (ignored for email)
    provider_template_name: Mapped[str | None] = mapped_column(String(200), default=None)
    provider_template_status: Mapped[str | None] = mapped_column(
        String(20), default=None
    )  # approved, pending, rejected

    # Metadata
    variables: Mapped[dict | None] = mapped_column(JSONB, default=None)
    description: Mapped[str | None] = mapped_column(String(500), default=None)

    # GitHub #155: draft/published/archived lifecycle. Default "published"
    # is deliberate, not an oversight — every pre-#155 caller (the existing
    # "override a system template" edit flow) creates a row that must stay
    # live immediately, exactly as before. Only the NEW "New"/"Duplicate"
    # actions explicitly request "draft" so a brand-new template can be
    # authored without ever auto-sending (service.py's create_template/
    # get_template enforce this — see their own docstrings).
    status: Mapped[str] = mapped_column(String(20), default="published", server_default="published")
    # Declared, typed variable schema for a custom (non-catalog) template —
    # the catalog's 22 built-in keys still derive this from their real
    # Jinja file instead (service.validate_required_variables); a custom
    # key has no file to introspect, so an admin declares it explicitly.
    required_variables: Mapped[list[str] | None] = mapped_column(JSONB, default=None)
    # Explicit manual-use / event-mapping (GitHub #155 acceptance
    # criteria): names the NotificationType this custom template is meant
    # to be triggered for via POST /notifications/send, or NULL for
    # "manual send only, never auto-triggered." A custom key can never be
    # a real NotificationType (that enum is closed), so this is purely
    # documentation/intent for staff — it does not itself wire up a new
    # automatic trigger.
    trigger_event: Mapped[str | None] = mapped_column(String(100), default=None)

    # Flags
    is_system: Mapped[bool] = mapped_column(Boolean, default=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)

    # Relationships
    clinic: Mapped["Clinic | None"] = relationship(foreign_keys=[clinic_id])
    versions: Mapped[list["NotificationTemplateVersion"]] = relationship(
        back_populates="template",
        cascade="all, delete-orphan",
        order_by="NotificationTemplateVersion.created_at.desc()",
    )

    __table_args__ = (
        UniqueConstraint(
            "clinic_id",
            "template_key",
            "locale",
            "channel",
            name="uq_notification_template_clinic_key_locale_channel",
        ),
        Index("idx_notification_templates_clinic", "clinic_id"),
        Index("idx_notification_templates_key", "template_key"),
        CheckConstraint(
            "status IN ('draft', 'published', 'archived')",
            name="ck_notification_template_status",
        ),
    )


class NotificationTemplateVersion(Base):
    """Append-only content snapshot for a ``NotificationTemplate`` (GitHub
    #155) — one row per content-changing save (create/duplicate/update),
    so an admin can see and restore a previous version. Status changes
    alone (publish/archive) don't snapshot — there's no content to
    restore from those.

    No ``TimestampMixin``/``updated_at`` — a version, once written, is
    never mutated; ``created_at`` alone is its full history.
    """

    __tablename__ = "notification_template_versions"

    id: Mapped[UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid4)
    template_id: Mapped[UUID] = mapped_column(
        ForeignKey("notification_templates.id", ondelete="CASCADE"), index=True
    )
    subject: Mapped[str | None] = mapped_column(String(255), default=None)
    body_html: Mapped[str | None] = mapped_column(Text, default=None)
    body_text: Mapped[str | None] = mapped_column(Text, default=None)
    description: Mapped[str | None] = mapped_column(String(500), default=None)
    required_variables: Mapped[list[str] | None] = mapped_column(JSONB, default=None)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("now()")
    )
    created_by_user_id: Mapped[UUID | None] = mapped_column(ForeignKey("users.id"), default=None)

    template: Mapped["NotificationTemplate"] = relationship(back_populates="versions")

    __table_args__ = (Index("idx_notification_template_versions_template", "template_id"),)


class NotificationPreference(Base, TimestampMixin):
    """Notification preferences for patients or users.

    Stores opt-in/opt-out settings. Either patient_id or user_id is set.
    """

    __tablename__ = "notification_preferences"

    id: Mapped[UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid4)
    clinic_id: Mapped[UUID] = mapped_column(ForeignKey("clinics.id"), index=True)

    # Subject - either patient or user
    patient_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("patients.id"), index=True, default=None
    )
    user_id: Mapped[UUID | None] = mapped_column(ForeignKey("users.id"), index=True, default=None)

    # Channel master toggles
    email_enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    # WhatsApp uses patients.phone as the number. Opt-out, like email: an
    # explicit False blocks; a missing row means the patient is reachable.
    whatsapp_enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    whatsapp_opt_in_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), default=None
    )
    # SMS uses patients.phone as the number (E.164). Opt-out, like email:
    # an explicit False blocks; a missing row means the patient is
    # reachable. sms_opt_in_at mirrors whatsapp_opt_in_at for the
    # consent trail.
    sms_enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    sms_opt_in_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), default=None)
    # GitHub #389 (shared Dentisflow-owned WhatsApp sender, approved
    # 2026-12-23): a DELIBERATELY DIFFERENT consent shape from
    # whatsapp_enabled above. That flag is opt-OUT (default True — a
    # missing row means reachable) because it governs a clinic's own
    # dedicated/self-managed number. Routing through a number shared
    # across multiple clinics is more privacy-sensitive, so this is
    # opt-IN (default False — a missing or False row means NOT
    # reachable via the shared sender, regardless of whatsapp_enabled).
    # whatsapp_kapso.KapsoAdapter checks this as a hard gate, independent
    # of clinic-level WhatsappSharedSenderParticipation.contractually_
    # authorized — a clinic being authorized never implies any one
    # patient has opted in.
    whatsapp_shared_sender_opt_in: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default=text("false")
    )
    whatsapp_shared_sender_opt_in_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), default=None
    )
    # WebPush uses the patient's registered browser subscriptions.
    # Opt-out, like email/WhatsApp: explicit False blocks; a missing
    # row means the patient is reachable (if they have a subscription).
    push_enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    # Last inbound message timestamp — opens the 24h free-form session window.
    last_inbound_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), default=None)

    # Per-type preferences (channel-agnostic opt-in)
    preferences: Mapped[dict] = mapped_column(JSONB, default=default_type_preferences)

    # Language preference
    # Corrected 2026-12-19: was "es" — matches
    # notifications.service.DEFAULT_COMMUNICATION_LOCALE ("en"). ORM-side
    # default only (no server_default), so this affects new rows created
    # via this model going forward, not a migration.
    preferred_locale: Mapped[str] = mapped_column(String(5), default="en")

    # Relationships
    clinic: Mapped["Clinic"] = relationship(foreign_keys=[clinic_id])
    patient: Mapped["Patient | None"] = relationship(foreign_keys=[patient_id])

    __table_args__ = (
        UniqueConstraint("clinic_id", "patient_id", name="uq_notification_pref_clinic_patient"),
        UniqueConstraint("clinic_id", "user_id", name="uq_notification_pref_clinic_user"),
        Index("idx_notification_preferences_clinic", "clinic_id"),
        Index("idx_notification_preferences_patient", "patient_id"),
        Index("idx_notification_preferences_user", "user_id"),
    )


class ClinicNotificationSettings(Base, TimestampMixin):
    """Clinic-level notification settings.

    Per-type ``settings`` answers *which events fire* (``enabled`` /
    ``auto_send`` / ``hours_before``). The clinic-wide channel columns answer
    *which channel they use*: ``preferred_channel`` is the default wire for
    every auto-send, ``fallback_enabled`` allows the other installed channel
    when the preferred one is not viable, and ``manual_channels`` drives which
    Send buttons the rest of the app renders. Defaults stay email-only so
    existing clinics are unchanged until an admin picks WhatsApp.
    """

    __tablename__ = "clinic_notification_settings"

    id: Mapped[UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid4)
    clinic_id: Mapped[UUID] = mapped_column(ForeignKey("clinics.id"), unique=True, index=True)

    # Clinic-wide channel configuration (not per-type).
    preferred_channel: Mapped[str] = mapped_column(
        String(20), default="email", server_default="email"
    )  # 'email' | 'whatsapp'
    fallback_enabled: Mapped[bool] = mapped_column(
        Boolean, default=True, server_default=text("true")
    )
    # Max SMS parts queued per clinic per clinic-local day (cost guard —
    # SMS is billed per message, unlike email). Enforced in enqueue via
    # NotificationGateway._sms_within_limit, which resolves the day
    # boundary through clinic_day_bounds_for — the clinic's own local
    # day, not the server's UTC day. Admins adjust it via clinic
    # settings. No equivalent cap exists for email/whatsapp (flat-rate
    # transports).
    sms_daily_limit: Mapped[int] = mapped_column(Integer, default=100, server_default="100")
    # Per-clinic email cap — defense-in-depth, not a cost guard (email is
    # flat-rate). Defaults to 0 = UNLIMITED, the opposite sentinel from
    # sms_daily_limit's 0 = blocked, because email has never been capped
    # and a silent new default cap would be a behavior change nobody
    # asked for. Enforced in enqueue via
    # NotificationGateway._email_within_limit.
    email_daily_limit: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    # Set by handlers.on_notification_failed when an admin email is sent.
    # Throttles to one alert per clinic per FAILURE_ALERT_THROTTLE (30 min)
    # — mirrors verifactu_settings.last_rejected_alert_at exactly, same
    # reason: a systemic outage shouldn't page an admin once per message.
    last_failure_alert_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), default=None
    )
    manual_channels: Mapped[list] = mapped_column(
        JSONB, default=lambda: ["email"], server_default=text("'[\"email\"]'::jsonb")
    )  # subset of installed channels

    # Phase 5 "Quiet hours" — one shared window across every channel
    # (not a distinct window per channel): the point is "don't disturb
    # patients at night", which doesn't change by wire. ``start``/``end``
    # are "HH:MM" in the clinic's own timezone (``Clinic.timezone``, not
    # a second timezone field here); ``start > end`` is a normal overnight
    # window (e.g. "21:00"-"08:00"), handled by crossing midnight rather
    # than rejected. Disabled by default — existing clinics are
    # unaffected until an admin turns it on, same posture as every other
    # column on this table.
    quiet_hours: Mapped[dict] = mapped_column(
        JSONB,
        default=lambda: {"enabled": False, "start": "21:00", "end": "08:00"},
        server_default=text('\'{"enabled": false, "start": "21:00", "end": "08:00"}\'::jsonb'),
    )

    settings: Mapped[dict] = mapped_column(
        JSONB,
        default=lambda: {
            "appointment_confirmation": {"auto_send": True, "enabled": True},
            "appointment_cancelled": {"auto_send": True, "enabled": True},
            "appointment_reminder": {"auto_send": True, "enabled": True, "hours_before": 24},
            "appointment_reschedule": {"auto_send": True, "enabled": True},
            "budget_sent": {"auto_send": False, "enabled": True},
            "budget_accepted": {"auto_send": True, "enabled": True},
            "welcome": {"auto_send": False, "enabled": True},
            "invoice_sent": {"auto_send": False, "enabled": True},
            "budget_reminder": {"auto_send": True, "enabled": True},
            "recall_reminder": {"auto_send": True, "enabled": True},
            "prescription_issued": {"auto_send": True, "enabled": True},
            "payment_recorded": {"auto_send": True, "enabled": True},
            "credit_note_issued": {"auto_send": True, "enabled": True},
            "treatment_completed": {"auto_send": True, "enabled": True},
        },
    )

    clinic: Mapped["Clinic"] = relationship(foreign_keys=[clinic_id])

    __table_args__ = (Index("idx_clinic_notification_settings_clinic", "clinic_id"),)


class ClinicChannelSettings(Base, TimestampMixin):
    """Which adapter handles which channel for a clinic. NO secrets here.

    Generic and reusable by any future vendor (Twilio, telephony). Vendor
    credentials live in the vendor module's own table.
    """

    __tablename__ = "clinic_channel_settings"

    id: Mapped[UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid4)
    clinic_id: Mapped[UUID] = mapped_column(ForeignKey("clinics.id"), index=True)

    channel: Mapped[str] = mapped_column(String(20))  # email, whatsapp, ...
    adapter_name: Mapped[str] = mapped_column(String(50))  # e.g. "whatsapp_kapso"
    is_enabled: Mapped[bool] = mapped_column(Boolean, default=False)
    is_verified: Mapped[bool] = mapped_column(Boolean, default=False)
    config: Mapped[dict | None] = mapped_column(JSONB, default=None)  # non-secret display config

    clinic: Mapped["Clinic"] = relationship(foreign_keys=[clinic_id])

    __table_args__ = (
        UniqueConstraint("clinic_id", "channel", name="uq_clinic_channel_settings_clinic_channel"),
        Index("idx_clinic_channel_settings_clinic", "clinic_id"),
    )


class ClinicSmtpSettings(Base, TimestampMixin):
    """SMTP configuration per clinic (Fernet-encrypted password)."""

    __tablename__ = "clinic_smtp_settings"

    id: Mapped[UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid4)
    clinic_id: Mapped[UUID] = mapped_column(ForeignKey("clinics.id"), unique=True, index=True)

    provider: Mapped[str] = mapped_column(String(20), default="smtp")  # smtp, console, disabled

    host: Mapped[str | None] = mapped_column(String(255), default=None)
    port: Mapped[int] = mapped_column(Integer, default=587)
    username: Mapped[str | None] = mapped_column(String(255), default=None)
    password_encrypted: Mapped[str | None] = mapped_column(Text, default=None)
    use_tls: Mapped[bool] = mapped_column(Boolean, default=True)
    use_ssl: Mapped[bool] = mapped_column(Boolean, default=False)

    from_email: Mapped[str | None] = mapped_column(String(255), default=None)
    from_name: Mapped[str | None] = mapped_column(String(255), default=None)

    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    is_verified: Mapped[bool] = mapped_column(Boolean, default=False)
    last_verified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), default=None)

    clinic: Mapped["Clinic"] = relationship(foreign_keys=[clinic_id])

    __table_args__ = (Index("idx_clinic_smtp_settings_clinic", "clinic_id"),)


class CommunicationMessage(Base, TimestampMixin):
    """Outbox queue row AND audit record for one outbound message.

    Lifecycle: ``queued`` → ``sending`` → ``sent`` → (``delivered``/``read``)
    or ``failed`` (retried up to ``max_attempts``) or ``skipped`` (consent /
    no viable channel). One source of truth across all channels.
    """

    __tablename__ = "communication_messages"

    id: Mapped[UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid4)
    clinic_id: Mapped[UUID] = mapped_column(ForeignKey("clinics.id"), index=True)

    # Routing
    channel: Mapped[str] = mapped_column(String(20), default="email")
    # outbound (we send) | inbound (patient replied) — the conversation thread.
    direction: Mapped[str] = mapped_column(String(20), default="outbound")
    to_address: Mapped[str] = mapped_column(String(255))  # email or E.164 phone (the counterparty)
    patient_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("patients.id"), index=True, default=None
    )
    # B35a-dep.multichannel (notif_0010): the staff recipient, when this
    # send targets one. ``to_address`` alone (e.g. a staff email) is not
    # enough to resolve WHICH push subscriptions to fan out to — unlike
    # email/WhatsApp/SMS, push needs the actual subscriber. Always NULL
    # for patient-targeted sends.
    recipient_user_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("users.id"), index=True, default=None
    )

    # Content reference
    template_key: Mapped[str] = mapped_column(String(100))
    message_kind: Mapped[str] = mapped_column(String(20), default="template")  # template | session
    subject: Mapped[str | None] = mapped_column(String(255), default=None)
    # Communications Repair Program Stage 2 (migration notif_0021): set
    # exclusively by ``NotificationGateway.enqueue_test_send`` -- never a
    # client-writable request field. Lets a template test-send reuse the
    # real outbox/dispatch/retry machinery while being excluded from
    # clinic/org email quota and from operational delivery statistics.
    is_test_send: Mapped[bool] = mapped_column(Boolean, default=False, server_default=text("false"))
    # Literal text for inbound messages and free-form (session) outbound sends.
    # Template outbound renders from the template, so this stays NULL there.
    body_text: Mapped[str | None] = mapped_column(Text, default=None)

    # Lifecycle
    status: Mapped[str] = mapped_column(
        String(20), default="queued", index=True
    )  # queued, sending, sent, simulated, failed, skipped, delivered, read,
    # needs_manual_review, delivery_failed, bounced, complained.
    # GitHub #85 (DF-84): "failed" is a pre-submission, retry-eligible
    # outcome (dispatch_outbox's own WHERE clause selects it);
    # "delivery_failed" is the distinct, terminal, NEVER-retried outcome
    # of a delivery-status webhook reporting failure on a message the
    # provider already accepted — see gateway.py's _DELIVERY_FAILED_
    # STATUS. Conflating the two caused dispatch_outbox to resubmit an
    # already-delivered-to-the-provider message.
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    max_attempts: Mapped[int] = mapped_column(Integer, default=5)
    next_attempt_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), default=None)

    # Provider info
    provider: Mapped[str | None] = mapped_column(String(50), default=None)
    provider_message_id: Mapped[str | None] = mapped_column(String(255), default=None)
    error_message: Mapped[str | None] = mapped_column(Text, default=None)

    # Idempotency
    dedup_key: Mapped[str | None] = mapped_column(String(200), default=None)

    # Manual-review resolution audit (bug A2 closure — migration notif_0009).
    # All three NULL means "never required/received manual resolution".
    resolved_by_user_id: Mapped[UUID | None] = mapped_column(ForeignKey("users.id"), default=None)
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), default=None)
    resolution_action: Mapped[str | None] = mapped_column(
        String(30), default=None
    )  # confirmed_sent | confirmed_not_sent_requeued

    # Unassigned-inbox audit (GitHub #119, DF-116 — migration notif_0023).
    # An inbound row with patient_id IS NULL and direction='inbound' is
    # either genuinely unknown (no candidate at all) or ambiguous (more
    # than one patient shares the sending address) — never an arbitrary
    # guess; see NotificationGateway.resolve_patient_by_phone. Distinct
    # from the manual-review audit above: that one corrects an outbound
    # send's own recorded outcome, this one assigns an inbound message
    # that was never attributed to anyone.
    ambiguous_candidate_ids: Mapped[list[str] | None] = mapped_column(JSONB, default=None)
    # Recorded at ingestion regardless of resolution, so a human assigning
    # this message later (or reviewing it unresolved) can see the sender
    # asked to stop — do_not_contact is only ever applied once the real
    # patient is known, never guessed at from an ambiguous/unknown sender.
    is_opt_out_keyword: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default=text("false")
    )
    assigned_by_user_id: Mapped[UUID | None] = mapped_column(ForeignKey("users.id"), default=None)
    assigned_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), default=None)

    # Timestamps (created_at/updated_at via TimestampMixin)
    sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), default=None)
    delivered_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), default=None)
    read_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), default=None)

    # Event tracking
    triggered_by_event: Mapped[str | None] = mapped_column(String(100), default=None)
    triggered_by_user_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("users.id"), index=True, default=None
    )

    # Sanitized template context for debugging
    context_data: Mapped[dict | None] = mapped_column(JSONB, default=None)

    clinic: Mapped["Clinic"] = relationship(foreign_keys=[clinic_id])
    patient: Mapped["Patient | None"] = relationship(foreign_keys=[patient_id])

    __table_args__ = (
        Index("idx_communication_messages_clinic", "clinic_id"),
        Index("idx_communication_messages_status", "status"),
        Index("idx_communication_messages_created_at", "created_at"),
        Index("idx_communication_messages_patient", "patient_id"),
        Index("idx_communication_messages_template", "template_key"),
        # Drives the dispatch poll.
        Index("idx_communication_messages_dispatch", "status", "next_attempt_at"),
        # Conversation thread read: messages for a patient on a channel, in order.
        Index(
            "idx_communication_messages_thread",
            "clinic_id",
            "patient_id",
            "channel",
            "created_at",
        ),
        # whatsapp_kapso's readiness.py: most-recent-N rows for one
        # clinic+channel+direction, ordered by created_at — without this,
        # only clinic_id narrows the scan (notif_0014).
        Index(
            "idx_communication_messages_channel_direction",
            "clinic_id",
            "channel",
            "direction",
            "created_at",
        ),
        # Idempotency: at most one row per (clinic, dedup_key) when set.
        Index(
            "uq_communication_messages_dedup",
            "clinic_id",
            "dedup_key",
            unique=True,
            postgresql_where=text("dedup_key IS NOT NULL"),
        ),
        # Unassigned inbox (GitHub #119, DF-116): the clinic-scoped list of
        # inbound messages never attributed to a patient — narrow partial
        # index, since this is a tiny minority of all inbound rows.
        Index(
            "idx_communication_messages_unassigned",
            "clinic_id",
            "created_at",
            postgresql_where=text("direction = 'inbound' AND patient_id IS NULL"),
        ),
    )


class PushSubscription(Base, TimestampMixin):
    """A browser push subscription (WebPush) — patient or staff.

    Registered from the subscriber's device (endpoint + p256dh/auth
    keys); the adapter fans a push message out to every active
    subscription. Endpoints that answer 410/404 are pruned on the next
    send — no manual cleanup. One row per (clinic, endpoint).

    Exactly one of ``patient_id``/``user_id`` is set (B35a-dep.multichannel,
    notif_0010) — a patient subscription (original, T6) or a staff
    member's own browser (new). Same table, same fan-out/pruning shape;
    only which parent a row validates against differs.
    """

    __tablename__ = "notification_push_subscriptions"

    id: Mapped[UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid4)
    clinic_id: Mapped[UUID] = mapped_column(ForeignKey("clinics.id"))
    patient_id: Mapped[UUID | None] = mapped_column(ForeignKey("patients.id"))
    user_id: Mapped[UUID | None] = mapped_column(ForeignKey("users.id"))

    endpoint: Mapped[str] = mapped_column(String(500))
    keys: Mapped[dict] = mapped_column(JSONB, default=dict)  # {"p256dh": ..., "auth": ...}
    user_agent: Mapped[str | None] = mapped_column(String(500), default=None)

    # Index names must match notif_0006/notif_0010 exactly (auto
    # index=True names do not) — patient/user lookups use the composite
    # indexes.
    __table_args__ = (
        Index("ix_push_subscriptions_clinic_id", "clinic_id"),
        Index("ix_push_subscriptions_clinic_patient", "clinic_id", "patient_id"),
        Index("ix_push_subscriptions_clinic_user", "clinic_id", "user_id"),
        Index(
            "uq_push_subscriptions_clinic_endpoint",
            "clinic_id",
            "endpoint",
            unique=True,
        ),
        CheckConstraint(
            "(patient_id IS NOT NULL) != (user_id IS NOT NULL)",
            name="ck_push_subscriptions_patient_xor_user",
        ),
    )


class PushSubscribeToken(Base, TimestampMixin):
    """Single-use patient subscribe token (WebPush patient flow).

    Minted by staff, redeemed once by the patient's browser with its
    subscription. Random UUID + 24 h expiry + used_at — the token is
    the auth, same shape as budget public links.
    """

    __tablename__ = "notification_push_subscribe_tokens"

    id: Mapped[UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid4)
    clinic_id: Mapped[UUID] = mapped_column(ForeignKey("clinics.id"))
    patient_id: Mapped[UUID] = mapped_column(ForeignKey("patients.id"))
    token: Mapped[UUID] = mapped_column(UUID(as_uuid=True), default=uuid4)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    # Index names must match notif_0007 exactly.
    __table_args__ = (
        Index("ix_push_subscribe_tokens_clinic_id", "clinic_id"),
        Index("ix_push_subscribe_tokens_patient_id", "patient_id"),
        Index("uq_push_subscribe_tokens_token", "token", unique=True),
    )


class EmailWebhookEvent(Base):
    """Durable, idempotent log of every Resend (or future provider)
    webhook event received (SUB-A task 2).

    Unique on ``(provider, event_id)`` — not ``event_id`` alone, since a
    future second provider's event IDs are not guaranteed globally
    unique. A row is inserted exactly once per real event (the webhook
    route catches the unique-constraint violation on a replay and treats
    it as an idempotent no-op); ``applied``/``pending_reason``/
    ``applied_at`` separately track whether that event was *successfully
    applied* to a ``CommunicationMessage`` — the durability correction:
    an event can be durably recorded (this row exists) before it is
    resolvable (the referenced message's ``provider_message_id`` hasn't
    been persisted yet, the early-arrival race). Task 5's reconciliation
    sweep retries rows where ``applied`` is still ``False``.

    No ``TimestampMixin`` — ``received_at`` is the one timestamp this
    table needs (set at insert, never updated); ``applied_at`` is a
    second, independent timestamp for a different fact, so adding
    ``updated_at``/``created_at`` on top would be redundant.
    """

    __tablename__ = "email_webhook_events"
    __table_args__ = (
        UniqueConstraint("provider", "event_id", name="uq_email_webhook_events_provider_event_id"),
    )

    id: Mapped[UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid4)
    provider: Mapped[str] = mapped_column(String(50))
    event_id: Mapped[str] = mapped_column(String(255))
    event_type: Mapped[str] = mapped_column(String(100))
    received_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("now()")
    )
    applied: Mapped[bool] = mapped_column(Boolean, default=False, server_default=text("false"))
    pending_reason: Mapped[str | None] = mapped_column(String(100), default=None)
    applied_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), default=None)
    raw_payload: Mapped[dict] = mapped_column(JSONB)


class EmailSuppression(Base):
    """Provider-scoped email suppression list (SUB-A task 2).

    Unique on ``(provider, email_address)`` — deliberately *not* scoped
    by ``clinic_id``: a suppression is a fact about the recipient address
    and the provider's willingness to deliver to it, not about which
    clinic happened to trigger the bounce. ``clinic_id`` is kept only as
    an informational "first observed via this clinic" pointer, nullable
    for a platform-wide/no-clinic-context observation. ``email_address``
    is always stored normalized (lower-cased, see
    ``webhook_support.normalize_email_address``) — every write and every
    lookup must go through that one function so the normalization rule
    never drifts between callers.

    No ``TimestampMixin`` — this table has no mutable "last updated"
    concept (a suppression is upserted by reason, not edited field by
    field); ``created_at`` alone is enough.

    GitHub #93 (DF-92): ``active``/``last_event_at`` added so a webhook
    event can never reverse a chronologically newer decision. A
    "removed" event no longer hard-deletes the row (``active=False``
    instead) — the row is the tombstone a later-arriving-but-older
    event needs to be correctly rejected against. ``last_event_at`` is
    the webhook's own event timestamp (Resend/Svix's ``svix-timestamp``),
    not ``created_at``/our receipt time — see ``public_router.py``'s
    ``_upsert_suppression``/``_remove_suppression``.
    """

    __tablename__ = "email_suppressions"
    __table_args__ = (
        UniqueConstraint("provider", "email_address", name="uq_email_suppressions_provider_email"),
        Index("ix_email_suppressions_email_address", "email_address"),
    )

    id: Mapped[UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid4)
    clinic_id: Mapped[UUID | None] = mapped_column(ForeignKey("clinics.id"), default=None)
    provider: Mapped[str] = mapped_column(String(50))
    email_address: Mapped[str] = mapped_column(String(255))
    reason: Mapped[str] = mapped_column(String(20))  # "bounce" | "complaint" | "manual"
    active: Mapped[bool] = mapped_column(Boolean, default=True, server_default=text("true"))
    last_event_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), default=None)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("now()")
    )


class OrganizationEmailSettings(Base, TimestampMixin):
    """Organization-level email identity and SMTP-override policy
    (SUB-J task 1, org-editable half of the split).

    Deliberately carries no quota, allowance, or usage field — that is
    the structural fix for Review Focus #1 (an org admin must not be
    able to grant itself quota by writing a field that doesn't exist on
    this table, not merely be blocked by a permission check).
    Platform-controlled entitlements live on the separate
    ``OrganizationEmailQuota`` table instead. ``organization_id`` is the
    primary key — one row per organization, lazily created on first
    write (no row is the default/unconfigured state, same convention as
    ``WhatsappOrganizationQuota``).

    ``smtp_password_encrypted`` reuses the one authoritative keyring
    this plan extends (Task 3) — never a second encryption scheme.
    ``active_domain_id`` has no FK constraint yet; SUB-K's own migration
    adds it once ``OrganizationEmailDomain`` exists.
    """

    __tablename__ = "organization_email_settings"

    organization_id: Mapped[UUID] = mapped_column(ForeignKey("organizations.id"), primary_key=True)
    from_name: Mapped[str | None] = mapped_column(String(200), default=None)
    from_email: Mapped[str | None] = mapped_column(String(255), default=None)
    reply_to: Mapped[str | None] = mapped_column(String(255), default=None)
    smtp_provider: Mapped[str | None] = mapped_column(String(50), default=None)
    smtp_host: Mapped[str | None] = mapped_column(String(255), default=None)
    smtp_port: Mapped[int] = mapped_column(Integer, default=587)
    smtp_username: Mapped[str | None] = mapped_column(String(255), default=None)
    smtp_password_encrypted: Mapped[str | None] = mapped_column(Text, default=None)
    smtp_use_tls: Mapped[bool] = mapped_column(Boolean, default=True, server_default=text("true"))
    smtp_use_ssl: Mapped[bool] = mapped_column(Boolean, default=False, server_default=text("false"))
    # Whether a clinic under this organization may keep using its own
    # ClinicSmtpSettings row. Defaults True: an organization that never
    # touches this feature changes nothing about any existing clinic's
    # behavior (Review Focus #5).
    allow_clinic_smtp_override: Mapped[bool] = mapped_column(
        Boolean, default=True, server_default=text("true")
    )
    # No FK yet — added by SUB-K's migration once OrganizationEmailDomain exists.
    active_domain_id: Mapped[UUID | None] = mapped_column(UUID(as_uuid=True), default=None)


class OrganizationEmailQuota(Base, TimestampMixin):
    """Organization-level email sending allowance (SUB-J task 1,
    platform-controlled half of the split).

    Mirrors ``WhatsappOrganizationQuota``'s exact shape and lazy-create
    convention. Reachable only via platform-scoped endpoints
    (``notifications/router.py``'s ``platform.email_quota.*``-gated
    routes, Task 5) — never via ``require_org_permission``. Usage
    counters (``emails_sent_this_period``) are written only by
    ``OrganizationEmailQuotaGuard`` under its row lock (Task 6), never
    by a request handler directly. ``is_unlimited`` takes precedence
    over any numeric value when both are set.
    """

    __tablename__ = "organization_email_quotas"

    organization_id: Mapped[UUID] = mapped_column(ForeignKey("organizations.id"), primary_key=True)
    monthly_allowance_override: Mapped[int | None] = mapped_column(Integer, default=None)
    is_unlimited: Mapped[bool] = mapped_column(Boolean, default=False, server_default=text("false"))
    bonus_allowance_this_period: Mapped[int] = mapped_column(Integer, default=0)
    # Platform entitlement gating SUB-K's custom-domain feature — kept
    # here (not on OrganizationEmailSettings) since it is platform-
    # controlled, not org-editable.
    custom_domains_enabled: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default=text("false")
    )
    max_domains: Mapped[int] = mapped_column(Integer, default=1, server_default=text("1"))
    period_start: Mapped[date] = mapped_column(Date)
    emails_sent_this_period: Mapped[int] = mapped_column(Integer, default=0)


class OrganizationEmailQuotaReservation(Base):
    """One row per outbox message that has consumed an organization's
    email quota (SUB-J task 6) — the idempotency correction.

    The primary key is the outbox message's own id (``communication_
    messages.id``), not a surrogate — a second reservation attempt for
    the same message (an outbox retry after a transient send failure)
    is a plain ``IntegrityError`` on insert, caught by
    ``OrganizationEmailQuotaGuard.check_and_reserve`` and treated as
    "already reserved, proceed without incrementing again." This is
    what makes the guard safe to call on every retry of the same
    logical send, not just the first attempt.

    No ``TimestampMixin`` — a reservation is never updated after
    creation, only ever inserted once; ``created_at`` alone is enough.
    """

    __tablename__ = "organization_email_quota_reservations"

    communication_message_id: Mapped[UUID] = mapped_column(
        ForeignKey("communication_messages.id"), primary_key=True
    )
    organization_id: Mapped[UUID] = mapped_column(ForeignKey("organizations.id"), index=True)
    period_start: Mapped[date] = mapped_column(Date)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("now()")
    )


class OrganizationEmailDomain(Base, TimestampMixin):
    """An organization's custom sending domain, verified via Resend's
    Domains API (SUB-K task 1).

    ``hostname`` is unique **globally**, not scoped to
    ``organization_id`` — the mandatory correction: a second
    organization must never be able to even create a local row for a
    hostname another organization already holds, regardless of that
    first row's verification status. This is enforced at the database
    layer, not merely checked in application code, so there is no
    check-then-insert race.

    ``status`` has six values: Resend itself reports
    ``not_started``/``pending``/``verified``/``failed``; ``creating``
    and ``deleting`` are local-only transient states Task 3's
    recoverable create/delete flow uses between writing the local row
    and the Resend API call actually completing — Resend never reports
    either of those two. A row in ``deleting`` represents a committed
    local intent and must never be overwritten back to a Resend-reported
    status by a concurrent poll, webhook event, or manual verify call —
    see ``domain_refresh.is_pending_removal`` (GitHub #97, DF-96).

    ``last_checked_at`` (bumped on any contact, regardless of outcome)
    and ``last_verified_at`` (bumped only when a write genuinely
    observes ``status == "verified"``, GitHub #101/DF-100) are
    deliberately two different fields — `EmailService` (Task 7) and the
    monitoring sweep (Task 5) must read ``last_verified_at`` to decide
    whether a ``verified`` status is still trustworthy, never
    ``last_checked_at``, which a status-free response or an unrelated
    metadata-only event can renew without proving anything.
    """

    __tablename__ = "organization_email_domains"

    id: Mapped[UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid4)
    organization_id: Mapped[UUID] = mapped_column(ForeignKey("organizations.id"), index=True)
    resend_domain_id: Mapped[str | None] = mapped_column(String(100), default=None)
    hostname: Mapped[str] = mapped_column(String(255), unique=True)
    region: Mapped[str] = mapped_column(String(50), default="us-east-1")
    status: Mapped[str] = mapped_column(String(20), default="not_started")
    dns_records: Mapped[dict] = mapped_column(JSONB, default=dict)
    last_checked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), default=None)
    # GitHub #101 (DF-100): distinct from last_checked_at ("we made
    # contact," any outcome) -- only ever advanced when a write
    # genuinely observes status == "verified" from Resend itself (see
    # domain_refresh.apply_domain_status_evidence). The send-time
    # freshness check in core/email/service.py reads this column, never
    # last_checked_at -- a status-free response or a metadata-only
    # webhook event renews contact but proves nothing, and must not
    # silently extend how long a stale "verified" is still trusted.
    last_verified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), default=None)


class PlatformEmailProviderUsage(Base, TimestampMixin):
    """GitHub #38 (DF-37): the current email provider's own real,
    account-wide usage/rate-limit figures — never per-clinic.

    This deployment has exactly one shared email-provider credential
    (``RESEND_API_KEY``, see ``app/config.py``) — there is no per-clinic
    Resend key, unlike (for example) WhatsApp's self-managed mode. So
    this is a **singleton row** (fixed ``id=1``, enforced at the
    application layer, never a clinic- or organization-scoped table) —
    deliberately the opposite shape from every other settings model in
    this module. Populated opportunistically from the quota/rate-limit
    headers Resend documents on every API response
    (``x-resend-daily-quota``/``x-resend-monthly-quota``/``ratelimit-*``,
    confirmed against Resend's own current API reference, 2026-12-22) —
    there is no separate "check usage" endpoint to poll instead (Resend
    doesn't document one; usage beyond these headers is dashboard-only).

    Replaces the previous ``EmailUsageSummary.provider_reported`` field
    in ``usage.py``, which was unconditionally hardcoded to ``None`` —
    not merely "process-local and stale" as an earlier version of this
    codebase's own docs described it, but entirely unpopulated; nothing
    ever wrote to it. See that module's own CHANGELOG entry for the full
    writeup. Must never be reported back to a caller as "this clinic's
    own usage" — same leak class CLAUDE.md already documents being fixed
    for copilot's shared OpenRouter key.
    """

    __tablename__ = "platform_email_provider_usage"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    provider: Mapped[str] = mapped_column(String(20))
    daily_quota: Mapped[int | None] = mapped_column(Integer, default=None)
    monthly_quota: Mapped[int | None] = mapped_column(Integer, default=None)
    rate_limit_limit: Mapped[int | None] = mapped_column(Integer, default=None)
    rate_limit_remaining: Mapped[int | None] = mapped_column(Integer, default=None)
    synced_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
