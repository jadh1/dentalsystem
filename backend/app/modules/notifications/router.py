"""Notifications module API router."""

from datetime import UTC, datetime
from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth.dependencies import (
    ClinicContext,
    PlatformContext,
    get_clinic_context,
    get_current_user,
    get_platform_context,
    require_permission,
    require_platform_permission,
)
from app.core.auth.models import Organization
from app.core.auth.router import limiter
from app.core.schemas import ApiResponse, PaginatedApiResponse
from app.core.utils.dates import usage_period_start_utc
from app.database import get_db

from .domain_reconciliation import get_platform_max_total_domains, set_platform_max_total_domains
from .gateway import NotificationGateway
from .models import NotificationTemplate, NotificationTemplateVersion, OrganizationEmailQuota
from .schemas import (
    AssignUnassignedMessageRequest,
    ChannelAvailabilityResponse,
    ClinicNotificationSettingsResponse,
    ClinicNotificationSettingsUpdate,
    ConversationMessageResponse,
    ConversationPageResponse,
    ConversationReplyRequest,
    EmailLogResponse,
    EmailTemplateArchiveRequest,
    EmailTemplateCreate,
    EmailTemplateDuplicateRequest,
    EmailTemplatePreviewRequest,
    EmailTemplatePreviewResponse,
    EmailTemplateResponse,
    EmailTemplateTestSendRequest,
    EmailTemplateTestSendResponse,
    EmailTemplateUpdate,
    EmailTemplateVersionResponse,
    EmailUsageResponse,
    ManualSendRequest,
    ManualSendResponse,
    MyAlertResponse,
    MyAlertsPageResponse,
    NotificationPreferenceResponse,
    NotificationPreferenceUpdate,
    PlatformDomainCapResponse,
    PlatformDomainCapUpdate,
    PlatformEmailQuotaResponse,
    PlatformEmailQuotaUpdate,
    PushSubscribeTokenCreate,
    PushSubscribeTokenResponse,
    PushSubscriptionCreate,
    PushSubscriptionResponse,
    ResolveManualReviewRequest,
    SmtpSettingsResponse,
    SmtpSettingsUpdate,
    SmtpTestRequest,
    StaffPushSubscriptionCreate,
    TemplateSendToPatientRequest,
    TestEmailRequest,
    TestEmailResponse,
    UnassignedCandidateResponse,
    UnassignedMessageResponse,
)
from .service import NotificationService, budget_treatments_context

router = APIRouter()


@router.get(
    "/platform/email-quota/organizations/{organization_id}",
    response_model=ApiResponse[PlatformEmailQuotaResponse],
)
async def get_platform_email_quota(
    organization_id: UUID,
    _ctx: Annotated[PlatformContext, Depends(get_platform_context)],
    __: Annotated[None, Depends(require_platform_permission("platform.email_quota.read"))],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> ApiResponse[PlatformEmailQuotaResponse]:
    """SUB-J task 5: platform-scoped, mirroring
    ``whatsapp_kapso``'s own ``platform.whatsapp_quota.*``-gated
    endpoints exactly. Touches only ``OrganizationEmailQuota`` — never
    reachable via ``require_org_permission``."""
    org = await db.get(Organization, organization_id)
    if org is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Organization not found")

    quota = await db.get(OrganizationEmailQuota, organization_id)
    if quota is None:
        quota = OrganizationEmailQuota(
            organization_id=organization_id,
            period_start=usage_period_start_utc(),
        )
        db.add(quota)
        await db.flush()
        await db.commit()

    return ApiResponse(
        data=PlatformEmailQuotaResponse(
            organization_id=organization_id,
            organization_name=org.name,
            monthly_allowance_override=quota.monthly_allowance_override,
            is_unlimited=quota.is_unlimited,
            bonus_allowance_this_period=quota.bonus_allowance_this_period,
            custom_domains_enabled=quota.custom_domains_enabled,
            max_domains=quota.max_domains,
            period_start=quota.period_start,
            emails_sent_this_period=quota.emails_sent_this_period,
        )
    )


@router.put(
    "/platform/email-quota/organizations/{organization_id}",
    response_model=ApiResponse[PlatformEmailQuotaResponse],
)
async def update_platform_email_quota(
    organization_id: UUID,
    data: PlatformEmailQuotaUpdate,
    _ctx: Annotated[PlatformContext, Depends(get_platform_context)],
    _: Annotated[None, Depends(require_platform_permission("platform.email_quota.write"))],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> ApiResponse[PlatformEmailQuotaResponse]:
    org = await db.get(Organization, organization_id)
    if org is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Organization not found")

    quota = await db.get(OrganizationEmailQuota, organization_id)
    if quota is None:
        quota = OrganizationEmailQuota(
            organization_id=organization_id,
            period_start=usage_period_start_utc(),
        )
        db.add(quota)
        await db.flush()

    for key, value in data.model_dump(exclude_unset=True).items():
        setattr(quota, key, value)

    await db.commit()
    await db.refresh(quota)

    return ApiResponse(
        data=PlatformEmailQuotaResponse(
            organization_id=organization_id,
            organization_name=org.name,
            monthly_allowance_override=quota.monthly_allowance_override,
            is_unlimited=quota.is_unlimited,
            bonus_allowance_this_period=quota.bonus_allowance_this_period,
            custom_domains_enabled=quota.custom_domains_enabled,
            max_domains=quota.max_domains,
            period_start=quota.period_start,
            emails_sent_this_period=quota.emails_sent_this_period,
        )
    )


@router.get(
    "/platform/email-domain-cap",
    response_model=ApiResponse[PlatformDomainCapResponse],
)
async def get_platform_domain_cap(
    _ctx: Annotated[PlatformContext, Depends(get_platform_context)],
    __: Annotated[None, Depends(require_platform_permission("platform.email_domain_cap.read"))],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> ApiResponse[PlatformDomainCapResponse]:
    """SUB-K task 6: the platform's own real Resend plan domain limit —
    reuses ``PlatformSetting`` directly, read fresh on every check, no
    new table."""
    limit = await get_platform_max_total_domains(db)
    return ApiResponse(data=PlatformDomainCapResponse(limit=limit))


@router.put(
    "/platform/email-domain-cap",
    response_model=ApiResponse[PlatformDomainCapResponse],
)
async def set_platform_domain_cap(
    data: PlatformDomainCapUpdate,
    ctx: Annotated[PlatformContext, Depends(get_platform_context)],
    _: Annotated[None, Depends(require_platform_permission("platform.email_domain_cap.write"))],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> ApiResponse[PlatformDomainCapResponse]:
    """Runtime-editable, no restart — Task 4's own entitlement check
    reads this fresh on every domain-creation attempt."""
    limit = await set_platform_max_total_domains(db, data.limit, actor_user_id=ctx.user_id)
    return ApiResponse(data=PlatformDomainCapResponse(limit=limit))


# ============================================================================
# Email Template Endpoints
# ============================================================================


@router.get("/templates", response_model=PaginatedApiResponse[EmailTemplateResponse])
async def list_templates(
    ctx: Annotated[ClinicContext, Depends(get_clinic_context)],
    _: Annotated[None, Depends(require_permission("notifications.templates.read"))],
    db: Annotated[AsyncSession, Depends(get_db)],
    page: int = Query(default=1, ge=1, le=1_000_000),
    page_size: int = Query(default=20, ge=1, le=100),
    locale: str | None = Query(default=None, max_length=5),
    include_system: bool = Query(default=True),
) -> PaginatedApiResponse[EmailTemplateResponse]:
    """List email templates for the clinic.

    Includes clinic-specific templates and optionally system templates.
    """
    templates, total = await NotificationService.list_templates(
        db,
        ctx.clinic_id,
        page=page,
        page_size=page_size,
        locale=locale,
        include_system=include_system,
    )
    return PaginatedApiResponse(
        data=[EmailTemplateResponse(**t) for t in templates],
        total=total,
        page=page,
        page_size=page_size,
    )


@router.get("/templates/{template_id}", response_model=ApiResponse[EmailTemplateResponse])
async def get_template(
    template_id: UUID,
    ctx: Annotated[ClinicContext, Depends(get_clinic_context)],
    _: Annotated[None, Depends(require_permission("notifications.templates.read"))],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> ApiResponse[EmailTemplateResponse]:
    """Get an email template by ID."""
    template = await NotificationService.get_template_by_id(db, ctx.clinic_id, template_id)
    if not template:
        raise HTTPException(status_code=404, detail="Template not found")
    return ApiResponse(data=EmailTemplateResponse.model_validate(template))


@router.post(
    "/templates",
    response_model=ApiResponse[EmailTemplateResponse],
    status_code=status.HTTP_201_CREATED,
)
async def create_template(
    data: EmailTemplateCreate,
    ctx: Annotated[ClinicContext, Depends(get_clinic_context)],
    _: Annotated[None, Depends(require_permission("notifications.templates.write"))],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> ApiResponse[EmailTemplateResponse]:
    """Create a custom email template for the clinic.

    Custom templates override system templates with the same key and locale.
    """
    # Check if template already exists for this clinic. This is an
    # optimistic pre-check, not the authoritative guard: get_template()
    # only matches is_active=True rows, but the DB's unique constraint
    # (clinic_id, template_key, locale, channel) covers inactive rows too
    # - so an inactive template with the same key never trips this check,
    # and the IntegrityError below is what actually catches it (GitHub
    # #383/#384). It also closes the ordinary TOCTOU gap between this
    # check and the insert for two concurrent creates.
    existing = await NotificationService.get_template(
        db, ctx.clinic_id, data.template_key, data.locale
    )
    if existing and existing.clinic_id == ctx.clinic_id:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Template '{data.template_key}' for locale '{data.locale}' already exists",
        )

    try:
        template = await NotificationService.create_template(
            db, ctx.clinic_id, data.model_dump(), created_by_user_id=ctx.user_id
        )
    except ValueError as e:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e))
    except IntegrityError:
        await db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Template '{data.template_key}' for locale '{data.locale}' already exists",
        )
    return ApiResponse(data=EmailTemplateResponse.model_validate(template))


@router.put("/templates/{template_id}", response_model=ApiResponse[EmailTemplateResponse])
async def update_template(
    template_id: UUID,
    data: EmailTemplateUpdate,
    ctx: Annotated[ClinicContext, Depends(get_clinic_context)],
    _: Annotated[None, Depends(require_permission("notifications.templates.write"))],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> ApiResponse[EmailTemplateResponse]:
    """Update an email template."""
    template = await NotificationService.get_template_by_id(db, ctx.clinic_id, template_id)
    if not template:
        raise HTTPException(status_code=404, detail="Template not found")

    if template.is_system:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Cannot modify system templates",
        )

    if template.clinic_id != ctx.clinic_id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Cannot modify templates from other clinics",
        )

    try:
        updated = await NotificationService.update_template(
            db, template, data.model_dump(exclude_unset=True), created_by_user_id=ctx.user_id
        )
        return ApiResponse(data=EmailTemplateResponse.model_validate(updated))
    except ValueError as e:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e))


@router.delete("/templates/{template_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_template(
    template_id: UUID,
    ctx: Annotated[ClinicContext, Depends(get_clinic_context)],
    _: Annotated[None, Depends(require_permission("notifications.templates.write"))],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> None:
    """Delete a custom email template.

    Deleting a custom template will cause the system template to be used instead.
    """
    template = await NotificationService.get_template_by_id(db, ctx.clinic_id, template_id)
    if not template:
        raise HTTPException(status_code=404, detail="Template not found")

    if template.is_system:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Cannot delete system templates",
        )

    if template.clinic_id != ctx.clinic_id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Cannot delete templates from other clinics",
        )

    try:
        await NotificationService.delete_template(db, template)
    except ValueError as e:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e))


async def _owned_template(
    db: AsyncSession, clinic_id: UUID, template_id: UUID
) -> NotificationTemplate:
    """Shared by every GitHub #155 lifecycle endpoint below — same shape
    ``update_template``/``delete_template`` above already use. 404 for an
    unknown id; also 404, not 403, for another clinic's row —
    ``get_template_by_id``'s own query (``clinic_id == clinic_id`` OR
    ``clinic_id IS NULL``) structurally excludes another tenant's
    non-null row, so it never resolves at all (confirmed by test, not
    assumed) — never leaking that the template exists under another
    tenant. 403 is reserved for a system template, the one case that
    genuinely does resolve but is never modifiable."""
    template = await NotificationService.get_template_by_id(db, clinic_id, template_id)
    if not template:
        raise HTTPException(status_code=404, detail="Template not found")
    if template.is_system:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN, detail="Cannot modify system templates"
        )
    return template


@router.post(
    "/templates/{template_id}/duplicate",
    response_model=ApiResponse[EmailTemplateResponse],
    status_code=status.HTTP_201_CREATED,
)
async def duplicate_template(
    template_id: UUID,
    data: EmailTemplateDuplicateRequest,
    ctx: Annotated[ClinicContext, Depends(get_clinic_context)],
    _: Annotated[None, Depends(require_permission("notifications.templates.write"))],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> ApiResponse[EmailTemplateResponse]:
    """Copy a template's content into a new draft (GitHub #155)."""
    source = await NotificationService.get_template_by_id(db, ctx.clinic_id, template_id)
    if not source:
        raise HTTPException(status_code=404, detail="Template not found")
    try:
        duplicate = await NotificationService.duplicate_template(
            db,
            ctx.clinic_id,
            source,
            new_template_key=data.new_template_key,
            new_locale=data.new_locale,
            created_by_user_id=ctx.user_id,
        )
    except ValueError as e:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e))
    except IntegrityError:
        await db.rollback()
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Duplicate already exists")
    return ApiResponse(data=EmailTemplateResponse.model_validate(duplicate))


@router.post("/templates/{template_id}/publish", response_model=ApiResponse[EmailTemplateResponse])
async def publish_template(
    template_id: UUID,
    ctx: Annotated[ClinicContext, Depends(get_clinic_context)],
    _: Annotated[None, Depends(require_permission("notifications.templates.write"))],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> ApiResponse[EmailTemplateResponse]:
    """Move a draft to published — the one place activation is actually
    enforced for content authored as a draft (GitHub #155)."""
    template = await _owned_template(db, ctx.clinic_id, template_id)
    try:
        published = await NotificationService.publish_template(db, ctx.clinic_id, template)
    except ValueError as e:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e))
    return ApiResponse(data=EmailTemplateResponse.model_validate(published))


@router.post("/templates/{template_id}/archive", response_model=ApiResponse[EmailTemplateResponse])
async def archive_template(
    template_id: UUID,
    data: EmailTemplateArchiveRequest,
    ctx: Annotated[ClinicContext, Depends(get_clinic_context)],
    _: Annotated[None, Depends(require_permission("notifications.templates.write"))],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> ApiResponse[EmailTemplateResponse]:
    """Retire a template without deleting its version history (GitHub
    #155). Warns (422) if this is the last published row for a custom
    key with no file-based fallback, unless ``force`` is set."""
    template = await _owned_template(db, ctx.clinic_id, template_id)
    try:
        archived = await NotificationService.archive_template(
            db, ctx.clinic_id, template, force=data.force
        )
    except ValueError as e:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(e))
    return ApiResponse(data=EmailTemplateResponse.model_validate(archived))


@router.get(
    "/templates/{template_id}/versions",
    response_model=ApiResponse[list[EmailTemplateVersionResponse]],
)
async def list_template_versions(
    template_id: UUID,
    ctx: Annotated[ClinicContext, Depends(get_clinic_context)],
    _: Annotated[None, Depends(require_permission("notifications.templates.read"))],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> ApiResponse[list[EmailTemplateVersionResponse]]:
    """Recoverable version history (GitHub #155)."""
    template = await NotificationService.get_template_by_id(db, ctx.clinic_id, template_id)
    if not template:
        raise HTTPException(status_code=404, detail="Template not found")
    try:
        versions = await NotificationService.list_versions(db, ctx.clinic_id, template)
    except LookupError as e:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(e))
    return ApiResponse(data=[EmailTemplateVersionResponse.model_validate(v) for v in versions])


@router.post(
    "/templates/{template_id}/versions/{version_id}/restore",
    response_model=ApiResponse[EmailTemplateResponse],
)
async def restore_template_version(
    template_id: UUID,
    version_id: UUID,
    ctx: Annotated[ClinicContext, Depends(get_clinic_context)],
    _: Annotated[None, Depends(require_permission("notifications.templates.write"))],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> ApiResponse[EmailTemplateResponse]:
    """Restore a past version's content onto the live row (GitHub #155)."""
    template = await _owned_template(db, ctx.clinic_id, template_id)
    version = await db.get(NotificationTemplateVersion, version_id)
    if version is None:
        raise HTTPException(status_code=404, detail="Version not found")
    try:
        restored = await NotificationService.restore_version(
            db, ctx.clinic_id, template, version, created_by_user_id=ctx.user_id
        )
    except LookupError as e:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(e))
    return ApiResponse(data=EmailTemplateResponse.model_validate(restored))


@router.post(
    "/templates/{template_id}/send-to-patient",
    response_model=ApiResponse[ManualSendResponse],
)
async def send_template_to_patient(
    template_id: UUID,
    data: TemplateSendToPatientRequest,
    ctx: Annotated[ClinicContext, Depends(get_clinic_context)],
    _: Annotated[None, Depends(require_permission("notifications.send"))],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> ApiResponse[ManualSendResponse]:
    """Explicit manual-use send path for a template by id (GitHub #155) —
    the only way to reach a *custom* template at all, since
    ``POST /notifications/send``'s ``notification_type`` is a closed
    enum a custom key can never belong to. Never auto-triggered by
    anything.

    Clinic-scoped, must be published (a draft is not sendable — same
    "no automatic send on save" guarantee as the preview/test-send
    endpoints, just enforced here by requiring an explicit publish
    first), and the patient must belong to this clinic.
    """
    from app.modules.patients.models import Patient

    template = await NotificationService.get_template_by_id(db, ctx.clinic_id, template_id)
    if not template:
        raise HTTPException(status_code=404, detail="Template not found")
    if template.clinic_id is not None and template.clinic_id != ctx.clinic_id:
        raise HTTPException(status_code=404, detail="Template not found")
    if template.status != "published":
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Template must be published before it can be sent",
        )

    result = await db.execute(
        select(Patient).where(Patient.id == data.patient_id, Patient.clinic_id == ctx.clinic_id)
    )
    patient = result.scalar_one_or_none()
    if not patient:
        raise HTTPException(status_code=404, detail="Patient not found")
    if not patient.email:
        raise HTTPException(status_code=400, detail="Patient has no email address")

    context = dict(data.context) if data.context else {}
    context.setdefault("patient_name", f"{patient.first_name} {patient.last_name}")

    msg = await NotificationGateway.enqueue(
        db=db,
        clinic_id=ctx.clinic_id,
        notification_type=template.template_key,
        context=context,
        patient_id=patient.id,
        to_address=patient.email,
        channels=["email"],
        triggered_by_user_id=ctx.user_id,
        force_send=True,
    )
    if msg is not None and msg.status == "queued":
        return ApiResponse(
            data=ManualSendResponse(
                success=True, message="Notificación encolada para envío", log_id=msg.id
            )
        )
    reason = msg.error_message if msg else "no se pudo encolar"
    return ApiResponse(
        data=ManualSendResponse(
            success=False, message=f"No se pudo enviar: {reason}", log_id=msg.id if msg else None
        )
    )


@router.post(
    "/templates/preview",
    response_model=ApiResponse[EmailTemplatePreviewResponse],
)
async def preview_template(
    data: EmailTemplatePreviewRequest,
    ctx: Annotated[ClinicContext, Depends(get_clinic_context)],
    _: Annotated[None, Depends(require_permission("notifications.templates.read"))],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> ApiResponse[EmailTemplatePreviewResponse]:
    """Render a template's real content without sending it.

    Communications Repair Program Stage 2. Resolves exactly like a real
    send (active clinic override, else the file-backed default) through
    ``EmailService.render_templated`` -- the one rendering seam
    ``send_templated``/test-send also use. ``unsaved_subject``/
    ``unsaved_html``/``unsaved_text`` preview an in-progress edit
    directly, field by field (any field left unset still resolves to
    the template's current real content) -- nothing is written,
    activated, or enqueued.
    """
    from app.core.email import email_service

    from .email_sample_data import get_sample_context
    from .email_template_catalog import EMAIL_TEMPLATE_KEYS

    db_template = await NotificationService.get_template(
        db, ctx.clinic_id, data.template_key, data.locale, channel="email"
    )
    resolved_subject = (db_template.subject if db_template else None) or (
        email_service.render_default_subject(data.template_key, data.locale)
    )
    template_html = (
        data.unsaved_html
        if data.unsaved_html is not None
        else (db_template.body_html if db_template else None)
    )
    template_text = (
        data.unsaved_text
        if data.unsaved_text is not None
        else (db_template.body_text if db_template else None)
    )
    subject = data.unsaved_subject if data.unsaved_subject is not None else resolved_subject
    if subject is None:
        subject = data.template_key

    context = (
        dict(data.context)
        if data.context is not None
        else (
            get_sample_context(data.template_key, data.locale)
            if data.template_key in EMAIL_TEMPLATE_KEYS
            else {}
        )
    )

    rendered = await email_service.render_templated(
        template_key=data.template_key,
        context=context,
        subject=subject,
        locale=data.locale,
        template_html=template_html,
        template_text=template_text,
        db=db,
        clinic_id=ctx.clinic_id,
    )
    if rendered is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Template not found")

    required = email_service.required_variables(data.template_key, data.locale) or set()
    missing = sorted(required - set(context.keys()))

    return ApiResponse(
        data=EmailTemplatePreviewResponse(
            template_key=data.template_key,
            locale=data.locale,
            subject=rendered.subject,
            html=rendered.body_html,
            text=rendered.body_text,
            missing_variables=missing,
        )
    )


@router.post(
    "/templates/test-send",
    response_model=ApiResponse[EmailTemplateTestSendResponse],
)
@limiter.limit("10/hour")
async def test_send_template(
    request: Request,
    data: EmailTemplateTestSendRequest,
    ctx: Annotated[ClinicContext, Depends(get_clinic_context)],
    current_user: Annotated[Any, Depends(get_current_user)],
    _: Annotated[None, Depends(require_permission("notifications.templates.write"))],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> ApiResponse[EmailTemplateTestSendResponse]:
    """Queue a real test copy of a template's rendered content.

    Communications Repair Program Stage 2. Goes through the real
    ``NotificationGateway.enqueue_test_send`` -> ``dispatch_outbox`` ->
    ``EmailService.send_templated`` path -- the same resolver/renderer
    preview uses and the same path every operational email takes -- so
    this module's own standing rule ("no outbound network calls during
    a request") still holds: the response reports that the send was
    *queued*, not that the provider has accepted or delivered it yet.
    Real provider acceptance/delivery status appears in the normal
    delivery log once the scheduler's next sweep dispatches it (within
    ~45s), exactly like any other outbox row. Rate-limited separately
    from clinic/org email quota (which this flag-marked row bypasses
    entirely) -- test-sends still consume real provider resources.
    """
    from .email_sample_data import get_sample_context
    from .email_template_catalog import EMAIL_TEMPLATE_KEYS

    context = (
        dict(data.context)
        if data.context is not None
        else (
            get_sample_context(data.template_key, data.locale)
            if data.template_key in EMAIL_TEMPLATE_KEYS
            else {}
        )
    )

    msg = await NotificationGateway.enqueue_test_send(
        db,
        ctx.clinic_id,
        data.template_key,
        data.locale,
        str(data.to_email),
        context,
        triggered_by_user_id=current_user.id,
    )
    await db.commit()

    return ApiResponse(
        data=EmailTemplateTestSendResponse(
            success=True,
            message="Test email queued for delivery",
            provider="queued",
            message_id=msg.id,
        )
    )


# ============================================================================
# Patient Notification Preferences Endpoints
# ============================================================================


async def _ensure_clinic_patient(db: AsyncSession, clinic_id: UUID, patient_id: UUID) -> None:
    """404 unless the patient is this clinic's.

    The preference endpoints create the row on first read and a reply writes a
    message row, so an unknown id hit the patients FK (500) and another
    clinic's patient got a row here.
    """
    from sqlalchemy import select

    from app.modules.patients.models import Patient

    found = await db.scalar(
        select(Patient.id).where(Patient.id == patient_id, Patient.clinic_id == clinic_id)
    )
    if found is None:
        raise HTTPException(status_code=404, detail="Patient not found")


@router.get(
    "/preferences/patient/{patient_id}",
    response_model=ApiResponse[NotificationPreferenceResponse],
)
async def get_patient_preferences(
    patient_id: UUID,
    ctx: Annotated[ClinicContext, Depends(get_clinic_context)],
    _: Annotated[None, Depends(require_permission("notifications.preferences.read"))],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> ApiResponse[NotificationPreferenceResponse]:
    """Get notification preferences for a patient.

    Creates default preferences if they don't exist.
    """
    await _ensure_clinic_patient(db, ctx.clinic_id, patient_id)
    prefs = await NotificationService.get_or_create_patient_preferences(
        db, ctx.clinic_id, patient_id
    )
    return ApiResponse(data=NotificationPreferenceResponse.model_validate(prefs))


@router.put(
    "/preferences/patient/{patient_id}",
    response_model=ApiResponse[NotificationPreferenceResponse],
)
async def update_patient_preferences(
    patient_id: UUID,
    data: NotificationPreferenceUpdate,
    ctx: Annotated[ClinicContext, Depends(get_clinic_context)],
    _: Annotated[None, Depends(require_permission("notifications.preferences.write"))],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> ApiResponse[NotificationPreferenceResponse]:
    """Update notification preferences for a patient."""
    await _ensure_clinic_patient(db, ctx.clinic_id, patient_id)
    prefs = await NotificationService.update_patient_preferences(
        db, ctx.clinic_id, patient_id, data.model_dump(exclude_unset=True)
    )
    return ApiResponse(data=NotificationPreferenceResponse.model_validate(prefs))


# ============================================================================
# Clinic Settings Endpoints
# ============================================================================


def _settings_response(
    settings, available_channels: list[str]
) -> ClinicNotificationSettingsResponse:
    """Serialize clinic settings + the computed available_channels list."""
    return ClinicNotificationSettingsResponse(
        id=settings.id,
        clinic_id=settings.clinic_id,
        preferred_channel=settings.preferred_channel,
        fallback_enabled=settings.fallback_enabled,
        sms_daily_limit=settings.sms_daily_limit,
        email_daily_limit=settings.email_daily_limit,
        manual_channels=list(settings.manual_channels or []),
        settings=settings.settings,
        quiet_hours=settings.quiet_hours,
        available_channels=available_channels,
        created_at=settings.created_at,
        updated_at=settings.updated_at,
    )


@router.get("/settings", response_model=ApiResponse[ClinicNotificationSettingsResponse])
async def get_clinic_settings(
    ctx: Annotated[ClinicContext, Depends(get_clinic_context)],
    _: Annotated[None, Depends(require_permission("notifications.settings.read"))],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> ApiResponse[ClinicNotificationSettingsResponse]:
    """Get notification settings for the clinic.

    Creates default settings if they don't exist. ``available_channels`` is
    computed from the channel registry + each adapter's per-clinic
    ``supports`` check (WhatsApp appears only when its vendor adapter is
    installed and connected for this clinic).
    """
    settings = await NotificationService.get_or_create_clinic_settings(db, ctx.clinic_id)
    available = await NotificationService.available_channels(db, ctx.clinic_id)
    return ApiResponse(data=_settings_response(settings, available))


@router.put("/settings", response_model=ApiResponse[ClinicNotificationSettingsResponse])
async def update_clinic_settings(
    data: ClinicNotificationSettingsUpdate,
    ctx: Annotated[ClinicContext, Depends(get_clinic_context)],
    _: Annotated[None, Depends(require_permission("notifications.settings.write"))],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> ApiResponse[ClinicNotificationSettingsResponse]:
    """Update notification settings for the clinic.

    Per-type ``settings`` control which notifications fire automatically vs
    manually; ``preferred_channel`` / ``fallback_enabled`` /
    ``manual_channels`` control which channel they use. Channel values must
    be available to this clinic (422 otherwise).
    """
    payload = data.model_dump(exclude_unset=True)
    current = await NotificationService.get_or_create_clinic_settings(db, ctx.clinic_id)
    available = await NotificationService.available_channels(db, ctx.clinic_id)

    if (
        payload.get("preferred_channel") is not None
        and payload["preferred_channel"] not in available
    ):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=(
                f"preferred_channel '{payload['preferred_channel']}' is not available "
                f"for this clinic (available: {available})"
            ),
        )

    manual = payload.get("manual_channels")
    if manual is not None:
        unavailable = [c for c in manual if c not in available]
        if unavailable:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=(
                    f"manual_channels {unavailable} are not available "
                    f"for this clinic (available: {available})"
                ),
            )

    # GitHub #54 (DF-53 · B33): a per-type channel_order is restricted to
    # email/whatsapp (never sms — a paid, rate-limited channel deliberately
    # excluded from this override) and, like manual_channels above, must
    # actually be available to this clinic.
    for notification_type, type_settings in (payload.get("settings") or {}).items():
        if not isinstance(type_settings, dict):
            continue
        channel_order = type_settings.get("channel_order")
        if channel_order is None:
            continue
        invalid = [c for c in channel_order if c not in ("email", "whatsapp")]
        if invalid:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=(
                    f"settings.{notification_type}.channel_order {invalid} must be "
                    f"'email' or 'whatsapp' only"
                ),
            )
        unavailable = [c for c in channel_order if c not in available]
        if unavailable:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=(
                    f"settings.{notification_type}.channel_order {unavailable} are not "
                    f"available for this clinic (available: {available})"
                ),
            )

    # Invariant: the preferred channel is always a manual channel too, so
    # staff can resend on the same wire. Insert it if the client omitted it.
    preferred = payload.get("preferred_channel") or current.preferred_channel
    effective_manual = list(manual if manual is not None else (current.manual_channels or []))
    if preferred not in effective_manual:
        payload["manual_channels"] = [preferred, *effective_manual]

    settings = await NotificationService.update_clinic_settings(db, ctx.clinic_id, payload)
    return ApiResponse(data=_settings_response(settings, available))


# ============================================================================
# Email Log Endpoints
# ============================================================================


@router.get("/logs", response_model=PaginatedApiResponse[EmailLogResponse])
async def list_email_logs(
    ctx: Annotated[ClinicContext, Depends(get_clinic_context)],
    _: Annotated[None, Depends(require_permission("notifications.logs.read"))],
    db: Annotated[AsyncSession, Depends(get_db)],
    page: int = Query(default=1, ge=1, le=1_000_000),
    page_size: int = Query(default=20, ge=1, le=100),
    patient_id: UUID | None = Query(default=None),
    status: str | None = Query(default=None, max_length=20),
    template_key: str | None = Query(default=None, max_length=100),
) -> PaginatedApiResponse[EmailLogResponse]:
    """List email logs for the clinic.

    Can be filtered by patient, status, or template.
    """
    logs, total = await NotificationService.list_logs(
        db,
        ctx.clinic_id,
        page=page,
        page_size=page_size,
        patient_id=patient_id,
        status=status,
        template_key=template_key,
    )
    return PaginatedApiResponse(
        data=[EmailLogResponse.model_validate(log) for log in logs],
        total=total,
        page=page,
        page_size=page_size,
    )


@router.get("/email-usage", response_model=ApiResponse[EmailUsageResponse])
async def get_email_usage(
    ctx: Annotated[ClinicContext, Depends(get_clinic_context)],
    _: Annotated[None, Depends(require_permission("notifications.settings.read"))],
    db: Annotated[AsyncSession, Depends(get_db)],
    days: int = Query(default=30, ge=1, le=365),
) -> ApiResponse[EmailUsageResponse]:
    """Local email usage for the clinic over the last ``days`` days
    (default 30), distinguished from provider-reported quota (SUB-A task
    8; persistence fixed GitHub #38, DF-37) — ``provider_reported`` is
    the email provider's own real, platform-wide snapshot, never this
    clinic's own number. See ``EmailUsageSummary``'s own docstring.
    """
    from datetime import UTC, datetime, timedelta

    from .usage import get_local_email_usage

    since = datetime.now(UTC) - timedelta(days=days)
    summary = await get_local_email_usage(db, ctx.clinic_id, since)
    return ApiResponse(
        data=EmailUsageResponse(
            local_counts=summary.local_counts, provider_reported=summary.provider_reported
        )
    )


@router.post("/logs/{message_id}/resolve", response_model=ApiResponse[EmailLogResponse])
async def resolve_manual_review(
    message_id: UUID,
    data: ResolveManualReviewRequest,
    ctx: Annotated[ClinicContext, Depends(get_clinic_context)],
    current_user: Annotated[Any, Depends(get_current_user)],
    _: Annotated[None, Depends(require_permission("notifications.logs.resolve"))],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> ApiResponse[EmailLogResponse]:
    """Resolve a `needs_manual_review` message (bug A2 closure).

    Clinic-scoped (404 for another clinic's message — never leaks
    existence across tenants), row-locked against a concurrent resolver,
    and never anything but the two explicit, named outcomes a human
    confirmed from real evidence: never an automatic resend, never a
    channel switch.
    """
    try:
        msg = await NotificationService.resolve_manual_review(
            db, ctx.clinic_id, message_id, data.action, current_user.id
        )
    except LookupError as e:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(e)) from e
    except ValueError as e:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(e)) from e
    return ApiResponse(data=EmailLogResponse.model_validate(msg))


# ============================================================================
# Unassigned Inbox (GitHub #119, DF-116)
# ============================================================================


@router.get("/unassigned", response_model=PaginatedApiResponse[UnassignedMessageResponse])
async def list_unassigned_messages(
    ctx: Annotated[ClinicContext, Depends(get_clinic_context)],
    _: Annotated[None, Depends(require_permission("notifications.unassigned.read"))],
    db: Annotated[AsyncSession, Depends(get_db)],
    page: int = Query(default=1, ge=1, le=1_000_000),
    page_size: int = Query(default=20, ge=1, le=100),
) -> PaginatedApiResponse[UnassignedMessageResponse]:
    """Clinic-scoped inbound replies never attributed to a patient —
    genuinely unknown senders, or ones ambiguous across more than one
    patient sharing the same address (GitHub #119, DF-116)."""
    from app.modules.patients.models import Patient

    messages, total = await NotificationService.list_unassigned_messages(
        db, ctx.clinic_id, page, page_size
    )

    all_candidate_ids = {
        UUID(pid) for msg in messages for pid in (msg.ambiguous_candidate_ids or [])
    }
    patients_by_id = {}
    if all_candidate_ids:
        rows = (
            (
                await db.execute(
                    select(Patient).where(
                        Patient.clinic_id == ctx.clinic_id, Patient.id.in_(all_candidate_ids)
                    )
                )
            )
            .scalars()
            .all()
        )
        patients_by_id = {p.id: p for p in rows}

    data = []
    for msg in messages:
        candidates = [
            UnassignedCandidateResponse.model_validate(patients_by_id[UUID(pid)])
            for pid in (msg.ambiguous_candidate_ids or [])
            if UUID(pid) in patients_by_id
        ]
        data.append(
            UnassignedMessageResponse(
                id=msg.id,
                clinic_id=msg.clinic_id,
                channel=msg.channel,
                to_address=msg.to_address,
                body_text=msg.body_text,
                is_opt_out_keyword=msg.is_opt_out_keyword,
                candidates=candidates,
                created_at=msg.created_at,
                sent_at=msg.sent_at,
            )
        )

    return PaginatedApiResponse(data=data, total=total, page=page, page_size=page_size)


@router.post("/unassigned/{message_id}/assign", response_model=ApiResponse[EmailLogResponse])
async def assign_unassigned_message(
    message_id: UUID,
    data: AssignUnassignedMessageRequest,
    ctx: Annotated[ClinicContext, Depends(get_clinic_context)],
    current_user: Annotated[Any, Depends(get_current_user)],
    _: Annotated[None, Depends(require_permission("notifications.unassigned.resolve"))],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> ApiResponse[EmailLogResponse]:
    """A human has identified who an unassigned inbound reply actually
    came from. Clinic-scoped for both the message and the target patient
    — never leaks existence across tenants, never assigns to a patient
    outside this clinic."""
    try:
        msg = await NotificationService.assign_unassigned_message(
            db, ctx.clinic_id, message_id, data.patient_id, current_user.id
        )
    except LookupError as e:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(e)) from e
    except ValueError as e:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(e)) from e
    return ApiResponse(data=EmailLogResponse.model_validate(msg))


@router.post("/unassigned/{message_id}/dismiss", response_model=ApiResponse[EmailLogResponse])
async def dismiss_unassigned_message(
    message_id: UUID,
    ctx: Annotated[ClinicContext, Depends(get_clinic_context)],
    current_user: Annotated[Any, Depends(get_current_user)],
    _: Annotated[None, Depends(require_permission("notifications.unassigned.resolve"))],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> ApiResponse[EmailLogResponse]:
    """Staff reviewed an unassigned message and determined it will never
    be assignable (wrong number, spam) — removes it from the inbox
    without guessing a patient."""
    try:
        msg = await NotificationService.dismiss_unassigned_message(
            db, ctx.clinic_id, message_id, current_user.id
        )
    except LookupError as e:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(e)) from e
    except ValueError as e:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(e)) from e
    return ApiResponse(data=EmailLogResponse.model_validate(msg))


# ============================================================================
# Manual Send Endpoints
# ============================================================================


@router.post("/send", response_model=ApiResponse[ManualSendResponse])
async def send_notification(
    data: ManualSendRequest,
    ctx: Annotated[ClinicContext, Depends(get_clinic_context)],
    _: Annotated[None, Depends(require_permission("notifications.send"))],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> ApiResponse[ManualSendResponse]:
    """Manually send a notification.

    Used for notifications that are not auto-sent, like welcome messages
    or budget messages when auto_send is disabled. Optional ``channels``
    picks the wire (e.g. ``["whatsapp"]``); the recipient is resolved per
    channel (phone for WhatsApp, email for email). Without ``channels`` the
    legacy email behaviour applies.
    """
    from sqlalchemy import select

    from app.modules.agenda.models import Appointment
    from app.modules.patients.models import Patient

    # Get patient if provided
    patient = None
    patient_email = None

    if data.patient_id:
        result = await db.execute(
            select(Patient).where(
                Patient.id == data.patient_id,
                Patient.clinic_id == ctx.clinic_id,
            )
        )
        patient = result.scalar_one_or_none()
        if not patient:
            raise HTTPException(status_code=404, detail="Patient not found")
        # No early "channels or bust" guard here — GitHub #54 made that
        # check (further down, against ``effective_channels``) general
        # enough to cover both the explicit-channels and the automatic
        # per-type/clinic-wide-routing cases correctly; a second, narrower
        # copy of the same validation right here would only reintroduce
        # the "no channels ⇒ email required, full stop" assumption #54
        # removed, even though the clinic's actual routing might resolve
        # to WhatsApp first.
        patient_email = patient.email

    # Build context based on notification type
    context = data.custom_context or {}

    if patient:
        context["patient_name"] = f"{patient.first_name} {patient.last_name}"

    # Get clinic info
    from app.core.auth.models import Clinic

    result = await db.execute(select(Clinic).where(Clinic.id == ctx.clinic_id))
    clinic = result.scalar_one_or_none()
    if clinic:
        context["clinic_name"] = clinic.name
        context["clinic_phone"] = clinic.phone
        context["clinic_address"] = clinic.address

    # Handle appointment-related notifications
    if data.notification_type in [
        "appointment_confirmation",
        "appointment_reminder",
        "appointment_cancelled",
        "appointment_reschedule",
    ]:
        if not data.appointment_id:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="appointment_id is required for appointment notifications",
            )

        result = await db.execute(
            select(Appointment).where(
                Appointment.id == data.appointment_id,
                Appointment.clinic_id == ctx.clinic_id,
            )
        )
        appointment = result.scalar_one_or_none()
        if not appointment:
            raise HTTPException(status_code=404, detail="Appointment not found")

        context["appointment_date"] = appointment.start_time.strftime("%d/%m/%Y")
        context["appointment_time"] = appointment.start_time.strftime("%H:%M")

        # Get professional
        if appointment.professional_id:
            from app.core.auth.models import User

            result = await db.execute(select(User).where(User.id == appointment.professional_id))
            professional = result.scalar_one_or_none()
            if professional:
                context["professional_name"] = f"{professional.first_name} {professional.last_name}"

        # Use patient from appointment if not provided
        if not patient:
            result = await db.execute(select(Patient).where(Patient.id == appointment.patient_id))
            patient = result.scalar_one_or_none()
            if patient:
                context["patient_name"] = f"{patient.first_name} {patient.last_name}"
                patient_email = patient.email

    # Handle budget notifications
    if data.notification_type in ["budget_sent", "budget_accepted"]:
        if not data.budget_id:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="budget_id is required for budget notifications",
            )

        from app.modules.budget.models import Budget

        result = await db.execute(
            select(Budget).where(
                Budget.id == data.budget_id,
                Budget.clinic_id == ctx.clinic_id,
            )
        )
        budget = result.scalar_one_or_none()
        if not budget:
            raise HTTPException(status_code=404, detail="Budget not found")

        context["budget_number"] = budget.budget_number
        context["budget_date"] = budget.valid_from.strftime("%d/%m/%Y")
        context["total"] = float(budget.total)
        context["subtotal"] = float(budget.subtotal)
        context["discount_amount"] = float(budget.total_discount) if budget.total_discount else None
        context["notes"] = budget.patient_notes

        if budget.valid_until:
            context["validity_days"] = (budget.valid_until - budget.valid_from).days

        if data.notification_type == "budget_accepted":
            context["accepted_date"] = budget.updated_at.strftime("%d/%m/%Y")

        # Get budget items for budget_sent
        if data.notification_type == "budget_sent":
            context["treatments"] = await budget_treatments_context(db, budget.id)

        # Use patient from budget if not provided
        if not patient:
            result = await db.execute(select(Patient).where(Patient.id == budget.patient_id))
            patient = result.scalar_one_or_none()
            if patient:
                context["patient_name"] = f"{patient.first_name} {patient.last_name}"
                patient_email = patient.email

    # GitHub #54: without an explicit `channels`, the gateway may still
    # auto-route this type to WhatsApp via a per-type `channel_order`
    # override (or the clinic-wide preferred channel) -- the upfront
    # recipient check below must reflect whichever channels will *actually*
    # be tried, not assume email is the only possibility just because the
    # caller didn't name one.
    effective_channels = data.channels or await NotificationGateway._clinic_channels(
        db, ctx.clinic_id, data.notification_type
    )
    # Recipient per effective channel: phone for WhatsApp/SMS, email for
    # email, the patient itself for push (the gateway checks the
    # subscriptions). A phone-only patient must not 400 on a WhatsApp/SMS
    # send (issue #392 review).
    has_recipient = any(
        (channel in ("whatsapp", "sms") and patient is not None and patient.phone)
        or (channel == "email" and patient_email)
        or (channel == "push" and patient is not None)
        for channel in effective_channels
    )
    if not has_recipient:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Patient has no contact address for the requested channels",
        )

    # Enqueue the notification (force_send=True to bypass auto_send check).
    # Delivery happens asynchronously via the outbox dispatch job.
    msg = await NotificationGateway.enqueue(
        db=db,
        clinic_id=ctx.clinic_id,
        notification_type=data.notification_type,
        context=context,
        patient_id=patient.id if patient else None,
        to_address=patient_email,
        channels=data.channels,
        triggered_by_user_id=ctx.user.id,
        force_send=True,
        scheduled_at=data.scheduled_at,
    )

    if msg is not None and msg.status == "queued":
        is_future = msg.next_attempt_at is not None and msg.next_attempt_at > datetime.now(UTC)
        return ApiResponse(
            data=ManualSendResponse(
                success=True,
                message="Notificación programada para envío"
                if is_future
                else "Notificación encolada para envío",
                log_id=msg.id,
                scheduled_at=msg.next_attempt_at if is_future else None,
            )
        )

    reason = msg.error_message if msg else "no se pudo encolar"
    return ApiResponse(
        data=ManualSendResponse(
            success=False,
            message=f"No se pudo enviar: {reason}",
            log_id=msg.id if msg else None,
        )
    )


@router.post("/logs/{message_id}/cancel-scheduled", response_model=ApiResponse[EmailLogResponse])
async def cancel_scheduled_message(
    message_id: UUID,
    ctx: Annotated[ClinicContext, Depends(get_clinic_context)],
    _: Annotated[None, Depends(require_permission("notifications.send"))],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> ApiResponse[EmailLogResponse]:
    """Cancel a not-yet-dispatched scheduled message (GitHub #52).

    Clinic-scoped (404 for another clinic's message — never leaks
    existence across tenants) and race-safe against a concurrent
    dispatch tick — see `NotificationGateway.cancel_scheduled`'s own
    docstring for why a plain row lock (not `skip_locked`) is correct
    here specifically.
    """
    try:
        msg = await NotificationGateway.cancel_scheduled(db, ctx.clinic_id, message_id)
    except LookupError as e:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(e)) from e
    except ValueError as e:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(e)) from e
    return ApiResponse(data=EmailLogResponse.model_validate(msg))


# ============================================================================
# Conversation Endpoints (patient message thread + reply)
# ============================================================================


@router.get(
    "/channels",
    response_model=ApiResponse[ChannelAvailabilityResponse],
)
async def list_available_channels(
    ctx: Annotated[ClinicContext, Depends(get_clinic_context)],
    _: Annotated[None, Depends(require_permission("notifications.logs.read"))],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> ApiResponse[ChannelAvailabilityResponse]:
    """Channels with a registered adapter that is configured for this clinic.

    Same permission as the conversation thread — the card that gates on
    this renders for every role that can read the thread.
    """
    from .channels import channel_registry

    available: list[str] = []
    for channel in channel_registry.available_channels():
        for adapter in channel_registry.adapters_for_channel(channel):
            if await adapter.supports(db, ctx.clinic_id):
                available.append(channel.value)
                break
    return ApiResponse(data=ChannelAvailabilityResponse(available=available))


@router.get(
    "/conversations/{patient_id}",
    response_model=ApiResponse[ConversationPageResponse],
)
async def get_conversation(
    patient_id: UUID,
    ctx: Annotated[ClinicContext, Depends(get_clinic_context)],
    _: Annotated[None, Depends(require_permission("notifications.logs.read"))],
    db: Annotated[AsyncSession, Depends(get_db)],
    channel: str | None = Query(default=None, max_length=20),
    limit: int = Query(default=200, ge=1, le=200),
    before_id: UUID | None = Query(default=None),
) -> ApiResponse[ConversationPageResponse]:
    """Return one page of a patient's message thread (inbound +
    outbound), oldest-first within the page.

    GitHub #128 (DF-124): no ``before_id`` returns the latest ``limit``
    messages, not the oldest — a long thread's most recent activity is
    reachable by default. Page further into history by passing the id
    of the oldest message already seen as ``before_id``.
    """
    messages, has_more = await NotificationService.list_conversation(
        db, ctx.clinic_id, patient_id, channel=channel, limit=limit, before_id=before_id
    )
    return ApiResponse(
        data=ConversationPageResponse(
            messages=[ConversationMessageResponse.model_validate(m) for m in messages],
            has_more=has_more,
        )
    )


@router.post(
    "/conversations/{patient_id}/reply",
    response_model=ApiResponse[ConversationMessageResponse],
    status_code=status.HTTP_201_CREATED,
)
async def reply_to_conversation(
    patient_id: UUID,
    data: ConversationReplyRequest,
    ctx: Annotated[ClinicContext, Depends(get_clinic_context)],
    _: Annotated[None, Depends(require_permission("notifications.send"))],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> ApiResponse[ConversationMessageResponse]:
    """Send a free-form reply to the patient (within the 24h session window)."""
    await _ensure_clinic_patient(db, ctx.clinic_id, patient_id)
    msg = await NotificationGateway.enqueue(
        db,
        ctx.clinic_id,
        "reply",
        context={},
        patient_id=patient_id,
        channels=[data.channel],
        message_kind="session",
        body_text=data.body,
        force_send=True,
        triggered_by_user_id=ctx.user.id,
    )
    if msg is None or msg.status == "skipped":
        reason = msg.error_message if msg else "no se pudo enviar"
        # Most common: the 24h free-form window is closed → needs a template.
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=(
                "No se puede responder en texto libre: la ventana de 24h está "
                f"cerrada o el canal no está disponible ({reason})."
            ),
        )
    return ApiResponse(data=ConversationMessageResponse.model_validate(msg))


# ============================================================================
# SMTP Settings Endpoints
# ============================================================================


@router.get("/smtp-settings", response_model=ApiResponse[SmtpSettingsResponse])
async def get_smtp_settings(
    ctx: Annotated[ClinicContext, Depends(get_clinic_context)],
    _: Annotated[None, Depends(require_permission("notifications.settings.read"))],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> ApiResponse[SmtpSettingsResponse]:
    """Get SMTP settings for the clinic.

    Returns the current SMTP configuration. Passwords are never returned,
    only a flag indicating if one is set.
    """
    settings = await NotificationService.get_or_create_smtp_settings(db, ctx.clinic_id)

    # SUB-J task 8: checked even when this clinic's own row is otherwise
    # valid — an organization's allow_clinic_smtp_override=False policy
    # silently stops using it, so the clinic admin must see why.
    from app.core.email.service import email_service

    override_disabled = False
    override_reason = None
    organization_id = await email_service._clinic_organization_id(db, ctx.clinic_id)
    if organization_id is not None:
        allowed = await email_service._clinic_smtp_override_allowed(db, organization_id)
        if not allowed:
            override_disabled = True
            override_reason = (
                "Tu organización ha desactivado el uso de la configuración SMTP propia de "
                "esta clínica. Los correos se envían a través de la configuración de la "
                "organización o del proveedor por defecto de la plataforma."
            )

    return ApiResponse(
        data=SmtpSettingsResponse(
            provider=settings.provider,
            host=settings.host,
            port=settings.port,
            username=settings.username,
            has_password=bool(settings.password_encrypted),
            use_tls=settings.use_tls,
            use_ssl=settings.use_ssl,
            from_email=settings.from_email,
            from_name=settings.from_name,
            is_active=settings.is_active,
            is_verified=settings.is_verified,
            last_verified_at=settings.last_verified_at,
            override_disabled_by_organization=override_disabled,
            override_disabled_reason=override_reason,
        )
    )


@router.put("/smtp-settings", response_model=ApiResponse[SmtpSettingsResponse])
async def update_smtp_settings(
    data: SmtpSettingsUpdate,
    ctx: Annotated[ClinicContext, Depends(get_clinic_context)],
    _: Annotated[None, Depends(require_permission("notifications.settings.write"))],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> ApiResponse[SmtpSettingsResponse]:
    """Update SMTP settings for the clinic.

    Passwords are encrypted before storage. If password is not provided
    in the update, the existing password is preserved.
    """
    settings = await NotificationService.update_smtp_settings(
        db, ctx.clinic_id, data.model_dump(exclude_unset=True)
    )

    return ApiResponse(
        data=SmtpSettingsResponse(
            provider=settings.provider,
            host=settings.host,
            port=settings.port,
            username=settings.username,
            has_password=bool(settings.password_encrypted),
            use_tls=settings.use_tls,
            use_ssl=settings.use_ssl,
            from_email=settings.from_email,
            from_name=settings.from_name,
            is_active=settings.is_active,
            is_verified=settings.is_verified,
            last_verified_at=settings.last_verified_at,
        )
    )


@router.post("/smtp-settings/test", response_model=ApiResponse[TestEmailResponse])
async def test_smtp_settings(
    data: SmtpTestRequest,
    ctx: Annotated[ClinicContext, Depends(get_clinic_context)],
    _: Annotated[None, Depends(require_permission("notifications.settings.write"))],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> ApiResponse[TestEmailResponse]:
    """Test SMTP connection with the provided settings.

    Sends a test email to verify the configuration before saving.
    On success, marks the SMTP settings as verified.
    """
    result = await NotificationService.test_smtp_settings(
        db=db,
        clinic_id=ctx.clinic_id,
        host=data.host,
        port=data.port,
        username=data.username,
        password=data.password,
        use_tls=data.use_tls,
        use_ssl=data.use_ssl,
        from_email=data.from_email,
        to_email=data.to_email,
    )

    return ApiResponse(
        data=TestEmailResponse(
            success=result.is_success,
            message="Conexión SMTP exitosa. Email de prueba enviado."
            if result.is_success
            else f"Error: {result.error_message}",
            provider="smtp",
        )
    )


# ============================================================================
# Test Email Endpoint
# ============================================================================


@router.post("/test", response_model=ApiResponse[TestEmailResponse])
async def test_email_connection(
    data: TestEmailRequest,
    ctx: Annotated[ClinicContext, Depends(get_clinic_context)],
    _: Annotated[None, Depends(require_permission("notifications.settings.write"))],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> ApiResponse[TestEmailResponse]:
    """Send a test email to verify *this clinic's* email configuration.

    Requires admin permissions. Bug A1c: previously tested the global
    provider regardless of which clinic asked.
    """
    result = await NotificationService.test_email_connection(data.to_email, db, ctx.clinic_id)

    return ApiResponse(
        data=TestEmailResponse(
            success=result.is_success,
            message="Test email enviado correctamente"
            if result.is_success
            else f"Error: {result.error_message}",
            provider=result.provider,
        )
    )


# ============================================================================
# WebPush Subscriptions (T6)
# ============================================================================


@router.post(
    "/push/subscriptions",
    response_model=ApiResponse[PushSubscriptionResponse],
    status_code=status.HTTP_201_CREATED,
)
async def register_push_subscription(
    data: PushSubscriptionCreate,
    ctx: Annotated[ClinicContext, Depends(get_clinic_context)],
    _: Annotated[None, Depends(require_permission("notifications.push.write"))],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> ApiResponse[PushSubscriptionResponse]:
    """Register (or refresh) a patient's browser subscription. Upserts on
    (clinic, endpoint): re-subscribing the same browser refreshes keys."""
    from .push import PushSubscriptionService

    try:
        row = await PushSubscriptionService.subscribe(
            db,
            ctx.clinic_id,
            data.patient_id,
            data.endpoint,
            data.keys.model_dump(),
            user_agent=data.user_agent,
        )
    except LookupError:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Patient not found")
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc))
    return ApiResponse(data=PushSubscriptionResponse.model_validate(row))


@router.get(
    "/push/subscriptions",
    response_model=ApiResponse[list[PushSubscriptionResponse]],
)
async def list_push_subscriptions(
    patient_id: UUID,
    ctx: Annotated[ClinicContext, Depends(get_clinic_context)],
    _: Annotated[None, Depends(require_permission("notifications.push.read"))],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> ApiResponse[list[PushSubscriptionResponse]]:
    """List a patient's push subscriptions (keys never leave the server)."""
    from .push import PushSubscriptionService

    rows = await PushSubscriptionService.list_for_patient(db, ctx.clinic_id, patient_id)
    return ApiResponse(data=[PushSubscriptionResponse.model_validate(i) for i in rows])


@router.delete("/push/subscriptions/{subscription_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_push_subscription(
    subscription_id: UUID,
    ctx: Annotated[ClinicContext, Depends(get_clinic_context)],
    _: Annotated[None, Depends(require_permission("notifications.push.write"))],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> None:
    from .push import PushSubscriptionService

    if not await PushSubscriptionService.unsubscribe(db, ctx.clinic_id, subscription_id):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Subscription not found")


@router.post(
    "/push/staff-subscriptions",
    response_model=ApiResponse[PushSubscriptionResponse],
    status_code=status.HTTP_201_CREATED,
)
async def register_staff_push_subscription(
    data: StaffPushSubscriptionCreate,
    ctx: Annotated[ClinicContext, Depends(get_clinic_context)],
    current_user: Annotated[Any, Depends(get_current_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> ApiResponse[PushSubscriptionResponse]:
    """Register (or refresh) the caller's OWN browser for push
    (B35a-dep.multichannel). No permission gate beyond being an
    authenticated member of this clinic — this manages only the
    caller's own subscription, which any role can opt into for their
    own task/lab-order notifications; it is not an admin action over
    someone else's data the way the patient endpoints above are."""
    from .push import PushSubscriptionService

    try:
        row = await PushSubscriptionService.subscribe_staff(
            db,
            ctx.clinic_id,
            current_user.id,
            data.endpoint,
            data.keys.model_dump(),
            user_agent=data.user_agent,
        )
    except LookupError:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Not a clinic member")
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc))
    return ApiResponse(data=PushSubscriptionResponse.model_validate(row))


@router.get(
    "/push/staff-subscriptions",
    response_model=ApiResponse[list[PushSubscriptionResponse]],
)
async def list_my_push_subscriptions(
    ctx: Annotated[ClinicContext, Depends(get_clinic_context)],
    current_user: Annotated[Any, Depends(get_current_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> ApiResponse[list[PushSubscriptionResponse]]:
    """List the caller's own push subscriptions."""
    from .push import PushSubscriptionService

    rows = await PushSubscriptionService.list_for_user(db, ctx.clinic_id, current_user.id)
    return ApiResponse(data=[PushSubscriptionResponse.model_validate(i) for i in rows])


@router.delete(
    "/push/staff-subscriptions/{subscription_id}", status_code=status.HTTP_204_NO_CONTENT
)
async def delete_my_push_subscription(
    subscription_id: UUID,
    ctx: Annotated[ClinicContext, Depends(get_clinic_context)],
    current_user: Annotated[Any, Depends(get_current_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> None:
    """Unsubscribe the caller's own browser — never another staff
    member's, enforced by scoping the delete to ``current_user.id``."""
    from .push import PushSubscriptionService

    if not await PushSubscriptionService.unsubscribe_own(
        db, ctx.clinic_id, current_user.id, subscription_id
    ):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Subscription not found")


@router.get(
    "/push/staff-vapid-public-key",
    response_model=ApiResponse[dict],
    responses={503: {"description": "WebPush is not configured on this deployment"}},
)
async def get_vapid_public_key_for_staff(
    ctx: Annotated[ClinicContext, Depends(get_clinic_context)],
) -> ApiResponse[dict]:
    """Same key as the admin endpoint below, reachable by any
    authenticated clinic member — a VAPID *public* key carries no
    secrecy requirement by design (it's handed to every subscribing
    browser), so gating it behind ``notifications.push.read`` would
    block exactly the roles (hygienist/receptionist) this self-service
    flow exists for."""
    from .channels.vapid import vapid_public_key

    public_key = vapid_public_key()
    if not public_key:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="WebPush is not configured (DENTISFLOW_VAPID_PRIVATE_KEY)",
        )
    return ApiResponse(data={"public_key": public_key})


@router.post("/push/test", response_model=ApiResponse[dict])
async def send_staff_push_test(
    ctx: Annotated[ClinicContext, Depends(get_clinic_context)],
    current_user: Annotated[Any, Depends(get_current_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> ApiResponse[dict]:
    """Send a one-off test push to the caller's own subscription(s)
    (GitHub #59/staff-push-infra). No permission gate beyond clinic
    membership — same posture as the subscribe endpoints; this never
    targets anyone but the caller."""
    msg = await NotificationGateway.enqueue_staff_push_test(db, ctx.clinic_id, current_user.id)
    await db.commit()
    return ApiResponse(data={"message_id": str(msg.id)})


def _to_my_alert_response(msg: Any) -> MyAlertResponse:
    return MyAlertResponse(
        id=msg.id,
        notification_type=msg.template_key,
        subject=msg.subject,
        body_text=msg.body_text,
        status=msg.status,
        created_at=msg.created_at,
        read_at=msg.read_at,
        destination_path=(msg.context_data or {}).get("destination_path"),
    )


@router.get("/my-alerts", response_model=ApiResponse[MyAlertsPageResponse])
async def list_my_alerts(
    ctx: Annotated[ClinicContext, Depends(get_clinic_context)],
    current_user: Annotated[Any, Depends(get_current_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
    limit: int = Query(default=50, ge=1, le=100),
    before_id: UUID | None = Query(default=None),
) -> ApiResponse[MyAlertsPageResponse]:
    """The caller's own persistent in-app alert inbox (GitHub #59/
    staff-push-infra). No permission gate beyond clinic membership —
    this only ever returns alerts addressed to the caller, same posture
    as the push self-service endpoints above."""
    items, unread_count, has_more = await NotificationService.list_my_alerts(
        db, ctx.clinic_id, current_user.id, limit=limit, before_id=before_id
    )
    return ApiResponse(
        data=MyAlertsPageResponse(
            items=[_to_my_alert_response(m) for m in items],
            unread_count=unread_count,
            has_more=has_more,
        )
    )


@router.post("/my-alerts/{alert_id}/read", response_model=ApiResponse[MyAlertResponse])
async def mark_my_alert_read(
    alert_id: UUID,
    ctx: Annotated[ClinicContext, Depends(get_clinic_context)],
    current_user: Annotated[Any, Depends(get_current_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> ApiResponse[MyAlertResponse]:
    """Mark one of the caller's own alerts read. Ownership-scoped in the
    service layer — never reachable for another staff member's alert."""
    try:
        msg = await NotificationService.mark_alert_read(
            db, ctx.clinic_id, current_user.id, alert_id
        )
    except LookupError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Alert not found"
        ) from exc
    await db.commit()
    return ApiResponse(data=_to_my_alert_response(msg))


@router.get(
    "/push/vapid-public-key",
    response_model=ApiResponse[dict],
    responses={503: {"description": "WebPush is not configured on this deployment"}},
)
async def get_vapid_public_key(
    ctx: Annotated[ClinicContext, Depends(get_clinic_context)],
    _: Annotated[None, Depends(require_permission("notifications.push.read"))],
) -> ApiResponse[dict]:
    """Serve the deployment's VAPID public key for PushManager.subscribe."""
    from .channels.vapid import vapid_public_key

    public_key = vapid_public_key()
    if not public_key:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="WebPush is not configured (DENTISFLOW_VAPID_PRIVATE_KEY)",
        )
    return ApiResponse(data={"public_key": public_key})


# ============================================================================
# Patient subscribe flow (T6): staff mints a single-use token here; the
# patient's browser redeems it through the PUBLIC router
# (./public_router.py) — no staff auth, the token is the auth, same
# shape as budget public links (ADR 0006).
# ============================================================================


@router.post(
    "/push/subscribe-tokens",
    response_model=ApiResponse[PushSubscribeTokenResponse],
    status_code=status.HTTP_201_CREATED,
)
async def mint_push_subscribe_token(
    data: PushSubscribeTokenCreate,
    ctx: Annotated[ClinicContext, Depends(get_clinic_context)],
    _: Annotated[None, Depends(require_permission("notifications.push.write"))],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> ApiResponse[PushSubscribeTokenResponse]:
    """Mint a single-use subscribe token for a patient (staff only)."""
    from .push import PushSubscribeTokenService

    try:
        row = await PushSubscribeTokenService.mint(db, ctx.clinic_id, data.patient_id)
    except LookupError:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Patient not found")
    return ApiResponse(data=PushSubscribeTokenResponse.model_validate(row))
