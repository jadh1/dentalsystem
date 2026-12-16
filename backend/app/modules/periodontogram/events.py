"""Event handlers consumed by the periodontogram module.

PR-3: both handlers are now transactional (ADR 0019) — they declare a
``db`` keyword parameter, so ``event_bus`` runs them inside the
publisher's own session and re-raises their exceptions into the
publisher's transaction instead of swallowing them.
"""

from __future__ import annotations

import logging
from typing import Any
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

logger = logging.getLogger(__name__)


def _parse_uuid(value: Any) -> UUID | None:
    if value is None:
        return None
    if isinstance(value, UUID):
        return value
    try:
        return UUID(str(value))
    except (ValueError, TypeError):
        return None


async def on_odontogram_treatment_performed(data: dict[str, Any], *, db: AsyncSession) -> None:
    """Refresh the active draft's ``is_present``/``is_implant`` flags.

    Mirrors ``PeriodontogramService._read_odontogram_flags``'s own rule
    exactly: only a performed ``implant`` treatment flips tooth state
    here. Extraction's effect on presence is driven by
    ``ToothRecord.general_condition``, which has no publishing event yet
    (see ``odontogram``'s own CLAUDE.md — ``tooth.updated``/
    ``condition.changed`` are declared but not emitted) — nothing to
    react to for that case today.

    No-op when there is no active draft (nothing to refresh) or no
    tooth numbers on the payload.
    """
    if data.get("clinical_type") != "implant":
        return
    clinic_id = _parse_uuid(data.get("clinic_id"))
    patient_id = _parse_uuid(data.get("patient_id"))
    tooth_numbers = data.get("tooth_numbers") or []
    if clinic_id is None or patient_id is None or not tooth_numbers:
        return

    from .service import PeriodontogramService

    await PeriodontogramService.refresh_teeth_for_performed_implant(
        db, clinic_id, patient_id, tooth_numbers
    )


async def on_patient_archived(data: dict[str, Any], *, db: AsyncSession) -> None:
    """Discard any active draft when its patient is archived.

    The partial unique index already prevented draft *re-use* against an
    archived patient; this removes the stale draft itself so it doesn't
    linger indefinitely. No-op when there is no active draft.
    """
    clinic_id = _parse_uuid(data.get("clinic_id"))
    patient_id = _parse_uuid(data.get("patient_id"))
    if clinic_id is None or patient_id is None:
        return

    from .service import PeriodontogramService

    await PeriodontogramService.discard_active_draft_for_patient(db, clinic_id, patient_id)
