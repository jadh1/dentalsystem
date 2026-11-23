"""Demo data seed for the payment_gateways module.

Only invoked by ``backend/scripts/seed_demo.py`` and only when the
``payment_gateways`` module is ``installed`` in ``core_module``. Lives
inside the module so uninstalling payment_gateways also removes this
seed code.

``PaymentRequest``/``GatewayRefundRequest`` are pure DB records of an
attempt — nothing here calls out to a real provider, so no gateway
credentials are needed to seed a plausible-looking history.
``provider_key="razorpay"`` is used as a realistic label (the only
provider module this repo ships); there is no FK tying it to an
installed provider, so this is safe even when ``razorpay`` itself isn't
installed in this demo. Refund requests are seeded in a non-terminal
``requested`` state only — completing one would require a real
``payments.Refund`` row, which this module never creates outside its
own ``complete()`` flow.
"""

from __future__ import annotations

import secrets
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.payments.models import Payment

from .constants import GatewayRefundState, PaymentRequestState
from .models import GatewayRefundRequest, PaymentRequest


async def seed_payment_gateways_demo(
    db: AsyncSession, clinic_id: UUID, created_by: UUID
) -> dict[str, int]:
    """Seed a handful of gateway payment/refund requests tied to existing
    demo payments. Returns a stats dict for the seed-demo summary."""
    stats = {"requests": 0, "succeeded": 0, "pending": 0, "failed": 0, "refund_requests": 0}

    payments = (
        (
            await db.execute(
                select(Payment).where(Payment.clinic_id == clinic_id).order_by(Payment.created_at)
            )
        )
        .scalars()
        .all()
    )
    if not payments:
        return stats

    now = datetime.now(UTC)

    def _ref() -> str:
        return f"pay_{secrets.token_hex(8)}"

    # A succeeded request linked to a real, already-collected Payment —
    # the realistic "this invoice was paid via the UPI link" case.
    succeeded_payment = payments[0]
    succeeded_request = PaymentRequest(
        id=uuid4(),
        clinic_id=clinic_id,
        patient_id=succeeded_payment.patient_id,
        provider_key="razorpay",
        requested_amount=succeeded_payment.amount,
        currency=succeeded_payment.currency,
        requested_method="upi",
        state=PaymentRequestState.SUCCEEDED,
        allocation_input=[],
        context={},
        idempotency_key=f"demo-{uuid4().hex}",
        provider_reference=_ref(),
        provider_payment_reference=_ref(),
        checkout_payload_snapshot={"upi_intent_url": "upi://pay?demo=1"},
        raw_status_snapshot={"status": "captured"},
        payment_id=succeeded_payment.id,
        expires_at=None,
        confirmed_at=now - timedelta(days=5),
        created_by=created_by,
        created_at=now - timedelta(days=5, minutes=4),
    )
    db.add(succeeded_request)
    stats["requests"] += 1
    stats["succeeded"] += 1

    # A still-open request awaiting the customer, and one that failed.
    db.add(
        PaymentRequest(
            id=uuid4(),
            clinic_id=clinic_id,
            patient_id=payments[min(1, len(payments) - 1)].patient_id,
            provider_key="razorpay",
            requested_amount=succeeded_payment.amount,
            currency=succeeded_payment.currency,
            requested_method="payment_link",
            state=PaymentRequestState.AWAITING_CUSTOMER_ACTION,
            allocation_input=[],
            context={},
            idempotency_key=f"demo-{uuid4().hex}",
            provider_reference=_ref(),
            checkout_payload_snapshot={"payment_link_url": "https://razorpay.com/demo-link"},
            expires_at=now + timedelta(hours=20),
            created_by=created_by,
            created_at=now - timedelta(hours=4),
        )
    )
    stats["requests"] += 1
    stats["pending"] += 1

    db.add(
        PaymentRequest(
            id=uuid4(),
            clinic_id=clinic_id,
            patient_id=payments[min(2, len(payments) - 1)].patient_id,
            provider_key="razorpay",
            requested_amount=succeeded_payment.amount,
            currency=succeeded_payment.currency,
            requested_method="card",
            state=PaymentRequestState.FAILED,
            allocation_input=[],
            context={},
            idempotency_key=f"demo-{uuid4().hex}",
            provider_reference=_ref(),
            failed_at=now - timedelta(days=1),
            error_code="card_declined",
            error_message="The card was declined by the issuing bank.",
            created_by=created_by,
            created_at=now - timedelta(days=1, minutes=10),
        )
    )
    stats["requests"] += 1
    stats["failed"] += 1

    await db.flush()

    # One outstanding refund request against the succeeded payment —
    # left in `requested` (non-terminal) so it never needs a real
    # `payments.Refund` row to exist.
    db.add(
        GatewayRefundRequest(
            id=uuid4(),
            clinic_id=clinic_id,
            payment_id=succeeded_payment.id,
            payment_request_id=succeeded_request.id,
            provider_key="razorpay",
            provider_payment_reference=succeeded_request.provider_payment_reference,
            requested_amount=succeeded_payment.amount,
            reason_code="treatment_cancelled",
            reason_note="Patient cancelled the follow-up session.",
            state=GatewayRefundState.REQUESTED,
            idempotency_key=f"demo-refund-{uuid4().hex}",
            requested_by=created_by,
            created_at=now - timedelta(hours=2),
        )
    )
    stats["refund_requests"] += 1

    await db.flush()
    return stats
