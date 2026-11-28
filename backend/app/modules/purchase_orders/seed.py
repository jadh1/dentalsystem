"""Demo data seed for the purchase_orders module.

Only invoked by ``backend/scripts/seed_demo.py`` and only when the
``purchase_orders`` module is ``installed`` in ``core_module``. Lives
inside the module so uninstalling purchase_orders also removes this
seed code.

Must run after ``suppliers.seed``, ``inventory.seed`` and
``supplier_items.seed`` — it only queries their rows by ``clinic_id``,
matching ``manifest.depends = ["contacts", "inventory", "suppliers"]``.

Receiving normally goes through ``InventoryService.apply_movement`` so
the stock ledger and ``InventoryItem.stock_quantity`` move together in
one row-locked transaction (see purchase_orders' own receive endpoint).
This seed mirrors that *outcome* directly — bump the item and append a
matching ``StockMovement`` — without calling the HTTP service, since
there is no concurrency at seed time and no request-scoped context to
satisfy. Every "received" quantity here has a matching ledger row so
the inventory movement history and the PO receipt history agree.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.contacts.models import Contact
from app.modules.inventory.models import InventoryItem, StockMovement
from app.modules.supplier_items.models import SupplierItem

from .models import PurchaseOrder, PurchaseOrderLine, PurchaseReceipt, PurchaseReceiptLine


async def seed_purchase_orders_demo(
    db: AsyncSession, clinic_id: UUID, created_by: UUID
) -> dict[str, int]:
    """Seed purchase orders spanning the full status lifecycle, with receipts
    (and matching inventory stock movements) for confirmed/received ones."""
    now = datetime.now(UTC)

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
    links_by_supplier: dict[UUID, list[SupplierItem]] = {}
    for link in (
        (
            await db.execute(
                select(SupplierItem).where(
                    SupplierItem.clinic_id == clinic_id, SupplierItem.is_active.is_(True)
                )
            )
        )
        .scalars()
        .all()
    ):
        links_by_supplier.setdefault(link.supplier_id, []).append(link)

    items_by_id = {
        item.id: item
        for item in (
            await db.execute(select(InventoryItem).where(InventoryItem.clinic_id == clinic_id))
        )
        .scalars()
        .all()
    }

    suppliers = [s for s in suppliers if links_by_supplier.get(s.id)]
    if not suppliers:
        return {"orders": 0, "lines": 0, "receipts": 0, "receipt_lines": 0, "stock_movements": 0}

    stats = {"orders": 0, "lines": 0, "receipts": 0, "receipt_lines": 0, "stock_movements": 0}

    def pick_supplier(i: int) -> Contact:
        return suppliers[i % len(suppliers)]

    def make_lines(po: PurchaseOrder, supplier: Contact, n: int) -> list[PurchaseOrderLine]:
        links = links_by_supplier[supplier.id][:n]
        lines = []
        for link in links:
            qty = Decimal("10")
            line = PurchaseOrderLine(
                clinic_id=clinic_id,
                purchase_order_id=po.id,
                inventory_item_id=link.inventory_item_id,
                quantity_ordered=qty,
                unit_price=link.price or items_by_id[link.inventory_item_id].unit_cost,
            )
            db.add(line)
            lines.append(line)
        stats["lines"] += len(lines)
        return lines

    async def receive_fully(
        po: PurchaseOrder, lines: list[PurchaseOrderLine], days_ago: int
    ) -> None:
        receipt = PurchaseReceipt(
            clinic_id=clinic_id,
            purchase_order_id=po.id,
            received_at=now - timedelta(days=days_ago),
            received_by=created_by,
        )
        db.add(receipt)
        await db.flush()
        stats["receipts"] += 1

        for line in lines:
            db.add(
                PurchaseReceiptLine(
                    clinic_id=clinic_id,
                    receipt_id=receipt.id,
                    purchase_order_line_id=line.id,
                    quantity_received=line.quantity_ordered,
                    quality="good",
                )
            )
            stats["receipt_lines"] += 1
            line.quantity_received = line.quantity_ordered

            item = items_by_id[line.inventory_item_id]
            item.stock_quantity = item.stock_quantity + line.quantity_ordered
            db.add(
                StockMovement(
                    clinic_id=clinic_id,
                    inventory_item_id=item.id,
                    delta=line.quantity_ordered,
                    reason="purchase_receipt",
                    note=f"Received against PO {po.id}",
                    reference_type="purchase_receipt",
                    reference_id=receipt.id,
                    created_by=created_by,
                    created_at=now - timedelta(days=days_ago),
                )
            )
            stats["stock_movements"] += 1

        po.received_at = now - timedelta(days=days_ago)

    async def receive_partial_with_rejects(
        po: PurchaseOrder, lines: list[PurchaseOrderLine], days_ago: int
    ) -> None:
        """First line: a mix of good + rejected units, line stays open
        (quantity_received < quantity_ordered) — the PO is not promoted to
        ``received``; it stays ``confirmed`` until a replacement delivery."""
        receipt = PurchaseReceipt(
            clinic_id=clinic_id,
            purchase_order_id=po.id,
            received_at=now - timedelta(days=days_ago),
            received_by=created_by,
        )
        db.add(receipt)
        await db.flush()
        stats["receipts"] += 1

        for idx, line in enumerate(lines):
            if idx == 0:
                good = (line.quantity_ordered * Decimal("0.6")).quantize(Decimal("0.01"))
                rejected = Decimal("2")
                db.add(
                    PurchaseReceiptLine(
                        clinic_id=clinic_id,
                        receipt_id=receipt.id,
                        purchase_order_line_id=line.id,
                        quantity_received=good,
                        quality="good",
                    )
                )
                db.add(
                    PurchaseReceiptLine(
                        clinic_id=clinic_id,
                        receipt_id=receipt.id,
                        purchase_order_line_id=line.id,
                        quantity_received=rejected,
                        quality="rejected",
                    )
                )
                stats["receipt_lines"] += 2
                line.quantity_received = good

                item = items_by_id[line.inventory_item_id]
                item.stock_quantity = item.stock_quantity + good
                db.add(
                    StockMovement(
                        clinic_id=clinic_id,
                        inventory_item_id=item.id,
                        delta=good,
                        reason="purchase_receipt",
                        note=f"Partial receipt against PO {po.id} (some units rejected)",
                        reference_type="purchase_receipt",
                        reference_id=receipt.id,
                        created_by=created_by,
                        created_at=now - timedelta(days=days_ago),
                    )
                )
                stats["stock_movements"] += 1
            # Remaining lines on this order are left unreceived — the order
            # is still waiting on the rest of the delivery.

    # --- 2 draft -------------------------------------------------------
    for i in range(2):
        supplier = pick_supplier(i)
        po = PurchaseOrder(
            clinic_id=clinic_id,
            supplier_id=supplier.id,
            status="draft",
            expected_date=(now + timedelta(days=10 + i)).date(),
            notes="Awaiting review before sending to supplier.",
            created_by=created_by,
        )
        db.add(po)
        await db.flush()
        make_lines(po, supplier, 3)
        stats["orders"] += 1

    # --- 2 sent ----------------------------------------------------------
    for i in range(2):
        supplier = pick_supplier(i + 2)
        po = PurchaseOrder(
            clinic_id=clinic_id,
            supplier_id=supplier.id,
            status="sent",
            expected_date=(now + timedelta(days=5 + i)).date(),
            notes="Sent to supplier, awaiting confirmation.",
            created_by=created_by,
        )
        db.add(po)
        await db.flush()
        make_lines(po, supplier, 4)
        stats["orders"] += 1

    # --- 2 confirmed, one with a partial/rejected receipt ----------------
    supplier = pick_supplier(4)
    po_confirmed_open = PurchaseOrder(
        clinic_id=clinic_id,
        supplier_id=supplier.id,
        status="confirmed",
        expected_date=(now + timedelta(days=3)).date(),
        notes="Confirmed by supplier, delivery pending.",
        created_by=created_by,
    )
    db.add(po_confirmed_open)
    await db.flush()
    make_lines(po_confirmed_open, supplier, 3)
    stats["orders"] += 1

    supplier = pick_supplier(5)
    po_confirmed_partial = PurchaseOrder(
        clinic_id=clinic_id,
        supplier_id=supplier.id,
        status="confirmed",
        expected_date=(now - timedelta(days=2)).date(),
        notes="Partial delivery received; remainder on backorder.",
        created_by=created_by,
    )
    db.add(po_confirmed_partial)
    await db.flush()
    lines = make_lines(po_confirmed_partial, supplier, 3)
    await db.flush()
    await receive_partial_with_rejects(po_confirmed_partial, lines, days_ago=4)
    stats["orders"] += 1

    # --- 3 received, fully --------------------------------------------
    for i, days_ago in enumerate((60, 35, 12)):
        supplier = pick_supplier(i + 6)
        po = PurchaseOrder(
            clinic_id=clinic_id,
            supplier_id=supplier.id,
            status="received",
            expected_date=(now - timedelta(days=days_ago + 2)).date(),
            notes=None,
            created_by=created_by,
        )
        db.add(po)
        await db.flush()
        lines = make_lines(po, supplier, 3)
        await db.flush()
        await receive_fully(po, lines, days_ago=days_ago)
        stats["orders"] += 1

    # --- 1 cancelled -------------------------------------------------
    supplier = pick_supplier(0)
    po_cancelled = PurchaseOrder(
        clinic_id=clinic_id,
        supplier_id=supplier.id,
        status="cancelled",
        expected_date=(now - timedelta(days=30)).date(),
        notes="Cancelled — found a better price elsewhere.",
        created_by=created_by,
    )
    db.add(po_cancelled)
    await db.flush()
    make_lines(po_cancelled, supplier, 2)
    stats["orders"] += 1

    await db.flush()
    return stats
