"""whatsapp_kapso Pydantic schemas. Secrets are never returned."""

from datetime import datetime

from pydantic import BaseModel, Field

from app.modules.notifications.models import NotificationType


class KapsoSettingsUpdate(BaseModel):
    api_key: str | None = Field(default=None, description="Kapso project API key (write-only).")
    phone_number_id: str | None = Field(default=None, max_length=64)
    business_account_id: str | None = Field(default=None, max_length=64)
    webhook_secret: str | None = Field(
        default=None, description="Webhook signing secret (write-only)."
    )
    display_phone_number: str | None = Field(default=None, max_length=32)
    is_active: bool | None = None


class KapsoSettingsResponse(BaseModel):
    phone_number_id: str | None
    business_account_id: str | None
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
    # 'unconfigured' | 'pending' | 'connected' | 'error' | 'disconnected'.
    connection_status: str
    # Not a secret (Kapso's own customer id, used only to show the admin
    # this clinic is centrally onboarded) — never the API key/webhook secret.
    has_kapso_customer: bool
    central_onboarding_available: bool = Field(
        description="Whether this deployment has KAPSO_API_KEY configured at all."
    )


class KapsoOnboardRequest(BaseModel):
    # The frontend's own origin — the backend has no reliable notion of its
    # own public site URL (PUBLIC_URL is a Caddy/Coolify-only concern, see
    # app/config.py). Purely a UX convenience: Kapso's completion webhook,
    # never this redirect, is what actually marks a clinic connected.
    success_redirect_url: str | None = Field(default=None, max_length=2000)
    failure_redirect_url: str | None = Field(default=None, max_length=2000)


class KapsoOnboardResponse(BaseModel):
    setup_url: str = Field(description="Hosted Kapso setup link — open or redirect to this.")
    connection_status: str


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
    to_number: str = Field(..., max_length=32)
    template_name: str = Field(..., max_length=200)
    language: str = Field(default="es", max_length=10)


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
    operational: bool
    operational_detail: str
