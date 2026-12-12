"""Durable reconciliation sweep for the webhook early-arrival race
(SUB-A task 5).

A webhook can arrive before our own ``send()`` call has persisted the
message's ``provider_message_id`` — Task 3's route saves such an event
with ``applied=False`` rather than dropping it. This sweep retries those
rows; one that stays unresolved past ``give_up_after_minutes`` is a
genuine problem (our own send crashed before persisting the id at all),
not routine latency, and is flagged for manual review rather than
retried forever silently.
"""

import logging
from datetime import UTC, datetime, timedelta

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from .models import EmailWebhookEvent
from .webhook_support import apply_delivery_status

logger = logging.getLogger(__name__)

_GIVE_UP_PENDING_REASON = "give_up_communication_message_never_found"
_EARLY_ARRIVAL_PENDING_REASON = "communication_message_not_found"


async def reconcile_pending_webhook_events(
    db: AsyncSession, limit: int = 100, give_up_after_minutes: int = 60
) -> dict[str, int]:
    """Retry unapplied `EmailWebhookEvent` rows; give up on stale ones.

    Returns ``{"applied": N, "still_pending": N, "given_up": N}``. Only
    rows with `pending_reason == "communication_message_not_found"` are
    retried — a row already flagged `_GIVE_UP_PENDING_REASON` has already
    been dispositioned and must never be silently retried again (it is
    surfaced for manual review, not for this sweep to keep polling).
    """
    cutoff = datetime.now(UTC) - timedelta(minutes=give_up_after_minutes)

    rows = (
        (
            await db.execute(
                select(EmailWebhookEvent)
                .where(
                    EmailWebhookEvent.applied.is_(False),
                    EmailWebhookEvent.pending_reason == _EARLY_ARRIVAL_PENDING_REASON,
                )
                .limit(limit)
            )
        )
        .scalars()
        .all()
    )

    counts = {"applied": 0, "still_pending": 0, "given_up": 0}

    for event in rows:
        email_id = (
            event.raw_payload.get("data", {}).get("email_id")
            if isinstance(event.raw_payload, dict)
            else None
        )
        msg = await apply_delivery_status(db, email_id, _status_for(event.event_type))
        if msg is not None:
            event.applied = True
            event.applied_at = datetime.now(UTC)
            counts["applied"] += 1
        elif event.received_at < cutoff:
            event.pending_reason = _GIVE_UP_PENDING_REASON
            logger.warning(
                "Giving up on webhook event %s (type=%s, received_at=%s): "
                "referenced CommunicationMessage was never found within %d minutes",
                event.event_id,
                event.event_type,
                event.received_at,
                give_up_after_minutes,
            )
            counts["given_up"] += 1
        else:
            counts["still_pending"] += 1

    await db.commit()
    return counts


def _status_for(event_type: str) -> str:
    """Map a webhook event_type back to the record_delivery_status value
    Task 3's route would have applied, for this sweep's own retry."""
    return {
        "email.delivered": "delivered",
        "email.opened": "delivered",
        "email.bounced": "bounced",
        "email.complained": "complained",
    }.get(event_type, "delivered")
