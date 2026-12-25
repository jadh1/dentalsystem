"""Background tasks for the notifications module.

Contains scheduled jobs for automated notifications like
appointment reminders.
"""

import logging
from datetime import UTC, datetime, timedelta
from uuid import UUID

from fastapi import HTTPException
from sqlalchemy import and_, select
from sqlalchemy.orm import selectinload

from app.config import settings as app_settings
from app.database import async_session_maker

logger = logging.getLogger(__name__)


def _reminder_checkin_url(appointment, clinic) -> str | None:
    """Day-valid reminder check-in link for the sweep (ADR 0037).

    Mints a ``source=reminder`` token living until the end of the
    appointment's clinic-local day and returns its patient-facing URL.
    Returns None (and logs) when no public origin is configured, so a
    missing ALLOWED_ORIGINS degrades to a link-less reminder instead of
    failing the whole sweep.
    """
    from app.core.utils.dates import as_utc, effective_timezone
    from app.modules.agenda.checkin import build_checkin_url, mint_checkin_token
    from app.modules.agenda.tz import safe_zone

    try:
        tz = safe_zone(effective_timezone(clinic) if clinic else None)
        now_utc = datetime.now(UTC)
        start_utc = as_utc(appointment.start_time, tz)
        day_end_local = start_utc.astimezone(tz).replace(
            hour=23, minute=59, second=59, microsecond=0
        )
        ttl_minutes = max(60, int((day_end_local.astimezone(UTC) - now_utc).total_seconds() // 60))
        token, _ = mint_checkin_token(
            appointment.id, appointment.clinic_id, source="reminder", ttl_minutes=ttl_minutes
        )
        return build_checkin_url(token)
    except HTTPException:
        # No public origin configured: link-less reminders, never a failed sweep.
        logger.warning("Reminder check-in link skipped: no public origin configured")
        return None
    except Exception as exc:  # noqa: BLE001
        # Anything else (bad signing key, clock skew) would go link-less
        # indefinitely on a WARNING; make a permanent failure visible.
        logger.error("Reminder check-in link skipped by unexpected error: %s", exc)
        return None


async def dispatch_outbox() -> None:
    """Scheduled tick: send a batch of due queued/failed messages.

    Thin wrapper around ``NotificationGateway.dispatch_outbox`` that owns the
    DB session. Network I/O happens here (in the scheduler), never in a request.
    """
    from app.modules.notifications.gateway import NotificationGateway

    try:
        async with async_session_maker() as db:
            sent = await NotificationGateway.dispatch_outbox(db)
            if sent:
                logger.debug("Outbox dispatch tick processed %d message(s)", sent)
    except Exception as exc:  # noqa: BLE001
        logger.error("Outbox dispatch tick failed: %s", exc, exc_info=True)


async def reconcile_pending_webhook_events_tick() -> None:
    """Scheduled tick: retry EmailWebhookEvent rows left unapplied by the
    early-arrival race (SUB-A task 5). See
    ``webhook_reconciliation.reconcile_pending_webhook_events`` for why a
    row that stays unresolved too long is flagged for manual review
    rather than retried forever."""
    from app.modules.notifications.webhook_reconciliation import (
        reconcile_pending_webhook_events,
    )

    try:
        async with async_session_maker() as db:
            result = await reconcile_pending_webhook_events(db)
            if result["applied"] or result["given_up"]:
                logger.info(
                    "Webhook reconciliation tick: applied=%d still_pending=%d given_up=%d",
                    result["applied"],
                    result["still_pending"],
                    result["given_up"],
                )
    except Exception as exc:  # noqa: BLE001
        logger.error("Webhook reconciliation tick failed: %s", exc, exc_info=True)


async def purge_expired_webhook_events_tick() -> None:
    """Scheduled tick: purge EmailWebhookEvent rows past the retention
    window (SUB-A task 9)."""
    from app.modules.notifications.webhook_retention import purge_expired_webhook_events

    try:
        async with async_session_maker() as db:
            deleted = await purge_expired_webhook_events(db)
            if deleted:
                logger.info("Webhook retention tick: purged %d expired event(s)", deleted)
    except Exception as exc:  # noqa: BLE001
        logger.error("Webhook retention tick failed: %s", exc, exc_info=True)


async def refresh_domains_tick() -> None:
    """Scheduled tick: two-pass domain status refresh (SUB-K task 5)."""
    from app.modules.notifications.domain_refresh import refresh_domains

    try:
        async with async_session_maker() as db:
            result = await refresh_domains(db)
            if result["checked"]:
                logger.info(
                    "Domain refresh tick: checked=%d updated=%d",
                    result["checked"],
                    result["updated"],
                )
    except Exception as exc:  # noqa: BLE001
        logger.error("Domain refresh tick failed: %s", exc, exc_info=True)


async def reconcile_stuck_domain_operations_tick() -> None:
    """Scheduled tick: retry/resolve OrganizationEmailDomain rows stuck
    mid-create or mid-delete (SUB-K task 3)."""
    from app.modules.notifications.domain_reconciliation import (
        reconcile_stuck_domain_operations,
    )

    try:
        async with async_session_maker() as db:
            result = await reconcile_stuck_domain_operations(db)
            if any(result.values()):
                logger.info(
                    "Domain reconciliation tick: adopted=%d failed=%d deleted=%d still_stuck=%d",
                    result["adopted"],
                    result["failed"],
                    result["deleted"],
                    result["still_stuck"],
                )
    except Exception as exc:  # noqa: BLE001
        logger.error("Domain reconciliation tick failed: %s", exc, exc_info=True)


async def recover_stuck_sending() -> None:
    """Scheduled tick: reclaim rows stuck in 'sending' past the crash-
    recovery threshold (bug A2). See ``NotificationGateway
    .recover_stuck_sending`` for why this moves to ``needs_manual_review``
    rather than guessing at an automatic retry."""
    from app.modules.notifications.gateway import NotificationGateway

    try:
        async with async_session_maker() as db:
            recovered = await NotificationGateway.recover_stuck_sending(db)
            if recovered:
                logger.warning(
                    "Recovered %d message(s) stuck in 'sending' -> needs_manual_review",
                    recovered,
                )
    except Exception as exc:  # noqa: BLE001
        logger.error("Stuck-sending recovery tick failed: %s", exc, exc_info=True)


async def process_appointment_reminders() -> None:
    """Process and send appointment reminders.

    This job runs periodically and:
    1. Gets all clinics with reminder enabled and auto_send=True
    2. For each clinic, finds appointments in the reminder window
    3. Checks if reminder was already sent (via email_logs)
    4. Sends reminder if not already sent

    The reminder window is: now < start_time <= now + hours_before
    """
    from app.core.auth.models import Clinic, User
    from app.modules.agenda.models import TERMINAL_APPOINTMENT_STATUSES, Appointment
    from app.modules.notifications.gateway import NotificationGateway
    from app.modules.notifications.models import ClinicNotificationSettings
    from app.modules.patients.models import Patient

    logger.debug("Processing appointment reminders...")
    # GitHub #129 (DF-125): this sweep only enqueues — the outbox dispatches
    # separately, so "sent" was never accurate (a queued row can still fail,
    # be skipped at dispatch-time revalidation, or sit retrying). Renamed
    # throughout to reflect what this function actually observes.
    reminders_queued = 0
    reminders_skipped = 0

    try:
        async with async_session_maker() as db:
            # Get all clinics with notification settings
            result = await db.execute(select(ClinicNotificationSettings))
            all_settings = list(result.scalars().all())

            for clinic_settings in all_settings:
                # Check if reminder is enabled and auto_send is True
                reminder_config = clinic_settings.settings.get("appointment_reminder", {})
                if not reminder_config.get("enabled", True):
                    continue
                if not reminder_config.get("auto_send", True):
                    continue

                # GitHub #53 (DF-52 · B32): a clinic may configure more than
                # one reminder offset for the same appointment (e.g. 48h and
                # 2h). ``offsets_hours_before`` is the new, optional list
                # form; a clinic that never touches it keeps the single
                # scalar ``hours_before`` exactly as before — both the
                # config shape and (critically, see below) the dedup_key
                # format stay unchanged for that majority case.
                raw_offsets = reminder_config.get("offsets_hours_before")
                offsets_hours = (
                    [int(h) for h in raw_offsets]
                    if raw_offsets
                    else [reminder_config.get("hours_before", 24)]
                )
                clinic_id = clinic_settings.clinic_id

                # Calculate the reminder window across every configured
                # offset -- the widest one determines which appointments are
                # even candidates; which SPECIFIC offset(s) a given
                # appointment currently qualifies for is re-checked per
                # appointment below.
                now = datetime.now(UTC)
                window_end = now + timedelta(hours=max(offsets_hours))

                # Find appointments in the window that are still scheduled
                result = await db.execute(
                    select(Appointment).where(
                        and_(
                            Appointment.clinic_id == clinic_id,
                            Appointment.status == "scheduled",
                            Appointment.start_time > now,
                            Appointment.start_time <= window_end,
                        )
                    )
                )
                appointments = list(result.scalars().all())

                if not appointments:
                    continue

                logger.debug(
                    f"Found {len(appointments)} appointments in reminder window for clinic {clinic_id}"
                )

                # Get clinic info once
                result = await db.execute(
                    select(Clinic)
                    .options(selectinload(Clinic.organization))
                    .where(Clinic.id == clinic_id)
                )
                clinic = result.scalar_one_or_none()

                for appointment in appointments:
                    # Get patient
                    result = await db.execute(
                        select(Patient).where(Patient.id == appointment.patient_id)
                    )
                    patient = result.scalar_one_or_none()
                    # Skip only patients with no contact at all — the gateway
                    # resolves email vs phone from the clinic's preferred
                    # channel (issue #287 bug 3).
                    if not patient or not (patient.email or patient.phone):
                        reminders_skipped += 1
                        continue

                    # Get professional info
                    professional_name = None
                    if appointment.professional_id:
                        result = await db.execute(
                            select(User).where(User.id == appointment.professional_id)
                        )
                        professional = result.scalar_one_or_none()
                        if professional:
                            professional_name = (
                                f"{professional.first_name} {professional.last_name}"
                            )

                    # Build context
                    clinic_display_name = (
                        clinic.name if clinic else app_settings.DENTISFLOW_PRODUCT_NAME
                    )
                    context = {
                        "patient_name": f"{patient.first_name} {patient.last_name}",
                        "appointment_date": appointment.start_time.isoformat(),
                        "appointment_time": appointment.start_time.isoformat(),
                        "professional_name": professional_name,
                        "clinic_name": clinic_display_name,
                        "clinic_phone": clinic.phone if clinic else None,
                        "clinic_address": clinic.address if clinic else None,
                        "appointment_id": str(appointment.id),  # For duplicate check
                        "checkin_url": _reminder_checkin_url(appointment, clinic),
                    }
                    from app.core.email.ics import appointment_calendar_context

                    context.update(
                        appointment_calendar_context(
                            appointment_id=appointment.id,
                            start=appointment.start_time,
                            end=appointment.end_time,
                            summary=f"Dental appointment — {clinic_display_name}",
                            location=clinic_display_name,
                            sequence=appointment.revision,
                        )
                    )

                    # GitHub #122 (DF-119): the appointment list above is a
                    # snapshot taken once at the top of this clinic's loop —
                    # everything since (patient/professional/clinic lookups,
                    # the check-in token mint, the ICS build) is time a
                    # concurrent cancellation can land in. A plain re-read
                    # under this session's open transaction (READ COMMITTED:
                    # each new SELECT sees the latest committed row, even one
                    # already read earlier in this same transaction) catches
                    # a cancel/reschedule/reassignment that committed in that
                    # window, right before the one place that matters: the
                    # provider-facing enqueue call. ``on_appointment_cancelled``
                    # retracts an *already-queued* reminder; this is the other
                    # half — a reminder that doesn't exist yet to retract.
                    current = (
                        await db.execute(
                            select(Appointment)
                            .where(Appointment.id == appointment.id)
                            # populate_existing=True: `appointment` is already
                            # in this session's identity map from the candidate
                            # query above — without this, SQLAlchemy returns
                            # that SAME already-loaded object with its STALE
                            # attributes instead of refreshing them from this
                            # new row, silently defeating the whole re-check.
                            .execution_options(populate_existing=True)
                        )
                    ).scalar_one_or_none()
                    if (
                        current is None
                        or current.status in TERMINAL_APPOINTMENT_STATUSES
                        or current.revision != appointment.revision
                    ):
                        reminders_skipped += 1
                        continue

                    # Enqueue reminder — dedup_key keeps the 5-min re-runs idempotent
                    # (replaces the old context_data["appointment_id"] log scan).
                    # Keyed on the appointment's REVISION (GitHub #88, DF-87), not
                    # the raw start_time: an id-only key would permanently block a
                    # fresh reminder after a reschedule, since one was already sent
                    # for the old slot under the same appointment id -- but keying
                    # on start_time directly had its own collision: moving
                    # A -> B -> back to A reused the exact key A already had.
                    # revision increments on every genuine reschedule
                    # (AppointmentService.update_appointment), so each distinct
                    # scheduling decision gets its own key even when the
                    # destination slot was used before. ``on_appointment_updated``
                    # (handlers.py) retracts a not-yet-dispatched row for the OLD
                    # revision via ``NotificationGateway
                    # .retract_appointment_reminders`` — matched by a ``LIKE``
                    # prefix on ``appointment_id``, which this key shape (id as a
                    # fixed-length prefix, revision as the suffix) makes
                    # unambiguous.
                    #
                    # GitHub #53: with multiple configured offsets, each one
                    # is its own reminder and needs its own dedup_key, or a
                    # second offset for the same appointment+revision would
                    # collide with the first's key and silently no-op as a
                    # "duplicate" it never was. The offset is appended only
                    # when there's more than one configured -- a clinic that
                    # never touches ``offsets_hours_before`` (the default,
                    # backward-compatible case) gets the *exact* legacy key
                    # format, unchanged, so a row already queued under the
                    # old format by a pre-#53 sweep is still correctly
                    # recognized as "already queued" rather than duplicated
                    # the first time this code runs against it.
                    single_offset = len(offsets_hours) == 1
                    qualifying_offsets = [
                        h
                        for h in offsets_hours
                        if now < appointment.start_time <= now + timedelta(hours=h)
                    ]
                    for hours_before in qualifying_offsets:
                        dedup_key = f"appointment_reminder:{appointment.id}:{appointment.revision}"
                        if not single_offset:
                            dedup_key += f":{hours_before}"

                        msg = await NotificationGateway.enqueue(
                            db=db,
                            clinic_id=clinic_id,
                            notification_type="appointment_reminder",
                            context=context,
                            patient_id=patient.id,
                            triggered_by_event="scheduler.appointment_reminder",
                            force_send=True,  # Skip preference check (already checked auto_send)
                            dedup_key=dedup_key,
                        )

                        if msg is None or msg.status == "skipped":
                            reminders_skipped += 1
                        else:
                            reminders_queued += 1
                            # GitHub #129: never the raw recipient (email/phone) —
                            # same convention as core/email/providers/smtp.py's
                            # own logging, an opaque message id + channel only.
                            # Must stay inside this branch: `enqueue()` legitimately
                            # returns bare None on a routine dedup_key no-op (a row
                            # with this key already exists — see its own docstring),
                            # and this function's single try/except wraps the entire
                            # multi-clinic sweep with one db.commit() after the loop
                            # — an unconditional msg.id/msg.channel access here used
                            # to crash on that routine None, silently rolling back
                            # every reminder already queued earlier in the same tick.
                            logger.info(
                                "Queued appointment reminder",
                                extra={"message_id": str(msg.id), "channel": msg.channel},
                            )

            # This job owns its session, so it commits what ``enqueue``
            # flushed. Once for the whole sweep: the ``dedup_key`` makes a
            # re-run after a failure a no-op.
            await db.commit()

        if reminders_queued > 0 or reminders_skipped > 0:
            logger.info(
                f"Reminder job complete: {reminders_queued} queued, {reminders_skipped} skipped"
            )

    except Exception as e:
        logger.error(f"Error processing appointment reminders: {e}", exc_info=True)


async def send_single_reminder(appointment_id: UUID, clinic_id: UUID) -> bool:
    """Send a single appointment reminder manually.

    This can be called directly from the API for manual reminder sending.

    Args:
        appointment_id: The appointment to send reminder for.
        clinic_id: The clinic ID.

    Returns:
        True if sent successfully, False otherwise.
    """
    from app.core.auth.models import Clinic, User
    from app.modules.agenda.models import Appointment
    from app.modules.notifications.gateway import NotificationGateway
    from app.modules.patients.models import Patient

    try:
        async with async_session_maker() as db:
            # Get appointment
            result = await db.execute(
                select(Appointment).where(
                    and_(
                        Appointment.id == appointment_id,
                        Appointment.clinic_id == clinic_id,
                    )
                )
            )
            appointment = result.scalar_one_or_none()
            if not appointment:
                logger.error(f"Appointment not found: {appointment_id}")
                return False

            # Get patient
            result = await db.execute(select(Patient).where(Patient.id == appointment.patient_id))
            patient = result.scalar_one_or_none()
            if not patient or not (patient.email or patient.phone):
                logger.warning(f"Patient has no email or phone for appointment: {appointment_id}")
                return False

            # Get clinic
            result = await db.execute(
                select(Clinic)
                .options(selectinload(Clinic.organization))
                .where(Clinic.id == clinic_id)
            )
            clinic = result.scalar_one_or_none()

            # Get professional
            professional_name = None
            if appointment.professional_id:
                result = await db.execute(
                    select(User).where(User.id == appointment.professional_id)
                )
                professional = result.scalar_one_or_none()
                if professional:
                    professional_name = f"{professional.first_name} {professional.last_name}"

            # Build context
            clinic_display_name = clinic.name if clinic else app_settings.DENTISFLOW_PRODUCT_NAME
            context = {
                "patient_name": f"{patient.first_name} {patient.last_name}",
                "appointment_date": appointment.start_time.isoformat(),
                "appointment_time": appointment.start_time.isoformat(),
                "professional_name": professional_name,
                "clinic_name": clinic_display_name,
                "clinic_phone": clinic.phone if clinic else None,
                "clinic_address": clinic.address if clinic else None,
                "appointment_id": str(appointment.id),
                "checkin_url": _reminder_checkin_url(appointment, clinic),
            }
            from app.core.email.ics import appointment_calendar_context

            context.update(
                appointment_calendar_context(
                    appointment_id=appointment.id,
                    start=appointment.start_time,
                    end=appointment.end_time,
                    summary=f"Dental appointment — {clinic_display_name}",
                    location=clinic_display_name,
                    sequence=appointment.revision,
                )
            )

            # Enqueue reminder (force_send to bypass auto_send check). The
            # gateway resolves the address from the clinic's preferred
            # channel + patient.email / patient.phone. Same revision-aware
            # dedup_key shape as process_appointment_reminders above.
            msg = await NotificationGateway.enqueue(
                db=db,
                clinic_id=clinic_id,
                notification_type="appointment_reminder",
                context=context,
                patient_id=patient.id,
                triggered_by_event="manual.appointment_reminder",
                force_send=True,
                dedup_key=f"appointment_reminder:{appointment.id}:{appointment.revision}",
            )
            await db.commit()  # own session → own commit (``enqueue`` only flushes)

            return msg is not None and msg.status != "skipped"

    except Exception as e:
        logger.error(f"Error sending single reminder: {e}", exc_info=True)
        return False
