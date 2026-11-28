"""Demo data seed for the supplier_items module.

Only invoked by ``backend/scripts/seed_demo.py`` and only when the
``supplier_items`` module is ``installed`` in ``core_module``. Lives
inside the module so uninstalling supplier_items also removes this
seed code.

Must run after ``suppliers.seed`` and ``inventory.seed`` — it only
queries their rows by ``clinic_id``, never imports seed data from
either sibling module directly (matches ``manifest.depends`` on both).
"""

from __future__ import annotations

import random
from decimal import Decimal
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.contacts.models import Contact
from app.modules.inventory.models import InventoryItem

from .models import SupplierItem


async def seed_supplier_items_demo(db: AsyncSession, clinic_id: UUID) -> dict[str, int]:
    """Link each active supplier to a handful of inventory items it sources."""
    rng = random.Random(42)  # deterministic across re-runs

    suppliers = (
        (
            await db.execute(
                select(Contact).where(
                    Contact.clinic_id == clinic_id,
                    Contact.contact_type == "supplier",
                    Contact.is_active.is_(True),
                )
            )
        )
        .scalars()
        .all()
    )
    items = (
        (await db.execute(select(InventoryItem).where(InventoryItem.clinic_id == clinic_id)))
        .scalars()
        .all()
    )

    if not suppliers or not items:
        return {"links": 0}

    created = 0
    for i, supplier in enumerate(suppliers):
        # Each supplier sources 3-6 items, staggered so no two suppliers
        # claim the exact same bundle.
        count = rng.randint(3, 6)
        offset = (i * 3) % len(items)
        picked = [items[(offset + j) % len(items)] for j in range(count)]
        seen_item_ids = set()
        for item in picked:
            if item.id in seen_item_ids:
                continue
            seen_item_ids.add(item.id)
            base_cost = item.unit_cost or Decimal("10.00")
            # This supplier's quote varies ±15% around the item's own cost
            # so prices aren't suspiciously identical across vendors.
            variance = Decimal(str(rng.uniform(0.85, 1.15))).quantize(Decimal("0.01"))
            db.add(
                SupplierItem(
                    clinic_id=clinic_id,
                    supplier_id=supplier.id,
                    inventory_item_id=item.id,
                    supplier_sku=f"{supplier.name[:3].upper()}-{item.id.hex[:6].upper()}",
                    price=(base_cost * variance).quantize(Decimal("0.01")),
                    is_active=True,
                )
            )
            created += 1

    await db.flush()
    return {"links": created}
