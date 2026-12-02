"""Scheduled jobs for the patient_timeline module (B15)."""

import logging

from app.database import async_session_maker

logger = logging.getLogger(__name__)


async def process_outbox_tick() -> None:
    """Scheduled tick: apply a batch of the durable-dispatch outbox.

    Thin wrapper around ``TimelineService.process_outbox`` that owns the
    DB session, same shape as ``notifications.tasks.dispatch_outbox``.
    """
    from app.modules.patient_timeline.service import TimelineService

    try:
        async with async_session_maker() as db:
            processed = await TimelineService.process_outbox(db)
            if processed:
                logger.debug("patient_timeline outbox tick processed %d row(s)", processed)
    except Exception as exc:  # noqa: BLE001
        logger.error("patient_timeline outbox tick failed: %s", exc, exc_info=True)
