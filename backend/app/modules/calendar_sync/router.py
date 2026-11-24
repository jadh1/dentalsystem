"""calendar_sync HTTP surface — mounted at ``/api/v1/calendar_sync/``.

All routes are personal: they always act on ``ctx.user_id`` (the signed-in
staff member's own calendar connection), never an arbitrary target user —
Google/Microsoft accounts are individual, not clinic-shared (see
``models.py`` docstring). RBAC (`calendar_sync.settings.read`/`.write`)
gates *whether* a role may manage calendar sync at all; which connection
gets touched is always "mine", enforced in code, not just by convention.
"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, status
from fastapi.responses import RedirectResponse
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth.dependencies import ClinicContext, get_clinic_context, require_permission
from app.core.schemas import ApiResponse
from app.database import get_db

from .models import PROVIDERS
from .schemas import (
    CalendarConnectionResponse,
    CalendarSyncSettingsResponse,
    ProviderSettingsResponse,
)
from .service import CalendarSyncService, provider_configured
from .state import InvalidOAuthStateError

router = APIRouter()

#: Where the browser lands after a callback (success or failure) — a
# relative path, assumed same-origin behind the usual reverse proxy. No
# dedicated "frontend base URL" setting exists elsewhere in this codebase
# (checked EMAIL_*/webhooks settings) for an OAuth-style browser redirect,
# so this follows the same "relative path, same origin" assumption as
# every other frontend route this API serves.
_SETTINGS_PAGE_PATH = "/settings/integrations/calendar-sync"


def _validate_provider(provider: str) -> None:
    if provider not in PROVIDERS:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="unknown provider")


@router.get("/settings", response_model=ApiResponse[CalendarSyncSettingsResponse])
async def get_settings(
    ctx: Annotated[ClinicContext, Depends(get_clinic_context)],
    _: Annotated[None, Depends(require_permission("calendar_sync.settings.read"))],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> ApiResponse[CalendarSyncSettingsResponse]:
    providers = []
    for provider in PROVIDERS:
        connection = await CalendarSyncService.get_connection(
            db, ctx.clinic_id, ctx.user_id, provider
        )
        providers.append(
            ProviderSettingsResponse(
                provider=provider,
                configured=provider_configured(provider),
                connection=CalendarConnectionResponse.model_validate(connection)
                if connection
                else None,
            )
        )
    return ApiResponse(data=CalendarSyncSettingsResponse(providers=providers))


@router.get("/{provider}/connect")
async def connect(
    provider: str,
    ctx: Annotated[ClinicContext, Depends(get_clinic_context)],
    _: Annotated[None, Depends(require_permission("calendar_sync.settings.write"))],
) -> RedirectResponse:
    _validate_provider(provider)
    try:
        url = CalendarSyncService.build_authorization_url(
            provider, clinic_id=ctx.clinic_id, user_id=ctx.user_id
        )
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))
    return RedirectResponse(url=url, status_code=status.HTTP_307_TEMPORARY_REDIRECT)


@router.get("/{provider}/callback")
async def callback(
    provider: str,
    ctx: Annotated[ClinicContext, Depends(get_clinic_context)],
    _: Annotated[None, Depends(require_permission("calendar_sync.settings.write"))],
    db: Annotated[AsyncSession, Depends(get_db)],
    code: str | None = Query(default=None),
    state: str | None = Query(default=None),
    error: str | None = Query(default=None),
) -> RedirectResponse:
    _validate_provider(provider)

    if error or not code or not state:
        return RedirectResponse(
            url=f"{_SETTINGS_PAGE_PATH}?calendar_sync_status=error&provider={provider}",
            status_code=status.HTTP_302_FOUND,
        )

    try:
        connection = await CalendarSyncService.complete_connect(
            db, provider, clinic_id=ctx.clinic_id, user_id=ctx.user_id, code=code, state=state
        )
    except InvalidOAuthStateError:
        return RedirectResponse(
            url=f"{_SETTINGS_PAGE_PATH}?calendar_sync_status=invalid_state&provider={provider}",
            status_code=status.HTTP_302_FOUND,
        )

    return RedirectResponse(
        url=f"{_SETTINGS_PAGE_PATH}?calendar_sync_status={connection.status}&provider={provider}",
        status_code=status.HTTP_302_FOUND,
    )


@router.delete("/{provider}/connection", response_model=ApiResponse[CalendarConnectionResponse])
async def disconnect(
    provider: str,
    ctx: Annotated[ClinicContext, Depends(get_clinic_context)],
    _: Annotated[None, Depends(require_permission("calendar_sync.settings.write"))],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> ApiResponse[CalendarConnectionResponse]:
    _validate_provider(provider)
    connection = await CalendarSyncService.disconnect(db, ctx.clinic_id, ctx.user_id, provider)
    if connection is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="not connected")
    return ApiResponse(data=CalendarConnectionResponse.model_validate(connection))
