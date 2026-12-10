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

from fastapi import APIRouter, Depends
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

from .models import OrganizationEmailSettings
from .schemas import OrganizationEmailSettingsResponse, OrganizationEmailSettingsUpdate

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
        if not is_allowed_sender_domain(update_data["from_email"]):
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
