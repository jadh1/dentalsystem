"""Demo data seed for the supplier_ratings module.

Only invoked by ``backend/scripts/seed_demo.py`` and only when the
``supplier_ratings`` module is ``installed`` in ``core_module``. Lives
inside the module so uninstalling supplier_ratings also removes this
seed code.

Must run after ``suppliers.seed`` (and ideally ``purchase_orders.seed``,
so the on-demand delivery/quality metrics this module computes have
real history to summarize) — it only queries rows by ``clinic_id``,
matching ``manifest.depends = ["contacts", "purchase_orders"]``.
"""

from __future__ import annotations

from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.contacts.models import Contact

from .models import SupplierReview

# (score, comment) cycled across suppliers for variety.
_REVIEWS: list[tuple[int, str]] = [
    (5, "Always responsive, confirms orders same day."),
    (4, "Good communication overall, occasional slow reply on weekends."),
    (3, "Average — sometimes takes a few days to confirm an order."),
    (5, "Excellent account rep, proactively flags backorders."),
    (2, "Hard to reach by phone, email is the only reliable channel."),
]


async def seed_supplier_ratings_demo(db: AsyncSession, clinic_id: UUID) -> dict[str, int]:
    """Seed one communication review for most active suppliers."""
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

    created = 0
    # Review every supplier but one, so the UI also shows an unrated vendor.
    for i, supplier in enumerate(suppliers[:-1] if len(suppliers) > 1 else suppliers):
        score, comment = _REVIEWS[i % len(_REVIEWS)]
        db.add(
            SupplierReview(
                clinic_id=clinic_id,
                supplier_id=supplier.id,
                score=score,
                comment=comment,
            )
        )
        created += 1

    await db.flush()
    return {"reviews": created}
