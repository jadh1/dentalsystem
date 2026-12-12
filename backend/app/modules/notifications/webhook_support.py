"""Shared helpers for provider webhook/suppression handling (SUB-A).

Kept in one small module so logic shared between the webhook route
(Task 3) and its reconciliation sweep (Task 5) has exactly one
definition — never two copies that can drift.
"""

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from .models import CommunicationMessage


def normalize_email_address(value: str) -> str:
    """The one normalization rule for suppression-list email addresses.

    Lower-cased and stripped so "Bounced@Example.COM" and
    "bounced@example.com" are recognized as the same suppression entry.
    """
    return value.strip().lower()


async def apply_delivery_status(
    db: AsyncSession, provider_message_id: str | None, new_status: str
) -> CommunicationMessage | None:
    """Resolve the clinic_id for ``record_delivery_status`` by looking up
    the message via ``provider_message_id`` first — a webhook payload
    carries no clinic context, so clinic identity is never decoded from
    it directly. Returns ``None`` when no matching message exists yet
    (the early-arrival race) — the caller decides what that means (Task
    3's route marks the event unapplied; Task 5's sweep leaves it
    pending or gives up)."""
    from .gateway import NotificationGateway

    if not provider_message_id:
        return None
    msg = (
        await db.execute(
            select(CommunicationMessage).where(
                CommunicationMessage.provider_message_id == provider_message_id
            )
        )
    ).scalar_one_or_none()
    if msg is None:
        return None
    return await NotificationGateway.record_delivery_status(
        db, msg.clinic_id, provider_message_id, new_status, commit=False
    )
