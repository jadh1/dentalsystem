"""Organization-scoped email settings endpoints (SUB-J task 5).

GET/PUT ``/organizations/email-settings`` — lands at
``/api/v1/notifications/organizations/email-settings`` once mounted
(the module loader always prefixes a module's whole router with
``/api/v1/<module name>``; a bare ``/api/v1/organizations/...`` path
is not reachable from inside a module, the same constraint SUB-A's own
``/public/resend-webhook`` route already worked within).

Touches only ``OrganizationEmailSettings`` — the request/response
schema has no quota field at all (Review Focus #1's structural
guarantee, proven again here since even a caller who tries to smuggle
an extra ``is_unlimited``/``monthly_allowance_override`` key gets it
silently dropped by the Update schema, never applied to any table).
"""

from __future__ import annotations

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth.dependencies import (
    OrganizationContext,
    get_organization_context,
    require_org_permission,
)
from app.core.email.encryption import encrypt_password
from app.core.email.service import is_allowed_sender_domain
from app.core.schemas import ApiResponse
from app.database import get_db

from .domain_reconciliation import (
    build_resend_domains_client,
    create_domain_with_recovery,
    delete_domain_with_recovery,
    get_platform_max_total_domains,
)
from .domain_refresh import apply_domain_status_evidence, is_pending_removal
from .models import OrganizationEmailDomain, OrganizationEmailQuota, OrganizationEmailSettings
from .schemas import (
    OrganizationDomainEntitlementResponse,
    OrganizationEmailDomainCreate,
    OrganizationEmailDomainResponse,
    OrganizationEmailSettingsResponse,
    OrganizationEmailSettingsUpdate,
)

router = APIRouter(prefix="/organizations", tags=["organizations"])


async def _get_or_create(db: AsyncSession, organization_id) -> OrganizationEmailSettings:
    row = await db.get(OrganizationEmailSettings, organization_id)
    if row is None:
        row = OrganizationEmailSettings(organization_id=organization_id)
        db.add(row)
        await db.flush()
    return row


def _to_response(row: OrganizationEmailSettings) -> OrganizationEmailSettingsResponse:
    return OrganizationEmailSettingsResponse(
        from_name=row.from_name,
        from_email=row.from_email,
        reply_to=row.reply_to,
        smtp_provider=row.smtp_provider,
        smtp_host=row.smtp_host,
        smtp_port=row.smtp_port,
        smtp_username=row.smtp_username,
        has_smtp_password=bool(row.smtp_password_encrypted),
        smtp_use_tls=row.smtp_use_tls,
        smtp_use_ssl=row.smtp_use_ssl,
        allow_clinic_smtp_override=row.allow_clinic_smtp_override,
    )


@router.get("/email-settings", response_model=ApiResponse[OrganizationEmailSettingsResponse])
async def get_email_settings(
    ctx: Annotated[OrganizationContext, Depends(get_organization_context)],
    _: Annotated[None, Depends(require_org_permission("org_email_settings.read"))],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> ApiResponse[OrganizationEmailSettingsResponse]:
    row = await _get_or_create(db, ctx.organization_id)
    await db.commit()
    return ApiResponse(data=_to_response(row))


@router.put("/email-settings", response_model=ApiResponse[OrganizationEmailSettingsResponse])
async def update_email_settings(
    data: OrganizationEmailSettingsUpdate,
    ctx: Annotated[OrganizationContext, Depends(get_organization_context)],
    _: Annotated[None, Depends(require_org_permission("org_email_settings.write"))],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> ApiResponse[OrganizationEmailSettingsResponse]:
    from fastapi import HTTPException, status

    row = await _get_or_create(db, ctx.organization_id)
    update_data = data.model_dump(exclude_unset=True)

    if "from_email" in update_data and update_data["from_email"]:
        if not await is_allowed_sender_domain(db, ctx.organization_id, update_data["from_email"]):
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=(
                    "from_email must use the platform's own sending domain "
                    "(no verified custom domain exists for this organization yet)."
                ),
            )

    if "smtp_password" in update_data:
        plaintext = update_data.pop("smtp_password")
        row.smtp_password_encrypted = encrypt_password(plaintext) if plaintext else None

    for key, value in update_data.items():
        setattr(row, key, value)

    await db.commit()
    await db.refresh(row)
    return ApiResponse(data=_to_response(row))


# --------------------------------------------------------------------------- #
# Domain management (SUB-K task 4). Every check here — entitlement, per-org
# cap, platform-wide cap, tenant ownership — happens locally before any
# Resend API call or is enforced by a plain organization_id filter, never
# discovered as a Resend-side rejection or a cross-tenant leak.
# --------------------------------------------------------------------------- #


def _domain_to_response(row: OrganizationEmailDomain) -> OrganizationEmailDomainResponse:
    return OrganizationEmailDomainResponse(
        id=row.id,
        resend_domain_id=row.resend_domain_id,
        hostname=row.hostname,
        region=row.region,
        status=row.status,
        dns_records=row.dns_records,
        last_checked_at=row.last_checked_at,
    )


async def _get_owned_domain_or_404(
    db: AsyncSession, organization_id: UUID, domain_id: UUID
) -> OrganizationEmailDomain:
    row = await db.get(OrganizationEmailDomain, domain_id)
    if row is None or row.organization_id != organization_id:
        # Never 403 — a mismatched lookup must look identical to a
        # nonexistent one, disclosing nothing about whether the id
        # belongs to someone else.
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Domain not found")
    return row


@router.post(
    "/email-domains",
    response_model=ApiResponse[OrganizationEmailDomainResponse],
    status_code=status.HTTP_201_CREATED,
)
async def create_email_domain(
    data: OrganizationEmailDomainCreate,
    ctx: Annotated[OrganizationContext, Depends(get_organization_context)],
    _: Annotated[None, Depends(require_org_permission("org_email_domains.write"))],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> ApiResponse[OrganizationEmailDomainResponse]:
    quota = await db.get(OrganizationEmailQuota, ctx.organization_id)
    if quota is None or not quota.custom_domains_enabled:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Your organization is not entitled to custom sending domains.",
        )

    own_count = await db.scalar(
        select(func.count())
        .select_from(OrganizationEmailDomain)
        .where(OrganizationEmailDomain.organization_id == ctx.organization_id)
    )
    if own_count >= quota.max_domains:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Your organization has reached its maximum number of domains.",
        )

    total_count = await db.scalar(select(func.count()).select_from(OrganizationEmailDomain))
    max_total = await get_platform_max_total_domains(db)
    if total_count >= max_total:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="The platform has reached its total domain capacity.",
        )

    try:
        row = await create_domain_with_recovery(
            db, ctx.organization_id, data.hostname, region=data.region
        )
    except IntegrityError:
        await db.rollback()
        # Generic on purpose: never names the other organization, never
        # distinguishes "taken by another org" from "taken by you
        # already" — a caller's own domain list already tells them that.
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT, detail="This domain is already registered."
        )

    return ApiResponse(data=_domain_to_response(row))


@router.get(
    "/email-domains/entitlement",
    response_model=ApiResponse[OrganizationDomainEntitlementResponse],
)
async def get_email_domain_entitlement(
    ctx: Annotated[OrganizationContext, Depends(get_organization_context)],
    _: Annotated[None, Depends(require_org_permission("org_email_domains.read"))],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> ApiResponse[OrganizationDomainEntitlementResponse]:
    """SUB-K task 8: a narrow, read-only entitlement subset of
    ``OrganizationEmailQuota`` — never the commercial allowance/usage
    fields, which stay platform-only even for reading. Registered
    before ``/email-domains/{domain_id}`` so "entitlement" is never
    swallowed by that route's own UUID path parameter."""
    quota = await db.get(OrganizationEmailQuota, ctx.organization_id)
    current_count = await db.scalar(
        select(func.count())
        .select_from(OrganizationEmailDomain)
        .where(OrganizationEmailDomain.organization_id == ctx.organization_id)
    )
    return ApiResponse(
        data=OrganizationDomainEntitlementResponse(
            custom_domains_enabled=bool(quota and quota.custom_domains_enabled),
            max_domains=quota.max_domains if quota else 0,
            current_domain_count=current_count or 0,
        )
    )


@router.get("/email-domains", response_model=ApiResponse[list[OrganizationEmailDomainResponse]])
async def list_email_domains(
    ctx: Annotated[OrganizationContext, Depends(get_organization_context)],
    _: Annotated[None, Depends(require_org_permission("org_email_domains.read"))],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> ApiResponse[list[OrganizationEmailDomainResponse]]:
    rows = (
        (
            await db.execute(
                select(OrganizationEmailDomain).where(
                    OrganizationEmailDomain.organization_id == ctx.organization_id
                )
            )
        )
        .scalars()
        .all()
    )
    return ApiResponse(data=[_domain_to_response(row) for row in rows])


@router.get(
    "/email-domains/{domain_id}", response_model=ApiResponse[OrganizationEmailDomainResponse]
)
async def get_email_domain(
    domain_id: UUID,
    ctx: Annotated[OrganizationContext, Depends(get_organization_context)],
    _: Annotated[None, Depends(require_org_permission("org_email_domains.read"))],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> ApiResponse[OrganizationEmailDomainResponse]:
    row = await _get_owned_domain_or_404(db, ctx.organization_id, domain_id)
    return ApiResponse(data=_domain_to_response(row))


@router.post(
    "/email-domains/{domain_id}/verify",
    response_model=ApiResponse[OrganizationEmailDomainResponse],
)
async def verify_email_domain(
    domain_id: UUID,
    ctx: Annotated[OrganizationContext, Depends(get_organization_context)],
    _: Annotated[None, Depends(require_org_permission("org_email_domains.write"))],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> ApiResponse[OrganizationEmailDomainResponse]:
    from datetime import UTC, datetime

    row = await _get_owned_domain_or_404(db, ctx.organization_id, domain_id)
    # GitHub #97 (DF-96): a domain already mid-deletion must never be
    # re-verified — that would write back whatever Resend still reports
    # (stale, since the delete may not have landed there yet) over a
    # committed local removal intent.
    if row.resend_domain_id and not is_pending_removal(row):
        client = build_resend_domains_client()
        result = await client.verify(row.resend_domain_id)
        # GitHub #101 (DF-100): raw value, no fallback to row.status —
        # a status-free verify() response must not be treated as fresh
        # re-confirmation of whatever status already happened to be
        # stored.
        apply_domain_status_evidence(row, result.get("status"), datetime.now(UTC))
        await db.commit()
        await db.refresh(row)
    return ApiResponse(data=_domain_to_response(row))


@router.delete("/email-domains/{domain_id}", response_model=ApiResponse[None])
async def delete_email_domain(
    domain_id: UUID,
    ctx: Annotated[OrganizationContext, Depends(get_organization_context)],
    _: Annotated[None, Depends(require_org_permission("org_email_domains.write"))],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> ApiResponse[None]:
    row = await _get_owned_domain_or_404(db, ctx.organization_id, domain_id)

    org_settings = await db.get(OrganizationEmailSettings, ctx.organization_id)
    if org_settings is not None and org_settings.active_domain_id == domain_id:
        # Cleared on the session now, with no separate commit — it rides
        # along in delete_domain_with_recovery's own first commit
        # (status="deleting"), so clearing the pointer and starting the
        # deletion land in the same transaction, never one without the
        # other.
        org_settings.active_domain_id = None

    await delete_domain_with_recovery(db, row)
    return ApiResponse(data=None)
