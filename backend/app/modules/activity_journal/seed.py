"""Demo backfill for the activity_journal module.

Only invoked by ``backend/scripts/seed_demo.py`` and only when the
``activity_journal`` module is ``installed`` in ``core_module``. Lives
inside the module so uninstalling activity_journal also removes this
seed code.

Why this hand-inserts rows instead of replaying real events: every
other entity in the core demo flow (patients, appointments, budgets,
invoices, payments) is created with raw ``db.add(...)`` in
``seed_demo.py``, never through a service that publishes an event — so
this module (a pure event-bus listener, per its own module docstring)
has no real activity to show for any of it. This backfills a plausible
trail for exactly that gap.

Deliberately does **not** duplicate anything the other new optional
modules already produce for real: when ``treasury``, ``staff_attendance``
or the payments-refund seed run, they go through their own services and
publish real events, which this module's live event handlers pick up on
their own — adding rows for those here would double them up.

No cross-module imports (``manifest.depends = []`` — same discipline as
the module's runtime code, which only ever sees event payloads, never
other modules' tables). Every identifier this needs comes in as plain
UUIDs/timestamps the caller already has in hand from the earlier seed
steps — see the parameter shapes below.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from .models import ActivityJournalEntry


async def seed_activity_journal_demo(
    db: AsyncSession,
    clinic_id: UUID,
    admin_id: UUID,
    dentist_id: UUID,
    receptionist_id: UUID,
    # (patient_id, created_at) — a handful is enough, doesn't need all 15.
    patients: list[tuple[UUID, datetime]],
    # (appointment_id, patient_id, start_time, status)
    appointments: list[tuple[UUID, UUID, datetime, str]],
    # (budget_id, patient_id, created_at, status)
    budgets: list[tuple[UUID, UUID, datetime, str]],
    # (invoice_id, patient_id, issued_at)
    invoices: list[tuple[UUID, UUID, datetime]],
    # (payment_id, patient_id, payment_date, amount)
    payments: list[tuple[UUID, UUID, datetime, Decimal]],
) -> dict[str, int]:
    """Insert ~18 plausible historical entries. Returns ``{"total": N}``."""
    rows: list[ActivityJournalEntry] = []

    def add(
        event_type: str,
        source_table: str,
        *,
        occurred_at: datetime,
        actor_id=None,
        patient_id=None,
        source_entity_id=None,
        payload: dict | None = None,
    ) -> None:
        rows.append(
            ActivityJournalEntry(
                clinic_id=clinic_id,
                event_type=event_type,
                actor_id=actor_id,
                patient_id=patient_id,
                source_table=source_table,
                source_entity_id=source_entity_id,
                payload=payload or {},
                occurred_at=occurred_at,
            )
        )

    for patient_id, created_at in patients[:5]:
        add(
            "patient.created",
            "patient",
            occurred_at=created_at,
            actor_id=receptionist_id,
            patient_id=patient_id,
            source_entity_id=patient_id,
            payload={"patient_id": str(patient_id), "clinic_id": str(clinic_id)},
        )

    for appt_id, patient_id, start_time, status in appointments[:5]:
        event_type = {
            "scheduled": "appointment.scheduled",
            "completed": "appointment.completed",
            "cancelled": "appointment.cancelled",
            "no_show": "appointment.no_show",
        }.get(status, "appointment.scheduled")
        add(
            event_type,
            "appointment",
            occurred_at=start_time,
            actor_id=receptionist_id,
            patient_id=patient_id,
            source_entity_id=appt_id,
            payload={"appointment_id": str(appt_id), "patient_id": str(patient_id)},
        )

    for budget_id, patient_id, created_at, status in budgets[:4]:
        event_type = {
            "sent": "budget.sent",
            "accepted": "budget.accepted",
            "rejected": "budget.rejected",
        }.get(status, "budget.sent")
        add(
            event_type,
            "budget",
            occurred_at=created_at + timedelta(hours=1),
            actor_id=dentist_id,
            patient_id=patient_id,
            source_entity_id=budget_id,
            payload={"budget_id": str(budget_id), "patient_id": str(patient_id)},
        )

    for invoice_id, patient_id, issued_at in invoices[:3]:
        add(
            "invoice.sent",
            "invoice",
            occurred_at=issued_at,
            actor_id=admin_id,
            patient_id=patient_id,
            source_entity_id=invoice_id,
            payload={"invoice_id": str(invoice_id), "patient_id": str(patient_id)},
        )

    for payment_id, patient_id, payment_date, amount in payments[:3]:
        occurred_at = datetime.combine(payment_date, datetime.min.time(), tzinfo=UTC)
        add(
            "payment.allocated",
            "payment",
            occurred_at=occurred_at,
            actor_id=receptionist_id,
            patient_id=patient_id,
            source_entity_id=payment_id,
            payload={
                "payment_id": str(payment_id),
                "patient_id": str(patient_id),
                "amount": str(amount),
            },
        )

    for row in rows:
        db.add(row)
    await db.flush()
    return {"total": len(rows)}
