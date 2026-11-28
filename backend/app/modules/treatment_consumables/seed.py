"""Demo data seed for the treatment_consumables module.

Only invoked by ``backend/scripts/seed_demo.py`` and only when the
``treatment_consumables`` module is ``installed`` in ``core_module``.
Lives inside the module so uninstalling treatment_consumables also
removes this seed code.

Must run after ``catalog.seed`` (via the main demo catalog step, always
present) and ``inventory.seed`` — it only queries their rows by
``clinic_id``, matching ``manifest.depends = ["catalog", "inventory"]``.
Keyword-matches a few well-known catalog items by their English name so
the links read as real clinical sense (composite filling -> anesthetic +
gloves) rather than an arbitrary pairing; falls back to pairing whatever
catalog items exist with whatever consumable items exist if none of the
keywords match (e.g. a non-English demo locale with different catalog
seed copy).
"""

from __future__ import annotations

from decimal import Decimal
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.catalog.models import TreatmentCatalogItem
from app.modules.inventory.models import InventoryItem

from .models import TreatmentConsumable

# catalog-name keyword -> [(inventory-item-name keyword, quantity, note)]
_LINKS: dict[str, list[tuple[str, Decimal, str | None]]] = {
    "composite": [
        ("Lidocaine 2% Cartridges", Decimal("1"), None),
        ("Nitrile Exam Gloves", Decimal("2"), "per pair"),
        ("Composite Resin A2 Syringe", Decimal("1"), None),
    ],
    "root canal": [
        ("Lidocaine 2% Cartridges", Decimal("2"), None),
        ("Gutta-Percha Points Assortment", Decimal("1"), None),
        ("Sodium Hypochlorite 5.25%", Decimal("1"), "irrigation"),
    ],
    "extraction": [
        ("Lidocaine 2% Cartridges", Decimal("2"), None),
        ("Nitrile Exam Gloves", Decimal("2"), "per pair"),
        ("Cotton Rolls", Decimal("2"), None),
    ],
    "cleaning": [
        ("Prophy Paste", Decimal("1"), None),
        ("Disposable Saliva Ejectors", Decimal("1"), None),
    ],
    "crown": [
        ("Alginate Impression Material", Decimal("1"), "impression"),
        ("Nitrile Exam Gloves", Decimal("2"), "per pair"),
    ],
}


async def seed_treatment_consumables_demo(db: AsyncSession, clinic_id: UUID) -> dict[str, int]:
    """Link a handful of catalog treatments to the consumables they use."""
    catalog_items = (
        (
            await db.execute(
                select(TreatmentCatalogItem).where(TreatmentCatalogItem.clinic_id == clinic_id)
            )
        )
        .scalars()
        .all()
    )
    inventory_items = (
        (await db.execute(select(InventoryItem).where(InventoryItem.clinic_id == clinic_id)))
        .scalars()
        .all()
    )

    if not catalog_items or not inventory_items:
        return {"links": 0}

    def catalog_name(item: TreatmentCatalogItem) -> str:
        return ((item.names or {}).get("en") or next(iter((item.names or {}).values()), "")).lower()

    created = 0
    linked_catalog_ids: set[UUID] = set()

    for keyword, consumable_specs in _LINKS.items():
        match = next((c for c in catalog_items if keyword in catalog_name(c)), None)
        if match is None or match.id in linked_catalog_ids:
            continue
        for item_keyword, qty, note in consumable_specs:
            inv_match = next(
                (i for i in inventory_items if item_keyword.lower() in i.name.lower()), None
            )
            if inv_match is None:
                continue
            db.add(
                TreatmentConsumable(
                    clinic_id=clinic_id,
                    catalog_item_id=match.id,
                    inventory_item_id=inv_match.id,
                    quantity=qty,
                    note=note,
                )
            )
            created += 1
        linked_catalog_ids.add(match.id)

    # Fallback for a non-English demo locale where none of the English
    # keywords matched any catalog item name: pair the first few catalog
    # items with a couple of generic consumables so the screen isn't empty.
    if created == 0:
        generic = [
            i for i in inventory_items if "glove" in i.name.lower() or "cotton" in i.name.lower()
        ]
        generic = generic or inventory_items[:2]
        for catalog_item in catalog_items[:5]:
            for inv_item in generic[:2]:
                db.add(
                    TreatmentConsumable(
                        clinic_id=clinic_id,
                        catalog_item_id=catalog_item.id,
                        inventory_item_id=inv_item.id,
                        quantity=Decimal("1"),
                    )
                )
                created += 1

    await db.flush()
    return {"links": created}
