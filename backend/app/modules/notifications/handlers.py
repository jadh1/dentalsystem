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
from typing import Any
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings

from .service import budget_treatments_context

logger = logging.getLogger(__name__)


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
                context = {
                    "patient_name": f"{patient.first_name} {patient.last_name}",
                    "appointment_date": appointment.start_time.strftime("%d/%m/%Y"),
                    "appointment_time": appointment.start_time.strftime("%H:%M"),
                    "professional_name": professional_name,
                    "clinic_name": clinic.name if clinic else settings.DENTISFLOW_PRODUCT_NAME,
                    "clinic_phone": clinic.phone if clinic else None,
                    "clinic_address": clinic.address if clinic else None,
                }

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
                    "appointment_date": appointment.start_time.strftime("%d/%m/%Y"),
                    "appointment_time": appointment.start_time.strftime("%H:%M"),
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
    async def on_appointment_updated(data: dict[str, Any]) -> None:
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

        Own-session (ADR 0019): ``agenda/service.py`` publishes
        ``APPOINTMENT_UPDATED`` without ``db=`` (it's a plain field edit, not
        a status transition — the row already exists from an earlier,
        already-committed request), so a handler declaring a ``db`` keyword
        parameter would make the event bus raise ``RuntimeError`` at publish
        time for *every* appointment update in the system, transactional or
        not — this must open its own session, same as `on_patient_created`
        below.
        """
        from app.database import async_session_maker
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
            async with async_session_maker() as db:
                result = await db.execute(
                    select(Appointment).where(
                        Appointment.clinic_id == clinic_id, Appointment.id == appointment_id
                    )
                )
                appointment = result.scalar_one_or_none()
                if not appointment:
                    return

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

                        context = {
                            "patient_name": f"{patient.first_name} {patient.last_name}",
                            "appointment_date": appointment.start_time.strftime("%d/%m/%Y"),
                            "appointment_time": appointment.start_time.strftime("%H:%M"),
                            "professional_name": professional_name,
                            "clinic_name": clinic.name
                            if clinic
                            else settings.DENTISFLOW_PRODUCT_NAME,
                            "clinic_phone": clinic.phone if clinic else None,
                            "clinic_address": clinic.address if clinic else None,
                        }
                        old_start_time = data.get("old_start_time")
                        if old_start_time:
                            from datetime import datetime as _dt

                            old_dt = _dt.fromisoformat(old_start_time)
                            context["old_appointment_date"] = old_dt.strftime("%d/%m/%Y")
                            context["old_appointment_time"] = old_dt.strftime("%H:%M")

                        await NotificationGateway.enqueue(
                            db=db,
                            clinic_id=clinic_id,
                            notification_type="appointment_reschedule",
                            context=context,
                            patient_id=patient.id,
                            triggered_by_event="appointment.updated",
                        )

                await db.commit()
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

        try:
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
                    return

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
                    "budget_date": budget.valid_from.strftime("%d/%m/%Y"),
                    "treatments": treatments,
                    "subtotal": float(budget.subtotal),
                    "discount_amount": float(budget.total_discount)
                    if budget.total_discount
                    else None,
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
                await NotificationGateway.enqueue(
                    db=db,
                    clinic_id=clinic_id,
                    notification_type="budget_sent",
                    context=context,
                    patient_id=patient.id,
                    channels=[send_method],
                    force_send=True,
                    triggered_by_event="budget.sent",
                )

        except Exception as e:
            logger.error(f"Error handling budget.sent: {e}", exc_info=True)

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
        """
        from app.modules.billing.models import Invoice, InvoiceItem
        from app.modules.notifications.gateway import NotificationGateway
        from app.modules.patients.models import Patient

        # Only queue when staff explicitly picked a channel.
        send_method = data.get("send_method", "manual")
        if send_method not in ("email", "whatsapp"):
            logger.info(
                f"Invoice sent manually (no channel), skipping notification: {data.get('invoice_id')}"
            )
            return

        try:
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

                # Build context
                context = {
                    "patient_name": f"{patient.first_name} {patient.last_name}",
                    "invoice_number": invoice.invoice_number,
                    "invoice_date": invoice.issue_date.strftime("%d/%m/%Y")
                    if invoice.issue_date
                    else None,
                    "due_date": invoice.due_date.strftime("%d/%m/%Y") if invoice.due_date else None,
                    "items": invoice_items,
                    "subtotal": float(invoice.subtotal),
                    "total_discount": float(invoice.total_discount)
                    if invoice.total_discount
                    else None,
                    "total_tax": float(invoice.total_tax) if invoice.total_tax else None,
                    "total": float(invoice.total),
                    "balance_due": float(invoice.balance_due),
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

        except Exception as e:
            logger.error(f"Error handling invoice.sent: {e}", exc_info=True)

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
                    "accepted_date": budget.updated_at.strftime("%d/%m/%Y"),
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
                if not _has_contact(patient):
                    logger.info(
                        f"Patient has no email or phone, skipping budget reminder: {budget_id}"
                    )
                    return

                # Get clinic info
                from app.core.auth.models import Clinic

                result = await db.execute(select(Clinic).where(Clinic.id == clinic_id))
                clinic = result.scalar_one_or_none()

                context = {
                    "patient_name": f"{patient.first_name} {patient.last_name}",
                    "budget_number": budget.budget_number,
                    "milestone_days": milestone_days,
                    "total": float(budget.total) if budget.total is not None else None,
                    "valid_until": budget.valid_until.strftime("%d/%m/%Y")
                    if budget.valid_until
                    else None,
                    "public_url": _public_budget_url(budget.public_token),
                    "clinic_name": clinic.name if clinic else settings.DENTISFLOW_PRODUCT_NAME,
                    "clinic_phone": clinic.phone if clinic else None,
                }

                # No force_send: the clinic-level budget_reminder toggle and
                # the patient's per-type opt-out both apply. A skip still
                # writes an outbox row with the real reason, so "reminder
                # sent" on the timeline is never silent again.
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
