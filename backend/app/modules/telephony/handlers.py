"""telephony event handlers.

Phase 5 "missed-call follow-up": the one deliberately-unused
extensibility point (ADR 0003) this module's own docs flagged — nothing
reacted to a matched ``call.missed`` event. On a match, this creates an
unassigned staff-board task (claimable by whoever picks it up) and
assigns it to the clinic's longest-standing admin as a fallback
notification path — the existing ``staff_task.created`` → email wiring
(B34) already fires for an assigned task, so one action gives both the
durable, claimable record and the immediate notification, reusing
tested infrastructure on both sides rather than inventing a new
broadcast channel for a missing single recipient.
"""

from __future__ import annotations

import logging
from typing import Any
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth.models import ClinicMembership, User

logger = logging.getLogger(__name__)


async def _longest_standing_admin(db: AsyncSession, clinic_id: UUID) -> User | None:
    """The clinic's own oldest-membership admin — a deterministic,
    always-someone fallback, not a notification preference to configure."""
    result = await db.execute(
        select(User)
        .join(ClinicMembership, ClinicMembership.user_id == User.id)
        .where(
            ClinicMembership.clinic_id == clinic_id,
            ClinicMembership.role == "admin",
            User.is_active.is_(True),
        )
        .order_by(ClinicMembership.created_at.asc())
        .limit(1)
    )
    return result.scalars().first()


async def on_call_missed(data: dict[str, Any], *, db: AsyncSession) -> None:
    """Handle ``call.missed`` (EventType.CALL_MISSED).

    Only acts when the call matched a patient — an unmatched missed
    call has nothing more specific to hand staff than the screen-pop
    already showed while it was ringing.
    """
    patient_id_raw = data.get("patient_id")
    if not patient_id_raw:
        return

    try:
        from app.modules.staff_tasks.schemas import StaffTaskCreate
        from app.modules.staff_tasks.service import StaffTaskService
    except ImportError:
        # staff_tasks is an optional module (manifest.depends) — if a
        # clinic somehow runs telephony without it installed, skip
        # quietly rather than raise out of an event handler.
        return

    clinic_id = UUID(data["clinic_id"])
    patient_id = UUID(patient_id_raw)
    from_number = data.get("from_number") or ""

    try:
        async with db.begin_nested():
            from app.modules.patients.models import Patient

            patient = await db.get(Patient, patient_id)
            patient_name = (
                f"{patient.first_name} {patient.last_name}".strip() if patient else from_number
            )
            admin = await _longest_standing_admin(db, clinic_id)

            await StaffTaskService.create_task(
                db,
                clinic_id,
                StaffTaskCreate(
                    title=f"Llamada perdida: {patient_name}",
                    details=f"Devolver llamada a {patient_name} ({from_number}).",
                    priority="high",
                    assignee_id=admin.id if admin else None,
                ),
                created_by=None,
                commit=False,
            )
    except Exception:  # noqa: BLE001 — a missed-call follow-up bug must not break call ingest
        logger.exception(
            "telephony: failed to create missed-call follow-up task for clinic %s patient %s",
            clinic_id,
            patient_id,
        )
