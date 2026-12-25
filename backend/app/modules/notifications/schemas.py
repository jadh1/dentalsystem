"""Notifications module Pydantic schemas."""

import re
from datetime import date, datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, EmailStr, Field, field_validator

from .models import PatientNotificationType, default_type_preferences

# ============================================================================
# Email Template Schemas
# ============================================================================


class EmailTemplateBase(BaseModel):
    """Base schema for email templates."""

    template_key: str = Field(..., max_length=100)
    channel: str = Field(default="email", max_length=20)
    locale: str = Field(default="es", max_length=5)
    subject: str | None = Field(default=None, max_length=255)
    body_html: str | None = None
    body_text: str | None = None
    provider_template_name: str | None = Field(default=None, max_length=200)
    variables: dict | None = None
    description: str | None = Field(default=None, max_length=500)
    is_active: bool = True
    # GitHub #155. ``status`` is deliberately omitted from the base
    # schema's own default: a client that never mentions it (the
    # existing "override a system template" flow) must keep getting the
    # model column's own "published" default, not a schema-level
    # override that could silently diverge from it.
    status: Literal["draft", "published", "archived"] | None = None
    required_variables: list[str] | None = Field(
        default=None,
        description=(
            "Declared variable schema for a custom (non-catalog) template — "
            "a catalog key derives this from its own file instead and should "
            "leave this unset."
        ),
    )
    trigger_event: str | None = Field(
        default=None,
        max_length=100,
        description=(
            "Informational only: the NotificationType this custom template is "
            "intended for via the manual-send-by-id path, or null for "
            "manual-only. Never auto-wires a new automatic trigger."
        ),
    )


class EmailTemplateCreate(EmailTemplateBase):
    """Schema for creating an email template."""

    pass


class EmailTemplateUpdate(BaseModel):
    """Schema for updating an email template."""

    subject: str | None = Field(default=None, max_length=255)
    body_html: str | None = None
    body_text: str | None = None
    variables: dict | None = None
    description: str | None = Field(default=None, max_length=500)
    is_active: bool | None = None
    required_variables: list[str] | None = None
    trigger_event: str | None = Field(default=None, max_length=100)


class EmailTemplateResponse(EmailTemplateBase):
    """Schema for email template response.

    ``id``/``created_at``/``updated_at`` are nullable because the
    Communications Repair Program's Stage 1 catalog (``list_templates``)
    returns a resolved entry for every one of the 22 known template keys
    even when no ``notification_templates`` DB row exists for it yet --
    ``source="file"`` in that case, with no row to carry an id or
    timestamps. ``source="db_system"``/``"override"`` always carry a real
    id and timestamps, unchanged from before.
    """

    id: UUID | None = None
    clinic_id: UUID | None
    is_system: bool
    status: Literal["draft", "published", "archived"] = "published"
    source: Literal["file", "db_system", "override"] = "db_system"
    created_at: datetime | None = None
    updated_at: datetime | None = None

    model_config = {"from_attributes": True}


# ============================================================================
# Email Template Lifecycle Schemas (GitHub #155)
# ============================================================================


class EmailTemplateDuplicateRequest(BaseModel):
    new_template_key: str | None = Field(default=None, max_length=100)
    new_locale: str | None = Field(default=None, max_length=5)


class EmailTemplateArchiveRequest(BaseModel):
    force: bool = False


class EmailTemplateVersionResponse(BaseModel):
    id: UUID
    subject: str | None
    body_html: str | None
    body_text: str | None
    description: str | None
    required_variables: list[str] | None
    created_at: datetime
    created_by_user_id: UUID | None

    model_config = {"from_attributes": True}


class TemplateSendToPatientRequest(BaseModel):
    """Explicit manual-use send path for a template by id (GitHub #155) —
    the existing `POST /notifications/send` endpoint's
    `notification_type` is a closed enum (`PatientNotificationType`) that
    a custom template's own key can never belong to, so it has no way to
    reach a custom template at all. Never auto-triggered by anything —
    only ever called by an explicit, authenticated staff action."""

    patient_id: UUID
    context: dict | None = None


# ============================================================================
# Notification Preference Schemas
# ============================================================================


class NotificationPreferenceBase(BaseModel):
    """Base schema for notification preferences."""

    email_enabled: bool = True
    whatsapp_enabled: bool = True
    sms_enabled: bool = True
    push_enabled: bool = True
    # GitHub #389 — deliberately opt-IN (default False), unlike
    # whatsapp_enabled above. See NotificationPreference's own docstring.
    whatsapp_shared_sender_opt_in: bool = False
    preferences: dict = Field(default_factory=default_type_preferences)
    # Corrected 2026-12-19: was "es" — matches
    # notifications.service.DEFAULT_COMMUNICATION_LOCALE ("en").
    preferred_locale: str = Field(default="en", max_length=5)


class NotificationPreferenceCreate(NotificationPreferenceBase):
    """Schema for creating notification preferences."""

    patient_id: UUID | None = None
    user_id: UUID | None = None


class NotificationPreferenceUpdate(BaseModel):
    """Schema for updating notification preferences."""

    email_enabled: bool | None = None
    whatsapp_enabled: bool | None = None
    sms_enabled: bool | None = None
    push_enabled: bool | None = None
    whatsapp_shared_sender_opt_in: bool | None = None
    # Keyed by the closed, patient-facing vocabulary, so a misspelt type
    # is a 422 rather than a stored opt-out nothing ever reads (#683).
    # Merged into the stored dict: sending one type leaves the others as
    # recorded. Staff-only types (STAFF_NOTIFICATION_TYPES) are excluded
    # — a patient cannot opt in or out of a notification addressed to
    # staff, never to them.
    preferences: dict[PatientNotificationType, bool] | None = None
    preferred_locale: str | None = Field(default=None, max_length=5)


class NotificationPreferenceResponse(NotificationPreferenceBase):
    """Schema for notification preference response."""

    id: UUID
    clinic_id: UUID
    patient_id: UUID | None
    user_id: UUID | None
    created_at: datetime
    updated_at: datetime

    model_config = {"from_attributes": True}


# ============================================================================
# Clinic Notification Settings Schemas
# ============================================================================


class NotificationTypeSettings(BaseModel):
    """Settings for a specific notification type.

    Answers *which events fire*; the channel they use is the clinic-wide
    ``preferred_channel`` / ``manual_channels`` configuration.
    """

    auto_send: bool = True
    enabled: bool = True
    hours_before: int | None = None  # For reminders


def _validate_manual_channels(value: list[str] | None) -> list[str] | None:
    if value is None:
        return value
    if not value:
        raise ValueError("channel list must not be empty")
    if len(set(value)) != len(value):
        raise ValueError("channel list must not contain duplicates")
    return value


class ClinicNotificationSettingsBase(BaseModel):
    """Base schema for clinic notification settings."""

    preferred_channel: str = "email"
    fallback_enabled: bool = True
    sms_daily_limit: int = 100
    email_daily_limit: int = 0
    manual_channels: list[str] = Field(default_factory=lambda: ["email"])
    settings: dict = Field(
        default_factory=lambda: {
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
        }
    )
    # Phase 5 "Quiet hours" — one shared window across every channel.
    # "HH:MM" in the clinic's own timezone; start > end is a normal
    # overnight window (e.g. "21:00"/"08:00"), not an error.
    quiet_hours: dict = Field(
        default_factory=lambda: {"enabled": False, "start": "21:00", "end": "08:00"}
    )


def _validate_quiet_hours(value: dict | None) -> dict | None:
    if value is None:
        return value
    if not isinstance(value, dict) or "enabled" not in value:
        raise ValueError('quiet_hours must include "enabled"')
    if value["enabled"]:
        for key in ("start", "end"):
            raw = value.get(key)
            if not isinstance(raw, str) or not re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", raw):
                raise ValueError(f'quiet_hours.{key} must be "HH:MM" (00:00-23:59)')
    return value


class ClinicNotificationSettingsUpdate(BaseModel):
    """Schema for updating clinic notification settings."""

    settings: dict | None = None
    preferred_channel: str | None = Field(default=None, pattern="^(email|whatsapp|sms)$")
    fallback_enabled: bool | None = None
    sms_daily_limit: int | None = Field(default=None, ge=0)
    email_daily_limit: int | None = Field(default=None, ge=0)
    manual_channels: list[str] | None = None
    quiet_hours: dict | None = None

    _check_manual_channels = field_validator("manual_channels")(_validate_manual_channels)
    _check_quiet_hours = field_validator("quiet_hours")(_validate_quiet_hours)


class ClinicNotificationSettingsResponse(ClinicNotificationSettingsBase):
    """Schema for clinic notification settings response.

    ``available_channels`` is computed per request from the channel registry
    (each adapter's ``supports``), never stored.
    """

    id: UUID
    clinic_id: UUID
    available_channels: list[str] = Field(default_factory=list)
    created_at: datetime
    updated_at: datetime

    model_config = {"from_attributes": True}


# ============================================================================
# Email Log Schemas
# ============================================================================


class EmailLogResponse(BaseModel):
    """Schema for a communication-message (outbox + audit) response."""

    id: UUID
    clinic_id: UUID
    channel: str
    to_address: str
    patient_id: UUID | None
    template_key: str
    subject: str | None
    status: str
    attempts: int
    provider: str | None
    provider_message_id: str | None
    error_message: str | None
    resolved_by_user_id: UUID | None
    resolved_at: datetime | None
    resolution_action: str | None
    created_at: datetime
    sent_at: datetime | None
    delivered_at: datetime | None
    triggered_by_event: str | None
    #: Communications Repair Program Stage 2 -- lets the delivery log UI
    #: badge a template test-send distinctly from real patient/staff
    #: traffic.
    is_test_send: bool = False

    model_config = {"from_attributes": True}


class EmailUsageResponse(BaseModel):
    """SUB-A task 8 + GitHub #38 (DF-37): local email usage,
    distinguished from provider-reported quota. ``local_counts`` is this
    clinic's own send counts; ``provider_reported`` (when not ``None``)
    is the sending provider's real, **platform-wide** usage/rate-limit
    snapshot — every clinic on this deployment shares one email-provider
    credential, so this is never this clinic's own number. See
    ``EmailUsageSummary``'s own docstring (usage.py) for the full
    distinction."""

    local_counts: dict[str, int]
    provider_reported: dict | None = None


# ============================================================================
# Conversation Schemas
# ============================================================================


class ChannelAvailabilityResponse(BaseModel):
    """Channels a clinic can actually converse on right now.

    ``available`` = the adapter is registered AND configured/active for
    this clinic (``ChannelAdapter.supports``). The patient-summary
    conversation card gates on this instead of rendering a reply box
    that can only ever 409.
    """

    available: list[str]


class ConversationMessageResponse(BaseModel):
    """One message in a patient conversation thread (inbound or outbound)."""

    id: UUID
    channel: str
    direction: str  # outbound | inbound
    message_kind: str  # template | session
    status: str
    subject: str | None
    body_text: str | None
    template_key: str
    error_message: str | None
    created_at: datetime
    sent_at: datetime | None
    delivered_at: datetime | None
    read_at: datetime | None

    model_config = {"from_attributes": True}


class ConversationPageResponse(BaseModel):
    """One cursor page of a patient conversation thread (GitHub #128).

    ``has_more`` is true when an older page exists — the client pages
    further into history by passing the id of the oldest message in
    ``messages`` as the next request's ``before_id``.
    """

    messages: list[ConversationMessageResponse]
    has_more: bool


class ConversationReplyRequest(BaseModel):
    """Free-form reply to a patient within the channel's session window."""

    channel: str = Field(default="whatsapp", max_length=20)
    body: str = Field(..., min_length=1, max_length=4096)


# ============================================================================
# Manual Send Schemas
# ============================================================================


class ManualSendRequest(BaseModel):
    """Schema for a manual notification send request."""

    # Patient-facing types only — this endpoint always resolves a patient
    # recipient (email/phone), which staff-only types (e.g.
    # copilot_morning_digest) never have.
    notification_type: PatientNotificationType = Field(
        ..., description="Type of notification to send"
    )
    patient_id: UUID | None = Field(
        default=None, description="Patient to send to (required for most types)"
    )
    appointment_id: UUID | None = Field(
        default=None, description="Appointment ID (for appointment notifications)"
    )
    budget_id: UUID | None = Field(default=None, description="Budget ID (for budget notifications)")
    custom_context: dict | None = Field(default=None, description="Additional context variables")
    channels: list[str] | None = Field(
        default=None,
        description=(
            "Ordered channels to try, e.g. ['whatsapp']. Omitted = legacy "
            "email behaviour (clinic channel order, email recipient required)."
        ),
    )
    scheduled_at: datetime | None = Field(
        default=None,
        description=(
            "GitHub #52: explicit future delivery time (ISO 8601, with the "
            "sender's own UTC offset — same convention as every other "
            "datetime field in this app, e.g. appointment start_time). "
            "Omitted = send now (existing behaviour). A past/present value "
            "is treated as 'send now', not rejected."
        ),
    )

    _check_channels = field_validator("channels")(_validate_manual_channels)


class ManualSendResponse(BaseModel):
    """Schema for manual send response."""

    success: bool
    message: str
    log_id: UUID | None = None
    scheduled_at: datetime | None = Field(
        default=None,
        description="Echoes the resolved next_attempt_at when this was scheduled, not sent immediately.",
    )


# ============================================================================
# Test Email Schema
# ============================================================================


class TestEmailRequest(BaseModel):
    """Schema for testing email configuration."""

    to_email: EmailStr = Field(..., description="Email address to send test to")


class TestEmailResponse(BaseModel):
    """Schema for test email response."""

    success: bool
    message: str
    provider: str


class EmailTemplatePreviewRequest(BaseModel):
    """Communications Repair Program Stage 2: render a template without
    sending it. ``unsaved_subject``/``unsaved_html``/``unsaved_text``
    render an in-progress edit directly -- never written anywhere -- so
    previewing a draft cannot persist, activate, or modify the real
    template. ``context`` is optional: omitted, the sample-data catalog
    (``email_sample_data.get_sample_context``) drives the preview.
    """

    template_key: str = Field(..., max_length=100)
    locale: str = Field(default="en", max_length=5)
    context: dict[str, object] | None = None
    unsaved_subject: str | None = None
    unsaved_html: str | None = None
    unsaved_text: str | None = None


class EmailTemplatePreviewResponse(BaseModel):
    """Rendered preview content -- never enqueued, never sent."""

    template_key: str
    locale: str
    subject: str
    html: str
    text: str | None
    missing_variables: list[str] = Field(default_factory=list)


class EmailTemplateTestSendRequest(BaseModel):
    """Communications Repair Program Stage 2: send a real test copy of a
    template's rendered content to an explicitly authorized recipient.
    ``context`` is optional: omitted, the sample-data catalog drives the
    send, same as preview -- so a test-send with no context renders
    identically to its own preview."""

    template_key: str = Field(..., max_length=100)
    locale: str = Field(default="en", max_length=5)
    to_email: EmailStr
    context: dict[str, object] | None = None


class EmailTemplateTestSendResponse(BaseModel):
    """Provider-acceptance result, not a delivery confirmation -- real
    delivery status arrives later via the normal delivery log /
    provider webhook, same as any other outbox message."""

    success: bool
    message: str
    provider: str
    message_id: UUID


class ResolveManualReviewRequest(BaseModel):
    """Bug A2 closure: an administrator's resolution of an ambiguous
    ('needs_manual_review') send, based on evidence outside this app
    (the provider's own dashboard, a mail server log)."""

    action: Literal["confirmed_sent", "confirmed_not_sent_requeued"] = Field(
        ...,
        description=(
            "confirmed_sent: evidence shows it really went out — mark sent, "
            "never resend. confirmed_not_sent_requeued: evidence shows it did "
            "not go out — requeue it on its original channel."
        ),
    )


# ============================================================================
# Unassigned Inbox Schemas (GitHub #119, DF-116)
# ============================================================================


class UnassignedCandidateResponse(BaseModel):
    """One ambiguous candidate — enough to tell two same-number patients
    apart in the UI without a second round-trip."""

    id: UUID
    first_name: str
    last_name: str

    model_config = {"from_attributes": True}


class UnassignedMessageResponse(BaseModel):
    """An inbound reply never attributed to a patient — either no match
    at all, or ambiguous across more than one (``candidates`` non-empty).
    """

    id: UUID
    clinic_id: UUID
    channel: str
    to_address: str
    body_text: str | None
    is_opt_out_keyword: bool
    candidates: list[UnassignedCandidateResponse] = Field(default_factory=list)
    created_at: datetime
    sent_at: datetime | None

    model_config = {"from_attributes": True}


class AssignUnassignedMessageRequest(BaseModel):
    """Staff has identified who an unassigned inbound reply came from."""

    patient_id: UUID


# ============================================================================
# SMTP Settings Schemas
# ============================================================================


class SmtpSettingsResponse(BaseModel):
    """Schema for SMTP settings response.

    Note: Never includes the actual password, only has_password boolean.
    """

    provider: str
    host: str | None
    port: int | None
    username: str | None
    has_password: bool
    use_tls: bool
    use_ssl: bool
    from_email: str | None
    from_name: str | None
    is_active: bool
    is_verified: bool
    last_verified_at: datetime | None
    # SUB-J task 8: populated even when this clinic's own row is
    # otherwise valid — an organization's allow_clinic_smtp_override=False
    # policy silently stops using these exact values, so a clinic admin
    # must see why rather than a form that looks functional but isn't.
    override_disabled_by_organization: bool = False
    override_disabled_reason: str | None = None

    model_config = {"from_attributes": True}


class SmtpSettingsUpdate(BaseModel):
    """Schema for updating SMTP settings."""

    provider: str = Field(default="smtp", pattern="^(smtp|console|disabled)$")
    host: str | None = Field(default=None, max_length=255)
    port: int = Field(default=587, ge=1, le=65535)
    username: str | None = Field(default=None, max_length=255)
    password: str | None = Field(default=None)  # Only for updates, never returned
    use_tls: bool = True
    use_ssl: bool = False
    from_email: str | None = Field(default=None, max_length=255)
    from_name: str | None = Field(default=None, max_length=255)


class SmtpTestRequest(BaseModel):
    """Schema for testing SMTP connection with specific settings."""

    host: str = Field(..., max_length=255)
    port: int = Field(default=587, ge=1, le=65535)
    username: str | None = Field(default=None, max_length=255)
    password: str | None = Field(default=None)
    use_tls: bool = True
    use_ssl: bool = False
    from_email: EmailStr = Field(...)
    to_email: EmailStr = Field(...)


class PushSubscriptionKeys(BaseModel):
    """Browser-generated WebPush keys (p256dh + auth)."""

    p256dh: str = Field(max_length=200)
    auth: str = Field(max_length=100)


def _https_endpoint(value: str) -> str:
    # The worker POSTs wherever it is pointed — refuse non-HTTPS so a
    # staff typo (or worse) cannot turn the dispatcher into an
    # intranet HTTP client. Mirrors the service-layer check.
    if not value.startswith("https://"):
        raise ValueError("subscription endpoint must be an https:// URL")
    return value


class PushSubscriptionCreate(BaseModel):
    """Register (or refresh) a patient's browser subscription."""

    patient_id: UUID
    endpoint: str = Field(max_length=500)

    @field_validator("endpoint")
    @classmethod
    def _endpoint_https(cls, value: str) -> str:
        return _https_endpoint(value)

    keys: PushSubscriptionKeys
    user_agent: str | None = Field(default=None, max_length=500)


class PushSubscriptionResponse(BaseModel):
    """A registered subscription (keys never leave the server).

    Exactly one of ``patient_id``/``user_id`` is set (B35a-dep.multichannel).
    """

    id: UUID
    clinic_id: UUID
    patient_id: UUID | None = None
    user_id: UUID | None = None
    endpoint: str
    created_at: datetime
    updated_at: datetime

    model_config = {"from_attributes": True}


class StaffPushSubscriptionCreate(BaseModel):
    """Register (or refresh) the caller's own browser subscription
    (B35a-dep.multichannel). No ``user_id`` field — always the
    authenticated caller, never a param, so one staff member can never
    register a subscription on another's behalf."""

    endpoint: str = Field(max_length=500)

    @field_validator("endpoint")
    @classmethod
    def _endpoint_https(cls, value: str) -> str:
        return _https_endpoint(value)

    keys: PushSubscriptionKeys
    user_agent: str | None = Field(default=None, max_length=500)


class MyAlertResponse(BaseModel):
    """One staff-targeted alert (GitHub #59/staff-push-infra follow-up).

    Backed by the same ``CommunicationMessage`` row every channel uses —
    this is deliberately not a separate notification table (see this
    module's own CLAUDE.md on why a persistent in-app inbox reuses the
    existing audit/outbox row rather than a competing model). ``status``
    is the row's own delivery outcome (``skipped`` when push couldn't
    reach the browser yet is common and expected, not an error to hide);
    ``read_at`` is this inbox's own concept, independent of delivery —
    a staff member can "read" an alert whether or not push ever
    delivered it.
    """

    id: UUID
    notification_type: str
    subject: str | None = None
    body_text: str | None = None
    status: str
    created_at: datetime
    read_at: datetime | None = None
    destination_path: str | None = None

    model_config = {"from_attributes": True}


class MyAlertsPageResponse(BaseModel):
    """One page of :class:`MyAlertResponse`, oldest-to-newest cursor via
    ``before_id`` (same convention as ``ConversationPageResponse``)."""

    items: list[MyAlertResponse]
    unread_count: int
    has_more: bool


class PushSubscribeTokenCreate(BaseModel):
    """Staff mints a single-use subscribe token for a patient."""

    patient_id: UUID


class PushSubscribeTokenResponse(BaseModel):
    """The token (shown once) — the patient redeems it with a browser."""

    token: UUID
    patient_id: UUID
    expires_at: datetime

    model_config = {"from_attributes": True}


class PushSubscribeTokenValidate(BaseModel):
    """Token validity + consent-screen data (public, no auth)."""

    valid: bool
    clinic_name: str
    expires_at: datetime
    public_key: str


class PushPatientRedeem(BaseModel):
    """Browser redeems a path token with its subscription (no auth)."""

    endpoint: str = Field(max_length=500)

    @field_validator("endpoint")
    @classmethod
    def _endpoint_https(cls, value: str) -> str:
        return _https_endpoint(value)

    keys: PushSubscriptionKeys
    user_agent: str | None = Field(default=None, max_length=500)


class PushSubscribed(BaseModel):
    """Minimal redeem receipt — no ids leak to the token holder."""

    subscribed: bool = True


# ============================================================================
# Organization Email Settings / Platform Email Quota Schemas (SUB-J task 5)
# ============================================================================


class OrganizationEmailSettingsResponse(BaseModel):
    """Org-editable identity + SMTP-override policy only.

    Structurally carries no quota/allowance field (Review Focus #1) and
    never serializes the raw password — only ``has_smtp_password``.
    """

    from_name: str | None
    from_email: str | None
    reply_to: str | None
    smtp_provider: str | None
    smtp_host: str | None
    smtp_port: int
    smtp_username: str | None
    has_smtp_password: bool
    smtp_use_tls: bool
    smtp_use_ssl: bool
    allow_clinic_smtp_override: bool

    model_config = {"from_attributes": True}


class OrganizationEmailSettingsUpdate(BaseModel):
    """Partial update — every field optional, applied via
    ``model_dump(exclude_unset=True)`` so an omitted field is left
    unchanged, not reset to its default. Deliberately has no
    quota/allowance field at all — the structural guarantee behind
    Review Focus #1, not merely a permission check."""

    from_name: str | None = Field(default=None, max_length=200)
    from_email: EmailStr | None = None
    reply_to: EmailStr | None = None
    smtp_provider: str | None = Field(default=None, max_length=50)
    smtp_host: str | None = Field(default=None, max_length=255)
    smtp_port: int | None = Field(default=None, ge=1, le=65535)
    smtp_username: str | None = Field(default=None, max_length=255)
    smtp_password: str | None = Field(default=None)  # plaintext in, encrypted before storage
    smtp_use_tls: bool | None = None
    smtp_use_ssl: bool | None = None
    allow_clinic_smtp_override: bool | None = None


class PlatformEmailQuotaResponse(BaseModel):
    """Platform-controlled entitlement — never org-editable."""

    organization_id: UUID
    organization_name: str
    monthly_allowance_override: int | None
    is_unlimited: bool
    bonus_allowance_this_period: int
    custom_domains_enabled: bool
    max_domains: int
    period_start: date
    emails_sent_this_period: int

    model_config = {"from_attributes": True}


class PlatformEmailQuotaUpdate(BaseModel):
    """Platform-admin-only write. Omitted fields are left unchanged
    (``model_fields_set``-driven, mirroring
    ``PlatformOrganizationQuotaUpdate``'s own convention for the
    sibling WhatsApp quota endpoint)."""

    monthly_allowance_override: int | None = Field(default=None, ge=0)
    is_unlimited: bool | None = None
    bonus_allowance_this_period: int | None = Field(default=None, ge=0)
    custom_domains_enabled: bool | None = None
    max_domains: int | None = Field(default=None, ge=0)


# ============================================================================
# Organization Email Domain Schemas (SUB-K task 4)
# ============================================================================


class OrganizationEmailDomainCreate(BaseModel):
    hostname: str = Field(max_length=255)
    region: str = Field(default="us-east-1", max_length=50)


class OrganizationEmailDomainResponse(BaseModel):
    id: UUID
    resend_domain_id: str | None
    hostname: str
    region: str
    status: str
    dns_records: dict
    last_checked_at: datetime | None

    model_config = {"from_attributes": True}


class PlatformDomainCapResponse(BaseModel):
    limit: int


class PlatformDomainCapUpdate(BaseModel):
    limit: int = Field(ge=0)


class OrganizationDomainEntitlementResponse(BaseModel):
    """Read-only entitlement subset of ``OrganizationEmailQuota`` an
    org admin may see (SUB-K task 8) — never the commercial/billing
    fields (allowance, usage counters), which stay platform-only even
    for reading. Needed so the frontend can show a clear entitlement
    message instead of a doomed ``POST`` attempt."""

    custom_domains_enabled: bool
    max_domains: int
    current_domain_count: int
