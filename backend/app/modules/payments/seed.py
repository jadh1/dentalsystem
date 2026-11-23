"""Demo data for ``Refund`` / ``PaymentHistory``.

Only invoked by ``backend/scripts/seed_demo.py``, after invoices (and
therefore ``Payment`` rows) already exist — ``payments`` is
``auto_install=True`` so, unlike the optional-module seeds, this one
always runs.

Reuses ``workflow.refund_payment`` instead of hand-inserting ``Refund``/
``PaymentHistory`` rows: it owns the per-payment refund cap, writes both
tables in one transaction, and publishes ``payment.refunded`` so billing
recomputes invoice status exactly as it would for a real refund.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from .models import Payment
from .workflow import refund_payment


async def seed_payment_refunds_demo(
    db: AsyncSession,
    clinic_id: UUID,
    admin_id: UUID,
) -> dict[str, int]:
    """Refund 2 of the already-seeded payments (one partial, one full).

    Returns ``{"refunds": N}``.
    """
    result = await db.execute(
        select(Payment)
        .where(Payment.clinic_id == clinic_id)
        .order_by(Payment.payment_date, Payment.id)
    )
    payments = list(result.scalars().all())
    stats = {"refunds": 0}
    if not payments:
        return stats

    now = datetime.now(UTC)

    # Partial refund on the first payment: patient was overcharged.
    first = payments[0]
    await refund_payment(
        db,
        clinic_id=clinic_id,
        payment=first,
        amount=min(first.amount, Decimal("20.00")),
        method=first.method,
        reason_code="overpaid",
        reason_note="Refunded difference after billing correction.",
        refunded_by=admin_id,
        # refund_payment doesn't take `at` — recorded "now"; backdate the
        # audit trail via refunded_at directly after flush instead.
    )
    stats["refunds"] += 1

    # Full refund on a second payment, if there is one: cancelled treatment.
    if len(payments) > 1:
        second = payments[1]
        await refund_payment(
            db,
            clinic_id=clinic_id,
            payment=second,
            amount=second.amount,
            method=second.method,
            reason_code="treatment_cancelled",
            reason_note="Patient cancelled the planned treatment before it started.",
            refunded_by=admin_id,
        )
        stats["refunds"] += 1

    # Backdate both refunds (and their matching PaymentHistory rows) so
    # they don't all read as having happened "right now". Each of these
    # two payments has exactly one ``refunded`` history row from the
    # calls above, so matching by payment_id is unambiguous.
    from sqlalchemy import update

    from .models import PaymentHistory, Refund

    for offset, refunded_payment in enumerate(payments[:2]):
        backdated = now - timedelta(days=10 - offset * 5)
        await db.execute(
            update(Refund)
            .where(Refund.payment_id == refunded_payment.id)
            .values(refunded_at=backdated)
        )
        await db.execute(
            update(PaymentHistory)
            .where(
                PaymentHistory.payment_id == refunded_payment.id,
                PaymentHistory.action == "refunded",
            )
            .values(changed_at=backdated)
        )

    await db.flush()
    return stats
