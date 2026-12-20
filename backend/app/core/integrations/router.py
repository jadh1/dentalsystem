"""Unified cross-channel integration health (B24).

One read-only view across every channel the app can notify a patient or
staff member through — not email alone. Aggregates each *active*
module's own :meth:`~app.core.plugins.base.BaseModule.get_integration_health`
answer, the same loose-coupling shape ``gdpr`` already uses for erasure
contributors: this router never imports a contributing module directly,
so an integration that isn't installed for this clinic simply contributes
no rows instead of needing to be special-cased out.
"""

import logging
from typing import Annotated

from fastapi import APIRouter, Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth.dependencies import ClinicContext, get_clinic_context, require_permission
from app.core.plugins import module_registry
from app.core.schemas import ApiResponse
from app.database import get_db

from .types import IntegrationHealthStatus

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/integrations", tags=["integrations"])


@router.get("/health", response_model=ApiResponse[list[IntegrationHealthStatus]])
async def get_integration_health(
    ctx: Annotated[ClinicContext, Depends(get_clinic_context)],
    _: Annotated[None, Depends(require_permission("admin.integrations.read"))],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> ApiResponse[list[IntegrationHealthStatus]]:
    """One row per channel any active module reports on, for this clinic.

    GitHub #34 (DF-33): an unhandled contributor error used to interrupt
    the whole aggregation (a plain, un-isolated `await` in the loop), so
    one broken integration hid the status of every healthy one too.
    Each contributor is now isolated — a failing module contributes one
    `error` row naming itself instead of taking down the rest.
    """
    statuses: list[IntegrationHealthStatus] = []
    for module in module_registry.list_active():
        try:
            statuses.extend(await module.get_integration_health(db, ctx.clinic_id))
        except Exception:
            logger.exception("integration health check failed for module %s", module.name)
            statuses.append(
                IntegrationHealthStatus(
                    channel=module.name,
                    display_name=module.name,
                    state="error",
                    configured=False,
                    detail="Health check failed for this integration.",
                    # GitHub #112 (DF-111): translated even for this
                    # generic fallback row — a crashing contributor is a
                    # real, user-visible state, not just a debug detail.
                    reason_code="integration.health_check_failed",
                )
            )
    return ApiResponse(data=statuses)
