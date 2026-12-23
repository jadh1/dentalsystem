"""whatsapp_kapso HTTP surface — mounted at ``/api/v1/whatsapp_kapso/``.

Settings endpoints require ``whatsapp_kapso.settings.*``. ``/webhook`` is
PUBLIC (no JWT — auth is per-route, there is no global gate): it resolves the
clinic by ``phone_number_id`` and verifies the per-clinic HMAC signature.
"""

from __future__ import annotations

import json
import logging
from datetime import UTC, datetime
from typing import Annotated
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, HTTPException, Request, status
from limits import parse as parse_rate_limit
from slowapi.util import get_remote_address
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings as app_settings
from app.core.auth.dependencies import (
    ClinicContext,
    PlatformContext,
    get_clinic_context,
    get_platform_context,
    require_permission,
    require_platform_permission,
)
from app.core.auth.models import Organization, PlatformAuditLog
from app.core.auth.router import limiter
from app.core.schemas import ApiResponse
from app.core.utils.dates import usage_period_start_utc
from app.database import get_db
from app.modules.notifications.gateway import NotificationGateway

from . import client, shared_sender
from .models import WhatsappKapsoSettings
from .readiness import DimensionStatus, derive_doctor_facing_status, get_readiness
from .schemas import (
    ClinicWhatsappQuotaResponse,
    KapsoAssistedOnboardingResponse,
    KapsoConnectionResponse,
    KapsoOnboardRequest,
    KapsoOnboardResponse,
    KapsoProviderUsageResponse,
    KapsoQuotaResponse,
    KapsoReadinessDimension,
    KapsoReadinessResponse,
    KapsoSettingsResponse,
    KapsoSettingsUpdate,
    KapsoTemplateMapRequest,
    KapsoTemplateResponse,
    KapsoTestRequest,
    PlatformKapsoCapacityResponse,
    PlatformKapsoCapacityUpdate,
    PlatformOrganizationQuotaResponse,
    PlatformOrganizationQuotaUpdate,
    PlatformQuotaDefaultResponse,
    PlatformQuotaDefaultUpdate,
    PlatformWhatsappUsageResponse,
    SharedSenderNumberEnabledUpdate,
    SharedSenderNumberRegisterRequest,
    SharedSenderNumberResponse,
    SharedSenderParticipationActiveUpdate,
    SharedSenderParticipationAuthorizeRequest,
    SharedSenderParticipationResponse,
    SharedSenderTemplateProvisionResponse,
    SharedSenderTemplateResponse,
)
from .service import (
    KapsoCapacityAdmin,
    KapsoNotConfiguredError,
    KapsoProviderUsageService,
    KapsoService,
    OrganizationWhatsappQuotaAdmin,
    _parse_ts,
)

logger = logging.getLogger(__name__)
router = APIRouter()

# Pre-authentication abuse control: a legitimate Kapso delivery (even a
# buffered batch) is a small JSON document — media is referenced by URL,
# never embedded. Reject anything grossly larger before it ever reaches a
# DB insert, independent of (and before) signature verification.
_MAX_WEBHOOK_BODY_BYTES = 1_000_000

# Corrected architecture (two rounds of pre-cutover hardening):
#
# Round 1 found: a plain `@limiter.limit("120/minute")` decorator keys by
# source IP by default, and every clinic's Kapso deliveries arrive from
# Kapso's own shared egress — so ALL clinics shared ONE budget for this
# route, and one clinic's volume could 429 another's legitimate delivery.
#
# Round 1's own fix (a *per-clinic* 120/minute HTTP-layer check) was
# ITSELF still wrong, for two separate reasons the durable-inbox
# architecture requires fixing:
#   1. A valid, correctly-signed, legitimately busy clinic could still be
#      429'd by its OWN volume at the HTTP layer — contradicting the
#      explicit requirement that an authenticated delivery is always
#      durably staged, never refused. Per-clinic THROUGHPUT is a
#      scheduling concern, not an admission-control one; it already has
#      a home in the async layer (`per_clinic_limit` in
#      `KapsoService.process_staged_events` — see service.py), which
#      drains fairly across clinics without ever rejecting an accepted
#      delivery.
#   2. The per-clinic check ran BEFORE signature verification (it has to
#      — `phone_number_id` is only known once the body is parsed, but the
#      decorator's replacement still checked it ahead of the signature).
#      `phone_number_id` is not secret, so an attacker sending garbage
#      with an invalid signature under a real clinic's `phone_number_id`
#      could consume THAT CLINIC's quota before authentication ever ran —
#      an unauthenticated requester degrading a specific, real clinic's
#      legitimate service.
#
# Fixed by removing the per-clinic HTTP-layer check entirely. What
# remains here is only a generic, non-clinic-specific, IP-keyed floor —
# pure abuse/flood protection, checked before the body is even read, and
# never a stand-in for per-clinic throughput control:
_WEBHOOK_IP_FLOOR = parse_rate_limit("1000/minute")


def _enforce_webhook_rate_limit(item, key: str) -> None:
    if not limiter.enabled:
        return
    if not limiter.limiter.hit(item, key):
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS, detail="rate limit exceeded"
        )


def _settings_response(settings) -> KapsoSettingsResponse:
    return KapsoSettingsResponse(
        has_phone_number=bool(settings and settings.phone_number_id),
        has_business_account=bool(settings and settings.business_account_id),
        display_phone_number=settings.display_phone_number if settings else None,
        has_api_key=bool(settings and settings.api_key_encrypted),
        has_webhook_secret=bool(settings and settings.webhook_secret_encrypted),
        is_active=bool(settings and settings.is_active),
        is_verified=bool(settings and settings.is_verified),
        last_verified_at=settings.last_verified_at if settings else None,
        last_template_sync_at=settings.last_template_sync_at if settings else None,
        credential_mode=settings.credential_mode if settings else "unconfigured",
        connection_status=settings.connection_status if settings else "unconfigured",
        connection_type=settings.connection_type if settings else None,
        has_kapso_customer=bool(settings and settings.kapso_customer_id),
        central_onboarding_available=bool(app_settings.KAPSO_API_KEY),
    )


@router.get("/settings", response_model=ApiResponse[KapsoSettingsResponse])
async def get_settings(
    ctx: Annotated[ClinicContext, Depends(get_clinic_context)],
    _: Annotated[None, Depends(require_permission("whatsapp_kapso.settings.read"))],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> ApiResponse[KapsoSettingsResponse]:
    settings = await KapsoService.get_settings(db, ctx.clinic_id)
    return ApiResponse(data=_settings_response(settings))


@router.put("/settings", response_model=ApiResponse[KapsoSettingsResponse])
async def update_settings(
    data: KapsoSettingsUpdate,
    ctx: Annotated[ClinicContext, Depends(get_clinic_context)],
    _: Annotated[None, Depends(require_permission("whatsapp_kapso.settings.write"))],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> ApiResponse[KapsoSettingsResponse]:
    settings = await KapsoService.upsert_settings(db, ctx.clinic_id, data.model_dump())
    return ApiResponse(data=_settings_response(settings))


def _dimension_response(status_: DimensionStatus) -> KapsoReadinessDimension:
    return KapsoReadinessDimension(
        state=status_.state.value,
        detail=status_.detail,
        evidence_at=status_.evidence_at,
        stale=status_.stale,
    )


@router.get("/readiness", response_model=ApiResponse[KapsoReadinessResponse])
async def readiness(
    ctx: Annotated[ClinicContext, Depends(get_clinic_context)],
    _: Annotated[None, Depends(require_permission("whatsapp_kapso.settings.read"))],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> ApiResponse[KapsoReadinessResponse]:
    """Authoritative WhatsApp connection-readiness breakdown for this
    clinic (Phase 2). See ``readiness.py``'s module docstring for exactly
    what evidence backs each dimension — none of them are inferred from
    configuration alone."""
    result = await get_readiness(db, ctx.clinic_id, ctx.organization_id)
    return ApiResponse(
        data=KapsoReadinessResponse(
            connection=_dimension_response(result.connection),
            ownership=_dimension_response(result.ownership),
            webhook_registration=_dimension_response(result.webhook_registration),
            outbound_evidence=_dimension_response(result.outbound_evidence),
            inbound_evidence=_dimension_response(result.inbound_evidence),
            payment_eligibility=_dimension_response(result.payment_eligibility),
            templates=_dimension_response(result.templates),
            provider_availability=_dimension_response(result.provider_availability),
            funding_configuration=_dimension_response(result.funding_configuration),
            display_name=_dimension_response(result.display_name),
            organization_quota=_dimension_response(result.organization_quota),
            event_processing_health=_dimension_response(result.event_processing_health),
            operational=result.operational,
            operational_detail=result.operational_detail,
        )
    )


async def _quota_response(
    db: AsyncSession, organization_id: UUID | None, settings_row: WhatsappKapsoSettings | None
) -> KapsoQuotaResponse:
    """Platform administration foundation, Stage 4: real numbers, not
    just the ``not_applicable``/``unavailable`` placeholder Phase 7
    shipped. Only ever populated for a ``centrally_managed`` connection
    — self-managed sending has no allowance concept at all (tracked,
    never enforced, per design), so showing an "allowance" for one would
    fabricate a cap that was never actually real. This is the one typed
    numeric contract for quota data (``KapsoQuotaResponse``) — never
    overloaded onto ``readiness.DimensionStatus``, which stays the
    state/evidence vocabulary every other dimension already uses.
    """
    if (
        organization_id is None
        or settings_row is None
        or settings_row.credential_mode != "centrally_managed"
    ):
        return KapsoQuotaResponse(available=False)

    view = await OrganizationWhatsappQuotaAdmin.clinic_view(db, organization_id)
    period_start = view["period_start"]
    reset_month = period_start.month % 12 + 1
    reset_year = period_start.year + (period_start.month // 12)
    reset_at = datetime(reset_year, reset_month, 1, tzinfo=UTC)
    return KapsoQuotaResponse(
        available=True,
        allowance=view["allowance"],
        used=view["used"],
        remaining=view["remaining"],
        reset_at=reset_at,
    )


async def _connection_response(db: AsyncSession, ctx: ClinicContext) -> KapsoConnectionResponse:
    settings_row = await KapsoService.get_settings(db, ctx.clinic_id)
    result = await get_readiness(db, ctx.clinic_id, ctx.organization_id)
    doctor_status = derive_doctor_facing_status(result, settings_row)
    can_reconnect = bool(
        app_settings.KAPSO_API_KEY
        and (settings_row is None or settings_row.credential_mode != "self_managed")
        and (settings_row is None or settings_row.connection_status != "connected")
    )
    can_disconnect = bool(
        settings_row is not None
        and settings_row.credential_mode == "centrally_managed"
        and settings_row.connection_status != "disconnected"
    )
    return KapsoConnectionResponse(
        status=doctor_status.value,
        business_name=settings_row.verified_business_name if settings_row else None,
        display_phone_number=settings_row.display_phone_number if settings_row else None,
        connection_type=settings_row.connection_type if settings_row else None,
        can_reconnect=can_reconnect,
        can_disconnect=can_disconnect,
        central_onboarding_available=bool(app_settings.KAPSO_API_KEY),
        quota=await _quota_response(db, ctx.organization_id, settings_row),
    )


@router.get("/connection", response_model=ApiResponse[KapsoConnectionResponse])
async def connection(
    ctx: Annotated[ClinicContext, Depends(get_clinic_context)],
    _: Annotated[None, Depends(require_permission("whatsapp_kapso.settings.read"))],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> ApiResponse[KapsoConnectionResponse]:
    """Phase 7 ("fully managed WhatsApp" mandate): the doctor-facing,
    clinic-safe connection summary — the only endpoint the simplified
    settings UI calls to render its status. Derived entirely from the
    same authoritative ``readiness.get_readiness`` Phase 2 already
    computes (never a second, competing judgment). Deliberately excludes
    every raw provider identifier, credential, and technical diagnostic
    that ``/settings`` and ``/readiness`` still carry for admin/
    diagnostic use — see the module CLAUDE.md's Phase 7 section.
    """
    return ApiResponse(data=await _connection_response(db, ctx))


@router.post(
    "/assisted-onboarding-request",
    response_model=ApiResponse[KapsoAssistedOnboardingResponse],
)
async def assisted_onboarding_request(
    ctx: Annotated[ClinicContext, Depends(get_clinic_context)],
    _: Annotated[None, Depends(require_permission("whatsapp_kapso.settings.write"))],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> ApiResponse[KapsoAssistedOnboardingResponse]:
    """Records that this clinic wants to move an existing WhatsApp
    API-provider number onto Dentisflow. Nothing here is automated — see
    ``docs/checklists/whatsapp-existing-number-assisted-onboarding.md``
    and ``KapsoService.request_assisted_onboarding``."""
    requested_at = await KapsoService.request_assisted_onboarding(db, ctx.clinic_id)
    return ApiResponse(data=KapsoAssistedOnboardingResponse(requested_at=requested_at))


@router.post("/onboard", response_model=ApiResponse[KapsoOnboardResponse])
async def onboard(
    data: KapsoOnboardRequest,
    ctx: Annotated[ClinicContext, Depends(get_clinic_context)],
    _: Annotated[None, Depends(require_permission("whatsapp_kapso.settings.write"))],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> ApiResponse[KapsoOnboardResponse]:
    """Connect this clinic's WhatsApp number through Dentisflow's own
    centrally-managed Kapso account — no Kapso account, API key, or
    webhook configuration required from the clinic admin. Idempotent and
    safe to call again (e.g. the hosted link expired, or the admin closed
    the tab): the clinic's own customer is never recreated, only a fresh
    setup link is issued."""
    try:
        settings, setup_url = await KapsoService.onboard_clinic(
            db,
            ctx.clinic_id,
            success_redirect_url=data.success_redirect_url,
            failure_redirect_url=data.failure_redirect_url,
            connection_type=data.connection_type,
        )
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))
    except KapsoNotConfiguredError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc))
    return ApiResponse(
        data=KapsoOnboardResponse(
            setup_url=setup_url,
            connection_status=settings.connection_status,
            connection_type=settings.connection_type or data.connection_type,
        )
    )


@router.post("/onboard/disconnect", response_model=ApiResponse[KapsoConnectionResponse])
async def disconnect_central(
    ctx: Annotated[ClinicContext, Depends(get_clinic_context)],
    _: Annotated[None, Depends(require_permission("whatsapp_kapso.settings.write"))],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> ApiResponse[KapsoConnectionResponse]:
    """Disconnect a centrally-managed clinic's number. Local-only — does
    not touch the customer/number on Kapso's own platform. Re-onboarding
    later reuses the same Kapso customer (never recreated). Returns the
    same clinic-safe connection summary ``/connection`` does (Phase 7) —
    never the raw-identifier-carrying ``KapsoSettingsResponse``."""
    try:
        await KapsoService.disconnect_centrally_managed(db, ctx.clinic_id)
    except KapsoNotConfiguredError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc))
    return ApiResponse(data=await _connection_response(db, ctx))


@router.get("/quota", response_model=ApiResponse[ClinicWhatsappQuotaResponse])
async def get_organization_quota(
    ctx: Annotated[ClinicContext, Depends(get_clinic_context)],
    _: Annotated[None, Depends(require_permission("whatsapp_kapso.settings.read"))],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> ApiResponse[ClinicWhatsappQuotaResponse]:
    """Platform administration foundation, Stage 3: the caller's own
    organization's current WhatsApp allowance/usage. No platform
    permission needed — a clinic can always see its own organization's
    own numbers (design §9.4)."""
    if ctx.organization_id is None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="This clinic has no organization_id — refusing to report quota "
            "(data integrity violation).",
        )
    view = await OrganizationWhatsappQuotaAdmin.clinic_view(db, ctx.organization_id)
    return ApiResponse(data=ClinicWhatsappQuotaResponse(**view))


def _provider_usage_response(row) -> KapsoProviderUsageResponse:
    applicable = row.credential_mode == "centrally_managed" and bool(row.business_account_id)
    return KapsoProviderUsageResponse(
        applicable=applicable,
        billable_messages=row.provider_usage_billable_messages if applicable else None,
        charge_micro_usd=row.provider_usage_charge_micro_usd if applicable else None,
        period_start=row.provider_usage_period_start if applicable else None,
        period_end=row.provider_usage_period_end if applicable else None,
        synced_at=row.provider_usage_synced_at if applicable else None,
        sync_error=row.provider_usage_sync_error,
    )


@router.get("/provider-usage", response_model=ApiResponse[KapsoProviderUsageResponse])
async def get_provider_usage(
    ctx: Annotated[ClinicContext, Depends(get_clinic_context)],
    _: Annotated[None, Depends(require_permission("whatsapp_kapso.settings.read"))],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> ApiResponse[KapsoProviderUsageResponse]:
    """GitHub #38 — cached Kapso-reported WABA usage (no network call);
    mirrors copilot's ``GET /provider-usage``."""
    row = await KapsoService.get_settings(db, ctx.clinic_id)
    if row is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Not configured")
    return ApiResponse(data=_provider_usage_response(row))


@router.post("/provider-usage/refresh", response_model=ApiResponse[KapsoProviderUsageResponse])
async def refresh_provider_usage(
    ctx: Annotated[ClinicContext, Depends(get_clinic_context)],
    _: Annotated[None, Depends(require_permission("whatsapp_kapso.settings.write"))],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> ApiResponse[KapsoProviderUsageResponse]:
    """GitHub #38 — live-checks Kapso's own usage endpoint and caches
    the result; never fabricates a number on failure — see
    ``KapsoProviderUsageService.refresh``'s own docstring."""
    try:
        row = await KapsoProviderUsageService.refresh(db, ctx.clinic_id)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc))
    await db.commit()
    return ApiResponse(data=_provider_usage_response(row))


@router.get(
    "/platform/quota/default",
    response_model=ApiResponse[PlatformQuotaDefaultResponse],
)
async def get_platform_quota_default(
    _ctx: Annotated[PlatformContext, Depends(get_platform_context)],
    __: Annotated[None, Depends(require_platform_permission("platform.whatsapp_quota.read"))],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> ApiResponse[PlatformQuotaDefaultResponse]:
    amount = await OrganizationWhatsappQuotaAdmin.get_platform_default(db)
    return ApiResponse(data=PlatformQuotaDefaultResponse(amount=amount))


@router.put(
    "/platform/quota/default",
    response_model=ApiResponse[PlatformQuotaDefaultResponse],
)
async def set_platform_quota_default(
    data: PlatformQuotaDefaultUpdate,
    ctx: Annotated[PlatformContext, Depends(get_platform_context)],
    _: Annotated[None, Depends(require_platform_permission("platform.whatsapp_quota.write"))],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> ApiResponse[PlatformQuotaDefaultResponse]:
    """Runtime-editable, no restart — read fresh on every check, so this
    takes effect on the very next quota check, in the same process."""
    amount = await OrganizationWhatsappQuotaAdmin.set_platform_default(
        db, data.amount, actor_user_id=ctx.user_id
    )
    return ApiResponse(data=PlatformQuotaDefaultResponse(amount=amount))


@router.get(
    "/platform/capacity",
    response_model=ApiResponse[PlatformKapsoCapacityResponse],
)
async def get_platform_capacity(
    _ctx: Annotated[PlatformContext, Depends(get_platform_context)],
    __: Annotated[None, Depends(require_platform_permission("platform.whatsapp_quota.read"))],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> ApiResponse[PlatformKapsoCapacityResponse]:
    """GitHub #389 engineering item 2: how many centrally-managed numbers
    the current Kapso subscription actually includes, and how many are
    already provisioned or mid-onboarding against that limit. Reconciled
    live against Kapso's own project-wide number list, not just this
    app's local rows — see ``provisioned_or_pending_count``'s own
    docstring for why a local-only count already proved unsafe."""
    capacity = await KapsoCapacityAdmin.get_platform_capacity(db)
    try:
        current = await KapsoCapacityAdmin.provisioned_or_pending_count(db)
    except client.KapsoError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=f"could not verify WhatsApp number capacity against Kapso right now ({exc})",
        ) from exc
    return ApiResponse(
        data=PlatformKapsoCapacityResponse(capacity=capacity, provisioned_or_pending=current)
    )


@router.put(
    "/platform/capacity",
    response_model=ApiResponse[PlatformKapsoCapacityResponse],
)
async def set_platform_capacity(
    data: PlatformKapsoCapacityUpdate,
    ctx: Annotated[PlatformContext, Depends(get_platform_context)],
    _: Annotated[None, Depends(require_platform_permission("platform.whatsapp_quota.write"))],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> ApiResponse[PlatformKapsoCapacityResponse]:
    """Raise/lower the number of centrally-managed numbers `onboard_clinic`
    is allowed to provision. This never touches the real Kapso subscription
    itself — a platform admin sets this only AFTER actually upgrading (or
    downgrading) the real plan, so onboarding capacity never silently
    outruns what's actually paid for."""
    capacity = await KapsoCapacityAdmin.set_platform_capacity(
        db, data.capacity, actor_user_id=ctx.user_id
    )
    try:
        current = await KapsoCapacityAdmin.provisioned_or_pending_count(db)
    except client.KapsoError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=f"could not verify WhatsApp number capacity against Kapso right now ({exc})",
        ) from exc
    return ApiResponse(
        data=PlatformKapsoCapacityResponse(capacity=capacity, provisioned_or_pending=current)
    )


@router.get(
    "/platform/quota/organizations",
    response_model=ApiResponse[list[PlatformOrganizationQuotaResponse]],
)
async def list_platform_organization_quotas(
    _ctx: Annotated[PlatformContext, Depends(get_platform_context)],
    __: Annotated[None, Depends(require_platform_permission("platform.whatsapp_quota.read"))],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> ApiResponse[list[PlatformOrganizationQuotaResponse]]:
    """Read-only — deliberately never lazy-creates a quota row just from
    being listed (unlike the single-organization view/update endpoints
    below, which intentionally initialize one). An organization with no
    row yet reports the current platform default as its effective
    allowance, matching what its first send would actually apply."""
    default = await OrganizationWhatsappQuotaAdmin.get_platform_default(db)
    result = []
    for org, quota in await OrganizationWhatsappQuotaAdmin.list_organizations(db):
        if quota is None:
            result.append(
                PlatformOrganizationQuotaResponse(
                    organization_id=org.id,
                    organization_name=org.name,
                    monthly_allowance_override=None,
                    is_unlimited=False,
                    bonus_allowance_this_period=0,
                    effective_allowance=default,
                    centrally_managed_messages_used=0,
                    self_managed_messages_used=0,
                    period_start=usage_period_start_utc(),
                )
            )
            continue
        effective = (
            None
            if quota.is_unlimited
            else (quota.monthly_allowance_override or default) + quota.bonus_allowance_this_period
        )
        result.append(
            PlatformOrganizationQuotaResponse(
                organization_id=org.id,
                organization_name=org.name,
                monthly_allowance_override=quota.monthly_allowance_override,
                is_unlimited=quota.is_unlimited,
                bonus_allowance_this_period=quota.bonus_allowance_this_period,
                effective_allowance=effective,
                centrally_managed_messages_used=quota.centrally_managed_messages_used,
                self_managed_messages_used=quota.self_managed_messages_used,
                period_start=quota.period_start,
            )
        )
    return ApiResponse(data=result)


@router.put(
    "/platform/quota/organizations/{organization_id}",
    response_model=ApiResponse[PlatformOrganizationQuotaResponse],
)
async def update_platform_organization_quota(
    organization_id: UUID,
    data: PlatformOrganizationQuotaUpdate,
    ctx: Annotated[PlatformContext, Depends(get_platform_context)],
    _: Annotated[None, Depends(require_platform_permission("platform.whatsapp_quota.write"))],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> ApiResponse[PlatformOrganizationQuotaResponse]:
    org = await db.get(Organization, organization_id)
    if org is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Organization not found")

    set_fields = data.model_fields_set
    quota = await OrganizationWhatsappQuotaAdmin.set_organization_override(
        db,
        organization_id,
        monthly_allowance_override=data.monthly_allowance_override,
        is_unlimited=data.is_unlimited,
        bonus_allowance_this_period=data.bonus_allowance_this_period,
        set_fields=set_fields,
        actor_user_id=ctx.user_id,
    )
    effective = await OrganizationWhatsappQuotaAdmin.effective_allowance_for_display(db, quota)
    return ApiResponse(
        data=PlatformOrganizationQuotaResponse(
            organization_id=organization_id,
            organization_name=org.name,
            monthly_allowance_override=quota.monthly_allowance_override,
            is_unlimited=quota.is_unlimited,
            bonus_allowance_this_period=quota.bonus_allowance_this_period,
            effective_allowance=effective,
            centrally_managed_messages_used=quota.centrally_managed_messages_used,
            self_managed_messages_used=quota.self_managed_messages_used,
            period_start=quota.period_start,
        )
    )


@router.get(
    "/platform/usage",
    response_model=ApiResponse[PlatformWhatsappUsageResponse],
)
async def get_platform_whatsapp_usage(
    _ctx: Annotated[PlatformContext, Depends(get_platform_context)],
    __: Annotated[None, Depends(require_platform_permission("platform.whatsapp_usage.read"))],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> ApiResponse[PlatformWhatsappUsageResponse]:
    """Platform-wide totals across every organization's own counters.
    Kapso's own project-level billing/usage figures (confirmed in the
    design as needing live-API verification before exposing here) are
    not yet added — this reports Dentisflow's own authoritative counts
    only, never a fabricated or guessed provider number."""
    totals = await OrganizationWhatsappQuotaAdmin.usage_totals(db)
    return ApiResponse(data=PlatformWhatsappUsageResponse(**totals))


@router.post("/templates/sync", response_model=ApiResponse[list[KapsoTemplateResponse]])
async def sync_templates(
    ctx: Annotated[ClinicContext, Depends(get_clinic_context)],
    _: Annotated[None, Depends(require_permission("whatsapp_kapso.settings.write"))],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> ApiResponse[list[KapsoTemplateResponse]]:
    try:
        templates = await KapsoService.sync_templates(db, ctx.clinic_id)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))
    return ApiResponse(data=[KapsoTemplateResponse.model_validate(t) for t in templates])


@router.post("/templates/map", status_code=status.HTTP_204_NO_CONTENT)
async def map_template(
    data: KapsoTemplateMapRequest,
    ctx: Annotated[ClinicContext, Depends(get_clinic_context)],
    _: Annotated[None, Depends(require_permission("whatsapp_kapso.settings.write"))],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> None:
    await KapsoService.map_template(
        db,
        ctx.clinic_id,
        notification_type=data.notification_type,
        locale=data.locale,
        template_name=data.template_name,
    )


@router.post("/test", response_model=ApiResponse[dict])
async def test_connection(
    data: KapsoTestRequest,
    ctx: Annotated[ClinicContext, Depends(get_clinic_context)],
    _: Annotated[None, Depends(require_permission("whatsapp_kapso.settings.write"))],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> ApiResponse[dict]:
    ok, error = await KapsoService.test_connection(
        db, ctx.clinic_id, data.to_number, data.template_name, data.language
    )
    return ApiResponse(data={"success": ok, "error": error})


# --------------------------------------------------------------------------- #
# Shared Dentisflow-owned WhatsApp sender (GitHub #389, approved 2026-12-23).
# Platform-admin endpoints register/enable/disable the number and authorize
# clinic participation; clinic-facing endpoints read a clinic's own
# participation status and request migration to a dedicated number. See
# shared_sender.py's own module docstring for the full architecture —
# nothing here activates real messaging on its own (is_enabled defaults
# false, and WHATSAPP_KAPSO_SHARED_SENDER_ENABLED is a separate, additional
# gate KapsoAdapter checks before ever sending through this path).
# --------------------------------------------------------------------------- #


def _shared_number_response(row) -> SharedSenderNumberResponse:
    return SharedSenderNumberResponse(
        id=row.id,
        phone_number_id=row.phone_number_id,
        business_account_id=row.business_account_id,
        display_phone_number=row.display_phone_number,
        purpose=row.purpose,
        webhook_kind=row.webhook_kind,
        connection_status=row.connection_status,
        is_enabled=row.is_enabled,
        disabled_reason=row.disabled_reason,
        disabled_at=row.disabled_at,
        daily_message_limit=row.daily_message_limit,
        daily_message_count=row.daily_message_count,
        daily_count_date=row.daily_count_date,
        quality_rating=row.quality_rating,
        quality_checked_at=row.quality_checked_at,
    )


def _participation_response(row) -> SharedSenderParticipationResponse:
    return SharedSenderParticipationResponse(
        clinic_id=row.clinic_id,
        platform_number_id=row.platform_number_id,
        contractually_authorized=row.contractually_authorized,
        authorized_at=row.authorized_at,
        is_active=row.is_active,
        disclosure_name=row.disclosure_name,
        migrated_to_dedicated_at=row.migrated_to_dedicated_at,
    )


@router.post(
    "/platform/shared-sender/numbers",
    response_model=ApiResponse[SharedSenderNumberResponse],
    status_code=status.HTTP_201_CREATED,
)
async def register_shared_sender_number(
    data: SharedSenderNumberRegisterRequest,
    ctx: Annotated[PlatformContext, Depends(get_platform_context)],
    _: Annotated[
        None, Depends(require_platform_permission("platform.whatsapp_shared_sender.write"))
    ],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> ApiResponse[SharedSenderNumberResponse]:
    """Registers a platform number's already-known connection details.
    Never calls Kapso's own provisioning API — per the standing
    instruction, this does not purchase capacity or provision a new live
    number; it records a number that already exists on Kapso's side."""
    try:
        row = await shared_sender.KapsoPlatformNumberAdmin.register_number(
            db,
            phone_number_id=data.phone_number_id,
            business_account_id=data.business_account_id,
            display_phone_number=data.display_phone_number,
            webhook_secret=data.webhook_secret,
            kapso_customer_id=data.kapso_customer_id,
            purpose=data.purpose,
            webhook_kind=data.webhook_kind,
            actor_user_id=ctx.user_id,
        )
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc))
    return ApiResponse(data=_shared_number_response(row))


@router.get(
    "/platform/shared-sender/numbers/{purpose}",
    response_model=ApiResponse[SharedSenderNumberResponse],
)
async def get_shared_sender_number(
    purpose: str,
    _ctx: Annotated[PlatformContext, Depends(get_platform_context)],
    __: Annotated[
        None, Depends(require_platform_permission("platform.whatsapp_shared_sender.read"))
    ],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> ApiResponse[SharedSenderNumberResponse]:
    row = await shared_sender.KapsoPlatformNumberAdmin.get_number(db, purpose)
    if row is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="not registered")
    return ApiResponse(data=_shared_number_response(row))


@router.put(
    "/platform/shared-sender/numbers/{number_id}/enabled",
    response_model=ApiResponse[SharedSenderNumberResponse],
)
async def set_shared_sender_number_enabled(
    number_id: UUID,
    data: SharedSenderNumberEnabledUpdate,
    ctx: Annotated[PlatformContext, Depends(get_platform_context)],
    _: Annotated[
        None, Depends(require_platform_permission("platform.whatsapp_shared_sender.write"))
    ],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> ApiResponse[SharedSenderNumberResponse]:
    """The activation flag AND the emergency disable switch — the same
    endpoint serves both: a platform owner flips `enabled=true` to go
    live, and any platform admin flips `enabled=false` to immediately
    stop all shared-sender sending, with an audited reason."""
    try:
        row = await shared_sender.KapsoPlatformNumberAdmin.set_enabled(
            db, number_id, enabled=data.enabled, actor_user_id=ctx.user_id, reason=data.reason
        )
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc))
    return ApiResponse(data=_shared_number_response(row))


@router.post(
    "/platform/shared-sender/numbers/{number_id}/templates/provision",
    response_model=ApiResponse[SharedSenderTemplateProvisionResponse],
)
async def provision_shared_sender_templates(
    number_id: UUID,
    ctx: Annotated[PlatformContext, Depends(get_platform_context)],
    _: Annotated[
        None, Depends(require_platform_permission("platform.whatsapp_shared_sender.write"))
    ],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> ApiResponse[SharedSenderTemplateProvisionResponse]:
    """Submits every applicable registry template, every supported
    language, against this platform number's own WABA. Gated by the
    EXISTING `WHATSAPP_KAPSO_AUTO_PROVISION_TEMPLATES` flag (the same
    authorization gate the dedicated-number auto-provisioning sweep
    already uses) rather than a second, duplicate flag — this is a real
    submission to Meta via Kapso, never attempted implicitly."""
    if not app_settings.WHATSAPP_KAPSO_AUTO_PROVISION_TEMPLATES:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="WHATSAPP_KAPSO_AUTO_PROVISION_TEMPLATES is not enabled on this deployment "
            "— template submission is not authorized",
        )
    try:
        results = await shared_sender.SharedSenderTemplateAdmin.provision_templates(db, number_id)
    except KapsoNotConfiguredError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc))
    db.add(
        PlatformAuditLog(
            id=uuid4(),
            actor_user_id=ctx.user_id,
            action="whatsapp_kapso.shared_sender.templates_provisioned",
            details={"platform_number_id": str(number_id), "results": results},
        )
    )
    await db.commit()
    return ApiResponse(data=SharedSenderTemplateProvisionResponse(results=results))


@router.post(
    "/platform/shared-sender/numbers/{number_id}/templates/sync",
    response_model=ApiResponse[list[SharedSenderTemplateResponse]],
)
async def sync_shared_sender_templates(
    number_id: UUID,
    _ctx: Annotated[PlatformContext, Depends(get_platform_context)],
    __: Annotated[
        None, Depends(require_platform_permission("platform.whatsapp_shared_sender.write"))
    ],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> ApiResponse[list[SharedSenderTemplateResponse]]:
    """Re-syncs already-provisioned templates' approval status from Meta
    — the activation step `KapsoAdapter._send_shared` depends on."""
    try:
        rows = await shared_sender.SharedSenderTemplateAdmin.sync_templates(db, number_id)
    except KapsoNotConfiguredError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc))
    return ApiResponse(
        data=[
            SharedSenderTemplateResponse(
                name=t.name,
                language=t.language,
                status=t.status,
                category=t.category,
                registry_notification_type=t.registry_notification_type,
            )
            for t in rows
        ]
    )


@router.post(
    "/platform/shared-sender/clinics/{clinic_id}/authorize",
    response_model=ApiResponse[SharedSenderParticipationResponse],
)
async def authorize_shared_sender_clinic(
    clinic_id: UUID,
    data: SharedSenderParticipationAuthorizeRequest,
    ctx: Annotated[PlatformContext, Depends(get_platform_context)],
    _: Annotated[
        None, Depends(require_platform_permission("platform.whatsapp_shared_sender.write"))
    ],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> ApiResponse[SharedSenderParticipationResponse]:
    """Records the clinic's CONTRACTUAL authorization to participate —
    the legal gate the approved architecture requires. This alone does
    not start routing any messages: `is_active` (set via the endpoint
    below) and the per-patient `whatsapp_shared_sender_opt_in` consent
    flag both still gate an actual send."""
    row = await shared_sender.SharedSenderParticipationAdmin.authorize(
        db,
        clinic_id,
        data.platform_number_id,
        actor_user_id=ctx.user_id,
        disclosure_name=data.disclosure_name,
    )
    return ApiResponse(data=_participation_response(row))


@router.put(
    "/platform/shared-sender/clinics/{clinic_id}/active",
    response_model=ApiResponse[SharedSenderParticipationResponse],
)
async def set_shared_sender_clinic_active(
    clinic_id: UUID,
    data: SharedSenderParticipationActiveUpdate,
    _ctx: Annotated[PlatformContext, Depends(get_platform_context)],
    __: Annotated[
        None, Depends(require_platform_permission("platform.whatsapp_shared_sender.write"))
    ],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> ApiResponse[SharedSenderParticipationResponse]:
    try:
        row = await shared_sender.SharedSenderParticipationAdmin.set_active(
            db, clinic_id, is_active=data.is_active
        )
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc))
    return ApiResponse(data=_participation_response(row))


@router.get(
    "/shared-sender/participation",
    response_model=ApiResponse[SharedSenderParticipationResponse | None],
)
async def get_my_shared_sender_participation(
    ctx: Annotated[ClinicContext, Depends(get_clinic_context)],
    _: Annotated[None, Depends(require_permission("whatsapp_kapso.settings.read"))],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> ApiResponse[SharedSenderParticipationResponse | None]:
    row = await shared_sender.SharedSenderParticipationAdmin.get_participation(db, ctx.clinic_id)
    return ApiResponse(data=_participation_response(row) if row else None)


@router.post(
    "/shared-sender/migrate-to-dedicated",
    response_model=ApiResponse[SharedSenderParticipationResponse],
)
async def migrate_shared_sender_clinic_to_dedicated(
    ctx: Annotated[ClinicContext, Depends(get_clinic_context)],
    _: Annotated[None, Depends(require_permission("whatsapp_kapso.settings.write"))],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> ApiResponse[SharedSenderParticipationResponse]:
    """Safe migration off the shared sender — deactivates shared routing
    for this clinic (history preserved, not deleted). The clinic then
    connects its own dedicated number via the existing, unchanged
    `POST /onboard` flow — this endpoint does not call it automatically."""
    try:
        row = await shared_sender.SharedSenderParticipationAdmin.migrate_to_dedicated(
            db, ctx.clinic_id
        )
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc))
    return ApiResponse(data=_participation_response(row))


# --------------------------------------------------------------------------- #
# PUBLIC secure action link — no JWT (no staff/clinic auth at all). A
# patient-facing link whose own signed payload names the clinic/patient
# directly (budget.public_router's established pattern, same secret-key
# convention). Resolves identity only; this does not itself perform any
# business action — a future caller reads the resolved clinic/patient/
# action/resource_id and acts on it. See shared_sender.py's own docstring.
# --------------------------------------------------------------------------- #
@router.get("/shared/action/{token}", response_model=ApiResponse[dict])
async def resolve_shared_action_link(token: str) -> ApiResponse[dict]:
    payload = shared_sender.decode_action_link_token(token)
    if payload is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="invalid or expired link")
    return ApiResponse(data=payload)


# --------------------------------------------------------------------------- #
# PUBLIC webhook — no JWT. Verified by per-clinic HMAC signature.
# --------------------------------------------------------------------------- #
@router.post("/webhook")
async def webhook(
    request: Request,
    db: Annotated[AsyncSession, Depends(get_db)],
) -> dict:
    _enforce_webhook_rate_limit(
        _WEBHOOK_IP_FLOOR, f"whatsapp_kapso_webhook_ip:{get_remote_address(request)}"
    )

    raw = await request.body()
    if len(raw) > _MAX_WEBHOOK_BODY_BYTES:
        raise HTTPException(
            status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE, detail="payload too large"
        )
    try:
        payload = json.loads(raw)
    except json.JSONDecodeError:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="invalid json")

    phone_number_id = payload.get("phone_number_id")
    if not phone_number_id:
        return {"ok": True}  # nothing to route

    settings = await KapsoService.resolve_by_phone_number_id(db, phone_number_id)
    if settings is not None:
        signature = request.headers.get("X-Webhook-Signature", "")
        if not KapsoService.verify_signature(settings, raw, signature):
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED, detail="invalid signature"
            )

        # Durable staging is the entire request-path responsibility now — the
        # staged-event processor (service.py, scheduled every 10s) is the
        # sole authoritative business-processing path (cutover, approved).
        # Commits on its own: if this fails (e.g. the DB is genuinely
        # unreachable), the exception propagates, nothing is acknowledged,
        # and Kapso's own retry (+10s/+40s) is the correct recovery, not a
        # swallowed fake success. Ack latency is now independent of
        # business-processing latency/correctness by construction — there is
        # nothing else in this function that could slow or fail the ack.
        await KapsoService.stage_event(db, settings.clinic_id, raw, dict(request.headers))
        await db.commit()
        return {"ok": True}

    # Not a dedicated-number clinic — GitHub #389: check the shared
    # platform number before giving up. A dedicated-number row is always
    # checked FIRST and exclusively above; this branch only ever runs for
    # a phone_number_id with no matching WhatsappKapsoSettings row at all,
    # so the two tenant-resolution paths can never both match the same
    # number (enforced independently by each table's own unique index on
    # phone_number_id).
    platform_number = await shared_sender.resolve_platform_number_by_phone_number_id(
        db, phone_number_id
    )
    if platform_number is None:
        # Unknown number — accept-and-ignore so Kapso doesn't hammer retries.
        return {"ok": True}

    signature = request.headers.get("X-Webhook-Signature", "")
    if not shared_sender.verify_platform_number_signature(platform_number, raw, signature):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="invalid signature")

    await shared_sender.stage_inbound_event(db, platform_number.id, raw, dict(request.headers))
    await db.commit()
    return {"ok": True}


# --------------------------------------------------------------------------- #
# PUBLIC central-onboarding platform webhook — a DIFFERENT event set than
# /webhook above (account/phone-number lifecycle only, confirmed via Kapso's
# own docs — never message/conversation events). One shared project-level
# secret, not per-clinic, since clinic identity isn't known until the
# customer id inside the payload is resolved during processing.
# --------------------------------------------------------------------------- #
@router.post("/platform-webhook")
async def platform_webhook(
    request: Request,
    db: Annotated[AsyncSession, Depends(get_db)],
) -> dict:
    _enforce_webhook_rate_limit(
        _WEBHOOK_IP_FLOOR, f"whatsapp_kapso_platform_webhook_ip:{get_remote_address(request)}"
    )

    raw = await request.body()
    if len(raw) > _MAX_WEBHOOK_BODY_BYTES:
        raise HTTPException(
            status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE, detail="payload too large"
        )

    signature = request.headers.get("X-Webhook-Signature", "")
    if not KapsoService.verify_platform_signature(raw, signature):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="invalid signature")

    # Same ack contract as /webhook: staging is the entire request-path
    # responsibility, a scheduler job is the sole authoritative processor.
    await KapsoService.stage_platform_event(db, raw, dict(request.headers))
    await db.commit()
    return {"ok": True}


async def _process_event(db: AsyncSession, clinic_id, payload: dict) -> None:
    """The retired synchronous path. No longer called from `webhook()` —
    the staged-event processor is the sole authoritative path post-
    cutover. Kept only as the exact, tested rollback artifact: restoring
    a call to this from `webhook()` is the documented rollback procedure
    (module CHANGELOG), and `tests/modules/whatsapp_kapso/
    test_cutover_rollback.py` exercises it directly against that
    scenario.

    This function does NOT understand batch envelopes or BSUID-only
    identities — it never did (see CLAUDE.md gotchas) — so restoring it
    is a partial fallback, not a complete substitute for the processor:
    it only ever covers phone-identified inbound messages and delivery-
    status updates for single (non-batch) deliveries.
    """
    message = payload.get("message") or {}
    kapso = message.get("kapso") or {}
    wamid = message.get("id")
    direction = kapso.get("direction")

    if direction == "inbound":
        from_addr = message.get("from") or ""
        body = (message.get("text") or {}).get("body") or kapso.get("content") or ""
        # GitHub #119 (DF-116): a shared family/household number can
        # resolve to more than one patient — never guess, land it in the
        # unassigned inbox instead (patient_id=None, candidates recorded).
        candidates = await NotificationGateway.resolve_patient_by_phone(db, clinic_id, from_addr)
        resolved_patient_id = candidates[0].id if len(candidates) == 1 else None
        ambiguous_ids = [p.id for p in candidates] if len(candidates) > 1 else None
        # Same resolver the processor calls (KapsoService._resolve_
        # idempotency_key) — this path and the processor must never
        # disagree on a message's dedup key, or the two could duplicate
        # it between them if both ever ran at once again (rollback).
        idem_key = KapsoService._resolve_idempotency_key(clinic_id, payload, message)
        await NotificationGateway.record_inbound_reply(
            db,
            clinic_id,
            channel="whatsapp",
            from_address=from_addr,
            body=body,
            patient_id=resolved_patient_id,
            ambiguous_candidate_ids=ambiguous_ids,
            provider_message_id=wamid,
            dedup_key=idem_key,
            occurred_at=_parse_ts(message.get("timestamp")),
        )
        return

    # Outbound delivery/read/failed status.
    status_value = kapso.get("status")
    if status_value in ("delivered", "read", "failed") and wamid:
        await NotificationGateway.record_delivery_status(db, clinic_id, wamid, status_value)
