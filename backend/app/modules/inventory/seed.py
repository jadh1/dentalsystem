"""Demo data seed for the inventory module.

Only invoked by ``backend/scripts/seed_demo.py`` and only when the
``inventory`` module is ``installed`` in ``core_module``. Lives inside
the module so uninstalling inventory also removes this seed code.

Stock changes normally go through ``InventoryService.apply_movement``
(the single write path, row-locked). Seeding bypasses it on purpose —
there is no concurrency at seed time — but keeps every ``StockMovement``
in sync with the item's final ``stock_quantity`` so the ledger reads
as a real, self-consistent history rather than a shortcut.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from .models import InventoryItem, StockMovement

# (name, category, unit, opening_stock, min_quantity, unit_cost)
_ITEMS: list[tuple[str, str, str, Decimal, Decimal, Decimal]] = [
    (
        "Nitrile Exam Gloves (M)",
        "consumables",
        "box",
        Decimal("40"),
        Decimal("10"),
        Decimal("8.50"),
    ),
    ("Nitrile Exam Gloves (L)", "consumables", "box", Decimal("6"), Decimal("10"), Decimal("8.50")),
    (
        "Lidocaine 2% Cartridges",
        "consumables",
        "box",
        Decimal("15"),
        Decimal("5"),
        Decimal("22.00"),
    ),
    (
        "Composite Resin A2 Syringe",
        "consumables",
        "unit",
        Decimal("12"),
        Decimal("4"),
        Decimal("45.00"),
    ),
    (
        "Composite Resin A3 Syringe",
        "consumables",
        "unit",
        Decimal("3"),
        Decimal("4"),
        Decimal("45.00"),
    ),
    (
        "Alginate Impression Material",
        "consumables",
        "bag",
        Decimal("8"),
        Decimal("3"),
        Decimal("18.00"),
    ),
    (
        "Dental Burs — Diamond Assortment",
        "consumables",
        "pack",
        Decimal("20"),
        Decimal("5"),
        Decimal("30.00"),
    ),
    ("Prophy Paste — Mint", "consumables", "tub", Decimal("9"), Decimal("3"), Decimal("12.00")),
    ("Cotton Rolls", "consumables", "bag", Decimal("25"), Decimal("8"), Decimal("4.00")),
    ("Surgical Masks", "consumables", "box", Decimal("18"), Decimal("6"), Decimal("9.00")),
    (
        "Sodium Hypochlorite 5.25%",
        "consumables",
        "bottle",
        Decimal("2"),
        Decimal("4"),
        Decimal("11.00"),
    ),
    (
        "Gutta-Percha Points Assortment",
        "consumables",
        "box",
        Decimal("7"),
        Decimal("3"),
        Decimal("16.00"),
    ),
    ("Fluoride Varnish", "consumables", "box", Decimal("5"), Decimal("3"), Decimal("20.00")),
    (
        "Disposable Saliva Ejectors",
        "consumables",
        "bag",
        Decimal("30"),
        Decimal("10"),
        Decimal("6.00"),
    ),
    (
        "Autoclave Sterilization Pouches",
        "consumables",
        "box",
        Decimal("14"),
        Decimal("5"),
        Decimal("13.50"),
    ),
    (
        "Dental Chair Barrier Sleeves",
        "consumables",
        "roll",
        Decimal("4"),
        Decimal("4"),
        Decimal("7.00"),
    ),
    ("Intraoral Camera", "equipment", "unit", Decimal("2"), Decimal("1"), Decimal("450.00")),
    ("Curing Light", "equipment", "unit", Decimal("3"), Decimal("1"), Decimal("320.00")),
    ("Ultrasonic Scaler Tips", "equipment", "unit", Decimal("6"), Decimal("2"), Decimal("55.00")),
    (
        "Printer Paper (invoices/receipts)",
        "office",
        "ream",
        Decimal("10"),
        Decimal("3"),
        Decimal("5.00"),
    ),
]


async def seed_inventory_demo(
    db: AsyncSession, clinic_id: UUID, created_by: UUID
) -> dict[str, int]:
    """Seed stock items + a short, realistic movement history per item."""
    now = datetime.now(UTC)
    items_created = 0
    movements_created = 0

    for name, category, unit, target_stock, min_qty, unit_cost in _ITEMS:
        # The table's quantity is today's on-hand stock. The ledger tells a
        # consistent story leading up to it: a larger opening delivery,
        # then routine consumption bringing it down to that exact figure —
        # items at/under their min_quantity read as a natural "running low"
        # state, not a number picked independently of the history below it.
        consumed = (target_stock * Decimal("0.4")).quantize(Decimal("0.01"))
        opening_delivery = target_stock + consumed

        item = InventoryItem(
            clinic_id=clinic_id,
            name=name,
            category=category,
            unit=unit,
            stock_quantity=target_stock,
            min_quantity=min_qty,
            unit_cost=unit_cost,
            is_active=True,
            created_by=created_by,
        )
        db.add(item)
        await db.flush()
        items_created += 1

        db.add(
            StockMovement(
                clinic_id=clinic_id,
                inventory_item_id=item.id,
                delta=opening_delivery,
                reason="initial",
                note="Opening stock",
                created_by=created_by,
                created_at=now - timedelta(days=45),
            )
        )
        movements_created += 1

        if consumed > 0:
            db.add(
                StockMovement(
                    clinic_id=clinic_id,
                    inventory_item_id=item.id,
                    delta=-consumed,
                    reason="consumption",
                    note="Routine use",
                    created_by=None,
                    created_at=now - timedelta(days=20),
                )
            )
            movements_created += 1

    await db.flush()
    return {"items": items_created, "movements": movements_created}
