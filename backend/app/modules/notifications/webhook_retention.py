"""Webhook payload retention policy (SUB-A task 9).

``email_webhook_events.raw_payload`` carries a provider's full webhook
envelope, which includes the recipient's email address — a privacy
liability if retained indefinitely. ``retention_days=90`` is this plan's
own proposed default, not sourced from an existing documented data-
retention policy; flagged for the coordinator to confirm or override.
"""

import logging
from datetime import UTC, datetime, timedelta

from sqlalchemy import delete
from sqlalchemy.ext.asyncio import AsyncSession

from .models import EmailWebhookEvent

logger = logging.getLogger(__name__)

DEFAULT_RETENTION_DAYS = 90


async def purge_expired_webhook_events(
    db: AsyncSession, retention_days: int = DEFAULT_RETENTION_DAYS
) -> int:
    """Delete `email_webhook_events` rows older than `retention_days`.

    Applied uniformly regardless of `applied`/`pending_reason` — an
    unresolved row past the reconciliation sweep's own give-up window
    (Task 5) has already been durably flagged for manual review by
    then; retaining the raw payload indefinitely beyond this window adds
    privacy liability without adding diagnostic value a human hasn't
    already been alerted to.
    """
    cutoff = datetime.now(UTC) - timedelta(days=retention_days)
    result = await db.execute(
        delete(EmailWebhookEvent).where(EmailWebhookEvent.received_at < cutoff)
    )
    await db.commit()
    deleted = result.rowcount or 0
    if deleted:
        logger.info(f"Purged {deleted} expired webhook event(s) older than {retention_days} days")
    return deleted
