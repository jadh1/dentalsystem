"""Scheduler-owned background jobs for whatsapp_kapso.

Thin wrappers that own their own DB session, mirroring
``notifications.tasks.dispatch_outbox`` — a job function takes no
arguments, opens its own session, and isolates tick-level failures so one
bad tick never kills the scheduler.
"""

import logging

from app.database import async_session_maker

logger = logging.getLogger(__name__)


async def process_staged_whatsapp_events() -> None:
    """Scheduled tick: drain due staged inbound webhook events.

    The sole authoritative business-processing path (cutover complete —
    ``router.webhook`` only durably stages; it no longer calls the
    retired synchronous ``_process_event``). A tick-level failure here
    is caught and logged, never propagated: one bad tick must not kill
    the scheduler, and a row left ``pending``/``failed`` is safely
    retried by the next tick (or by any other application instance's
    own tick — see ``KapsoService.process_staged_events``'s own
    ``FOR UPDATE SKIP LOCKED`` docstring).
    """
    from .service import KapsoService

    try:
        async with async_session_maker() as db:
            processed = await KapsoService.process_staged_events(db)
            if processed:
                logger.debug("whatsapp_kapso inbound-staging tick processed %d event(s)", processed)
    except Exception as exc:  # noqa: BLE001
        logger.error("whatsapp_kapso inbound-staging tick failed: %s", exc, exc_info=True)


async def process_staged_whatsapp_platform_events() -> None:
    """Scheduled tick: drain due staged central-onboarding platform events
    (phone number created/disconnected/reconnected, account health). Same
    isolation contract as ``process_staged_whatsapp_events`` above — a
    tick-level failure is caught and logged, never propagated."""
    from .service import KapsoService

    try:
        async with async_session_maker() as db:
            processed = await KapsoService.process_staged_platform_events(db)
            if processed:
                logger.debug("whatsapp_kapso platform-event tick processed %d event(s)", processed)
    except Exception as exc:  # noqa: BLE001
        logger.error("whatsapp_kapso platform-event tick failed: %s", exc, exc_info=True)


async def reconcile_whatsapp_kapso_onboarding() -> None:
    """Scheduled tick: catch an onboarding session that never reported
    back via webhook (see ``KapsoService.reconcile_pending_onboarding``'s
    own docstring for exactly what this does and does not handle). Same
    isolation contract as every other job in this file — a tick-level
    failure is caught and logged, never propagated."""
    from .service import KapsoService

    try:
        async with async_session_maker() as db:
            reconciled = await KapsoService.reconcile_pending_onboarding(db)
            if reconciled:
                logger.info(
                    "whatsapp_kapso onboarding-reconciliation tick updated %d clinic(s)",
                    reconciled,
                )
    except Exception as exc:  # noqa: BLE001
        logger.error("whatsapp_kapso onboarding-reconciliation tick failed: %s", exc, exc_info=True)


async def auto_provision_whatsapp_kapso_templates() -> None:
    """Scheduled tick: provision registry templates for any clinic newly
    connected since the last tick (see ``KapsoService
    .auto_provision_newly_connected``'s own docstring — a no-op whenever
    ``WHATSAPP_KAPSO_AUTO_PROVISION_TEMPLATES`` is off, the default).
    Same isolation contract as every other job in this file."""
    from .service import KapsoService

    try:
        async with async_session_maker() as db:
            processed = await KapsoService.auto_provision_newly_connected(db)
            if processed:
                logger.info(
                    "whatsapp_kapso auto-provisioning tick processed %d clinic(s)", processed
                )
    except Exception as exc:  # noqa: BLE001
        logger.error("whatsapp_kapso auto-provisioning tick failed: %s", exc, exc_info=True)


async def sync_and_activate_whatsapp_kapso_templates() -> None:
    """Scheduled tick: Phase 5's approval-driven activation + approval
    reconciliation (see ``KapsoService
    .sync_and_activate_registry_templates``'s own docstring). Unlike
    ``auto_provision_whatsapp_kapso_templates``, this one is NOT gated by
    ``WHATSAPP_KAPSO_AUTO_PROVISION_TEMPLATES`` — it only ever re-syncs
    and re-mirrors templates that already exist (created either by a
    human via the pre-existing ``POST /templates/sync`` + manual mapping,
    or by Phase 4's provisioning once that flag is explicitly turned on);
    it never submits anything new to Meta, so there is nothing for that
    flag to gate here. Same isolation contract as every other job in
    this file."""
    from .service import KapsoService

    try:
        async with async_session_maker() as db:
            processed = await KapsoService.sync_and_activate_registry_templates(db)
            if processed:
                logger.debug(
                    "whatsapp_kapso approval-reconciliation tick processed %d clinic(s)",
                    processed,
                )
    except Exception as exc:  # noqa: BLE001
        logger.error("whatsapp_kapso approval-reconciliation tick failed: %s", exc, exc_info=True)


async def purge_whatsapp_kapso_inbound_events() -> None:
    """Scheduled tick: redact raw payloads on old, fully-processed staged
    events (see ``KapsoService.purge_processed_inbound_events`` for the
    retention policy itself — this is just the scheduler-owned session
    wrapper, mirroring every other job in this file)."""
    from .service import KapsoService

    try:
        async with async_session_maker() as db:
            redacted = await KapsoService.purge_processed_inbound_events(db)
            if redacted:
                logger.info("whatsapp_kapso inbound-events retention redacted %d row(s)", redacted)
    except Exception as exc:  # noqa: BLE001
        logger.error("whatsapp_kapso inbound-events retention tick failed: %s", exc, exc_info=True)


async def process_staged_whatsapp_shared_sender_events() -> None:
    """Scheduled tick: attribute-or-quarantine staged shared-sender
    inbound events (GitHub #389). Same isolation contract as
    ``process_staged_whatsapp_events`` above — a tick-level failure is
    caught and logged, never propagated. Safe to run even when the
    shared sender has never been activated: with no platform number
    registered, nothing is ever staged, so this simply finds zero rows
    every tick."""
    from . import shared_sender

    try:
        async with async_session_maker() as db:
            processed = await shared_sender.process_staged_events(db)
            if processed:
                logger.debug(
                    "whatsapp_kapso shared-sender inbound-staging tick processed %d event(s)",
                    processed,
                )
    except Exception as exc:  # noqa: BLE001
        logger.error(
            "whatsapp_kapso shared-sender inbound-staging tick failed: %s", exc, exc_info=True
        )
