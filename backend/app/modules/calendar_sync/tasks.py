"""Scheduler-owned background job for calendar_sync.

Thin wrapper that owns its own DB session — same shape as
``integrations.tasks.dispatch_outbox`` / ``whatsapp_kapso.tasks.
process_staged_whatsapp_events``. Network I/O (the provider calls) happens
here, in the scheduler tick, never inside a request.
"""

import logging

from app.database import async_session_maker

logger = logging.getLogger(__name__)


async def dispatch_calendar_sync_outbox() -> None:
    """Scheduled tick: send a batch of due pending/failed calendar syncs."""
    from .service import CalendarSyncService

    try:
        async with async_session_maker() as db:
            attempted = await CalendarSyncService.dispatch_pending(db)
            if attempted:
                logger.debug(
                    "calendar_sync outbox dispatch tick processed %d mapping(s)", attempted
                )
    except Exception as exc:  # noqa: BLE001
        logger.error("calendar_sync outbox dispatch tick failed: %s", exc, exc_info=True)
