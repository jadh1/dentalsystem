"""Demo data seed for the expenses module.

Only invoked by ``backend/scripts/seed_demo.py`` and only when the
``expenses`` module is ``installed`` in ``core_module``. Lives inside
the module so uninstalling expenses also removes this seed code.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from .models import Expense

# (category, amount, description, months_ago, day)
_EXPENSES: tuple[tuple[str, str, str, int, int], ...] = (
    ("rent", "2200.00", "Monthly clinic rent", 2, 1),
    ("rent", "2200.00", "Monthly clinic rent", 1, 1),
    ("rent", "2200.00", "Monthly clinic rent", 0, 1),
    ("utilities", "180.50", "Electricity bill", 2, 5),
    ("utilities", "165.00", "Electricity bill", 1, 5),
    ("utilities", "172.30", "Electricity bill", 0, 5),
    ("utilities", "60.00", "Water bill", 1, 10),
    ("salaries", "9800.00", "Staff payroll", 2, 28),
    ("salaries", "9800.00", "Staff payroll", 1, 28),
    ("salaries", "9800.00", "Staff payroll", 0, 28),
    ("supplies", "340.75", "Gloves, masks and disposables restock", 1, 12),
    ("supplies", "512.40", "Composite resin and anesthetic cartridges", 0, 8),
    ("equipment", "1250.00", "Autoclave maintenance and parts", 1, 20),
    ("equipment", "3200.00", "New intraoral camera", 0, 15),
    ("insurance", "410.00", "Clinic liability insurance (quarterly)", 2, 3),
    ("maintenance", "95.00", "Dental chair servicing", 0, 22),
    ("other", "75.00", "Office supplies and stationery", 0, 18),
)


def _expense_date(months_ago: int, day: int) -> date:
    today = date.today()
    month = today.month - months_ago
    year = today.year
    while month <= 0:
        month += 12
        year -= 1
    return date(year, month, min(day, 28))


async def seed_expenses_demo(db: AsyncSession, clinic_id: UUID, created_by: UUID) -> dict[str, int]:
    """Seed ~17 expenses spread over the last 3 months across every category.

    Returns ``{"expenses": N}``.
    """
    count = 0
    for category, amount, description, months_ago, day in _EXPENSES:
        db.add(
            Expense(
                clinic_id=clinic_id,
                category=category,
                amount=Decimal(amount),
                expense_date=_expense_date(months_ago, day),
                description=description,
                created_by=created_by,
            )
        )
        count += 1
    await db.flush()
    return {"expenses": count}
