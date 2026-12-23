"""whatsapp_kapso Pydantic schemas. Secrets are never returned."""

from datetime import date, datetime
from uuid import UUID

from pydantic import BaseModel, Field

from app.modules.notifications.models import NotificationType

# Every field below is either a provider technical identifier (Meta/Kapso
# never issue one containing a control character or non-ASCII code point)
# or a secret this app generates/forwards verbatim. Each one eventually gets
# interpolated into an outbound URL path segment or an HTTP header value
# (client.py, KapsoService.resolve_credentials) - a control/non-ASCII
# character surviving validation here previously surfaced far downstream as
# a raw 500 ("Invalid non-printable ASCII character in URL" from httpx's own
# URL parser, or "'ascii' codec can't encode characters" from header
# encoding) instead of a 422 at the boundary that actually owns the value
# (GitHub #383/#384). `\x20-\x7e` is the full printable-ASCII range.
_ASCII_PRINTABLE = r"^[\x20-\x7e]*$"


class KapsoSettingsUpdate(BaseModel):
    api_key: str | None = Field(
        default=None, pattern=_ASCII_PRINTABLE, description="Kapso project API key (write-only)."
    )
    phone_number_id: str | None = Field(default=None, max_length=64, pattern=_ASCII_PRINTABLE)
    business_account_id: str | None = Field(default=None, max_length=64, pattern=_ASCII_PRINTABLE)
    webhook_secret: str | None = Field(
        default=None,
        pattern=_ASCII_PRINTABLE,
        description="Webhook signing secret (write-only).",
    )
    display_phone_number: str | None = Field(default=None, max_length=32, pattern=_ASCII_PRINTABLE)
    is_active: bool | None = None


class KapsoSettingsResponse(BaseModel):
    # Phase 7 final-acceptance audit (2026-12-10): phone_number_id and
    # business_account_id are Meta/Kapso's own internal technical
    # identifiers — meaningless to a human and not needed by anything
    # that still calls this endpoint (confirmed: zero frontend
    # consumers remain after Phase 7's rewrite). Reduced to booleans,
    # the same "has a value, never the value itself" convention
    # has_api_key/has_webhook_secret already use — data minimization,
    # not a new permission/role. display_phone_number stays: it is the
    # number itself, not a provider-internal identifier.
    has_phone_number: bool
    has_business_account: bool
    display_phone_number: str | None
    has_api_key: bool
    has_webhook_secret: bool
    is_active: bool
    is_verified: bool
    last_verified_at: datetime | None
    last_template_sync_at: datetime | None
    # Central-credential architecture (2026-12-07): 'self_managed' |
    # 'centrally_managed' | 'unconfigured', derived, never a raw credential.
    credential_mode: str
    # 'unconfigured' | 'pending' | 'connected' | 'error' | 'disconnected' | 'expired'.
    connection_status: str
    # 'dedicated' | 'coexistence' | None (self-managed, or onboarded before
    # this field existed).
    connection_type: str | None = None
    # Not a secret (Kapso's own customer id, used only to show the admin
    # this clinic is centrally onboarded) — never the API key/webhook secret.
    has_kapso_customer: bool
    central_onboarding_available: bool = Field(
        description="Whether this deployment has KAPSO_API_KEY configured at all."
    )


class KapsoQuotaResponse(BaseModel):
    """Phase 7: the organization-level WhatsApp quota contract, exposed
    clinic-safe. ``available`` is only ever true once the dedicated
    whatsapp-platform-admin worktree registers a real
    ``OrganizationQuotaEligibilityProvider`` (see ``readiness.py``) — the
    numeric fields stay ``None`` until that provider actually supplies
    them. Never fabricated, never defaulted to implying unlimited usage.
    """

    available: bool
    allowance: int | None = None
    used: int | None = None
    remaining: int | None = None
    reset_at: datetime | None = None


class KapsoConnectionResponse(BaseModel):
    """Phase 7 ("fully managed WhatsApp" mandate): the doctor-facing,
    clinic-safe connection summary. Deliberately excludes every raw
    provider identifier, credential, and technical diagnostic that
    :class:`KapsoReadinessResponse`/:class:`KapsoSettingsResponse` carry
    for admin/diagnostic use — ``status`` is the one vocabulary a simple
    UI needs, derived (never duplicated) from ``readiness.get_readiness``
    via ``readiness.derive_doctor_facing_status``.
    """

    status: str
    business_name: str | None = None
    display_phone_number: str | None = None
    connection_type: str | None = None
    can_reconnect: bool
    can_disconnect: bool
    central_onboarding_available: bool
    quota: KapsoQuotaResponse


class KapsoAssistedOnboardingResponse(BaseModel):
    requested_at: datetime


class ClinicWhatsappQuotaResponse(BaseModel):
    """``GET /whatsapp_kapso/quota`` — platform administration foundation,
    Stage 3. The caller's own organization's current allowance/usage —
    no platform permission needed to see your own organization's own
    numbers (design §9.4)."""

    organization_id: UUID
    is_unlimited: bool
    allowance: int | None = Field(description="None when is_unlimited is true.")
    used: int
    remaining: int | None = Field(description="None when is_unlimited is true.")
    period_start: date


class KapsoProviderUsageResponse(BaseModel):
    """``GET/POST /whatsapp_kapso/provider-usage[/refresh]`` (GitHub #38).

    Kapso's own real, Meta-billed usage for this clinic's WABA —
    distinct from ``KapsoQuotaResponse``'s
    ``centrally_managed_messages_used``/``self_managed_messages_used``,
    which are this deployment's own locally-incremented counters. Never
    conflated, same convention as copilot's ``ProviderUsageResponse``.
    ``applicable=False`` for a self-managed clinic or one with no WABA
    on record yet — the numeric fields are always ``None`` in that case,
    never a fabricated zero.
    """

    applicable: bool
    billable_messages: int | None = None
    charge_micro_usd: int | None = None
    period_start: datetime | None = None
    period_end: datetime | None = None
    synced_at: datetime | None = Field(
        default=None, description="Last successful sync. None if never synced."
    )
    sync_error: str | None = None


class PlatformQuotaDefaultResponse(BaseModel):
    amount: int


class PlatformQuotaDefaultUpdate(BaseModel):
    amount: int = Field(gt=0)


class PlatformKapsoCapacityResponse(BaseModel):
    capacity: int
    provisioned_or_pending: int


class PlatformKapsoCapacityUpdate(BaseModel):
    capacity: int = Field(ge=0)


class PlatformOrganizationQuotaResponse(BaseModel):
    organization_id: UUID
    organization_name: str
    monthly_allowance_override: int | None
    is_unlimited: bool
    bonus_allowance_this_period: int
    effective_allowance: int | None = Field(description="None when is_unlimited is true.")
    centrally_managed_messages_used: int
    self_managed_messages_used: int
    period_start: date


class PlatformOrganizationQuotaUpdate(BaseModel):
    """All-optional + ``exclude_unset`` (same convention as
    ``OrganizationRegionalSettingsUpdate``) — a platform admin PUTs only
    the field they changed. ``monthly_allowance_override: null`` clears
    an override back to the platform default."""

    monthly_allowance_override: int | None = None
    is_unlimited: bool | None = None
    bonus_allowance_this_period: int | None = None


class PlatformWhatsappUsageResponse(BaseModel):
    period_start: date
    total_centrally_managed_messages_used: int
    total_self_managed_messages_used: int
    organizations_with_usage: int


class KapsoOnboardRequest(BaseModel):
    # The frontend's own origin — the backend has no reliable notion of its
    # own public site URL (PUBLIC_URL is a Caddy/Coolify-only concern, see
    # app/config.py). Purely a UX convenience: Kapso's completion webhook,
    # never this redirect, is what actually marks a clinic connected.
    success_redirect_url: str | None = Field(default=None, max_length=2000)
    failure_redirect_url: str | None = Field(default=None, max_length=2000)
    # 'dedicated' (API-only — a new number, or an existing one already
    # released from any other provider/WhatsApp Business App registration)
    # or 'coexistence' (an existing WhatsApp Business App number stays
    # usable in the app while Kapso also delivers/receives via the API).
    # These are the only two values Kapso's multi-tenant setup-link API
    # supports (confirmed 2026-12-09) — there is no third "migration" type;
    # see KapsoService.VALID_CONNECTION_TYPES / the module CLAUDE.md.
    connection_type: str = Field(default="dedicated", max_length=20)


class KapsoOnboardResponse(BaseModel):
    setup_url: str = Field(description="Hosted Kapso setup link — open or redirect to this.")
    connection_status: str
    connection_type: str


class KapsoTemplateResponse(BaseModel):
    name: str
    language: str
    status: str
    category: str | None
    synced_at: datetime | None

    model_config = {"from_attributes": True}


class KapsoTemplateMapRequest(BaseModel):
    notification_type: NotificationType
    locale: str = Field(..., max_length=10)
    template_name: str = Field(..., max_length=200)


class KapsoTestRequest(BaseModel):
    to_number: str = Field(..., max_length=32, pattern=_ASCII_PRINTABLE)
    template_name: str = Field(..., max_length=200, pattern=_ASCII_PRINTABLE)
    language: str = Field(default="es", max_length=10, pattern=_ASCII_PRINTABLE)


class KapsoReadinessDimension(BaseModel):
    """One evidence-backed dimension of :mod:`readiness`'s authoritative
    assessment — never a bare boolean. See that module's own docstring
    for exactly what each state means and what evidence backs it."""

    state: str
    detail: str
    evidence_at: datetime | None = None
    stale: bool = False


class KapsoReadinessResponse(BaseModel):
    """The full Phase 2 connection-readiness breakdown for this clinic.

    ``operational`` is the single rollup field a simple UI can show as a
    headline — but it is never computed from configuration alone (a
    connected number, a registered webhook, or an HTTP 200 from Kapso),
    only from real evidence this backend observed itself. Every other
    field explains exactly which signal contributed what.
    """

    connection: KapsoReadinessDimension
    ownership: KapsoReadinessDimension
    webhook_registration: KapsoReadinessDimension
    outbound_evidence: KapsoReadinessDimension
    inbound_evidence: KapsoReadinessDimension
    payment_eligibility: KapsoReadinessDimension
    templates: KapsoReadinessDimension
    provider_availability: KapsoReadinessDimension
    funding_configuration: KapsoReadinessDimension
    display_name: KapsoReadinessDimension
    organization_quota: KapsoReadinessDimension
    event_processing_health: KapsoReadinessDimension
    operational: bool
    operational_detail: str


# ============================================================================
# Shared Dentisflow-owned WhatsApp sender (GitHub #389, approved 2026-12-23)
# ============================================================================


class SharedSenderNumberRegisterRequest(BaseModel):
    phone_number_id: str = Field(max_length=64, pattern=_ASCII_PRINTABLE)
    business_account_id: str | None = Field(default=None, max_length=64, pattern=_ASCII_PRINTABLE)
    display_phone_number: str | None = Field(default=None, max_length=32, pattern=_ASCII_PRINTABLE)
    webhook_secret: str = Field(pattern=_ASCII_PRINTABLE)
    kapso_customer_id: str | None = Field(default=None, max_length=64, pattern=_ASCII_PRINTABLE)
    purpose: str = Field(pattern=r"^(qa|production_shared)$")
    webhook_kind: str = Field(default="kapso", pattern=r"^(kapso|meta)$")


class SharedSenderNumberResponse(BaseModel):
    id: UUID
    phone_number_id: str
    business_account_id: str | None
    display_phone_number: str | None
    purpose: str
    webhook_kind: str
    connection_status: str
    is_enabled: bool
    disabled_reason: str | None
    disabled_at: datetime | None
    daily_message_limit: int
    daily_message_count: int
    daily_count_date: date | None
    quality_rating: str | None
    quality_checked_at: datetime | None


class SharedSenderNumberEnabledUpdate(BaseModel):
    enabled: bool
    reason: str | None = Field(default=None, max_length=500)


class SharedSenderParticipationAuthorizeRequest(BaseModel):
    platform_number_id: UUID
    disclosure_name: str | None = Field(default=None, max_length=200)


class SharedSenderParticipationActiveUpdate(BaseModel):
    is_active: bool


class SharedSenderParticipationResponse(BaseModel):
    clinic_id: UUID
    platform_number_id: UUID
    contractually_authorized: bool
    authorized_at: datetime | None
    is_active: bool
    disclosure_name: str | None
    migrated_to_dedicated_at: datetime | None


class SharedSenderTemplateProvisionResponse(BaseModel):
    results: dict[str, str]


class SharedSenderTemplateResponse(BaseModel):
    name: str
    language: str
    status: str
    category: str | None
    registry_notification_type: str | None
