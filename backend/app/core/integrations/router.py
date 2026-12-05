"""Unified cross-channel integration health (B24).

One read-only view across every channel the app can notify a patient or
staff member through — not email alone. Aggregates each *active*
module's own :meth:`~app.core.plugins.base.BaseModule.get_integration_health`
answer, the same loose-coupling shape ``gdpr`` already uses for erasure
contributors: this router never imports a contributing module directly,
so an integration that isn't installed for this clinic simply contributes
no rows instead of needing to be special-cased out.
"""

from typing import Annotated

from fastapi import APIRouter, Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth.dependencies import ClinicContext, get_clinic_context, require_permission
from app.core.plugins import module_registry
from app.core.schemas import ApiResponse
from app.database import get_db

from .types import IntegrationHealthStatus

router = APIRouter(prefix="/integrations", tags=["integrations"])


@router.get("/health", response_model=ApiResponse[list[IntegrationHealthStatus]])
async def get_integration_health(
    ctx: Annotated[ClinicContext, Depends(get_clinic_context)],
    _: Annotated[None, Depends(require_permission("admin.integrations.read"))],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> ApiResponse[list[IntegrationHealthStatus]]:
    """One row per channel any active module reports on, for this clinic."""
    statuses: list[IntegrationHealthStatus] = []
    for module in module_registry.list_active():
        statuses.extend(await module.get_integration_health(db, ctx.clinic_id))
    return ApiResponse(data=statuses)
