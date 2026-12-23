"""whatsapp_kapso models — per-clinic Kapso credentials + template cache.

Secrets (api key, webhook secret) are Fernet-encrypted at rest via the
project-wide ``app.core.email.encryption`` util. Tables live on the module's
own Alembic branch so uninstall drops them cleanly.
"""

from datetime import date, datetime
from typing import TYPE_CHECKING
from uuid import uuid4

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    Date,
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
    """Per-clinic Kapso connection: credentials + connected number.

    Two mutually-exclusive credential modes, never stored as a separate
    field (derived from which columns are populated — see
    :meth:`credential_mode`):

    - ``self_managed`` — the clinic's own Kapso account. ``api_key_encrypted``
      / ``webhook_secret_encrypted`` set, ``kapso_customer_id`` null. The
      only mode that existed before the 2026-12-07 central-architecture
      investigation; unchanged, zero migration needed for these rows.
    - ``centrally_managed`` — onboarded through Dentisflow's own Kapso
      platform account via ``kapso_customer_id``. Credentials resolve to
      the central ``KAPSO_API_KEY``/``KAPSO_WEBHOOK_SECRET`` env instead
      (see ``service.KapsoService.resolve_credentials``); this row's own
      ``api_key_encrypted``/``webhook_secret_encrypted`` stay null — the
      DB check constraint below makes the two modes impossible to mix.

    ``connection_status`` is the explicit onboarding/connection lifecycle,
    independent of credential mode: a centrally-managed clinic is
    ``pending`` from customer-creation until the number webhook fires and
    flips it to ``connected``; a self-managed clinic goes straight from
    ``unconfigured`` to ``connected`` once ``PUT /settings`` is called
    with valid values. Never conflate this with ``is_active`` (an
    operator kill-switch) or ``is_verified`` (true only after one real
    successful send — connection existing is not the same as proven to
    work, see module CLAUDE.md).
    """

    __tablename__ = "whatsapp_kapso_settings"

    id: Mapped[UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid4)
    clinic_id: Mapped[UUID] = mapped_column(ForeignKey("clinics.id"), unique=True, index=True)

    api_key_encrypted: Mapped[str | None] = mapped_column(Text, default=None)
    # Kapso/Meta phone number id — the tenant key on every webhook event.
    # Null while a centrally-managed clinic's onboarding is still pending.
    phone_number_id: Mapped[str | None] = mapped_column(String(64), default=None)
    business_account_id: Mapped[str | None] = mapped_column(String(64), default=None)
    webhook_secret_encrypted: Mapped[str | None] = mapped_column(Text, default=None)
    display_phone_number: Mapped[str | None] = mapped_column(String(32), default=None)
    # The Kapso platform "customer" id this clinic was onboarded as, for
    # centrally-managed mode only. external_customer_id on Kapso's side is
    # always str(clinic_id) — a trivial, tamper-proof mapping back here.
    kapso_customer_id: Mapped[str | None] = mapped_column(String(64), default=None)
    connection_status: Mapped[str] = mapped_column(
        String(20), default="unconfigured", server_default="unconfigured"
    )
    # Phase 3 (onboarding lifecycle): which of Kapso's two documented setup-
    # link connection types ('dedicated' | 'coexistence') the clinic's most
    # recent onboarding attempt requested. Display/audit only — Meta's own
    # hosted signup flow is what actually enforces it; this never gates any
    # behavior here. Null for rows onboarded before this column existed.
    connection_type: Mapped[str | None] = mapped_column(String(20), default=None)
    # The specific Kapso setup_link this clinic's PENDING onboarding is
    # waiting on, so the reconciliation job (tasks.py) can poll Kapso's own
    # GET .../setup_links for one that never reported back via webhook —
    # exactly the pattern Kapso's own docs recommend ("read the link when
    # you need to reconcile state or debug a setup that never reported
    # back"). Cleared once onboarding completes, errors, or is superseded
    # by a fresh setup link.
    setup_link_id: Mapped[str | None] = mapped_column(String(64), default=None)
    setup_link_expires_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), default=None
    )
    # Phase 4: set once KapsoService.auto_provision_newly_connected has
    # processed this clinic (regardless of each individual template's
    # outcome) — the automatic-provisioning sweep's own "already handled
    # this clinic" marker, so a connected clinic is only ever
    # auto-triggered once. Null means never attempted.
    templates_auto_provisioned_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), default=None
    )
    # Phase 7 (doctor-facing UI): Meta's own ``verified_name`` for this
    # number, captured from Kapso's phone-number listing — confirmed
    # present in that response schema (2026-12-10), distinct from
    # ``display_phone_number`` (the number itself). Null until the next
    # successful capture point runs (onboarding completion or
    # reconciliation) for a given row — never fabricated, never backfilled
    # by guesswork.
    verified_business_name: Mapped[str | None] = mapped_column(String(200), default=None)
    # Phase 7: set when a clinic asks, from the doctor-facing UI, to move
    # an existing WhatsApp API-provider number onto Dentisflow. Durable
    # record for an operator to action per docs/checklists/whatsapp-
    # existing-number-assisted-onboarding.md — nothing here automates
    # that process; see KapsoService.request_assisted_onboarding.
    assisted_onboarding_requested_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), default=None
    )
    # Platform-admin foundation (Stage 1, per-clinic webhook secret
    # isolation, 2026-12-10): Kapso's own id for this clinic's number-
    # scoped message-webhook registration, returned by
    # ``create_number_webhook`` and required by the PATCH-based rotation
    # endpoint (confirmed: Kapso's update-webhook API needs both
    # phone_number_id and webhook_id as path parameters, there is no
    # update-by-phone-number-alone call). Doubles as the idempotency
    # signal in ``_on_phone_number_created``: once set, a duplicate/
    # retried completion event skips re-registering (and re-generating a
    # secret for) a number that already has one. Null for every row
    # connected before this column existed, and for every self-managed
    # row (which never calls ``create_number_webhook`` at all).
    webhook_id: Mapped[str | None] = mapped_column(String(128), default=None)

    # GitHub #38 (DF-37) — Kapso-reported WABA usage reconciliation cache.
    # Populated only by ``service.KapsoProviderUsageService.refresh``, a
    # live call to Kapso's own ``GET .../whatsapp/accounts/{waba_id}/usage``
    # (platform API, central KAPSO_API_KEY — see that method's own
    # docstring for why this is centrally-managed-only). Distinct from
    # ``WhatsappOrganizationQuota.centrally_managed_messages_used``, which
    # is this deployment's own locally-incremented count and never touched
    # by this reconciliation — the two are reported side by side, never
    # conflated, same convention as copilot's ``provider_usage_*`` columns.
    # On a failed refresh only ``provider_usage_sync_error`` changes; the
    # numeric fields and ``provider_usage_synced_at`` (last *successful*
    # sync) are left exactly as they were.
    provider_usage_billable_messages: Mapped[int | None] = mapped_column(Integer, default=None)
    provider_usage_charge_micro_usd: Mapped[int | None] = mapped_column(BigInteger, default=None)
    provider_usage_period_start: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), default=None
    )
    provider_usage_period_end: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), default=None
    )
    provider_usage_synced_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), default=None
    )
    provider_usage_sync_error: Mapped[str | None] = mapped_column(Text, default=None)

    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    is_verified: Mapped[bool] = mapped_column(Boolean, default=False)
    last_verified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), default=None)
    last_template_sync_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), default=None
    )

    clinic: Mapped["Clinic"] = relationship(foreign_keys=[clinic_id])

    __table_args__ = (
        Index("idx_whatsapp_kapso_settings_clinic", "clinic_id"),
        Index(
            "uq_whatsapp_kapso_settings_phone_number_id",
            "phone_number_id",
            unique=True,
            postgresql_where=text("phone_number_id IS NOT NULL"),
        ),
        Index(
            "uq_whatsapp_kapso_settings_customer_id",
            "kapso_customer_id",
            unique=True,
            postgresql_where=text("kapso_customer_id IS NOT NULL"),
        ),
        CheckConstraint(
            "NOT (api_key_encrypted IS NOT NULL AND kapso_customer_id IS NOT NULL)",
            name="ck_whatsapp_kapso_settings_single_credential_mode",
        ),
    )

    @property
    def credential_mode(self) -> str:
        """Derived, never stored: 'self_managed' | 'centrally_managed' | 'unconfigured'."""
        if self.api_key_encrypted:
            return "self_managed"
        if self.kapso_customer_id:
            return "centrally_managed"
        return "unconfigured"


class WhatsappKapsoTemplate(Base, TimestampMixin):
    """Cache of the clinic's Meta templates synced from Kapso (for the picker).

    Phase 4 ("fully managed WhatsApp" mandate) extends this same cache —
    deliberately not a second table — with provisioning-tracking columns
    for templates ``KapsoService.provision_templates_for_clinic`` submits
    from ``template_registry.TEMPLATE_REGISTRY``. A row with
    ``registry_notification_type IS NULL`` is organic (synced from Meta
    but not something this registry manages — e.g. an operator's own
    hand-created template, or ``qa_appointment_test``) and is never
    touched by provisioning.
    """

    __tablename__ = "whatsapp_kapso_templates"

    id: Mapped[UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid4)
    clinic_id: Mapped[UUID] = mapped_column(ForeignKey("clinics.id"), index=True)

    name: Mapped[str] = mapped_column(String(200))
    language: Mapped[str] = mapped_column(String(10))
    status: Mapped[str] = mapped_column(String(20))  # approved | pending | rejected
    category: Mapped[str | None] = mapped_column(String(50), default=None)
    synced_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), default=None)
    # Meta's own template id (e.g. "992498590232013") — tracked so a
    # specific submission can be looked up/audited directly, independent
    # of the (clinic_id, name, language) triple this table already keys on.
    provider_template_id: Mapped[str | None] = mapped_column(String(64), default=None)
    # Meta's own rejection reason text, when status == 'rejected'. Checked
    # directly against both Kapso's documented endpoints that could carry
    # it (list templates, get template by id) — neither exposes a
    # rejected_reason/quality_score field as of this investigation
    # (2026-12-09), so this column is currently always None in practice.
    # Kept (not removed) because Meta's own Graph API does document this
    # concept elsewhere (rejected_reason enum values like ABUSIVE_CONTENT,
    # INVALID_FORMAT, ...) — if Kapso's proxy ever surfaces it, there is
    # already a column to receive it without a new migration.
    rejection_reason: Mapped[str | None] = mapped_column(Text, default=None)
    # Set only for a row this registry actually submitted/adopted — NULL
    # for an organic template (synced from Meta but not registry-managed).
    registry_notification_type: Mapped[str | None] = mapped_column(String(100), default=None)
    registry_version: Mapped[int | None] = mapped_column(Integer, default=None)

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


class WhatsappKapsoPlatformEvent(Base, TimestampMixin):
    """Durable staging row for the central-onboarding platform webhook.

    Same staged-then-processed split as ``WhatsappKapsoInboundEvent`` (Phase
    A: verify + stage; Phase B: a scheduler job interprets), but ``clinic_id``
    is nullable: a platform event is keyed by Kapso's own ``customer.id``,
    resolved to a clinic only during processing — an event referencing an
    unknown customer is still durably recorded for operator reconciliation,
    never silently dropped. Idempotent on ``kapso_event_id`` (Kapso's own
    event id, unique, occasional-volume lifecycle events rather than
    high-volume messages, so no batching/buffering concerns apply here).
    """

    __tablename__ = "whatsapp_kapso_platform_events"

    id: Mapped[UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid4)
    kapso_event_id: Mapped[str] = mapped_column(String(128))
    event_type: Mapped[str] = mapped_column(String(64))
    clinic_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("clinics.id", ondelete="SET NULL"), index=True, default=None
    )

    raw_body: Mapped[bytes] = mapped_column(LargeBinary)
    headers: Mapped[dict] = mapped_column(JSONB)

    status: Mapped[str] = mapped_column(String(20), default="pending", server_default="pending")
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    max_attempts: Mapped[int] = mapped_column(Integer, default=5)
    error_message: Mapped[str | None] = mapped_column(Text, default=None)

    received_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    processed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), default=None)

    clinic: Mapped["Clinic | None"] = relationship(foreign_keys=[clinic_id])

    __table_args__ = (
        Index("uq_whatsapp_kapso_platform_events_event_id", "kapso_event_id", unique=True),
        Index("idx_whatsapp_kapso_platform_events_clinic", "clinic_id"),
        Index(
            "idx_whatsapp_kapso_platform_events_poll",
            "status",
            "received_at",
            postgresql_where=text("status IN ('pending', 'failed')"),
        ),
    )


class WhatsappKapsoPlatformNumber(Base, TimestampMixin):
    """A Dentisflow-owned WhatsApp number, belonging to no clinic.

    GitHub #389 (shared-sender architecture, approved 2026-12-23 after
    Kapso's written confirmation that its Terms permit it — Meta's own
    policy position is separately unconfirmed). Deliberately a NEW,
    separate table rather than relaxing ``WhatsappKapsoSettings.clinic_id``
    to nullable: that column is mandatory *and* unique by design (one
    number per clinic), and retrofitting a clinic-less row onto it would
    either require a fake clinic row (wrong — pollutes every clinic-scoped
    query, RBAC check, and multi-tenant assumption elsewhere in the
    codebase) or weakening a constraint every other row in that table
    still correctly depends on. This table carries zero clinic
    association at all — a shared number's per-clinic relationships live
    on :class:`WhatsappSharedSenderParticipation` instead.

    ``purpose`` distinguishes the pre-existing QA/live-verification number
    (``"qa"``) from a future genuinely-shared production number
    (``"production_shared"``) — never inferred, always explicit, so the
    existing QA number is never silently repurposed by code that merely
    queries "the platform number" without checking which one.

    ``is_enabled`` starts ``False`` and serves two roles: the initial
    go-live flag (a platform owner flips it once activation is actually
    authorized) AND the emergency kill switch (any platform admin can
    flip it back off immediately). ``KapsoAdapter`` additionally requires
    ``settings.WHATSAPP_KAPSO_SHARED_SENDER_ENABLED`` — see that flag's
    own docstring for why a DB row alone is not sufficient authorization.
    """

    __tablename__ = "whatsapp_kapso_platform_numbers"

    id: Mapped[UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid4)

    phone_number_id: Mapped[str] = mapped_column(String(64))
    business_account_id: Mapped[str | None] = mapped_column(String(64), default=None)
    display_phone_number: Mapped[str | None] = mapped_column(String(32), default=None)
    kapso_customer_id: Mapped[str | None] = mapped_column(String(64), default=None)
    webhook_secret_encrypted: Mapped[str] = mapped_column(Text)
    webhook_id: Mapped[str | None] = mapped_column(String(128), default=None)
    # "kapso" (default — strips Meta's context.id on button/quoted-reply
    # webhooks) | "meta" (raw payload forwarding — required for context.id
    # to reach reply attribution). Informational/config-tracking only;
    # actually switching a live webhook's kind is a Kapso-side dashboard/
    # API action, not something flipping this column does by itself.
    webhook_kind: Mapped[str] = mapped_column(String(10), default="kapso", server_default="kapso")
    purpose: Mapped[str] = mapped_column(String(20))  # "qa" | "production_shared"
    connection_status: Mapped[str] = mapped_column(
        String(20), default="unconfigured", server_default="unconfigured"
    )

    is_enabled: Mapped[bool] = mapped_column(Boolean, default=False, server_default=text("false"))
    disabled_reason: Mapped[str | None] = mapped_column(Text, default=None)
    disabled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), default=None)
    disabled_by_user_id: Mapped[UUID | None] = mapped_column(ForeignKey("users.id"), default=None)

    # Messaging-limit enforcement + sender-quality monitoring. A simple
    # calendar-day counter (not a rolling window) — mirrors the existing
    # `sms_daily_limit`/reset-at-day-boundary convention already used by
    # notifications' SMS channel, rather than inventing a second shape.
    daily_message_limit: Mapped[int] = mapped_column(Integer, default=1000, server_default="1000")
    daily_message_count: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    daily_count_date: Mapped[date | None] = mapped_column(Date, default=None)
    # Meta's own health-check vocabulary (GREEN/YELLOW/RED), captured
    # best-effort from check_whatsapp_number_health-equivalent data —
    # never fabricated when unknown.
    quality_rating: Mapped[str | None] = mapped_column(String(20), default=None)
    quality_checked_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), default=None
    )

    __table_args__ = (
        Index(
            "uq_whatsapp_kapso_platform_numbers_phone_number_id",
            "phone_number_id",
            unique=True,
        ),
        CheckConstraint(
            "purpose IN ('qa', 'production_shared')",
            name="ck_whatsapp_kapso_platform_numbers_purpose",
        ),
        CheckConstraint(
            "webhook_kind IN ('kapso', 'meta')",
            name="ck_whatsapp_kapso_platform_numbers_webhook_kind",
        ),
    )


class WhatsappSharedSenderTemplate(Base, TimestampMixin):
    """Cache of templates provisioned against a SHARED platform number's
    own WABA — the platform-number-scoped sibling of
    ``WhatsappKapsoTemplate`` (clinic-scoped). A separate table, not a
    nullable ``clinic_id`` on the existing one, for the identical reason
    ``WhatsappKapsoPlatformNumber`` is separate from ``WhatsappKapsoSettings``:
    ``WhatsappKapsoTemplate.clinic_id`` is mandatory and heavily relied on
    by the existing, heavily-tested clinic-scoped provisioning path.

    GitHub #389 reconciliation (2026-12-23): template bodies in
    ``template_registry.TEMPLATE_REGISTRY`` already declare ``clinic_name``
    as a NAMED parameter — Meta never re-reviews a NAMED parameter's
    runtime VALUE, only the approved body text/placeholder structure (this
    is literally how ``patient_name`` already works for every dedicated-
    number send today, unapproved per-message, by design). The mandatory
    "Dentisflow, on behalf of X" disclosure is therefore satisfiable with
    the EXISTING registry content — no new template body needs authoring —
    by formatting the ``clinic_name`` parameter's value to include it at
    send time (see ``adapter._send_shared``). The one genuine prerequisite
    is that a template must be approved specifically against the SENDING
    number's own WABA (``business_account_id``) before Meta will deliver
    it — the shared platform number's WABA is necessarily different from
    any clinic's, so none of the per-clinic approved templates exist on it
    regardless of parameter content. This table is what lets that real,
    narrow prerequisite actually be satisfied once a real platform number
    exists and submission is separately authorized — see
    ``shared_sender.provision_templates_for_platform_number``.
    """

    __tablename__ = "whatsapp_shared_sender_templates"

    id: Mapped[UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid4)
    platform_number_id: Mapped[UUID] = mapped_column(
        ForeignKey("whatsapp_kapso_platform_numbers.id"), index=True
    )

    name: Mapped[str] = mapped_column(String(200))
    language: Mapped[str] = mapped_column(String(10))
    status: Mapped[str] = mapped_column(String(20))  # approved | pending | rejected
    category: Mapped[str | None] = mapped_column(String(50), default=None)
    synced_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), default=None)
    provider_template_id: Mapped[str | None] = mapped_column(String(64), default=None)
    rejection_reason: Mapped[str | None] = mapped_column(Text, default=None)
    registry_notification_type: Mapped[str | None] = mapped_column(String(100), default=None)
    registry_version: Mapped[int | None] = mapped_column(Integer, default=None)

    platform_number: Mapped["WhatsappKapsoPlatformNumber"] = relationship(
        foreign_keys=[platform_number_id]
    )

    __table_args__ = (
        UniqueConstraint(
            "platform_number_id", "name", "language", name="uq_whatsapp_shared_sender_template"
        ),
        Index("idx_whatsapp_shared_sender_templates_platform_number", "platform_number_id"),
    )


class WhatsappSharedSenderParticipation(Base, TimestampMixin):
    """One clinic's contractual authorization to route messages through a
    shared :class:`WhatsappKapsoPlatformNumber`.

    A clinic participates in AT MOST one shared number at a time (unique
    on ``clinic_id``) — this is deliberately independent of
    ``WhatsappKapsoSettings``: a clinic can hold a dedicated/self-managed
    row AND a participation row simultaneously during a migration window
    (see ``migrated_to_dedicated_at``), but ``KapsoAdapter`` always
    prefers an active dedicated settings row when one exists, exactly
    mirroring how ``credential_mode`` already prefers self-managed over
    centrally-managed — shared-sender is the last-resort fallback, never
    a competing default.

    ``contractually_authorized`` is the clinic-level legal gate (required
    by the approved architecture); ``is_active`` is the operational
    toggle (a clinic can be authorized but temporarily paused, or mid-
    migration to a dedicated number). Patient-level consent is tracked
    separately on ``notifications.NotificationPreference
    .whatsapp_shared_sender_opt_in`` — a clinic being authorized never
    implies any one patient has opted in.
    """

    __tablename__ = "whatsapp_shared_sender_participations"

    id: Mapped[UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid4)
    clinic_id: Mapped[UUID] = mapped_column(ForeignKey("clinics.id"), unique=True, index=True)
    platform_number_id: Mapped[UUID] = mapped_column(
        ForeignKey("whatsapp_kapso_platform_numbers.id"), index=True
    )

    contractually_authorized: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default=text("false")
    )
    authorized_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), default=None)
    authorized_by_user_id: Mapped[UUID | None] = mapped_column(ForeignKey("users.id"), default=None)
    is_active: Mapped[bool] = mapped_column(Boolean, default=False, server_default=text("false"))
    # Name shown in the mandatory "Dentisflow on behalf of <name>"
    # disclosure — defaults to the clinic's own name at authorization
    # time but is independently overridable (e.g. a clinic's legal name
    # differs from its patient-facing display name).
    disclosure_name: Mapped[str | None] = mapped_column(String(200), default=None)
    migrated_to_dedicated_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), default=None
    )

    clinic: Mapped["Clinic"] = relationship(foreign_keys=[clinic_id])
    platform_number: Mapped["WhatsappKapsoPlatformNumber"] = relationship(
        foreign_keys=[platform_number_id]
    )

    __table_args__ = (
        Index("idx_whatsapp_shared_sender_participations_clinic", "clinic_id"),
        Index(
            "idx_whatsapp_shared_sender_participations_platform_number",
            "platform_number_id",
        ),
    )


class WhatsappSharedSenderInboundEvent(Base, TimestampMixin):
    """Staged inbound delivery on the SHARED number — clinic unknown until
    attribution resolves it, unlike ``WhatsappKapsoInboundEvent`` (whose
    ``clinic_id`` is known immediately from a unique ``phone_number_id``
    lookup). Same staged-then-processed split as every other inbound
    table in this module (Phase A: verify + stage; Phase B: a scheduler
    job interprets), but with an explicit ``quarantined`` terminal status
    a dedicated-number event never needs: a shared-sender reply with no
    resolvable clinic context is never guessed — it lands here and stays
    visible to platform operators instead of being silently dropped or
    misattributed.

    ``resolution_method`` records HOW ``resolved_clinic_id`` was
    determined: ``"context_id"`` (Meta's ``context.id`` on a button-tap/
    quoted-reply webhook, matched against ``CommunicationMessage
    .provider_message_id``) or ``"action_link"`` (a secure, signed action
    link — see ``WHATSAPP_KAPSO_SHARED_ACTION_SECRET_KEY`` — whose own
    payload names the clinic/patient directly, no guessing involved
    either). ``NULL`` on a still-pending or quarantined row.
    """

    __tablename__ = "whatsapp_shared_sender_inbound_events"

    id: Mapped[UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid4)
    platform_number_id: Mapped[UUID] = mapped_column(
        ForeignKey("whatsapp_kapso_platform_numbers.id"), index=True
    )

    raw_body: Mapped[bytes] = mapped_column(LargeBinary)
    headers: Mapped[dict] = mapped_column(JSONB)
    from_address: Mapped[str | None] = mapped_column(String(32), default=None)
    # Meta's wamid of the message this reply is quoting/button-replying
    # to, when present — the one field a `kind: "kapso"` webhook strips
    # and a `kind: "meta"` one (or a REST list-messages pull) preserves.
    context_id: Mapped[str | None] = mapped_column(String(128), default=None)

    resolved_clinic_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("clinics.id", ondelete="SET NULL"), index=True, default=None
    )
    resolved_patient_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("patients.id", ondelete="SET NULL"), default=None
    )
    resolution_method: Mapped[str | None] = mapped_column(String(20), default=None)

    status: Mapped[str] = mapped_column(String(20), default="pending", server_default="pending")
    # pending | processing | done | quarantined | failed
    quarantine_reason: Mapped[str | None] = mapped_column(Text, default=None)
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    max_attempts: Mapped[int] = mapped_column(Integer, default=5)
    error_message: Mapped[str | None] = mapped_column(Text, default=None)

    received_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    processed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), default=None)

    platform_number: Mapped["WhatsappKapsoPlatformNumber"] = relationship(
        foreign_keys=[platform_number_id]
    )
    resolved_clinic: Mapped["Clinic | None"] = relationship(foreign_keys=[resolved_clinic_id])
    resolved_patient: Mapped["Patient | None"] = relationship(foreign_keys=[resolved_patient_id])

    __table_args__ = (
        Index(
            "idx_whatsapp_shared_sender_inbound_events_platform_number",
            "platform_number_id",
        ),
        Index(
            "idx_whatsapp_shared_sender_inbound_events_poll",
            "status",
            "received_at",
            postgresql_where=text("status IN ('pending', 'failed')"),
        ),
        CheckConstraint(
            "status IN ('pending', 'processing', 'done', 'quarantined', 'failed')",
            name="ck_whatsapp_shared_sender_inbound_events_status",
        ),
    )


class WhatsappOrganizationQuota(Base, TimestampMixin):
    """Organization-level WhatsApp sending allowance (platform
    administration foundation, Stage 3, 2026-12-10).

    One row per organization, created lazily on first send attempt
    (mirrors ``CopilotSettings.get_or_create``'s own lazy-create shape —
    no backfill migration needed, no row for an organization that has
    never sent a centrally-managed WhatsApp message). ``organization_id``
    is the primary key — there is exactly one quota row per organization,
    never per clinic, since the central Kapso account's allowance is a
    per-organization commercial concept, not a per-clinic one.

    ``monthly_allowance_override``/``is_unlimited``/
    ``bonus_allowance_this_period`` are platform-admin-editable (see
    ``router_platform.py``'s quota endpoints, Stage 4); the two usage
    counters are written ONLY by
    ``service.OrganizationWhatsappQuotaGuard`` under its row lock — never
    by a request handler directly. ``is_unlimited`` takes precedence over
    any numeric value when both are set. Effective monthly limit when not
    unlimited: ``(monthly_allowance_override if not None else the
    platform default) + bonus_allowance_this_period``.
    """

    __tablename__ = "whatsapp_kapso_organization_quotas"

    organization_id: Mapped[UUID] = mapped_column(ForeignKey("organizations.id"), primary_key=True)
    # NULL = use the current platform default (PlatformSetting
    # "whatsapp_kapso.default_monthly_quota", read fresh on every check,
    # no caching). Non-NULL permanently overrides it for this
    # organization until changed again.
    monthly_allowance_override: Mapped[int | None] = mapped_column(Integer, default=None)
    is_unlimited: Mapped[bool] = mapped_column(Boolean, default=False, server_default=text("false"))
    # One-off top-up on top of whichever allowance applies THIS period
    # only — reset to 0 on rollover, distinct from a permanent override.
    bonus_allowance_this_period: Mapped[int] = mapped_column(Integer, default=0)

    period_start: Mapped[date] = mapped_column(Date)
    # Enforced counter — only sends where the clinic's
    # WhatsappKapsoSettings.credential_mode == "centrally_managed"
    # (resolve_credentials fell back to the central KAPSO_API_KEY).
    centrally_managed_messages_used: Mapped[int] = mapped_column(Integer, default=0)
    # Tracked, never enforced — credential_mode == "self_managed". Kept
    # on the same row (not a second table) because both counters share
    # the identical lock/rollover lifecycle; splitting them would only
    # buy two tables that always get locked/rolled together.
    self_managed_messages_used: Mapped[int] = mapped_column(Integer, default=0)
