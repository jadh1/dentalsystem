"""treatment_consumables event handlers — subscription inversion (#226).

``odontogram.treatment.performed`` → read the treatment_consumables links
for the performed catalog item via ORM and call
``InventoryService.apply_consumption`` (a clean public primitive on
inventory).  No raw SQL, no inspector guard, no fail-soft branch.

This module already depends on inventory (declared in manifest), so
the subscription direction is legal and creates no cycle.
"""

from __future__ import annotations

import logging
from decimal import Decimal
from uuid import UUID

from sqlalchemy import select

logger = logging.getLogger(__name__)

# Payload keys checked for actor attribution on the deduction ledger
# rows (same approach as activity_journal's _ACTOR_KEYS).
_ACTOR_KEYS = ("performed_by", "changed_by", "user_id")


async def on_treatment_performed(data: dict, db) -> None:
    from app.modules.inventory.service import InventoryService
    from app.modules.treatment_consumables.models import TreatmentConsumable

    clinic_raw = data.get("clinic_id")
    catalog_raw = data.get("catalog_item_id")
    if not clinic_raw or not catalog_raw:
        return  # treatment without a catalog link — nothing to deduct

    try:
        clinic_id = UUID(str(clinic_raw))
        catalog_item_id = UUID(str(catalog_raw))
    except (ValueError, TypeError):
        logger.warning("treatment_consumables: malformed ids in treatment.performed — skipped")
        return

    # A missing/malformed treatment_id must skip the deduction entirely
    # rather than degrade to a referenceless one (GitHub #25, DF-24/
    # INV-226). apply_consumption's idempotency guard only activates
    # when reference_id is set (inventory/service.py's is_consumption_ref
    # check) — a referenceless call falls through to an unconditional
    # stock update with no duplicate check at all, so replaying the same
    # malformed event (the at-least-once bus contract explicitly
    # tolerates replays, ADR 0019) would deduct stock again every time.
    # The normal publisher (odontogram.service.py) always supplies a
    # real treatment_id; only a malformed/third-party payload hits this.
    raw_treatment = data.get("treatment_id")
    if not raw_treatment:
        logger.warning(
            "treatment_consumables: missing treatment_id in treatment.performed — skipped"
        )
        return
    try:
        treatment_reference_id = UUID(str(raw_treatment))
    except (ValueError, TypeError):
        logger.warning(
            "treatment_consumables: malformed treatment_id in treatment.performed — skipped"
        )
        return

    actor_id = None
    for key in _ACTOR_KEYS:
        raw = data.get(key)
        if raw:
            try:
                actor_id = UUID(str(raw))
                break
            except (ValueError, TypeError):
                continue

    # Resolve links with our own ORM model — inventory never sees this table.
    rows = (
        await db.execute(
            select(TreatmentConsumable.inventory_item_id, TreatmentConsumable.quantity).where(
                TreatmentConsumable.clinic_id == clinic_id,
                TreatmentConsumable.catalog_item_id == catalog_item_id,
            )
        )
    ).all()
    if not rows:
        return  # no linked consumables for this catalog item

    links: list[tuple[UUID, Decimal]] = [
        (row.inventory_item_id, Decimal(str(row.quantity))) for row in rows
    ]

    applied = await InventoryService.apply_consumption(
        db,
        clinic_id=clinic_id,
        links=links,
        treatment_reference_id=treatment_reference_id,
        actor_id=actor_id,
    )
    if applied:
        logger.info(
            "treatment_consumables: auto-deducted %d consumable(s) for treatment %s",
            len(applied),
            data.get("treatment_id"),
        )
