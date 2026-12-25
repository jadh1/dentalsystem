"""Event handlers for the notifications module.

These handlers listen to events from other modules and queue notifications
when appropriate.

All of them are **transactional** (ADR 0019): they read the publisher's own
rows and queue a ``CommunicationMessage`` on its session. Nothing is sent
here — ``NotificationGateway.dispatch_outbox`` (scheduler) owns the network
I/O, so there is no external side effect inside the transaction.

Each body runs inside a **savepoint**: queueing a message is best-effort and
must never fail the appointment, patient or invoice it announces, but an
error still has to unwind cleanly or the publisher's transaction would be
left unusable. The outer transaction rolling back discards the queued
message too, which is the point — no confirmation email for an appointment
that was never booked (issue #183).
"""

import logging
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings

from .service import budget_treatments_context

logger = logging.getLogger(__name__)

# Mirrors verifactu_settings' own 30-minute alert throttle exactly — a
# systemic outage (SMTP down, provider misconfigured) must not page an
# admin once per failed message.
FAILURE_ALERT_THROTTLE = timedelta(minutes=30)

# GitHub #59: staff arrival-alert copy, by clinic communication locale
# (en/ar/fr — this product's maintained locales, root CLAUDE.md's "Code
# style" section). The push adapter never renders Jinja on body_text —
# a DB template row's content is used verbatim, no placeholders
# (notif_0008's own docstring) — so a per-arrival dynamic message (who,
# what time, which clinic) cannot come from a stored template the way
# email copy does; it is composed here with plain ``str.format`` instead,
# picked by locale the same way a template lookup would be.
_ARRIVAL_PUSH_COPY: dict[str, tuple[str, str, str]] = {
    "en": (
        "Patient arrived",
        "{patient_name} has arrived for the {time} appointment at {clinic_name}.",
        "A patient",
    ),
    "fr": (
        "Patient arrivé",
        "{patient_name} est arrivé(e) pour le rendez-vous de {time} à {clinic_name}.",
        "Un patient",
    ),
    "ar": (
        "وصل المريض",
        "وصل {patient_name} لموعد الساعة {time} في {clinic_name}.",
        "مريض",
    ),
}


class NotificationNotQueuedError(RuntimeError):
    """Raised by a transactional handler (GitHub #382) when a caller
    explicitly requested an electronic send and nothing was actually
    queued for it — a consent/channel skip, or no contact at all.

    Deliberately a plain exception, not anything notifications-specific:
    the publishing module (e.g. ``budget``) cannot import this module's
    types (one-directional ``manifest.depends``, ADR 0003), so it can
    only catch ``Exception`` around its own ``event_bus.publish(...)``
    call and re-raise as its own domain error. Propagating any exception
    here — this one included — rolls back the whole publisher
    transaction (ADR 0019), undoing a status flip to "sent" that would
    otherwise misreport a skipped attempt as a real send.
    """


def _has_contact(patient) -> bool:
    """A patient is reachable when they have an email OR a phone.

    The gateway resolves the concrete address per channel
    (``patient.email`` for email, ``patient.phone`` for WhatsApp), so
    handlers only gate on "some contact exists" and never steer the
    channel by passing an email address.
    """
    return patient is not None and bool(patient.email or patient.phone)


def _public_budget_url(public_token) -> str | None:
    """Best-effort absolute public quote link (``/p/budget/{token}``).

    The frontend origin is not stored per clinic; the first configured
    ``ALLOWED_ORIGINS`` entry is the deployment's public origin. Without
    one (dev/test) the path is still emitted so templates can render a
    stable link target.
    """
    if not public_token:
        return None
    from app.config import settings

    origins = settings.allowed_origins_list
    base = origins[0].rstrip("/") if origins else ""
    return f"{base}/p/budget/{public_token}"


class NotificationHandlers:
    """Event handlers for notification triggers."""

    @staticmethod
    async def on_appointment_scheduled(data: dict[str, Any], *, db: AsyncSession) -> None:
        """Handle appointment.scheduled event.

        Queues the appointment confirmation for the patient.

        Transactional (ADR 0019): queues the message on the publisher's
        session. Nothing is sent here — the outbox tick owns the network
        I/O — so a rolled-back request queues nothing, and the rows this
        reads are the publisher's own (issue #183).
        """
        from app.modules.agenda.models import Appointment
        from app.modules.notifications.gateway import NotificationGateway
        from app.modules.patients.models import Patient

        try:
            clinic_id = UUID(data["clinic_id"])
            appointment_id = UUID(data["appointment_id"])

            async with db.begin_nested():
                # Get appointment with patient
                result = await db.execute(
                    select(Appointment).where(
                        Appointment.clinic_id == clinic_id, Appointment.id == appointment_id
                    )
                )
                appointment = result.scalar_one_or_none()
                if not appointment:
                    logger.error(f"Appointment not found: {appointment_id}")
                    return

                # Get patient
                result = await db.execute(
                    select(Patient).where(
                        Patient.clinic_id == clinic_id, Patient.id == appointment.patient_id
                    )
                )
                patient = result.scalar_one_or_none()
                if not _has_contact(patient):
                    logger.info(
                        f"Patient has no email or phone, skipping notification: "
                        f"{appointment.patient_id}"
                    )
                    return

                # Get clinic info
                from app.core.auth.models import Clinic

                result = await db.execute(select(Clinic).where(Clinic.id == clinic_id))
                clinic = result.scalar_one_or_none()

                # Get professional info if assigned
                professional_name = None
                if appointment.professional_id:
                    from app.core.auth.models import User

                    result = await db.execute(
                        select(User).where(User.id == appointment.professional_id)
                    )
                    professional = result.scalar_one_or_none()
                    if professional:
                        professional_name = f"{professional.first_name} {professional.last_name}"

                # Build context
                clinic_display_name = clinic.name if clinic else settings.DENTISFLOW_PRODUCT_NAME
                context = {
                    "patient_name": f"{patient.first_name} {patient.last_name}",
                    "appointment_date": appointment.start_time.isoformat(),
                    "appointment_time": appointment.start_time.isoformat(),
                    "professional_name": professional_name,
                    "clinic_name": clinic_display_name,
                    "clinic_phone": clinic.phone if clinic else None,
                    "clinic_address": clinic.address if clinic else None,
                }
                # Patient-facing "Add to calendar" (independent of the
                # professional's own calendar_sync engine — see
                # app/core/email/ics.py's module docstring). No patient
                # name/treatment detail in the calendar entry itself.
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

                # Queue it — the outbox tick does the sending. No
                # to_address / channels: the gateway resolves the clinic's
                # preferred channel and the matching patient contact.
                await NotificationGateway.enqueue(
                    db=db,
                    clinic_id=clinic_id,
                    notification_type="appointment_confirmation",
                    context=context,
                    patient_id=patient.id,
                    triggered_by_event="appointment.scheduled",
                )

        except Exception as e:
            logger.error(f"Error handling appointment.scheduled: {e}", exc_info=True)

    @staticmethod
    async def on_appointment_cancelled(data: dict[str, Any], *, db: AsyncSession) -> None:
        """Handle appointment.cancelled event.

        Queues the cancellation notice for the patient.

        Transactional (ADR 0019): queues the message on the publisher's
        session. Nothing is sent here — the outbox tick owns the network
        I/O — so a rolled-back request queues nothing, and the rows this
        reads are the publisher's own (issue #183).
        """
        from app.modules.agenda.models import Appointment
        from app.modules.notifications.gateway import NotificationGateway
        from app.modules.patients.models import Patient

        try:
            clinic_id = UUID(data["clinic_id"])
            appointment_id = UUID(data["appointment_id"])
            cancellation_reason = data.get("reason")

            async with db.begin_nested():
                # Get appointment
                result = await db.execute(
                    select(Appointment).where(
                        Appointment.clinic_id == clinic_id, Appointment.id == appointment_id
                    )
                )
                appointment = result.scalar_one_or_none()
                if not appointment:
                    return

                # Retract any reminder already queued for this appointment —
                # dispatch_outbox ticks every 45s regardless of this handler,
                # and would otherwise still send a reminder for a visit that
                # no longer exists. Independent of patient contact below: a
                # reminder can only exist if the patient had contact when it
                # was queued.
                await NotificationGateway.retract_appointment_reminders(
                    db, clinic_id, appointment_id, reason="appointment_cancelled"
                )

                # Get patient
                result = await db.execute(
                    select(Patient).where(
                        Patient.clinic_id == clinic_id, Patient.id == appointment.patient_id
                    )
                )
                patient = result.scalar_one_or_none()
                if not _has_contact(patient):
                    return

                # Get clinic info
                from app.core.auth.models import Clinic

                result = await db.execute(select(Clinic).where(Clinic.id == clinic_id))
                clinic = result.scalar_one_or_none()

                # Get professional info
                professional_name = None
                if appointment.professional_id:
                    from app.core.auth.models import User

                    result = await db.execute(
                        select(User).where(User.id == appointment.professional_id)
                    )
                    professional = result.scalar_one_or_none()
                    if professional:
                        professional_name = f"{professional.first_name} {professional.last_name}"

                # Build context
                context = {
                    "patient_name": f"{patient.first_name} {patient.last_name}",
                    "appointment_date": appointment.start_time.isoformat(),
                    "appointment_time": appointment.start_time.isoformat(),
                    "professional_name": professional_name,
                    "cancellation_reason": cancellation_reason,
                    "clinic_name": clinic.name if clinic else settings.DENTISFLOW_PRODUCT_NAME,
                    "clinic_phone": clinic.phone if clinic else None,
                }

                await NotificationGateway.enqueue(
                    db=db,
                    clinic_id=clinic_id,
                    notification_type="appointment_cancelled",
                    context=context,
                    patient_id=patient.id,
                    triggered_by_event="appointment.cancelled",
                )

        except Exception as e:
            logger.error(f"Error handling appointment.cancelled: {e}", exc_info=True)

    @staticmethod
    async def on_appointment_checked_in(data: dict[str, Any], *, db: AsyncSession) -> None:
        """Alert the assigned doctor and reception staff on arrival (GitHub #59).

        Fires for every check-in method (manual, QR, reminder) — all three
        converge on the same ``AppointmentService.transition`` call, which
        publishes this event transactionally (ADR 0019): a rolled-back
        check-in alerts no one.

        Recipients: the appointment's assigned professional, plus every
        active ``receptionist``/``admin`` member of the clinic — minus
        whoever actually performed the check-in (``changed_by``), so the
        person who just clicked "mark as arrived" doesn't get a redundant
        alert for their own action; they already have the UI's own success
        feedback for that.

        Delivery reuses the existing staff PUSH channel
        (``recipient_user_id`` → ``notification_push_subscriptions``,
        B35a-dep.multichannel — see this module's own CLAUDE.md): real
        browser push once a recipient has subscribed via the existing
        self-service ``POST /push/staff-subscriptions`` endpoint, and
        always a persisted, deduplicated ``CommunicationMessage`` audit
        row either way (a clear ``skipped``/``no_viable_channel`` row when
        no subscription or VAPID key exists yet — an honest outcome, not a
        bug). ``dedup_key`` is per (appointment, recipient): defense in
        depth alongside ``transition``'s own ``AlreadyInStateError`` guard
        against a repeated check-in re-firing this event at all.
        """
        from app.core.auth.models import Clinic, ClinicMembership, User
        from app.modules.agenda.models import Appointment
        from app.modules.agenda.tz import get_clinic_tz
        from app.modules.notifications.gateway import NotificationGateway
        from app.modules.notifications.service import (
            resolve_clinic_communication_locale,
            safe_internal_destination,
        )
        from app.modules.patients.models import Patient

        try:
            clinic_id = UUID(data["clinic_id"])
            appointment_id = UUID(data["appointment_id"])
            changed_by_raw = data.get("changed_by")
            changed_by = UUID(changed_by_raw) if changed_by_raw else None

            async with db.begin_nested():
                result = await db.execute(
                    select(Appointment).where(
                        Appointment.clinic_id == clinic_id, Appointment.id == appointment_id
                    )
                )
                appointment = result.scalar_one_or_none()
                # Re-read the live status rather than trusting the event
                # payload's snapshot: if something already moved the
                # appointment on (in_treatment/cancelled/corrected back)
                # by the time this handler runs, there is nothing current
                # to alert about.
                if appointment is None or appointment.status != "checked_in":
                    return

                locale = await resolve_clinic_communication_locale(db, clinic_id)
                subject, body_template, unknown_patient_label = _ARRIVAL_PUSH_COPY.get(
                    locale, _ARRIVAL_PUSH_COPY["en"]
                )

                patient_name = unknown_patient_label
                if appointment.patient_id:
                    result = await db.execute(
                        select(Patient).where(
                            Patient.clinic_id == clinic_id, Patient.id == appointment.patient_id
                        )
                    )
                    patient = result.scalar_one_or_none()
                    if patient:
                        patient_name = f"{patient.first_name} {patient.last_name}"

                result = await db.execute(select(Clinic).where(Clinic.id == clinic_id))
                clinic = result.scalar_one_or_none()
                clinic_name = clinic.name if clinic else settings.DENTISFLOW_PRODUCT_NAME

                tz = await get_clinic_tz(db, clinic_id)
                local_start = appointment.start_time.astimezone(tz)
                time_label = local_start.strftime("%I:%M %p").lstrip("0")

                result = await db.execute(
                    select(User).where(User.id == appointment.professional_id)
                )
                doctor = result.scalar_one_or_none()

                result = await db.execute(
                    select(User)
                    .join(ClinicMembership, ClinicMembership.user_id == User.id)
                    .where(
                        ClinicMembership.clinic_id == clinic_id,
                        ClinicMembership.role.in_(("receptionist", "admin")),
                        User.is_active.is_(True),
                    )
                )
                reception = list(result.scalars())

                recipients: dict[UUID, None] = {}
                if doctor is not None and doctor.is_active:
                    recipients[doctor.id] = None
                for member in reception:
                    recipients[member.id] = None
                if changed_by is not None:
                    recipients.pop(changed_by, None)
                if not recipients:
                    return

                body_text = body_template.format(
                    patient_name=patient_name, time=time_label, clinic_name=clinic_name
                )
                # Reuses the appointments page's own existing
                # ?highlight=<id>&date=<YYYY-MM-DD> mechanism (pre-dates
                # this handler — originally built for reschedule
                # navigation) rather than inventing a second one: it
                # already navigates to the right week AND highlights the
                # card, which a naive modal-open attempt would have had
                # to duplicate.
                destination_path = safe_internal_destination(
                    f"/appointments?highlight={appointment_id}&date={local_start.date().isoformat()}"
                )
                context = {
                    "patient_name": patient_name,
                    "appointment_time": time_label,
                    "clinic_name": clinic_name,
                    "appointment_id": str(appointment_id),
                    "status": appointment.status,
                    "destination_path": destination_path,
                }

                for recipient_id in recipients:
                    await NotificationGateway.enqueue(
                        db=db,
                        clinic_id=clinic_id,
                        notification_type="appointment_checked_in",
                        context=context,
                        recipient_user_id=recipient_id,
                        channels=["push"],
                        subject=subject,
                        body_text=body_text,
                        force_send=True,
                        triggered_by_event="appointment.checked_in",
                        dedup_key=f"appointment_checked_in:{appointment_id}:{recipient_id}",
                    )

        except Exception as e:
            logger.error(f"Error handling appointment.checked_in: {e}", exc_info=True)

    @staticmethod
    async def on_appointment_updated(data: dict[str, Any], *, db: AsyncSession) -> None:
        """Handle appointment.updated event (a plain field edit; a status
        change goes through APPOINTMENT_STATUS_CHANGED instead, not this
        handler).

        The payload carries no ``start_time`` for a non-reschedule field
        edit, so this re-reads the appointment to confirm it exists and is
        owned by the event's clinic, then retracts any reminder already
        queued for the OLD slot via ``NotificationGateway
        .retract_appointment_reminders``. It does not enqueue a new reminder
        itself — the slot-aware ``dedup_key`` (``tasks.py``) lets the normal
        5-minute reminder sweep pick up the new ``start_time`` on its own,
        now unblocked by the stale queued row.

        When ``agenda/service.py`` detects the edit actually changed
        ``start_time`` (a real reschedule, not e.g. a ``treatment_type``
        edit), the payload additionally carries ``rescheduled: True`` plus
        ``old_start_time``/``new_start_time`` — this enqueues an
        ``appointment_reschedule`` notification in that case, same as any
        other business-event handler below.

        Transactional (ADR 0019) — **fixed GitHub #87 (DF-86)**: this used
        to declare no ``db`` parameter and open its own, independent
        session. ``agenda/service.py``'s ``update_appointment`` flushes the
        new ``start_time`` and publishes with ``db=db`` while still inside
        its own, uncommitted transaction — an own-session reader can't see
        that flush under READ COMMITTED, so the re-read here returned the
        STALE, pre-reschedule row. The reschedule email/ICS "new" time was
        then built from that stale row — the same value as "old" — and
        this handler's own independent commit meant a later rollback of
        the actual reschedule still left that wrong notification durably
        queued. Sharing the publisher's session (same pattern every
        sibling handler in this file already uses) fixes both: the
        flushed new value is visible immediately, and the queued message
        only survives if the outer request's own commit does. Wrapped in
        its own savepoint (module docstring) so a failure here can never
        fail the reschedule itself.
        """
        from app.modules.agenda.models import Appointment
        from app.modules.notifications.gateway import NotificationGateway
        from app.modules.patients.models import Patient

        try:
            clinic_id = UUID(data["clinic_id"])
            appointment_id = UUID(data["appointment_id"])
        except (KeyError, ValueError, TypeError) as e:
            logger.error(f"Error handling appointment.updated: {e}", exc_info=True)
            return

        try:
            async with db.begin_nested():
                result = await db.execute(
                    select(Appointment).where(
                        Appointment.clinic_id == clinic_id, Appointment.id == appointment_id
                    )
                )
                appointment = result.scalar_one_or_none()
                if not appointment:
                    return

                # GitHub #88 (DF-87): retraction must only fire for a
                # genuine reschedule. The dedup_key is now keyed on
                # appointment.revision (see tasks.py), which a field-
                # only edit never changes -- retracting unconditionally
                # used to mark the row for the still-current slot as
                # "skipped," permanently blocking any future reminder
                # for that revision (enqueue's dedup check is status-
                # agnostic: a skipped row still "occupies" its key).
                if data.get("rescheduled"):
                    await NotificationGateway.retract_appointment_reminders(
                        db, clinic_id, appointment_id, reason="appointment_rescheduled"
                    )

                if data.get("rescheduled") and appointment.patient_id:
                    result = await db.execute(
                        select(Patient).where(
                            Patient.clinic_id == clinic_id, Patient.id == appointment.patient_id
                        )
                    )
                    patient = result.scalar_one_or_none()
                    if _has_contact(patient):
                        professional_name = None
                        if appointment.professional_id:
                            from app.core.auth.models import User

                            result = await db.execute(
                                select(User).where(User.id == appointment.professional_id)
                            )
                            professional = result.scalar_one_or_none()
                            if professional:
                                professional_name = (
                                    f"{professional.first_name} {professional.last_name}"
                                )

                        from app.core.auth.models import Clinic

                        result = await db.execute(select(Clinic).where(Clinic.id == clinic_id))
                        clinic = result.scalar_one_or_none()

                        clinic_display_name = (
                            clinic.name if clinic else settings.DENTISFLOW_PRODUCT_NAME
                        )
                        context = {
                            "patient_name": f"{patient.first_name} {patient.last_name}",
                            "appointment_date": appointment.start_time.isoformat(),
                            "appointment_time": appointment.start_time.isoformat(),
                            "professional_name": professional_name,
                            "clinic_name": clinic_display_name,
                            "clinic_phone": clinic.phone if clinic else None,
                            "clinic_address": clinic.address if clinic else None,
                        }
                        old_start_time = data.get("old_start_time")
                        if old_start_time:
                            from datetime import datetime as _dt

                            old_dt = _dt.fromisoformat(old_start_time)
                            context["old_appointment_date"] = old_dt.isoformat()
                            context["old_appointment_time"] = old_dt.isoformat()

                        # Same stable UID as the original confirmation
                        # (appointment_calendar_context keys it off
                        # appointment.id) — a calendar app updates the
                        # existing event instead of creating a duplicate.
                        # GitHub #89 (DF-88): sequence=appointment.revision,
                        # never a hardcoded 1 — a hardcoded value repeats
                        # itself on a SECOND reschedule (RFC 5545 §3.8.7.4
                        # requires SEQUENCE to strictly increase on every
                        # real change; a repeated value lets a calendar
                        # client ignore the later update).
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

                        await NotificationGateway.enqueue(
                            db=db,
                            clinic_id=clinic_id,
                            notification_type="appointment_reschedule",
                            context=context,
                            patient_id=patient.id,
                            triggered_by_event="appointment.updated",
                            # E4: a double-submitted reschedule request
                            # publishes APPOINTMENT_UPDATED twice for the
                            # same logical reschedule, which without a
                            # dedup_key would double-send. Same slot-aware
                            # shape as the reminder sweep's own key
                            # (tasks.py) — new slot, not old, since that's
                            # what makes two reschedules TO THE SAME slot
                            # collapse into one notification while two
                            # distinct reschedules still each send.
                            dedup_key=(
                                f"appointment_reschedule:{appointment_id}:"
                                f"{appointment.start_time.isoformat()}"
                            ),
                        )
        except Exception as e:
            logger.error(f"Error handling appointment.updated: {e}", exc_info=True)

    @staticmethod
    async def on_clinic_created(data: dict[str, Any]) -> None:
        """Bug A5: eagerly create the clinic's notification-settings row
        at creation time, so the common case never hits the "missing row"
        state at all.

        Own-session, same reasoning as every other module's
        ``clinic.created`` handler (``agenda``, ``catalog``,
        ``medication_catalog``, ``billing``, ``schedules``):
        ``core/auth/router.py`` publishes this event without ``db=``,
        after its own transaction has already committed, specifically so
        that one module's seeding failure can never fail clinic creation
        itself (its own comment: "handler failures are logged, never
        raised"). This handler does not change that contract.

        This is deliberately *not* the only safety net: this handler's own
        failure (own-session, logged-not-raised, per the contract above)
        must not permanently strand a clinic without settings, so
        ``NotificationGateway._clinic_channels`` also reads via
        ``get_or_create_clinic_settings`` rather than the non-creating
        ``get_clinic_settings`` — self-healing on first real use, covering
        both this handler failing and every clinic created before this
        fix shipped, with no backfill migration needed.
        """
        from app.database import async_session_maker

        from .service import NotificationService

        clinic_id_raw = data.get("clinic_id")
        if not clinic_id_raw:
            return
        try:
            clinic_id = UUID(str(clinic_id_raw))
        except (ValueError, TypeError):
            return

        try:
            async with async_session_maker() as db:
                await NotificationService.get_or_create_clinic_settings(db, clinic_id)
                # This own, standalone session has no other commit point —
                # get_or_create_clinic_settings itself only flushes now
                # (never commits, so it can be called safely from inside
                # someone else's ambient transaction too — see its own
                # docstring). This caller owns this session outright, so
                # it, not the helper, is responsible for ending it.
                await db.commit()
        except Exception as e:  # noqa: BLE001 — own-session, never raise
            logger.error(
                f"Error handling clinic.created (notification settings init): {e}", exc_info=True
            )

    @staticmethod
    async def on_patient_created(data: dict[str, Any], *, db: AsyncSession) -> None:
        """Handle patient.created event.

        Queues the welcome message for the new patient (if auto_send is enabled).

        Transactional (ADR 0019): queues the message on the publisher's
        session. Nothing is sent here — the outbox tick owns the network
        I/O — so a rolled-back request queues nothing, and the rows this
        reads are the publisher's own (issue #183).
        """
        from app.modules.notifications.gateway import NotificationGateway
        from app.modules.patients.models import Patient

        if data.get("suppress_triggered_notifications"):
            return

        try:
            clinic_id = UUID(data["clinic_id"])
            patient_id = UUID(data["patient_id"])

            async with db.begin_nested():
                # Get patient
                result = await db.execute(
                    select(Patient).where(Patient.clinic_id == clinic_id, Patient.id == patient_id)
                )
                patient = result.scalar_one_or_none()
                if not _has_contact(patient):
                    return

                # Get clinic info
                from app.core.auth.models import Clinic

                result = await db.execute(select(Clinic).where(Clinic.id == clinic_id))
                clinic = result.scalar_one_or_none()

                # Build context
                context = {
                    "patient_name": f"{patient.first_name} {patient.last_name}",
                    "clinic_name": clinic.name if clinic else settings.DENTISFLOW_PRODUCT_NAME,
                    "clinic_phone": clinic.phone if clinic else None,
                    "clinic_address": clinic.address if clinic else None,
                }

                await NotificationGateway.enqueue(
                    db=db,
                    clinic_id=clinic_id,
                    notification_type="welcome",
                    context=context,
                    patient_id=patient.id,
                    triggered_by_event="patient.created",
                )

        except Exception as e:
            logger.error(f"Error handling patient.created: {e}", exc_info=True)

    @staticmethod
    async def on_budget_sent(data: dict[str, Any], *, db: AsyncSession) -> None:
        """Handle budget.sent event.

        Queues the budget notification for the patient when staff chose a
        real channel (``send_method`` is ``email`` or ``whatsapp``).
        Manual sends (printed/handed) don't queue anything.

        Transactional (ADR 0019): queues the message on the publisher's
        session. Nothing is sent here — the outbox tick owns the network
        I/O — so a rolled-back request queues nothing, and the rows this
        reads are the publisher's own (issue #183).

        **GitHub #382: this handler must never let a skipped electronic
        send look like a success.** ``budget.workflow.send_budget``
        already flipped ``Budget.status`` to ``"sent"`` and wrote the
        history entries *before* publishing this event — those writes are
        only flushed, not committed, so raising here (instead of the
        previous blanket ``except Exception: logger.error(...)``, which
        silently absorbed exactly this case) rolls the *entire* publisher
        transaction back, undoing the false "sent" status along with it.
        Deliberately **not** wrapped in a blanket try/except any more —
        same ADR 0019 reasoning GitHub #381 already applied to
        ``on_invoice_sent``: a transactional handler's failures are meant
        to propagate to the publisher, not be swallowed.
        """
        from app.modules.budget.models import Budget
        from app.modules.notifications.gateway import NotificationGateway
        from app.modules.patients.models import Patient

        # Only queue when staff explicitly picked a channel.
        send_method = data.get("send_method", "manual")
        if send_method not in ("email", "whatsapp"):
            logger.info(
                f"Budget sent manually (no channel), skipping notification: {data.get('budget_id')}"
            )
            return

        clinic_id = UUID(data["clinic_id"])
        budget_id = UUID(data["budget_id"])

        async with db.begin_nested():
            # Get budget with items
            result = await db.execute(
                select(Budget).where(Budget.clinic_id == clinic_id, Budget.id == budget_id)
            )
            budget = result.scalar_one_or_none()
            if not budget:
                return

            # Get patient
            result = await db.execute(
                select(Patient).where(
                    Patient.clinic_id == clinic_id, Patient.id == budget.patient_id
                )
            )
            patient = result.scalar_one_or_none()
            if not _has_contact(patient):
                raise NotificationNotQueuedError(
                    f"Cannot send budget by {send_method}: patient has no contact information"
                )

            # Get clinic info
            from app.core.auth.models import Clinic

            result = await db.execute(select(Clinic).where(Clinic.id == clinic_id))
            clinic = result.scalar_one_or_none()

            # Get budget items
            treatments = await budget_treatments_context(db, budget_id)

            # Build context
            context = {
                "patient_name": f"{patient.first_name} {patient.last_name}",
                "budget_number": budget.budget_number,
                "budget_date": budget.valid_from.isoformat(),
                "treatments": treatments,
                "subtotal": float(budget.subtotal),
                "discount_amount": float(budget.total_discount) if budget.total_discount else None,
                "total": float(budget.total),
                "validity_days": (budget.valid_until - budget.valid_from).days
                if budget.valid_until
                else None,
                "notes": budget.patient_notes,
                "custom_message": data.get("custom_message"),
                "clinic_name": clinic.name if clinic else settings.DENTISFLOW_PRODUCT_NAME,
                "clinic_phone": clinic.phone if clinic else None,
                # Public quote link — the WhatsApp HSM carries this
                # instead of the HTML treatments table.
                "public_url": _public_budget_url(budget.public_token),
            }

            # Staff explicitly picked the channel on the send modal, so
            # steer resolution to exactly that channel (no fallback) and
            # bypass the auto_send gate — this is a manual send.
            # ``do_not_contact`` still hard-blocks inside the gateway.
            queued = await NotificationGateway.enqueue(
                db=db,
                clinic_id=clinic_id,
                notification_type="budget_sent",
                context=context,
                patient_id=patient.id,
                channels=[send_method],
                force_send=True,
                triggered_by_event="budget.sent",
            )
            # GitHub #382: ``enqueue`` returning a "skipped" row (consent
            # block, no viable channel, a rate limit, ...) or ``None``
            # (an already-queued dedup no-op — can't happen here, this
            # call passes no ``dedup_key``, but handled for completeness)
            # both mean nothing will ever actually go out. Either must
            # block the send, not silently report success.
            if queued is None or queued.status == "skipped":
                reason = queued.error_message if queued else "duplicate_suppressed"
                raise NotificationNotQueuedError(f"Cannot send budget by {send_method}: {reason}")

    @staticmethod
    async def on_invoice_sent(data: dict[str, Any], *, db: AsyncSession) -> None:
        """Handle invoice.sent event.

        Queues the invoice notification for the patient when staff chose a
        real channel (``send_method`` is ``email`` or ``whatsapp``).
        Manual sends don't queue anything.

        Transactional (ADR 0019): queues the message on the publisher's
        session. Nothing is sent here — the outbox tick owns the network
        I/O — so a rolled-back request queues nothing, and the rows this
        reads are the publisher's own (issue #183).

        Deliberately uncaught (GitHub #381): this handler used to wrap
        its whole body in a blanket ``except Exception: logger.error(...)``,
        which silently swallowed an ``AttributeError`` from a stale
        ``invoice.balance_due`` reference (removed as a stored column —
        see ``billing/models.py`` and ``compute_paid_summary`` below)
        before the exception ever reached the event bus. Because this is
        a *transactional* handler, ``EventBus.publish`` is contractually
        supposed to re-raise its failures to the publisher so the whole
        request rolls back (ADR 0019) — the local catch defeated that,
        so the send-invoice route recorded a "sent" history entry and
        returned 200 even though nothing was queued. Letting a genuine
        failure here propagate is the correct behavior: ``get_db``
        rolls back the session and the route returns a 500 instead of a
        false success.
        """
        from app.modules.billing.models import Invoice, InvoiceItem
        from app.modules.billing.service import compute_paid_summary
        from app.modules.notifications.gateway import NotificationGateway
        from app.modules.patients.models import Patient

        # Only queue when staff explicitly picked a channel.
        send_method = data.get("send_method", "manual")
        if send_method not in ("email", "whatsapp"):
            logger.info(
                f"Invoice sent manually (no channel), skipping notification: {data.get('invoice_id')}"
            )
            return

        clinic_id = UUID(data["clinic_id"])
        invoice_id = UUID(data["invoice_id"])

        async with db.begin_nested():
            # Get invoice with items
            result = await db.execute(
                select(Invoice).where(Invoice.clinic_id == clinic_id, Invoice.id == invoice_id)
            )
            invoice = result.scalar_one_or_none()
            if not invoice:
                return

            # Get patient
            result = await db.execute(
                select(Patient).where(
                    Patient.clinic_id == clinic_id, Patient.id == invoice.patient_id
                )
            )
            patient = result.scalar_one_or_none()
            if not _has_contact(patient):
                return

            # Get clinic info
            from app.core.auth.models import Clinic

            result = await db.execute(select(Clinic).where(Clinic.id == clinic_id))
            clinic = result.scalar_one_or_none()

            # Get invoice items
            result = await db.execute(
                select(InvoiceItem).where(InvoiceItem.invoice_id == invoice_id)
            )
            items = result.scalars().all()

            # Build items list for template
            invoice_items = []
            for item in items:
                invoice_items.append(
                    {
                        "description": item.description,
                        "quantity": item.quantity,
                        "unit_price": float(item.unit_price),
                        "line_total": float(item.line_total),
                    }
                )

            _total_paid, balance_due = await compute_paid_summary(db, clinic_id, invoice_id)

            # Build context
            context = {
                "patient_name": f"{patient.first_name} {patient.last_name}",
                "invoice_number": invoice.invoice_number,
                "invoice_date": invoice.issue_date.isoformat() if invoice.issue_date else None,
                "due_date": invoice.due_date.isoformat() if invoice.due_date else None,
                "items": invoice_items,
                "subtotal": float(invoice.subtotal),
                "total_discount": float(invoice.total_discount) if invoice.total_discount else None,
                "total_tax": float(invoice.total_tax) if invoice.total_tax else None,
                "total": float(invoice.total),
                "balance_due": float(balance_due),
                "billing_name": invoice.billing_name,
                "custom_message": data.get("custom_message"),
                "clinic_name": clinic.name if clinic else settings.DENTISFLOW_PRODUCT_NAME,
                "clinic_phone": clinic.phone if clinic else None,
                "clinic_address": clinic.address if clinic else None,
            }

            # Staff explicitly picked the channel on the send modal —
            # same manual-send semantics as budget_sent above.
            await NotificationGateway.enqueue(
                db=db,
                clinic_id=clinic_id,
                notification_type="invoice_sent",
                context=context,
                patient_id=patient.id,
                channels=[send_method],
                force_send=True,
                triggered_by_event="invoice.sent",
            )

    @staticmethod
    async def on_budget_accepted(data: dict[str, Any], *, db: AsyncSession) -> None:
        """Handle budget.accepted event.

        Queues the budget acceptance confirmation for the patient.

        Transactional (ADR 0019): queues the message on the publisher's
        session. Nothing is sent here — the outbox tick owns the network
        I/O — so a rolled-back request queues nothing, and the rows this
        reads are the publisher's own (issue #183).
        """
        from app.modules.budget.models import Budget
        from app.modules.notifications.gateway import NotificationGateway
        from app.modules.patients.models import Patient

        try:
            clinic_id = UUID(data["clinic_id"])
            budget_id = UUID(data["budget_id"])

            async with db.begin_nested():
                # Get budget
                result = await db.execute(
                    select(Budget).where(Budget.clinic_id == clinic_id, Budget.id == budget_id)
                )
                budget = result.scalar_one_or_none()
                if not budget:
                    return

                # Get patient
                result = await db.execute(
                    select(Patient).where(
                        Patient.clinic_id == clinic_id, Patient.id == budget.patient_id
                    )
                )
                patient = result.scalar_one_or_none()
                if not _has_contact(patient):
                    return

                # Get clinic info
                from app.core.auth.models import Clinic

                result = await db.execute(select(Clinic).where(Clinic.id == clinic_id))
                clinic = result.scalar_one_or_none()

                # Build context
                context = {
                    "patient_name": f"{patient.first_name} {patient.last_name}",
                    "budget_number": budget.budget_number,
                    "accepted_date": budget.updated_at.isoformat(),
                    "total": float(budget.total),
                    "notes": budget.patient_notes,
                    "clinic_name": clinic.name if clinic else settings.DENTISFLOW_PRODUCT_NAME,
                    "clinic_phone": clinic.phone if clinic else None,
                }

                await NotificationGateway.enqueue(
                    db=db,
                    clinic_id=clinic_id,
                    notification_type="budget_accepted",
                    context=context,
                    patient_id=patient.id,
                    triggered_by_event="budget.accepted",
                )

        except Exception as e:
            logger.error(f"Error handling budget.accepted: {e}", exc_info=True)

    @staticmethod
    async def on_budget_reminder_sent(data: dict[str, Any], *, db: AsyncSession) -> None:
        """Handle budget.reminder_sent event (7d / 14d milestones).

        The budget cron (and the manual ``/send-reminder`` endpoint) only
        stamps ``last_reminder_sent_at`` and publishes the event — this
        handler is what actually queues a patient-visible message through
        the gateway (issue #287 bug 7: before it existed, the timeline
        recorded a reminder no patient ever received).

        Transactional (ADR 0019): queues the message on the publisher's
        session. Nothing is sent here — the outbox tick owns the network
        I/O — so a rolled-back request queues nothing, and the rows this
        reads are the publisher's own (issue #183).
        """
        from app.modules.budget.models import Budget
        from app.modules.notifications.gateway import NotificationGateway
        from app.modules.patients.models import Patient

        try:
            clinic_id = UUID(data["clinic_id"])
            budget_id = UUID(data["budget_id"])
            milestone_days = data.get("milestone_days")

            async with db.begin_nested():
                # Get budget
                result = await db.execute(
                    select(Budget).where(Budget.clinic_id == clinic_id, Budget.id == budget_id)
                )
                budget = result.scalar_one_or_none()
                if not budget:
                    return

                # Get patient
                result = await db.execute(
                    select(Patient).where(
                        Patient.clinic_id == clinic_id, Patient.id == budget.patient_id
                    )
                )
                patient = result.scalar_one_or_none()
                if patient is None:
                    return
                # GitHub #105 (DF-104): this used to short-circuit on
                # `not _has_contact(patient)` and return with zero trace —
                # no CommunicationMessage row, no event, nothing an
                # operator could ever see. `enqueue()` below already
                # resolves a contactless patient to its own
                # `_skip(..., "no_viable_channel", ...)` (every channel in
                # `_resolve_channel` requires a non-empty address), which
                # writes a real, reason-carrying `skipped` row — so this
                # case is just allowed to fall through to the same path
                # every other skip reason (opted out, channel disabled,
                # rate-limited) already takes, instead of being a special,
                # silent exception to it.

                # Get clinic info
                from app.core.auth.models import Clinic

                result = await db.execute(select(Clinic).where(Clinic.id == clinic_id))
                clinic = result.scalar_one_or_none()

                context = {
                    "patient_name": f"{patient.first_name} {patient.last_name}",
                    "budget_number": budget.budget_number,
                    "milestone_days": milestone_days,
                    "total": float(budget.total) if budget.total is not None else None,
                    "valid_until": budget.valid_until.isoformat() if budget.valid_until else None,
                    "public_url": _public_budget_url(budget.public_token),
                    "clinic_name": clinic.name if clinic else settings.DENTISFLOW_PRODUCT_NAME,
                    "clinic_phone": clinic.phone if clinic else None,
                }

                # No force_send: the clinic-level budget_reminder toggle and
                # the patient's per-type opt-out both apply. A skip still
                # writes a `skipped` row with the real reason (GitHub #105)
                # instead of vanishing silently. No `dedup_key` here,
                # deliberately: unlike the appointment-reminder sweep
                # (keyed on appointment+revision, #88/#122), this same
                # handler backs both the cron's own milestone-gated path
                # (already idempotent per-milestone via `reminder_Xd_
                # sent_at`, checked before `send_reminder` is ever called
                # again) AND the manual "prod the patient again" endpoint,
                # which is explicitly meant to be callable repeatedly for
                # the same budget — a dedup_key here would silently turn
                # a legitimate second manual reminder into a no-op.
                await NotificationGateway.enqueue(
                    db=db,
                    clinic_id=clinic_id,
                    notification_type="budget_reminder",
                    context=context,
                    patient_id=patient.id,
                    triggered_by_event="budget.reminder_sent",
                )

        except Exception as e:
            logger.error(f"Error handling budget.reminder_sent: {e}", exc_info=True)

    @staticmethod
    async def on_copilot_digest_requested(data: dict[str, Any]) -> None:
        """Bug A3: copilot's own digest send used to bypass this module
        entirely. ``copilot`` deliberately keeps ``manifest.depends = []``
        (ADR 0003) so it cannot import ``NotificationGateway`` directly —
        it publishes the fully-resolved send request instead, and this
        handler does the actual, durable enqueue using only the payload's
        own data (no query against any copilot model or table, so this
        module does not need ``copilot`` in its own ``depends`` either).

        Own-session: ``copilot/tasks.py`` publishes this without ``db=``
        (its own session has already committed by the time this runs; see
        that module's comment on why the agent/session rows it writes are
        committed independently of this).

        Staff recipient, not a patient: ``patient_id`` is deliberately
        never set. ``NotificationGateway.enqueue``'s consent/preference
        path (``NotificationPreference``, ``do_not_contact``) is entirely
        patient-shaped and must not run for a staff send — confirmed by
        inspection: every branch that matters (``patient is not None and
        ...``) is already false when ``patient_id`` is ``None``, so this
        is the same, already-safe path other patient_id=None sends use,
        not a new carve-out. ``force_send=True`` because copilot's own
        ``digest_enabled`` + recipient-list settings are the real gate,
        already checked upstream — the generic clinic-level per-type
        toggle this module owns is not copilot's to answer. ``channels``
        is pinned to email only: WhatsApp/SMS/Push resolution all hard-
        require a ``Patient`` today (see the staff-notification-channel
        finding, B35a) — not attempted here.
        """
        from app.database import async_session_maker

        from .gateway import NotificationGateway

        try:
            clinic_id = UUID(data["clinic_id"])
            to_email = data["to_email"]
        except (KeyError, ValueError, TypeError) as e:
            logger.error(f"Error handling copilot.digest.requested: {e}", exc_info=True)
            return

        try:
            async with async_session_maker() as db:
                await NotificationGateway.enqueue(
                    db=db,
                    clinic_id=clinic_id,
                    notification_type="copilot_morning_digest",
                    context=data.get("context") or {},
                    to_address=to_email,
                    channels=["email"],
                    force_send=True,
                    subject=data.get("subject"),
                    dedup_key=data.get("dedup_key"),
                    triggered_by_event="copilot.digest.requested",
                )
                await db.commit()
        except Exception as e:  # noqa: BLE001 — own-session, never raise
            logger.error(f"Error handling copilot.digest.requested: {e}", exc_info=True)

    @staticmethod
    async def on_prescription_issued(data: dict[str, Any], *, db: AsyncSession) -> None:
        """Handle prescription.issued event (B34).

        Transactional (ADR 0019): ``prescriptions/service.py`` publishes
        with ``db=db`` right after issuing, so this queues the message on
        the publisher's own session — a rolled-back issue queues nothing.
        """
        from app.modules.notifications.gateway import NotificationGateway
        from app.modules.patients.models import Patient
        from app.modules.prescriptions.models import Prescription, PrescriptionItem

        try:
            clinic_id = UUID(data["clinic_id"])
            prescription_id = UUID(data["prescription_id"])

            async with db.begin_nested():
                result = await db.execute(
                    select(Prescription).where(
                        Prescription.clinic_id == clinic_id, Prescription.id == prescription_id
                    )
                )
                prescription = result.scalar_one_or_none()
                if not prescription:
                    return

                result = await db.execute(
                    select(Patient).where(
                        Patient.clinic_id == clinic_id, Patient.id == prescription.patient_id
                    )
                )
                patient = result.scalar_one_or_none()
                if not _has_contact(patient):
                    return

                from app.core.auth.models import Clinic

                result = await db.execute(select(Clinic).where(Clinic.id == clinic_id))
                clinic = result.scalar_one_or_none()

                result = await db.execute(
                    select(PrescriptionItem)
                    .where(PrescriptionItem.prescription_id == prescription_id)
                    .order_by(PrescriptionItem.sort_order)
                )
                items = result.scalars().all()
                medications = [
                    {
                        "medication_name": item.medication_name,
                        "dosage": item.dosage,
                        "frequency": item.frequency,
                        "duration": item.duration,
                        "instructions": item.instructions,
                    }
                    for item in items
                ]

                context = {
                    "patient_name": f"{patient.first_name} {patient.last_name}",
                    "prescriber_name": prescription.prescriber_name,
                    "issued_date": prescription.issued_at.isoformat()
                    if prescription.issued_at
                    else None,
                    "medications": medications,
                    "clinic_name": clinic.name if clinic else settings.DENTISFLOW_PRODUCT_NAME,
                    "clinic_phone": clinic.phone if clinic else None,
                    "clinic_address": clinic.address if clinic else None,
                }

                await NotificationGateway.enqueue(
                    db=db,
                    clinic_id=clinic_id,
                    notification_type="prescription_issued",
                    context=context,
                    patient_id=patient.id,
                    triggered_by_event="prescription.issued",
                )

        except Exception as e:
            logger.error(f"Error handling prescription.issued: {e}", exc_info=True)

    @staticmethod
    async def on_payment_recorded(data: dict[str, Any], *, db: AsyncSession) -> None:
        """Handle payment.recorded event (B34).

        Transactional (ADR 0019), closed 2026-12-23 (second instance of
        the B34-TX bug class — see ``on_treatment_plan_treatment_completed``
        above for the first, GitHub #29/DF-28). Previously own-session,
        and documented as a *deliberate* choice — that reasoning was
        wrong. ``payments/workflow.py``'s ``record_payment`` dispatches
        subscribers to ``PAYMENT_RECORDED`` in registration order, and
        this module is mounted (hence registered) before ``treasury``.
        With the old own-session shape: this handler ran first, queued
        a "payment received" notification on its OWN independent
        connection, and committed it immediately and irreversibly;
        ``treasury.events.on_payment_recorded`` then ran second, on the
        publisher's own session — and since it's transactional
        (declares ``db``, raises rather than swallows per
        ``posting.py``'s own module docstring), a posting failure (an
        unmapped method, a routing failure, a genuine idempotency
        conflict) propagated out through ``record_payment``, rolling
        back the *entire* payment, ``Payment`` row included. Net result:
        the payment never existed, but a "you paid $X" notification had
        already been durably committed and queued for real delivery —
        a false payment confirmation for a payment that doesn't exist.

        Fixed the same way ``on_treatment_plan_treatment_completed`` was:
        this handler now declares ``db`` and runs inside the publisher's
        own session via ``begin_nested()`` (a SAVEPOINT), same shape as
        the sibling ``on_credit_note_issued`` below — no independent
        ``db.commit()`` call anywhere in this function. The notification's
        fate is now tied to whatever the publisher's own outer transaction
        ultimately does: if the payment commits, the savepoint's work
        commits with it; if anything downstream (treasury included)
        rolls the outer transaction back, this queued notification rolls
        back too, since it was never independently committed. A
        notification-side failure (a bad address, a suppression hit, a
        receipt-PDF render error) still can't block the payment itself —
        the outer ``try/except Exception: logger.error(...)`` below is
        unchanged and still swallows everything raised inside this
        handler before it could ever reach ``event_bus.publish``'s own
        re-raise path.
        """
        from app.modules.notifications.gateway import NotificationGateway
        from app.modules.patients.models import Patient

        try:
            clinic_id = UUID(data["clinic_id"])
            patient_id = UUID(data["patient_id"])
            payment_id = data["payment_id"]
        except (KeyError, ValueError, TypeError) as e:
            logger.error(f"Error handling payment.recorded: {e}", exc_info=True)
            return

        try:
            async with db.begin_nested():
                result = await db.execute(
                    select(Patient).where(Patient.clinic_id == clinic_id, Patient.id == patient_id)
                )
                patient = result.scalar_one_or_none()
                if not _has_contact(patient):
                    return

                from app.core.auth.models import Clinic

                result = await db.execute(select(Clinic).where(Clinic.id == clinic_id))
                clinic = result.scalar_one_or_none()

                context = {
                    "patient_name": f"{patient.first_name} {patient.last_name}",
                    "amount": data.get("amount"),
                    "currency": data.get("currency"),
                    "method": data.get("method"),
                    "payment_date": data.get("payment_date", "")[:10]
                    if data.get("payment_date")
                    else None,
                    "clinic_name": clinic.name if clinic else settings.DENTISFLOW_PRODUCT_NAME,
                    "clinic_phone": clinic.phone if clinic else None,
                }

                # GAP-01 (financial architecture program F5): "payments" is
                # in this module's own manifest.depends (same shape as the
                # prescriptions/staff_tasks/lab_orders deps just above) —
                # the thin event payload has everything the *text*
                # notification needs, but the attached PDF needs the real
                # Payment row. Best-effort: a PDF-render failure must never
                # block the payment-recorded notification itself.
                try:
                    from app.modules.payments.models import Payment as PaymentModel
                    from app.modules.payments.receipt import (
                        PaymentReceiptService,
                        receipt_attachment,
                    )

                    from .service import resolve_clinic_communication_locale

                    payment_row = await db.get(PaymentModel, UUID(payment_id))
                    if payment_row is not None:
                        pdf_locale = await resolve_clinic_communication_locale(db, clinic_id)
                        pdf_bytes = await PaymentReceiptService.generate_pdf(
                            payment_row, clinic, patient, locale=pdf_locale
                        )
                        context["_receipt_attachment"] = receipt_attachment(
                            pdf_bytes, filename=f"recibo_{str(payment_row.id)[:8]}.pdf"
                        )
                except Exception:  # noqa: BLE001 — never block the notification over a PDF
                    logger.warning(
                        "notifications: failed to render payment receipt for %s",
                        payment_id,
                        exc_info=True,
                    )

                await NotificationGateway.enqueue(
                    db=db,
                    clinic_id=clinic_id,
                    notification_type="payment_recorded",
                    context=context,
                    patient_id=patient.id,
                    triggered_by_event="payment.recorded",
                    # E4: a double-submitted "record payment" request
                    # publishes this event twice for one real payment;
                    # dedup on the payment's own id (unique by
                    # construction, one notification per payment ever).
                    dedup_key=f"payment_recorded:{payment_id}",
                )

        except Exception as e:
            logger.error(f"Error handling payment.recorded: {e}", exc_info=True)

    @staticmethod
    async def on_credit_note_issued(data: dict[str, Any], *, db: AsyncSession) -> None:
        """Handle credit_note.issued event (B34).

        Transactional (ADR 0019): ``billing/workflow.py`` now publishes
        this with ``db=db`` (it had zero publishers before this pass —
        Phase 1 reconciliation D.2/D.4) right after issuing the credit
        note, so this queues on the publisher's own session.
        """
        from app.modules.notifications.gateway import NotificationGateway
        from app.modules.patients.models import Patient

        try:
            clinic_id = UUID(data["clinic_id"])
            patient_id = UUID(data["patient_id"])

            async with db.begin_nested():
                result = await db.execute(
                    select(Patient).where(Patient.clinic_id == clinic_id, Patient.id == patient_id)
                )
                patient = result.scalar_one_or_none()
                if not _has_contact(patient):
                    return

                from app.core.auth.models import Clinic

                result = await db.execute(select(Clinic).where(Clinic.id == clinic_id))
                clinic = result.scalar_one_or_none()

                # GitHub #380: the event carries the issued document's own
                # currency (CUR-08) since billing/workflow.py's own fix —
                # a missing value here means an older, pre-fix event (or a
                # pre-CUR-08 invoice with no snapshot at all); fall back to
                # the live credit note's own `currency` column rather than
                # silently letting core/email/service.py's clinic-current
                # fallback run, which is exactly the relabeling bug this
                # closes. Only true "never had one" cases reach that
                # fallback, same as before.
                currency = data.get("currency")
                if not currency:
                    credit_note_id = data.get("credit_note_id")
                    if credit_note_id:
                        from app.modules.billing.models import Invoice as _Invoice

                        currency = (
                            await db.execute(
                                select(_Invoice.currency).where(
                                    _Invoice.id == UUID(credit_note_id),
                                    _Invoice.clinic_id == clinic_id,
                                )
                            )
                        ).scalar_one_or_none()

                context = {
                    "patient_name": f"{patient.first_name} {patient.last_name}",
                    "credit_note_number": data.get("credit_note_number"),
                    "original_invoice_number": data.get("original_invoice_number"),
                    "total": data.get("total"),
                    "clinic_name": clinic.name if clinic else settings.DENTISFLOW_PRODUCT_NAME,
                    "clinic_phone": clinic.phone if clinic else None,
                }
                if currency:
                    context["currency"] = currency

                await NotificationGateway.enqueue(
                    db=db,
                    clinic_id=clinic_id,
                    notification_type="credit_note_issued",
                    context=context,
                    patient_id=patient.id,
                    triggered_by_event="credit_note.issued",
                )

        except Exception as e:
            logger.error(f"Error handling credit_note.issued: {e}", exc_info=True)

    @staticmethod
    async def on_treatment_plan_treatment_completed(
        data: dict[str, Any], *, db: AsyncSession
    ) -> None:
        """Handle treatment_plan.treatment_completed event (B34).

        This is the event that actually fires for a completed treatment —
        the bare "treatment.completed" value the original roadmap doc
        named has zero publishers anywhere in the codebase (Phase 1
        reconciliation D.2); subscribing to it would be dead code.
        (Deliberately not spelled as the dotted ``EventType`` attribute
        here — `generate_catalogs.py`'s publisher scanner matches that
        literal token anywhere in a file that publishes dynamically,
        which would misattribute this comment as a real publisher.)

        Transactional (ADR 0019), closed 2026-12-20 (GitHub #29, DF-28 ·
        B34-TX). Previously own-session: it opened its own connection and
        committed a queued "treatment completed" message immediately,
        independent of the publisher's own transaction — all three
        publishers of this event (``treatment_plan/events.py``'s
        ``on_appointment_completed``/``on_treatment_performed``, and
        ``treatment_plan/service.py``'s ``_finalize_item``) can still fail
        *after* this point in the same request (e.g. the subsequent
        ``_check_and_complete_plan`` call, or the route's own final
        commit) and roll the clinical completion back — but the
        already-committed notification survived regardless, so a patient
        could receive a "your treatment is complete" message for work
        that was never actually finalized. Now runs inside the
        publisher's own session via ``begin_nested()`` (same shape as the
        sibling ``on_credit_note_issued`` above): a notification-enqueue
        failure can't block the real clinical completion (the savepoint
        rolls back on its own, caught and logged below, never
        propagated), but a later rollback of the *outer* transaction now
        correctly takes this queued message down with it too, since it
        was never independently committed.
        """
        from app.modules.notifications.gateway import NotificationGateway
        from app.modules.patients.models import Patient

        try:
            clinic_id = UUID(data["clinic_id"])
            patient_id_raw = data.get("patient_id")
            if not patient_id_raw:
                return
            patient_id = UUID(patient_id_raw)
            item_id = data["item_id"]
        except (KeyError, ValueError, TypeError) as e:
            logger.error(f"Error handling treatment_plan.treatment_completed: {e}", exc_info=True)
            return

        try:
            async with db.begin_nested():
                result = await db.execute(
                    select(Patient).where(Patient.clinic_id == clinic_id, Patient.id == patient_id)
                )
                patient = result.scalar_one_or_none()
                if not _has_contact(patient):
                    return

                from app.core.auth.models import Clinic

                result = await db.execute(select(Clinic).where(Clinic.id == clinic_id))
                clinic = result.scalar_one_or_none()

                context = {
                    "patient_name": f"{patient.first_name} {patient.last_name}",
                    "treatment_name": data.get("item_name"),
                    "clinic_name": clinic.name if clinic else settings.DENTISFLOW_PRODUCT_NAME,
                    "clinic_phone": clinic.phone if clinic else None,
                }

                await NotificationGateway.enqueue(
                    db=db,
                    clinic_id=clinic_id,
                    notification_type="treatment_completed",
                    context=context,
                    patient_id=patient.id,
                    triggered_by_event="treatment_plan.treatment_completed",
                    # E4: a double-submitted "complete treatment" request
                    # publishes this event twice for one real completion;
                    # dedup on the plan item's own id (unique by
                    # construction, one notification per item ever
                    # completed).
                    dedup_key=f"treatment_completed:{item_id}",
                )

        except Exception as e:
            logger.error(f"Error handling treatment_plan.treatment_completed: {e}", exc_info=True)

    @staticmethod
    async def on_staff_task_created(data: dict[str, Any], *, db: AsyncSession) -> None:
        """Handle staff_task.created event (B34).

        Staff recipient, not a patient: a task's ``assignee_id`` is a
        ``User``, so this resolves their email and sends with
        ``to_address`` + ``force_send=True`` + ``channels=["email"]``,
        same shape as `on_copilot_digest_requested` above — the patient
        consent/preference path in ``NotificationGateway.enqueue`` never
        runs because ``patient_id`` stays ``None``. Unassigned tasks
        (``assignee_id is None``) have no one to notify; skipped.

        Transactional (ADR 0019): ``staff_tasks/service.py`` publishes
        with ``db=db``.
        """
        from app.core.auth.models import User
        from app.modules.notifications.gateway import NotificationGateway
        from app.modules.staff_tasks.models import StaffTask

        try:
            clinic_id = UUID(data["clinic_id"])
            assignee_id_raw = data.get("assignee_id")
            if not assignee_id_raw:
                return
            assignee_id = UUID(assignee_id_raw)
            task_id = UUID(data["task_id"])

            async with db.begin_nested():
                result = await db.execute(select(User).where(User.id == assignee_id))
                assignee = result.scalar_one_or_none()
                if not assignee or not assignee.email:
                    return

                result = await db.execute(
                    select(StaffTask).where(
                        StaffTask.clinic_id == clinic_id, StaffTask.id == task_id
                    )
                )
                task = result.scalar_one_or_none()
                if not task:
                    return

                context = {
                    "assignee_name": assignee.first_name,
                    "task_title": task.title,
                    "task_details": task.details,
                    "priority": task.priority,
                    "due_date": task.due_date.isoformat() if task.due_date else None,
                }

                await NotificationGateway.enqueue(
                    db=db,
                    clinic_id=clinic_id,
                    notification_type="staff_task_created",
                    context=context,
                    to_address=assignee.email,
                    channels=["email"],
                    force_send=True,
                    triggered_by_event="staff_task.created",
                )

        except Exception as e:
            logger.error(f"Error handling staff_task.created: {e}", exc_info=True)

    @staticmethod
    async def on_lab_order_status_changed(data: dict[str, Any], *, db: AsyncSession) -> None:
        """Handle lab_order.status_changed event (B34).

        Staff recipient, not a patient (Phase 1 reconciliation D.2): a
        lab order's status is a clinic/lab logistics concern — whoever
        sent the order (``created_by``) is notified by email, same
        ``to_address`` + ``force_send=True`` shape as
        `on_staff_task_created` above. Orders with no recorded creator
        (pre-existing rows from before ``created_by`` was tracked) have
        no one to notify; skipped.

        Transactional (ADR 0019): ``lab_orders/service.py`` publishes
        with ``db=db``.
        """
        from app.core.auth.models import User
        from app.modules.lab_orders.models import LabOrder
        from app.modules.notifications.gateway import NotificationGateway

        try:
            clinic_id = UUID(data["clinic_id"])
            order_id = UUID(data["order_id"])

            async with db.begin_nested():
                result = await db.execute(
                    select(LabOrder).where(LabOrder.clinic_id == clinic_id, LabOrder.id == order_id)
                )
                order = result.scalar_one_or_none()
                if not order or not order.created_by:
                    return

                result = await db.execute(select(User).where(User.id == order.created_by))
                creator = result.scalar_one_or_none()
                if not creator or not creator.email:
                    return

                context = {
                    "recipient_name": creator.first_name,
                    "order_id": str(order.id),
                    "status": data.get("status"),
                    "work_type": data.get("work_type"),
                    "tooth_reference": data.get("tooth_reference"),
                }

                await NotificationGateway.enqueue(
                    db=db,
                    clinic_id=clinic_id,
                    notification_type="lab_order_status_changed",
                    context=context,
                    to_address=creator.email,
                    channels=["email"],
                    force_send=True,
                    triggered_by_event="lab_order.status_changed",
                )

        except Exception as e:
            logger.error(f"Error handling lab_order.status_changed: {e}", exc_info=True)

    @staticmethod
    async def on_notification_failed(data: dict[str, Any]) -> None:
        """Debounced admin alert on a repeated email delivery failure.

        Own-session: ``NotificationGateway._publish`` (gateway.py) calls
        ``event_bus.publish(event_type, payload)`` with no ``db=`` for
        every channel's failures — declaring a ``db`` keyword here would
        make the event bus raise ``RuntimeError`` on every failed
        notification in the system, same reasoning as
        ``on_payment_recorded`` above.

        Direct-send, not gateway-routed, deliberately: this is a
        systemic/administrative alert (the gateway itself failing),
        exactly like ``verifactu._notify_rejected``'s own role for its
        event — routing it back through the gateway it is reporting on
        would also need a new, vocabulary-registered notification_type
        for no real benefit (this alert is mandatory and not meant to
        be a clinic-configurable preference).

        Filters to ``channel == "email"`` — SMS/WhatsApp failures are
        not this alert's concern (they have their own rate-limit skip
        reasons, not a delivery failure in the same sense).

        GitHub #95 (DF-94): also filters out ``is_test_send`` — a failed
        template test-send is diagnostic (an admin actively testing a
        template/provider config), not an operational signal, and must
        never consume this alert's own throttle: doing so used to let a
        failed test silence the NEXT genuine production failure for the
        rest of the 30-minute window, with zero admins ever notified
        about the real outage.
        """
        from app.database import async_session_maker

        if data.get("channel") != "email" or data.get("is_test_send"):
            return

        try:
            clinic_id = UUID(data["clinic_id"])
        except (KeyError, ValueError, TypeError) as e:
            logger.error(f"Error handling notification.failed: {e}", exc_info=True)
            return

        try:
            async with async_session_maker() as db:
                from app.core.auth.models import Clinic, ClinicMembership, User
                from app.core.email.providers.base import EmailStatus
                from app.core.email.service import email_service

                from .models import ClinicNotificationSettings

                result = await db.execute(
                    select(ClinicNotificationSettings)
                    .where(ClinicNotificationSettings.clinic_id == clinic_id)
                    .with_for_update()
                    .execution_options(populate_existing=True)
                )
                settings_row = result.scalar_one_or_none()
                if settings_row is None:
                    # No settings row means no throttle counter to update —
                    # sending anyway would be unbounded, exactly what this
                    # handler exists to prevent. Bug A5 (auto-created
                    # settings row on clinic.created) means this should not
                    # happen in practice; treat it as a hard stop, not a
                    # silent unthrottled send.
                    logger.warning(
                        f"No ClinicNotificationSettings row for clinic {clinic_id} — "
                        "skipping delivery-failure alert rather than sending unthrottled"
                    )
                    return
                now = datetime.now(UTC)
                if (
                    settings_row.last_failure_alert_at is not None
                    and settings_row.last_failure_alert_at >= now - FAILURE_ALERT_THROTTLE
                ):
                    return

                result = await db.execute(
                    select(User)
                    .join(ClinicMembership, ClinicMembership.user_id == User.id)
                    .where(
                        ClinicMembership.clinic_id == clinic_id,
                        ClinicMembership.role == "admin",
                        User.is_active.is_(True),
                    )
                )
                admins = list(result.scalars())
                if not admins:
                    return

                result = await db.execute(select(Clinic).where(Clinic.id == clinic_id))
                clinic = result.scalar_one_or_none()

                context_base = {
                    "clinic_name": clinic.name if clinic else settings.DENTISFLOW_PRODUCT_NAME,
                    "template_key": data.get("template_key"),
                    "error_message": data.get("error_message"),
                }

                # GitHub #95 (DF-94): the throttle used to advance
                # unconditionally after this loop, regardless of whether
                # any admin alert actually sent — if the alert itself
                # returned FAILED or SKIPPED (plausible exactly when this
                # fires: the deployment's own email path is what's
                # broken), the next genuine failure within the throttle
                # window was silently swallowed with no admin ever
                # actually notified. Only a real EmailStatus.SUCCESS to
                # at least one admin counts as "alerted".
                delivered = False
                for admin in admins:
                    if not admin.email:
                        continue
                    ctx = dict(context_base, admin_name=admin.full_name)
                    result = await email_service.send_templated(
                        to_email=admin.email,
                        to_name=admin.full_name,
                        template_key="email_delivery_failure_alert",
                        context=ctx,
                        subject="Email delivery is failing — action required",
                        locale="en",
                        db=db,
                        clinic_id=clinic_id,
                    )
                    if result.status == EmailStatus.SUCCESS:
                        delivered = True

                if delivered:
                    settings_row.last_failure_alert_at = now
                await db.commit()

        except Exception as e:  # noqa: BLE001 — own-session, never raise
            logger.error(f"Error handling notification.failed: {e}", exc_info=True)
