"""Demo data seed for the payroll module.

Only invoked by ``backend/scripts/seed_demo.py`` and only when the
``payroll`` module is ``installed`` in ``core_module``. Lives inside
the module so uninstalling payroll also removes this seed code.

Bank/tax fields are left unset — they are write-only encrypted secrets
(see models.py's module docstring) and a demo clinic has no real ones
to store; the masked profile view renders correctly either way
(``has_bank_account=False`` etc).
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from .models import PayrollEntry, PayrollPeriod, PayrollProfile

# (role_key, monthly base amount EUR)
_PROFILES = (
    ("admin", Decimal("3200.00")),
    ("dentist", Decimal("4500.00")),
    ("hygienist", Decimal("2400.00")),
    ("assistant", Decimal("2000.00")),
    ("receptionist", Decimal("1900.00")),
)

# Flat simplified deduction rate used only to make demo numbers look
# internally consistent (gross - deductions == net) — not a real tax model.
_DEDUCTION_RATE = Decimal("0.21")


def _prev_month(d: date, months_back: int) -> tuple[int, int]:
    total = d.year * 12 + (d.month - 1) - months_back
    year, month0 = divmod(total, 12)
    return year, month0 + 1


async def seed_payroll_demo(
    db: AsyncSession,
    clinic_id: UUID,
    admin_id: UUID,
    dentist_id: UUID,
    hygienist_id: UUID,
    assistant_id: UUID,
    receptionist_id: UUID,
) -> dict[str, int]:
    """Create a payroll profile per staff member + 3 periods (2 settled,
    1 open draft with no entries yet — the realistic "not processed"
    state for the current month).

    Returns ``{"profiles": N, "periods": N, "entries": N}``.
    """
    users = {
        "admin": admin_id,
        "dentist": dentist_id,
        "hygienist": hygienist_id,
        "assistant": assistant_id,
        "receptionist": receptionist_id,
    }
    stats = {"profiles": 0, "periods": 0, "entries": 0}

    base_amounts: dict[UUID, Decimal] = {}
    for role_key, base_amount in _PROFILES:
        user_id = users[role_key]
        base_amounts[user_id] = base_amount
        db.add(
            PayrollProfile(
                clinic_id=clinic_id,
                user_id=user_id,
                payment_type="monthly",
                base_amount=base_amount,
                currency="EUR",
                is_active=True,
            )
        )
        stats["profiles"] += 1
    await db.flush()

    today = date.today()
    period_specs = (
        (2, "paid"),
        (1, "closed"),
        (0, "draft"),
    )
    for months_back, status in period_specs:
        year, month = _prev_month(today, months_back)
        period = PayrollPeriod(
            clinic_id=clinic_id,
            month=f"{year:04d}-{month:02d}",
            status=status,
        )
        db.add(period)
        await db.flush()
        stats["periods"] += 1

        if status == "draft":
            continue  # Not processed yet — the realistic empty-draft state.

        for user_id, base_amount in base_amounts.items():
            deductions = (base_amount * _DEDUCTION_RATE).quantize(Decimal("0.01"))
            db.add(
                PayrollEntry(
                    clinic_id=clinic_id,
                    period_id=period.id,
                    user_id=user_id,
                    gross=base_amount,
                    deductions=deductions,
                    net=base_amount - deductions,
                )
            )
            stats["entries"] += 1

    await db.flush()
    return stats
