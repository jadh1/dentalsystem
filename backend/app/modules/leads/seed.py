"""Demo data seed for the leads module.

Only invoked by ``backend/scripts/seed_demo.py`` and only when the
``leads`` module is ``installed`` in ``core_module``. Lives inside the
module so uninstalling leads also removes this seed code.

Every lead is created through ``LeadIntakeService.route`` (the one
documented insert path — CLAUDE.md) with a phone/email that cannot
match any seeded patient, so it always lands as a genuinely new lead,
never a routed recall. Status transitions after that reuse
``LeadService.update_lead`` / ``.convert`` rather than hand-editing
rows. ``created_at`` is backdated with a direct UPDATE afterward purely
for date realism — no service exposes that, and it has no bearing on
the dedup/routing invariants the "one insert path" rule protects.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from uuid import UUID

from sqlalchemy import update
from sqlalchemy.ext.asyncio import AsyncSession

from .models import Lead
from .service import LeadIntakeService, LeadService, LeadSettingsService

_LEADS = (
    # (days_ago, full_name, motive, availability_days, slot, final_status)
    (
        2,
        "Marta de la Fuente",
        "Consulta de ortodoncia invisible",
        ["mon", "wed"],
        "afternoon",
        "new",
    ),
    (3, "Youssef El Amrani", "Implante dental, primera visita", ["tue", "thu"], "morning", "new"),
    (5, "Chloé Bernard", "Blanqueamiento dental", None, None, "new"),
    (
        6,
        "Priya Nair",
        "Dolor de muela, cita urgente",
        ["mon", "tue", "wed", "thu", "fri"],
        None,
        "contacted",
    ),
    (8, "Liam O'Connor", "Revisión general + limpieza", ["sat"], "morning", "contacted"),
    (10, "Fatima Zahra", "Carillas de porcelana", ["fri"], "evening", "contacted"),
    (12, "Noah Fischer", "Segunda opinión sobre endodoncia", None, None, "discarded"),
    (15, "Aanya Gupta", "Ortodoncia para su hijo", ["wed"], "afternoon", "discarded"),
    (18, "Thomas Lefebvre", "Extracción de cordales", ["mon"], "morning", "converted"),
    (
        22,
        "Keerthana Raman",
        "Presupuesto de implantes múltiples",
        ["thu", "fri"],
        "afternoon",
        "converted",
    ),
    (25, "Diego Fernandez", "Revisión anual", ["tue"], None, "new"),
    (30, "Amara Nwosu", "Consulta estética, carillas", ["sat", "sun"], "morning", "contacted"),
    (35, "Hiroshi Tanaka", "Dolor en implante antiguo", None, None, "new"),
)


async def seed_leads_demo(db: AsyncSession, clinic_id: UUID) -> dict[str, int]:
    """Create ~13 leads spanning new/contacted/discarded/converted, plus
    the clinic's intake settings row.

    Returns ``{"new": N, "contacted": N, "discarded": N, "converted": N, "total": N}``.
    """
    now = datetime.now(UTC)
    stats = {"new": 0, "contacted": 0, "discarded": 0, "converted": 0, "total": 0}

    await LeadSettingsService.get_or_create(db, clinic_id)

    for i, (days_ago, full_name, motive, days, slot, final_status) in enumerate(_LEADS):
        created_at = now - timedelta(days=days_ago, hours=2 + i)
        outcome = await LeadIntakeService.route(
            db,
            clinic_id,
            {
                "full_name": full_name,
                # Deliberately not a real-looking local number range used by
                # any seeded patient — a synthetic +999 country code can
                # never collide with the trailing-9-digit matcher.
                "phone": f"+9995550{100 + i:03d}",
                "email": f"lead{i + 1}.demo@example.com",
                "motive": motive,
                "availability_days": days,
                "availability_slot": slot,
            },
            recommended_by=None,
        )
        assert outcome.outcome == "lead_created", "demo phone/email must never match a patient"
        lead = outcome.lead
        assert lead is not None

        if final_status == "contacted":
            await LeadService.update_lead(db, lead, {"status": "contacted"})
        elif final_status == "discarded":
            await LeadService.update_lead(db, lead, {"status": "discarded"})
        elif final_status == "converted":
            first_name, _, last_name = full_name.partition(" ")
            await LeadService.convert(
                db,
                clinic_id,
                lead,
                {
                    "first_name": first_name,
                    "last_name": last_name or first_name,
                    "phone": lead.phone,
                    "email": lead.email,
                    "notes": None,
                },
            )

        await db.execute(
            update(Lead)
            .where(Lead.id == lead.id)
            .values(created_at=created_at, updated_at=created_at)
        )
        stats[final_status] += 1
        stats["total"] += 1

    await db.flush()
    return stats
