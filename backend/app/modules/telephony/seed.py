"""Demo data seed for the telephony module.

Only invoked by ``backend/scripts/seed_demo.py`` and only when the
``telephony`` module is ``installed`` in ``core_module``. Lives inside
the module so uninstalling telephony also removes this seed code.
"""

from __future__ import annotations

import secrets
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.email.encryption import encrypt_password
from app.modules.patients.models import Patient

from .models import CallLog, TelephonySettings

# (direction, status, minutes_ago_started, duration_seconds | None, note | None)
# status: ringing | answered | ended | missed (model docstring) — ended rows
# are "answered and completed" in CTI terms, so duration is set on them.
_CALL_SHAPE: list[tuple[str, str, int, int | None, str | None]] = [
    ("inbound", "ended", 60 * 24 * 1, 184, "Asked to reschedule Thursday appointment"),
    ("inbound", "missed", 60 * 24 * 1 + 40, None, None),
    ("outbound", "ended", 60 * 24 * 2, 95, "Reminder call — confirmed"),
    ("inbound", "ended", 60 * 24 * 3, 312, "Billing question about invoice"),
    ("inbound", "missed", 60 * 24 * 3 + 20, None, None),
    ("outbound", "ended", 60 * 24 * 4, 48, "Left voicemail"),
    ("inbound", "ended", 60 * 24 * 5, 210, None),
    ("inbound", "ended", 60 * 24 * 6, 76, "New patient inquiry"),
    ("inbound", "missed", 60 * 24 * 6 + 15, None, None),
    ("outbound", "ended", 60 * 24 * 7, 134, "Treatment plan follow-up"),
    ("inbound", "ended", 60 * 24 * 8, 58, None),
    ("inbound", "ended", 60 * 24 * 9, 420, "Insurance pre-authorization"),
    ("outbound", "ended", 60 * 24 * 10, 29, "No answer, left voicemail"),
    ("inbound", "missed", 60 * 24 * 11, None, None),
    ("inbound", "ended", 60 * 24 * 12, 163, "Rescheduled to next week"),
    ("outbound", "ended", 60 * 24 * 13, 87, None),
    ("inbound", "ended", 60 * 24 * 14, 245, "Emergency — toothache"),
]

# Numbers with no patient match — a prospective caller / wrong number,
# realistic alongside the patient-linked calls above.
_UNKNOWN_CALLERS = ["+15550134892", "+15550147213", "+15550198765"]


async def seed_telephony_demo(db: AsyncSession, clinic_id: UUID) -> dict[str, int]:
    """Seed telephony settings + a call log history for the demo clinic.

    Returns a stats dict for the seed-demo summary.
    """
    stats = {"settings": 0, "calls": 0, "linked_to_patient": 0, "missed": 0}

    db.add(
        TelephonySettings(
            clinic_id=clinic_id,
            signing_secret_encrypted=encrypt_password(f"tel_{secrets.token_urlsafe(32)}"),
            default_country="US",
            is_active=True,
            last_event_at=datetime.now(UTC) - timedelta(minutes=90),
        )
    )
    stats["settings"] = 1

    patients = (
        (
            await db.execute(
                select(Patient)
                .where(Patient.clinic_id == clinic_id, Patient.phone.is_not(None))
                .order_by(Patient.created_at)
                .limit(len(_CALL_SHAPE))
            )
        )
        .scalars()
        .all()
    )

    now = datetime.now(UTC)
    for i, (direction, status, minutes_ago, duration, note) in enumerate(_CALL_SHAPE):
        started_at = now - timedelta(minutes=minutes_ago)
        patient = patients[i % len(patients)] if patients and i % 3 != 2 else None
        from_number = (
            patient.phone
            if direction == "inbound" and patient is not None
            else _UNKNOWN_CALLERS[i % len(_UNKNOWN_CALLERS)]
        )
        to_number = (
            patient.phone
            if direction == "outbound" and patient is not None
            else "+15550100100"
        )
        answered_at = started_at + timedelta(seconds=6) if status == "ended" else None
        ended_at = (
            answered_at + timedelta(seconds=duration)
            if answered_at is not None and duration is not None
            else (started_at + timedelta(seconds=25) if status == "missed" else None)
        )

        db.add(
            CallLog(
                id=uuid4(),
                clinic_id=clinic_id,
                provider="webhook",
                call_id=f"demo-call-{uuid4().hex[:12]}",
                direction=direction,
                from_number=from_number,
                to_number=to_number,
                agent_extension="203" if direction == "outbound" else None,
                patient_id=patient.id if patient is not None else None,
                status=status,
                started_at=started_at,
                answered_at=answered_at,
                ended_at=ended_at,
                duration_seconds=duration,
                note=note,
            )
        )
        stats["calls"] += 1
        if patient is not None:
            stats["linked_to_patient"] += 1
        if status == "missed":
            stats["missed"] += 1

    await db.flush()
    return stats
