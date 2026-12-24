"""Multi-channel notification gateway: consent gate, channel resolution,
outbox enqueue, and the dispatch loop.

Our communications logic lives here; adapters (email, whatsapp_kapso, …) only
put a rendered message on the wire. ``enqueue`` never touches the network — it
persists a ``queued`` row and returns; the scheduled ``dispatch_outbox`` job
sends with retry/backoff.
"""

import logging
import re
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID

from sqlalchemy import func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.events import EventType, event_bus
from app.core.utils.dates import clinic_day_bounds_for, clinic_zone_for

from .channels import Channel, OutboundMessage, SendStatus, channel_registry
from .email_template_catalog import EMAIL_LOCALES
from .models import CommunicationMessage, NotificationPreference
from .service import NotificationService, resolve_clinic_communication_locale

logger = logging.getLogger(__name__)

_BACKOFF_CAP_SECONDS = 3600
_DISPATCH_BATCH = 50
_SESSION_WINDOW = timedelta(hours=24)
# Bug A2: how long a row may sit in "sending" before being treated as
# stuck. Generous relative to any adapter's real timeout (SMTP/HTTP calls
# in this codebase all fail well under a minute) — this is a crash-
# recovery backstop, not a normal-path timeout.
_STUCK_SENDING_AFTER = timedelta(minutes=10)

# WhatsApp/SMS opt-out convention (Phase 5 "WhatsApp opt-out" repair item):
# an inbound reply whose ENTIRE body (not a substring) is one of these
# keywords, case/punctuation-insensitive, flips the same ``do_not_contact``
# flag every other channel already honors as a hard send-side block
# (``enqueue`` above) — one consent flag, not a WhatsApp-only toggle.
# Substring matching would misfire on a legitimate message that merely
# contains the word (e.g. "no puedo parar de toser").
_OPT_OUT_KEYWORDS = frozenset({"stop", "parar", "baja", "cancelar", "unsubscribe"})


def _is_opt_out_message(body: str) -> bool:
    normalized = re.sub(r"[^\w]", "", (body or "").strip().lower())
    return normalized in _OPT_OUT_KEYWORDS


def _backoff_seconds(attempts: int) -> int:
    """Exponential backoff with cap: 1m, 2m, 4m, … ≤ 1h."""
    return min(60 * (2 ** max(0, attempts - 1)), _BACKOFF_CAP_SECONDS)


def _session_window_open(prefs) -> bool:
    """True when the patient's 24h free-form session window is still open
    (i.e. they sent us an inbound message less than 24h ago)."""
    last = getattr(prefs, "last_inbound_at", None) if prefs is not None else None
    if last is None:
        return False
    if last.tzinfo is None:
        last = last.replace(tzinfo=UTC)
    return datetime.now(UTC) - last < _SESSION_WINDOW


def _sanitize(context: dict[str, Any]) -> dict[str, Any]:
    return {k: v for k, v in context.items() if k not in ("password", "token")}


def _quiet_hours_resume_at(quiet_hours: dict, tz, now_utc: datetime) -> datetime | None:
    """``None`` if ``now_utc`` isn't inside the quiet-hours window (send
    immediately, the existing behavior); otherwise the UTC instant the
    window ends — the caller sets this as ``next_attempt_at`` so the
    message is deferred, not dropped, and ``dispatch_outbox``'s normal
    poll picks it up once quiet hours are over.

    One shared window across every channel (not per-channel). Handles
    an overnight window (``start > end``, e.g. "21:00"-"08:00") by
    crossing midnight rather than rejecting it. Malformed config
    (missing/bad "start"/"end") fails open — never blocks a send over
    a config mistake.
    """
    if not quiet_hours.get("enabled"):
        return None
    try:
        start_h, start_m = (int(p) for p in quiet_hours["start"].split(":"))
        end_h, end_m = (int(p) for p in quiet_hours["end"].split(":"))
    except (KeyError, ValueError, AttributeError):
        return None

    local_now = now_utc.astimezone(tz)
    start_t = local_now.replace(hour=start_h, minute=start_m, second=0, microsecond=0)
    end_t = local_now.replace(hour=end_h, minute=end_m, second=0, microsecond=0)

    if start_t <= end_t:
        # Same-day window, e.g. "13:00"-"15:00".
        if not (start_t <= local_now < end_t):
            return None
        resume_local = end_t
    else:
        # Overnight window, e.g. "21:00"-"08:00".
        if not (local_now >= start_t or local_now < end_t):
            return None
        resume_local = end_t if local_now < end_t else end_t + timedelta(days=1)

    return resume_local.astimezone(UTC)


# SUB-A task 4: explicit delivery-status transition policy for
# record_delivery_status, replacing an earlier numeric-rank design. Keys
# are the message's *current* status; values are the set of statuses it
# may move to from there. A transition not listed (including the
# same-status case, handled separately above the lookup) is a no-op:
# acknowledged, state unchanged, no event published. Writing every
# allowed move down as a named fact — rather than deriving it from a
# number comparison — means a reviewer can check each one against the
# actual business rule directly, and a careless future edit can't
# silently reorder two statuses' relative priority by changing one
# integer.
#
# Reproduces the pre-existing behavior for the three original statuses
# exactly: "delivered" was reachable from everything except "read" itself
# (old `not in ("read",)` guard); "read" applied unconditionally
# regardless of prior status for every status this codebase had ever
# produced before "bounced"/"complained" existed; "failed" could not
# override "delivered"/"read" (old `not in ("delivered", "read")` guard).
# "bounced" and "complained" are new terminal statuses: once reached,
# nothing (including a late "delivered") can move the message again.
#
# GitHub #85 (DF-84): a delivery-status webhook's own "failed" (the
# provider's post-submission outcome — e.g. WhatsApp reporting a message
# undeliverable after Meta already accepted it) used to be stored as
# msg.status = "failed" — the exact same literal dispatch_outbox's
# retry-eligible WHERE clause selects (CommunicationMessage.status.in_
# (("queued", "failed"))). The provider already has this message; the
# next outbox tick would resubmit it, sending a genuine duplicate to the
# patient. "delivery_failed" is a distinct terminal state for exactly
# this case, never selected by the retry query. Callers still pass the
# provider's own vocabulary ("failed") into record_delivery_status() —
# only the internally-applied/stored value is renamed (see
# `_DELIVERY_FAILED_STATUS` below).
_DELIVERY_FAILED_STATUS = "delivery_failed"

_ALLOWED_TRANSITIONS: dict[str, frozenset[str]] = {
    "queued": frozenset(
        {"sending", "sent", "delivered", "read", _DELIVERY_FAILED_STATUS, "bounced", "complained"}
    ),
    "sending": frozenset(
        {"sent", "delivered", "read", _DELIVERY_FAILED_STATUS, "bounced", "complained"}
    ),
    "sent": frozenset({"delivered", "read", _DELIVERY_FAILED_STATUS, "bounced", "complained"}),
    "delivered": frozenset({"read", "bounced", "complained"}),
    "read": frozenset({"bounced", "complained"}),
    "failed": frozenset(),
    _DELIVERY_FAILED_STATUS: frozenset(),
    "bounced": frozenset(),
    "complained": frozenset(),
}


class NotificationGateway:
    """Owns enqueue + dispatch for every channel."""

    # ------------------------------------------------------------------ enqueue
    @staticmethod
    async def enqueue(
        db: AsyncSession,
        clinic_id: UUID,
        notification_type: str,
        *,
        context: dict[str, Any],
        patient_id: UUID | None = None,
        to_address: str | None = None,
        channels: list[str] | None = None,
        force_send: bool = False,
        message_kind: str | None = None,
        body_text: str | None = None,
        subject: str | None = None,
        triggered_by_event: str | None = None,
        triggered_by_user_id: UUID | None = None,
        dedup_key: str | None = None,
        recipient_user_id: UUID | None = None,
        scheduled_at: datetime | None = None,
    ) -> CommunicationMessage | None:
        """Queue a notification for delivery.

        ``subject`` overrides the template-derived subject when given —
        for callers whose subject needs caller-side data a stored
        template can't express (e.g. the copilot digest's per-locale,
        per-clinic-name subject). Every existing caller leaves this
        ``None`` and is unaffected.

        ``scheduled_at`` (GitHub #52) is an explicit future delivery time
        — naive input is treated as UTC (same normalization as
        ``_session_window_open`` above), and a past/present value is
        clamped to "now" rather than looking like an overdue send. It
        composes with quiet hours rather than replacing them: the window
        is evaluated against the *scheduled* instant, not against "now"
        at enqueue time, so a message scheduled for 2am during a clinic's
        quiet hours still defers to the window's end, not to 2am sharp.
        Reuses the existing outbox/``next_attempt_at``/dispatch
        machinery unchanged — no new polling path.

        Returns the queued ``CommunicationMessage`` (status ``queued`` or
        ``skipped``), or ``None`` when a row with the same ``dedup_key``
        already exists (idempotent no-op).
        """
        # Idempotency: never double-enqueue the same logical message.
        if dedup_key:
            existing = await db.execute(
                select(CommunicationMessage.id).where(
                    CommunicationMessage.clinic_id == clinic_id,
                    CommunicationMessage.dedup_key == dedup_key,
                )
            )
            if existing.first():
                return None

        patient = await NotificationGateway._load_patient(db, clinic_id, patient_id)

        # GitHub #382: when the caller explicitly named channel(s) (a staff
        # send picking WhatsApp, say), every skip before resolution narrows
        # to one channel should still be labelled with that explicit
        # request — never silently relabelled to the clinic's unrelated
        # preferred channel. A caller-less, auto-routed send (``channels``
        # is ``None``) has no single "the" channel yet, so ``_skip`` falls
        # back to its own clinic-preference heuristic in that case.
        _requested_channel_hint = channels[0] if channels else None

        # Consent: do_not_contact is a hard block on every channel, even when
        # force_send is set (manual sends / agent tool never override it).
        if patient is not None and patient.do_not_contact:
            return await NotificationGateway._skip(
                db,
                clinic_id,
                notification_type,
                patient_id,
                to_address or (patient.email or ""),
                "do_not_contact",
                triggered_by_event,
                triggered_by_user_id,
                requested_channel=_requested_channel_hint,
                recipient_user_id=recipient_user_id,
                body_text=body_text,
                subject=subject,
                dedup_key=dedup_key,
                context=context,
            )

        # A per-type opt-out is the patient's own record, so like
        # do_not_contact and the channel toggles it holds under force_send:
        # the reminder cron and staff sends both set it (#683). force_send
        # only bypasses the clinic's enable / auto_send gate below.
        prefs = (
            await NotificationService.get_patient_preferences(db, clinic_id, patient_id)
            if patient_id
            else None
        )
        if NotificationService.opted_out_of_type(prefs, notification_type):
            return await NotificationGateway._skip(
                db,
                clinic_id,
                notification_type,
                patient_id,
                to_address or (patient.email if patient else "") or "",
                f"patient_opted_out_of_{notification_type}",
                triggered_by_event,
                triggered_by_user_id,
                requested_channel=_requested_channel_hint,
                recipient_user_id=recipient_user_id,
                body_text=body_text,
                subject=subject,
                dedup_key=dedup_key,
                context=context,
            )

        # Clinic-level enable / auto_send + per-patient per-type opt-in.
        if not force_send:
            should, reason = await NotificationService.should_send_notification(
                db, clinic_id, notification_type, patient_id
            )
            if not should:
                return await NotificationGateway._skip(
                    db,
                    clinic_id,
                    notification_type,
                    patient_id,
                    to_address or (patient.email if patient else "") or "",
                    reason,
                    triggered_by_event,
                    triggered_by_user_id,
                    requested_channel=_requested_channel_hint,
                    recipient_user_id=recipient_user_id,
                    body_text=body_text,
                    subject=subject,
                    dedup_key=dedup_key,
                    context=context,
                )

        # Locale: clinic default → patient preference override.
        locale = await resolve_clinic_communication_locale(db, clinic_id)
        if prefs and prefs.preferred_locale:
            locale = prefs.preferred_locale

        # Channel resolution: first viable channel from the ordered list.
        requested = channels or await NotificationGateway._clinic_channels(
            db, clinic_id, notification_type
        )
        resolved = await NotificationGateway._resolve_channel(
            db,
            clinic_id,
            notification_type,
            patient,
            prefs,
            locale,
            requested,
            to_address,
            message_kind,
            recipient_user_id,
        )
        if resolved is None:
            return await NotificationGateway._skip(
                db,
                clinic_id,
                notification_type,
                patient_id,
                to_address or (patient.email if patient else "") or "",
                "no_viable_channel",
                triggered_by_event,
                triggered_by_user_id,
                requested_channel=_requested_channel_hint,
                recipient_user_id=recipient_user_id,
                body_text=body_text,
                subject=subject,
                dedup_key=dedup_key,
                context=context,
            )
        channel, addr, resolved_kind, _provider_template = resolved

        # Per-clinic SMS cost guard (flat-rate transports are uncapped). An
        # exhausted cap behaves like an unreachable channel: the remaining
        # channels in the order still get their turn (fallback), and only
        # when none is viable is the skip labelled ``sms_rate_limited``.
        if channel == Channel.SMS and not await NotificationGateway._sms_within_limit(
            db, clinic_id
        ):
            rest = requested[requested.index(Channel.SMS.value) + 1 :]
            resolved = (
                await NotificationGateway._resolve_channel(
                    db,
                    clinic_id,
                    notification_type,
                    patient,
                    prefs,
                    locale,
                    rest,
                    to_address,
                    message_kind,
                    recipient_user_id,
                )
                if rest
                else None
            )
            if resolved is None:
                return await NotificationGateway._skip(
                    db,
                    clinic_id,
                    notification_type,
                    patient_id,
                    addr,
                    "sms_rate_limited",
                    triggered_by_event,
                    triggered_by_user_id,
                    requested_channel=Channel.SMS.value,
                    recipient_user_id=recipient_user_id,
                    body_text=body_text,
                    subject=subject,
                    dedup_key=dedup_key,
                    context=context,
                )
            channel, addr, resolved_kind, _provider_template = resolved

        # Per-clinic email rate guard (generalizing the SMS cost guard
        # above — defense-in-depth against a runaway handler or
        # compromised account hammering a clinic's SMTP/provider, not a
        # cost guard, since email defaults to unlimited). Identity-level
        # sends (password reset) never reach this — they bypass the
        # gateway entirely via email_service.send_templated() directly,
        # so this limit can never block mandatory security mail.
        if channel == Channel.EMAIL and not await NotificationGateway._email_within_limit(
            db, clinic_id
        ):
            rest = requested[requested.index(Channel.EMAIL.value) + 1 :]
            resolved = (
                await NotificationGateway._resolve_channel(
                    db,
                    clinic_id,
                    notification_type,
                    patient,
                    prefs,
                    locale,
                    rest,
                    to_address,
                    message_kind,
                )
                if rest
                else None
            )
            if resolved is None:
                return await NotificationGateway._skip(
                    db,
                    clinic_id,
                    notification_type,
                    patient_id,
                    addr,
                    "email_rate_limited",
                    triggered_by_event,
                    triggered_by_user_id,
                    requested_channel=Channel.EMAIL.value,
                    recipient_user_id=recipient_user_id,
                    body_text=body_text,
                    subject=subject,
                    dedup_key=dedup_key,
                    context=context,
                )
            channel, addr, resolved_kind, _provider_template = resolved

        # Subject is resolved now (email) for the logs view; the body is
        # (re)rendered at dispatch time. Session (free-form) sends carry the
        # literal text in body_text and need no template.
        resolved_subject = subject
        if resolved_subject is None and resolved_kind == "template":
            template = await NotificationService.get_template(
                db, clinic_id, notification_type, locale, channel=channel.value
            )
            resolved_subject = template.subject if template else None
            # Communications Repair Program, Stage 1: with zero DB template
            # rows (today's reality for almost every email type), this used
            # to fall straight through to None, and channels/email_adapter
            # .py's own last-resort fallback is a hardcoded, unlocalized
            # "Notificación: {key}" -- every patient-facing email without a
            # DB override was getting a wrong-language, generic subject
            # line. The real templates already carry a correct, localized
            # subject in their own `{% block title %}`; read it from there
            # instead of leaving this to a bare placeholder. Scoped to
            # EMAIL_LOCALES (en/fr/ar) -- the other 10 locale directories
            # under templates/email/ are a separate, out-of-scope gap (see
            # the ledger's Stage 1 closure report).
            if resolved_subject is None and channel == Channel.EMAIL and locale in EMAIL_LOCALES:
                from app.core.email import email_service

                resolved_subject = email_service.render_default_subject(notification_type, locale)

        # Quiet hours: a message due now, during the clinic's configured
        # window, is deferred (next_attempt_at pushed to when the window
        # ends) rather than sent immediately or dropped — one shared
        # window across every channel, admin-configured, disabled by
        # default. `_clinic_channels` above loads the same settings row
        # but only returns the channel list, so this needs its own fetch.
        #
        # GitHub #52: an explicit `scheduled_at` moves the baseline this
        # whole block reasons about from "now" to the intended dispatch
        # time — quiet hours are then evaluated against *that* instant,
        # so a message scheduled for inside the window still defers to
        # the window's end rather than firing exactly on schedule.
        now = datetime.now(UTC)
        next_attempt_at = now
        if scheduled_at is not None:
            if scheduled_at.tzinfo is None:
                scheduled_at = scheduled_at.replace(tzinfo=UTC)
            next_attempt_at = max(scheduled_at, now)
        clinic_settings = await NotificationService.get_clinic_settings(db, clinic_id)
        if clinic_settings is not None and clinic_settings.quiet_hours.get("enabled"):
            tz = await clinic_zone_for(db, clinic_id)
            resume_at = _quiet_hours_resume_at(clinic_settings.quiet_hours, tz, next_attempt_at)
            if resume_at is not None:
                next_attempt_at = resume_at

        msg = CommunicationMessage(
            clinic_id=clinic_id,
            channel=channel.value,
            to_address=addr,
            patient_id=patient_id,
            recipient_user_id=recipient_user_id,
            template_key=notification_type,
            message_kind=resolved_kind,
            subject=resolved_subject,
            body_text=body_text,
            status="queued",
            # stash the resolved locale so dispatch renders in the right language
            context_data=_sanitize({**context, "locale": locale}),
            triggered_by_event=triggered_by_event,
            triggered_by_user_id=triggered_by_user_id,
            dedup_key=dedup_key,
            next_attempt_at=next_attempt_at,
        )
        db.add(msg)
        # Flush, don't commit: whoever owns the session decides when the
        # message becomes real. In a request that is ``get_db``; for a
        # transactional event handler it is the publisher, so a rolled-back
        # request queues nothing (ADR 0019). The scheduler jobs that own
        # their session commit explicitly.
        await db.flush()
        await NotificationGateway._publish(msg, EventType.NOTIFICATION_QUEUED)
        return msg

    # ------------------------------------------------------------- test-send
    @staticmethod
    async def enqueue_test_send(
        db: AsyncSession,
        clinic_id: UUID,
        template_key: str,
        locale: str,
        to_address: str,
        context: dict[str, Any],
        *,
        triggered_by_user_id: UUID | None = None,
    ) -> CommunicationMessage:
        """Communications Repair Program Stage 2: queue a template
        test-send through the real outbox/dispatch path.

        Deliberately not ``enqueue()`` — that method resolves a
        ``notification_type`` to a default template/channel via patient
        consent and clinic channel preferences, none of which apply here:
        a test-send explicitly names its own ``template_key``/``locale``
        and an administrator-supplied recipient, not a patient. This is
        why ``is_test_send=True`` can only ever be set from here, never
        from a request body — the only way to reach this code path is
        through the test-send endpoint's own permission check.

        No consent gate, no channel resolution, no quiet-hours deferral
        (an explicit "send a test now" action should not silently wait
        until morning) — but the *content* still resolves through the
        exact same ``dispatch_outbox`` -> ``_dispatch_one`` ->
        ``EmailChannelAdapter`` -> ``EmailService.send_templated`` path
        every real email takes, so a test-send gets real retry/idempotency
        and shows up in the real delivery log.
        """
        resolved_subject = None
        if locale in EMAIL_LOCALES:
            from app.core.email import email_service

            resolved_subject = email_service.render_default_subject(template_key, locale)

        msg = CommunicationMessage(
            clinic_id=clinic_id,
            channel=Channel.EMAIL.value,
            to_address=to_address,
            patient_id=None,
            recipient_user_id=None,
            template_key=template_key,
            message_kind="template",
            subject=resolved_subject,
            status="queued",
            is_test_send=True,
            context_data=_sanitize({**context, "locale": locale}),
            triggered_by_event="template_test_send",
            triggered_by_user_id=triggered_by_user_id,
            next_attempt_at=datetime.now(UTC),
        )
        db.add(msg)
        await db.flush()
        await NotificationGateway._publish(msg, EventType.NOTIFICATION_QUEUED)
        return msg

    # ------------------------------------------------------- staff push test-send
    @staticmethod
    async def enqueue_staff_push_test(
        db: AsyncSession,
        clinic_id: UUID,
        user_id: UUID,
    ) -> CommunicationMessage:
        """Staff-push-infra follow-up (GitHub #59): the settings card's
        "send a test notification" button.

        Same shape as ``enqueue_test_send`` (no consent gate — an
        explicit "send a test now" action an admin/staff member just
        clicked should not wait for anything), but through the real
        ``dispatch_outbox`` -> ``_dispatch_one`` -> ``PushAdapter``
        path, not a parallel send — a successful test is genuine proof
        the whole pipeline (VAPID configured, this device's subscription
        still valid) works, not just that the subscribe step did.
        """
        msg = CommunicationMessage(
            clinic_id=clinic_id,
            channel=Channel.PUSH.value,
            to_address="",
            patient_id=None,
            recipient_user_id=user_id,
            template_key="staff_push_test",
            message_kind="template",
            subject="Dentisflow",
            body_text="This is a test notification from Dentisflow.",
            status="queued",
            is_test_send=True,
            triggered_by_event="staff_push_test",
            next_attempt_at=datetime.now(UTC),
        )
        db.add(msg)
        await db.flush()
        await NotificationGateway._publish(msg, EventType.NOTIFICATION_QUEUED)
        return msg

    # ------------------------------------------------------------------ retraction
    @staticmethod
    async def retract_appointment_reminders(
        db: AsyncSession,
        clinic_id: UUID,
        appointment_id: UUID,
        reason: str,
    ) -> int:
        """Retract any not-yet-dispatched reminder for ``appointment_id``.

        A reminder already enqueued for a slot that no longer applies (the
        appointment was rescheduled or cancelled) must not go out just
        because ``dispatch_outbox`` hasn't picked it up yet — it ticks every
        45s, independently of whichever event handler reacts to the
        reschedule/cancellation. Matches on the ``appointment_reminder:{id}``
        prefix of ``dedup_key`` (the revision-aware shape ``tasks.py`` writes:
        ``appointment_reminder:{id}:{revision}`` — GitHub #88, DF-87; keying
        on the raw ``start_time`` instead of the monotonic revision counter
        let a reschedule back to a previously-used slot collide with that
        slot's old key), so a reminder already sent for THIS appointment's
        *previous* revision is untouched, while any still-pending row for it
        is retracted — called from ``handlers.on_appointment_updated`` (old
        revision, only on a genuine reschedule) and
        ``handlers.on_appointment_cancelled`` (any pending revision).

        Marks matching rows ``skipped`` — the existing terminal, non-error
        status (set by ``_skip`` for consent/no-channel skips) — rather than
        deleting them, so the audit trail still shows a reminder was queued
        and why it never sent. Only ``queued``/``failed`` rows qualify: a
        ``sent``/``delivered``/``read`` row already went out and stays as
        the send audit.

        Flushes (doesn't commit) — same convention as ``enqueue``: the
        caller's transaction/savepoint decides when this becomes real.
        Returns the number of rows retracted.
        """
        rows = (
            (
                await db.execute(
                    select(CommunicationMessage).where(
                        CommunicationMessage.clinic_id == clinic_id,
                        CommunicationMessage.template_key == "appointment_reminder",
                        CommunicationMessage.status.in_(("queued", "failed")),
                        CommunicationMessage.dedup_key.like(
                            f"appointment_reminder:{appointment_id}%"
                        ),
                    )
                )
            )
            .scalars()
            .all()
        )
        for msg in rows:
            msg.status = "skipped"
            msg.error_message = reason
            msg.next_attempt_at = None
        if rows:
            await db.flush()
        return len(rows)

    @staticmethod
    async def cancel_scheduled(
        db: AsyncSession,
        clinic_id: UUID,
        message_id: UUID,
    ) -> CommunicationMessage:
        """Cancel a not-yet-dispatched message before it sends (GitHub #52).

        A plain (blocking) ``FOR UPDATE`` — deliberately *not*
        ``skip_locked`` like ``dispatch_outbox``'s own batch query: that
        difference is what makes the two sides race-safe against each
        other. If a dispatch tick already grabbed this row first, this
        call waits for that short transaction to commit, then correctly
        sees the post-dispatch status and raises ``ValueError`` instead
        of cancelling a message that already went out. If this call
        grabs the row first, `dispatch_outbox`'s own ``skip_locked``
        means that tick simply skips it rather than blocking — it will
        see the cancelled status on its next poll.

        Raises ``LookupError`` if no such message exists for this clinic
        (tenant-scoped — never leaks another clinic's message id), or
        ``ValueError`` if it's no longer in a cancellable state (already
        dispatched, or already cancelled/skipped).
        """
        result = await db.execute(
            select(CommunicationMessage)
            .where(
                CommunicationMessage.id == message_id,
                CommunicationMessage.clinic_id == clinic_id,
            )
            .with_for_update()
            # GitHub #122-class: if this session already loaded this row
            # earlier (e.g. a caller sharing one session across a prior
            # read and this cancel), the identity map would otherwise hand
            # back the stale pre-lock instance instead of re-reading it.
            .execution_options(populate_existing=True)
        )
        msg = result.scalar_one_or_none()
        if msg is None:
            raise LookupError("Message not found")
        if msg.status != "queued":
            raise ValueError(f"Cannot cancel a message with status '{msg.status}'")
        msg.status = "skipped"
        msg.error_message = "cancelled_before_send"
        msg.next_attempt_at = None
        await db.flush()
        return msg

    # ------------------------------------------------------------------ dispatch
    @staticmethod
    async def dispatch_outbox(db: AsyncSession, limit: int = _DISPATCH_BATCH) -> int:
        """Send a batch of due queued/failed messages. Returns count attempted.

        Each row is locked ``FOR UPDATE SKIP LOCKED`` so concurrent dispatch
        ticks never grab the same message. Per-row exceptions are isolated.
        """
        now = datetime.now(UTC)
        rows = (
            (
                await db.execute(
                    select(CommunicationMessage)
                    .where(
                        CommunicationMessage.status.in_(("queued", "failed")),
                        CommunicationMessage.attempts < CommunicationMessage.max_attempts,
                        (CommunicationMessage.next_attempt_at.is_(None))
                        | (CommunicationMessage.next_attempt_at <= now),
                    )
                    .order_by(CommunicationMessage.created_at)
                    .limit(limit)
                    .with_for_update(skip_locked=True)
                    .execution_options(populate_existing=True)
                )
            )
            .scalars()
            .all()
        )

        attempted = 0
        for msg in rows:
            attempted += 1
            try:
                await NotificationGateway._dispatch_one(db, msg)
            except Exception as exc:  # noqa: BLE001 — isolate one poisoned row
                logger.error("dispatch failed for message %s: %s", msg.id, exc, exc_info=True)
                await db.rollback()
                await NotificationGateway._mark_failed(db, msg, str(exc))
        return attempted

    @staticmethod
    async def recover_stuck_sending(db: AsyncSession, limit: int = _DISPATCH_BATCH) -> int:
        """Bug A2: a row that crashed between the pre-send ``sending``
        commit (``_dispatch_one``, before the network call) and the
        terminal-status commit (after it) would otherwise stay ``sending``
        forever — invisible to ``dispatch_outbox``, which only selects
        ``queued``/``failed``.

        This never guesses the outcome and never auto-resends: no
        provider wired in this codebase today (console/SMTP, the
        sms_gateway ``log`` placeholder) exposes a way to verify, after
        the fact, whether an in-flight send actually reached the carrier —
        verified by inspecting each provider's adapter, not assumed.
        Every stuck row is therefore moved to ``needs_manual_review``,
        where a person — who can check a real sent-mail log or a
        provider's dashboard — makes the only call that can be made
        safely: confirm it sent (leave it) or confirm it didn't (requeue
        it). Never both automatically, and never a channel switch either —
        an ambiguous send might have gone out on its original channel,
        so retrying over a *different* one is a second, independent risk
        of duplicate delivery, not a mitigation of the first.

        ``FOR UPDATE SKIP LOCKED``, same shape as ``dispatch_outbox`` —
        safe to run from multiple replicas without double-claiming a row.
        """
        cutoff = datetime.now(UTC) - _STUCK_SENDING_AFTER
        rows = (
            (
                await db.execute(
                    select(CommunicationMessage)
                    .where(
                        CommunicationMessage.status == "sending",
                        CommunicationMessage.updated_at < cutoff,
                    )
                    .order_by(CommunicationMessage.updated_at)
                    .limit(limit)
                    .with_for_update(skip_locked=True)
                    .execution_options(populate_existing=True)
                )
            )
            .scalars()
            .all()
        )
        for msg in rows:
            msg.status = "needs_manual_review"
            msg.error_message = (
                f"stuck in 'sending' for over {_STUCK_SENDING_AFTER}; outcome could not be "
                "determined automatically — confirm with the provider/mail log before "
                "resending or marking delivered"
            )
        if rows:
            await db.commit()
        return len(rows)

    @staticmethod
    async def _sms_within_limit(db: AsyncSession, clinic_id: UUID) -> bool:
        """Per-clinic SMS daily cap (the clinic's own local day, skips
        don't consume).

        Bug A6 closure: the cap exists to protect against real-world SMS
        cost ("flat-rate transports are uncapped" — the comment above the
        caller already names this as a cost guard). A ``simulated`` send
        never reached a real carrier and cost nothing, so it must not
        consume this budget any more than a ``skipped`` one does — a
        clinic exercising the dev/test placeholder should never be able
        to trip a cap that exists to protect money it never spent.

        The cap's "day" is the clinic's own local day, not the server's
        UTC day — a clinic several hours from UTC would otherwise see
        its daily count reset at a moment with no relation to its actual
        business day, and be wrongly over/under its limit for hours
        around its own midnight (timezone architecture review finding).
        """
        settings = await NotificationService.get_clinic_settings(db, clinic_id)
        limit = (
            settings.sms_daily_limit if settings and settings.sms_daily_limit is not None else 100
        )
        if limit <= 0:
            return False
        day_start, _day_end = await clinic_day_bounds_for(db, clinic_id)
        used = (
            await db.execute(
                select(func.count())
                .select_from(CommunicationMessage)
                .where(
                    CommunicationMessage.clinic_id == clinic_id,
                    CommunicationMessage.channel == Channel.SMS.value,
                    CommunicationMessage.direction == "outbound",
                    CommunicationMessage.status.not_in(("skipped", "simulated")),
                    CommunicationMessage.created_at >= day_start,
                )
            )
        ).scalar_one()
        return used < limit

    @staticmethod
    async def _email_within_limit(db: AsyncSession, clinic_id: UUID) -> bool:
        """Per-clinic email daily cap — generalizes ``_sms_within_limit``'s
        pattern, with an INVERTED disabled sentinel.

        SMS defaults to a positive 100 and ``limit <= 0`` means an admin
        explicitly locked it out — ``False`` (blocked) is correct there.
        Email has never been capped before this; a silent new default
        cap would be a behavior change nobody asked for, so
        ``email_daily_limit`` defaults to ``0`` meaning *unlimited*, and
        ``limit <= 0`` here returns ``True`` (not limited) instead.
        """
        settings = await NotificationService.get_clinic_settings(db, clinic_id)
        limit = (
            settings.email_daily_limit if settings and settings.email_daily_limit is not None else 0
        )
        if limit <= 0:
            return True
        day_start, _day_end = await clinic_day_bounds_for(db, clinic_id)
        used = (
            await db.execute(
                select(func.count())
                .select_from(CommunicationMessage)
                .where(
                    CommunicationMessage.clinic_id == clinic_id,
                    CommunicationMessage.channel == Channel.EMAIL.value,
                    CommunicationMessage.direction == "outbound",
                    CommunicationMessage.status.not_in(("skipped", "simulated")),
                    CommunicationMessage.created_at >= day_start,
                    # Communications Repair Program Stage 2: a template
                    # test-send never reaches this check (it's enqueued
                    # via the dedicated enqueue_test_send, not this
                    # method's channel resolution) and must not consume
                    # the clinic's real daily allowance either.
                    CommunicationMessage.is_test_send.is_(False),
                )
            )
        ).scalar_one()
        return used < limit

    @staticmethod
    async def _supporting_adapter(db: AsyncSession, clinic_id, channel):
        """First adapter for ``channel`` that is configured for this clinic.

        With two vendors installed for one channel (kapso + webhook) the
        registry alone can't pick — ``supports`` reads the clinic's config
        and decides. Most-recently-registered wins only as a tie-break
        between two *configured* adapters.
        """
        for adapter in channel_registry.adapters_for_channel(channel):
            if await adapter.supports(db, clinic_id):
                return adapter
        return None

    @staticmethod
    async def _revalidate_before_dispatch(
        db: AsyncSession, msg: CommunicationMessage
    ) -> tuple[bool, str | None, str | None]:
        """Re-check eligibility against CURRENT data, immediately before
        the provider call (GitHub #86/#114/#117/#123/#124/#126).

        ``enqueue`` resolves consent/channel/address/template eligibility
        exactly once, at enqueue time, and ``_dispatch_one`` used to trust
        those stored fields forever after. A ``queued``/``failed`` row can
        sit for hours (retry backoff, an outbox outage) during which the
        patient can opt out, be erased, change contact info, lose WhatsApp
        session eligibility, lose an approved WhatsApp template, or — for
        a reminder — the appointment itself can simply pass. Checked in
        order: erasure -> consent (do_not_contact / per-type opt-out) ->
        appointment deadline -> address / session window / template
        eligibility (the last three folded into one call to the same
        ``_resolve_channel`` ``enqueue`` itself uses for this exact
        channel, since it already performs them in that order).

        Returns ``(True, resolved_address, None)`` when still eligible —
        the caller must dispatch to ``resolved_address``, not
        ``msg.to_address``: a patient contact change resolves to a fresh
        value here (#123). Returns ``(False, None, reason)`` when the
        send must be skipped with no provider call.
        """
        from .erasure import ERASED_PLACEHOLDER

        if msg.to_address == ERASED_PLACEHOLDER:
            return False, None, "recipient_erased"

        patient = await NotificationGateway._load_patient(db, msg.clinic_id, msg.patient_id)
        if patient is not None and patient.do_not_contact:
            return False, None, "do_not_contact"

        prefs = (
            await NotificationService.get_patient_preferences(db, msg.clinic_id, msg.patient_id)
            if msg.patient_id
            else None
        )
        if NotificationService.opted_out_of_type(prefs, msg.template_key):
            return False, None, f"patient_opted_out_of_{msg.template_key}"

        appointment_id = (msg.context_data or {}).get("appointment_id")
        if appointment_id:
            from app.modules.agenda.models import TERMINAL_APPOINTMENT_STATUSES, Appointment

            appointment = (
                await db.execute(
                    select(Appointment)
                    .where(Appointment.id == appointment_id)
                    # populate_existing=True (GitHub #122): if this session
                    # already loaded this appointment earlier (e.g. a caller
                    # sharing one long-lived session across a request and a
                    # dispatch), SQLAlchemy's identity map would otherwise
                    # return that same stale object instead of refreshing it
                    # from this row — silently defeating this whole check.
                    .execution_options(populate_existing=True)
                )
            ).scalar_one_or_none()
            if appointment is not None:
                if appointment.start_time <= datetime.now(UTC):
                    return False, None, "appointment_deadline_passed"
                # GitHub #122 (DF-119): the deadline check alone doesn't
                # catch a cancellation that landed well before the visit's
                # own start_time — a second line of defense alongside
                # tasks.py's own pre-enqueue recheck, for any reminder that
                # slips through some other path. Only the terminal statuses
                # block it — "confirmed"/"checked_in" are real, non-terminal
                # transitions a scheduled visit still deserves a reminder for.
                if appointment.status in TERMINAL_APPOINTMENT_STATUSES:
                    return False, None, "appointment_no_longer_scheduled"

        resolved = await NotificationGateway._resolve_channel(
            db,
            msg.clinic_id,
            msg.template_key,
            patient,
            prefs,
            _locale_of(msg),
            [msg.channel],
            msg.to_address,
            msg.message_kind,
            msg.recipient_user_id,
        )
        if resolved is None:
            return False, None, "no_longer_eligible"
        _channel, addr, _kind, _provider_template = resolved
        return True, addr, None

    @staticmethod
    async def _dispatch_one(db: AsyncSession, msg: CommunicationMessage) -> None:
        adapter = await NotificationGateway._supporting_adapter(db, msg.clinic_id, msg.channel)
        if adapter is None:
            await NotificationGateway._mark_failed(db, msg, f"no adapter for channel {msg.channel}")
            return

        (
            valid,
            resolved_address,
            skip_reason,
        ) = await NotificationGateway._revalidate_before_dispatch(db, msg)
        if not valid:
            msg.status = "skipped"
            msg.error_message = skip_reason
            msg.next_attempt_at = None
            await db.commit()
            return
        if resolved_address and resolved_address != msg.to_address:
            msg.to_address = resolved_address

        msg.status = "sending"
        msg.attempts += 1
        # ponytail: commit before the network call so we don't hold a row lock
        # across I/O. Ceiling: a crash mid-send leaves the row in 'sending'
        # (visible in the logs view). Upgrade path: sweep 'sending' rows whose
        # updated_at is older than N minutes back to 'failed'.
        await db.commit()

        # Template sends (re)render from the template at send time; session
        # (free-form) sends carry the literal text in msg.body_text.
        template = None
        if msg.message_kind == "template":
            template = await NotificationService.get_template(
                db, msg.clinic_id, msg.template_key, _locale_of(msg), channel=msg.channel
            )
        outbound = OutboundMessage(
            channel=Channel(msg.channel),
            to_address=msg.to_address,
            clinic_id=msg.clinic_id,
            template_key=msg.template_key,
            id=msg.id,
            locale=_locale_of(msg),
            context=msg.context_data or {},
            to_name=(msg.context_data or {}).get("patient_name"),
            patient_id=msg.patient_id,
            user_id=msg.recipient_user_id,
            message_kind=msg.message_kind,
            provider_template_name=template.provider_template_name if template else None,
            # GitHub #96 (DF-95): this used to pick template.subject
            # whenever an active template override existed, discarding
            # an explicit caller-supplied msg.subject entirely —
            # breaking enqueue()'s own documented precedence promise
            # ("subject overrides the template-derived subject when
            # given") for exactly the callers that need it (the copilot
            # digest's per-locale, per-clinic-name subject). Explicit
            # precedence now holds at dispatch time too: msg.subject
            # wins when set, template.subject is only the derived
            # default for ordinary template-driven sends that never set
            # an explicit subject.
            subject=msg.subject or (template.subject if template else None),
            body_html=template.body_html if template else None,
            body_text=(template.body_text if template else None) or msg.body_text,
            is_test_send=msg.is_test_send,
        )

        result = await adapter.send(db, outbound)
        if result.status == SendStatus.SENT:
            msg.status = "sent"
            msg.sent_at = result.sent_at or datetime.now(UTC)
            msg.provider = result.provider
            msg.provider_message_id = result.provider_message_id
            msg.error_message = None
            await db.commit()
            await NotificationGateway._publish(msg, EventType.NOTIFICATION_SENT)
        elif result.status == SendStatus.SIMULATED:
            # Bug A6: a dev/test placeholder backend accepted this
            # locally but never transmitted it. Recorded as its own
            # status — never "sent" — so nothing downstream (the logs
            # view, the integration-health page, NOTIFICATION_SENT
            # subscribers like patient_timeline) can represent this as a
            # genuinely delivered message. No NOTIFICATION_SENT publish.
            msg.status = "simulated"
            msg.sent_at = result.sent_at or datetime.now(UTC)
            msg.provider = result.provider
            msg.provider_message_id = result.provider_message_id
            msg.error_message = "simulated — accepted locally, not transmitted to a real carrier"
            await db.commit()
        elif result.status == SendStatus.SKIPPED:
            # The adapter resolved but had nothing to do (email globally
            # disabled, or a push with an empty body). That is an expected
            # outcome: record it without retrying or publishing a failure.
            msg.status = "skipped"
            msg.provider = result.provider
            msg.error_message = result.error_message[:2000] if result.error_message else None
            msg.next_attempt_at = None
            await db.commit()
        else:
            await NotificationGateway._mark_failed(
                db,
                msg,
                result.error_message or "send failed",
                retry_after_seconds=result.retry_after_seconds,
                # SUB-A task 7: a "permanent" classification (e.g. a
                # revoked/misconfigured credential) means retrying the
                # exact same request will never succeed — stop consuming
                # retry attempts immediately rather than burning the
                # whole retry budget on a misconfiguration. Any other
                # classification (including None, every non-email
                # channel today) keeps the existing backoff unchanged.
                permanent=(result.failure_classification == "permanent"),
            )

    @staticmethod
    async def _mark_failed(
        db: AsyncSession,
        msg: CommunicationMessage,
        error: str,
        *,
        retry_after_seconds: float | None = None,
        permanent: bool = False,
    ) -> None:
        msg.status = "failed"
        msg.error_message = error[:2000]
        if permanent:
            # SUB-A task 7: a permanent failure (e.g. a revoked/
            # misconfigured credential) means every remaining attempt
            # would hit the identical error — exhaust the retry budget
            # immediately rather than scheduling a next_attempt_at that
            # would otherwise let dispatch_outbox keep re-selecting this
            # row on the normal backoff schedule. attempts is clamped to
            # max_attempts directly (not just leaving next_attempt_at
            # unset) because dispatch_outbox's own WHERE clause treats a
            # NULL next_attempt_at as "due now" — only the attempts
            # ceiling actually excludes the row from re-selection.
            msg.attempts = msg.max_attempts
            msg.next_attempt_at = None
        elif msg.attempts < msg.max_attempts:
            # A provider-suggested delay (e.g. a 429's Retry-After) wins
            # over our own exponential schedule when given; otherwise fall
            # through to the existing backoff unchanged.
            delay = (
                retry_after_seconds
                if retry_after_seconds is not None
                else _backoff_seconds(msg.attempts)
            )
            msg.next_attempt_at = datetime.now(UTC) + timedelta(seconds=delay)
        await db.commit()
        await NotificationGateway._publish(msg, EventType.NOTIFICATION_FAILED)

    # ------------------------------------------------------------------ delivery
    @staticmethod
    async def record_delivery_status(
        db: AsyncSession,
        clinic_id: UUID,
        provider_message_id: str,
        status: str,
        *,
        commit: bool = True,
    ) -> CommunicationMessage | None:
        """Apply a vendor webhook delivery/read receipt. Clinic-scoped.

        ``commit=False`` flushes instead of committing, for a caller that
        owns a wider transaction of its own (e.g. a batch processor running
        this inside a `SAVEPOINT`) — calling ``commit()`` there would end
        the caller's transaction out from under it, not just this row's
        change.

        ``SELECT ... FOR UPDATE``: unlike the inbound-message path, this
        has no unique-key dedup to fall back on — the same status webhook
        legitimately arriving twice (dual-write during the pre-cutover
        rollout, or a Kapso retry) is meant to be idempotent on the DATA,
        but without this lock it is NOT idempotent on the EVENT PUBLISH
        below: two concurrent callers both reading the pre-update status
        would both compute "this ended in delivered/read" and both
        publish, even though only one of them caused a real transition.
        The lock serializes them so the second caller observes the
        first's already-applied status and correctly skips re-publishing.
        """
        msg = (
            await db.execute(
                select(CommunicationMessage)
                .where(
                    CommunicationMessage.clinic_id == clinic_id,
                    CommunicationMessage.provider_message_id == provider_message_id,
                )
                .with_for_update()
                .execution_options(populate_existing=True)
            )
        ).scalar_one_or_none()
        if msg is None:
            return None

        previous_status = msg.status
        # GitHub #85 (DF-84): the incoming webhook vocabulary stays
        # "failed" (what every provider's API calls it); the status
        # actually compared/stored is remapped to the non-retry-eligible
        # "delivery_failed" terminal state. See _DELIVERY_FAILED_STATUS's
        # own docstring above for why.
        effective_status = _DELIVERY_FAILED_STATUS if status == "failed" else status

        # SUB-A task 4: a same-status call is an explicit idempotent
        # no-op, checked before anything else — a duplicate webhook
        # delivery (two different provider event_ids describing the same
        # ultimate outcome, or a plain retry) must not re-stamp
        # delivered_at/read_at with a fresh timestamp, and must not
        # re-publish. This replaces the old implicit behavior where the
        # "delivered"/"read" branches re-applied unconditionally even
        # when nothing had actually changed.
        if effective_status == previous_status:
            if commit:
                await db.commit()
            else:
                await db.flush()
            return msg

        if effective_status not in _ALLOWED_TRANSITIONS.get(previous_status, frozenset()):
            # Out-of-order or regressing webhook: acknowledged, state
            # left exactly as it was, nothing published. Logged so an
            # operator can see a stale/out-of-order delivery was
            # received, rather than it being silently invisible.
            logger.info(
                "record_delivery_status: ignoring disallowed transition "
                f"{previous_status!r} -> {effective_status!r} for "
                f"provider_message_id={provider_message_id!r}"
            )
            if commit:
                await db.commit()
            else:
                await db.flush()
            return msg

        now = datetime.now(UTC)
        if effective_status == "delivered":
            msg.status = "delivered"
            msg.delivered_at = now
        elif effective_status == "read":
            msg.status = "read"
            msg.read_at = now
            msg.delivered_at = msg.delivered_at or now
        elif effective_status == _DELIVERY_FAILED_STATUS:
            msg.status = _DELIVERY_FAILED_STATUS
            msg.error_message = (
                msg.error_message
                or "Provider reported delivery failure after accepting this message."
            )
        elif effective_status == "bounced":
            msg.status = "bounced"
            msg.error_message = "Bounced: see email_suppressions"
        elif effective_status == "complained":
            msg.status = "complained"
            msg.error_message = "Complaint: see email_suppressions"

        if commit:
            await db.commit()
        else:
            await db.flush()
        # GitHub #121 (DF-118): this used to publish on every transition
        # INTO "delivered" or "read" — a normal sent -> delivered -> read
        # sequence fired NOTIFICATION_DELIVERED twice for the same
        # message (once on each transition), both stamped with the
        # current `now`, not the original delivery time. A subscriber
        # counting deliveries from events, or computing latency from
        # them, would overcount/misreport. Delivery is one fact: publish
        # only the first time a message reaches "delivered" or "read" —
        # i.e. when it wasn't already in one of those two states before
        # this call. A read received first (sent -> read directly, a
        # real allowed transition above) still publishes exactly once.
        # Read itself stays represented separately via msg.status/
        # read_at — no second event type is needed for that.
        if previous_status not in ("delivered", "read") and msg.status in ("delivered", "read"):
            await NotificationGateway._publish(msg, EventType.NOTIFICATION_DELIVERED)
        return msg

    # ------------------------------------------------------------------ inbound
    @staticmethod
    async def record_inbound_reply(
        db: AsyncSession,
        clinic_id: UUID,
        *,
        channel: str,
        from_address: str,
        body: str,
        patient_id: UUID | None = None,
        ambiguous_candidate_ids: list[UUID] | None = None,
        provider_message_id: str | None = None,
        dedup_key: str | None = None,
        occurred_at: datetime | None = None,
        commit: bool = True,
    ) -> CommunicationMessage | None:
        """Record an inbound patient message as an `inbound` thread row.

        Idempotent on ``dedup_key`` when given, else ``provider_message_id``
        (the vendor's own message id — the historical default, kept for
        backward compatibility with callers that only know a message id).
        Passing both lets a caller keep ``provider_message_id`` as the true
        vendor message reference while deduping on something else entirely —
        e.g. a provider's ``X-Idempotency-Key`` header, which can cover event
        types that carry no message id at all. Opens the 24h session window
        (``last_inbound_at``) and publishes ``NOTIFICATION_REPLY_RECEIVED``.
        Returns ``None`` on a duplicate.

        ``commit=False`` flushes instead of committing — for a caller that
        owns a wider transaction (e.g. a batch processor running this inside
        a `SAVEPOINT`); see ``record_delivery_status`` for the same reasoning.
        The concurrent-duplicate `IntegrityError` guard then re-raises
        instead of swallowing it, since there's no commit boundary here to
        roll back to — the caller's own `SAVEPOINT` handles that.

        **``commit=False`` does NOT publish ``NOTIFICATION_REPLY_RECEIVED``
        (fixed 2026-12-19, GitHub #120, DF-117).** `patient_timeline`'s own
        subscriber for this event is deliberately own-session (ADR 0019) —
        it opens its own session and commits a durable outbox row
        immediately, independent of this call's caller. Publishing inline
        here, before the caller's own wider transaction (the `SAVEPOINT`
        this flush lives inside) has actually committed, let a crash or a
        genuine error *after* this call but *before* the caller's outer
        commit roll back the `CommunicationMessage` row while the timeline
        entry it pointed to had already landed durably — an orphaned
        timeline entry with no matching source message. The caller is
        responsible for calling ``publish_reply_received(msg)`` itself,
        once it knows its own outer transaction actually committed.

        ``ambiguous_candidate_ids`` (GitHub #119, DF-116): when the
        caller's own phone/address resolution
        (``resolve_patient_by_phone``) found more than one candidate
        patient, it passes ``patient_id=None`` *and* the candidate list
        here — recorded for the unassigned inbox, never used to guess.
        """
        key = dedup_key or provider_message_id
        if key:
            dup = (
                await db.execute(
                    select(CommunicationMessage.id).where(
                        CommunicationMessage.clinic_id == clinic_id,
                        CommunicationMessage.dedup_key == key,
                    )
                )
            ).first()
            if dup:
                return None

        occurred = occurred_at or datetime.now(UTC)
        opted_out = _is_opt_out_message(body)
        msg = CommunicationMessage(
            clinic_id=clinic_id,
            channel=channel,
            direction="inbound",
            to_address=from_address,
            patient_id=patient_id,
            template_key="inbound",
            message_kind="session",
            status="received",
            body_text=body,
            provider=channel,
            provider_message_id=provider_message_id,
            dedup_key=key,
            sent_at=occurred,
            # Recorded regardless of whether patient_id resolved — an
            # ambiguous/unknown sender's opt-out keyword must never be
            # lost, just never guessed at (GitHub #119, DF-116).
            is_opt_out_keyword=opted_out,
            ambiguous_candidate_ids=(
                [str(pid) for pid in ambiguous_candidate_ids] if ambiguous_candidate_ids else None
            ),
        )
        db.add(msg)
        # Flush this insert immediately, before anything else touches the
        # session — a later query (e.g. inside get_or_create_patient_
        # preferences, below) would autoflush it at an unpredictable point
        # instead, and a concurrent-duplicate IntegrityError raised *there*
        # would propagate straight out of this function, bypassing the
        # handling below entirely.
        try:
            await db.flush()
        except IntegrityError:
            if commit:
                # The pre-check above is a plain SELECT, not a lock — two
                # concurrent deliveries for the same dedup_key can both pass
                # it and race to INSERT. The unique partial index on
                # dedup_key is the real guard; losing that race is a
                # duplicate, not a failure.
                await db.rollback()
                return None
            # No commit boundary here to roll back to — propagate to the
            # caller's own SAVEPOINT, which is what actually owns this
            # transaction.
            raise

        # Opt-out keyword check, before the session window is opened: a
        # patient texting "STOP" doesn't need a reply window held open for
        # them. ``do_not_contact`` is the same flag ``enqueue`` already
        # treats as a hard block on every channel (including under
        # ``force_send``) — so this one flip closes the loop without any
        # channel-specific state. No confirmation reply is sent back: the
        # consent flag is deliberately a hard block even under force_send,
        # so sending one more message after setting it would contradict the
        # rule this very code enforces for every other caller.
        #
        # Only applied when `patient_id` actually resolved — an ambiguous
        # or unknown sender's STOP is recorded (`is_opt_out_keyword` above)
        # but never guessed onto an arbitrary patient; it's applied once a
        # human (or `resolve_unassigned`) actually identifies who sent it.
        if patient_id and opted_out:
            patient = await NotificationGateway._load_patient(db, clinic_id, patient_id)
            if patient is not None and not patient.do_not_contact:
                patient.do_not_contact = True
                logger.info(
                    "patient %s opted out via inbound %r keyword on channel %s",
                    patient_id,
                    body.strip(),
                    channel,
                )

        # Open the 24h free-form window so staff can reply.
        if patient_id:
            prefs = await NotificationService.get_or_create_patient_preferences(
                db, clinic_id, patient_id, commit=commit
            )
            # GitHub #115 (DF-114): this used to assign unconditionally —
            # a delayed/out-of-order delivery of an older, distinct
            # message (different dedup_key/provider_message_id, so never
            # caught by the de-dup check above) processed after a newer
            # one shortened the session window back, blocking staff from
            # replying despite genuinely recent patient contact. A plain
            # Python-level `if occurred > prefs.last_inbound_at` read-
            # then-write is itself racy under real concurrency (two
            # inbound messages landing at once could both read the same
            # stale value and the later COMMIT — not the later
            # timestamp — would win). GREATEST() inside the UPDATE's own
            # WHERE-free SET clause is evaluated against the row's live
            # value at write time, so it's atomic regardless of read
            # timing or commit order; GREATEST(NULL, occurred) = occurred
            # in Postgres, so a never-before-opened window (NULL) is
            # handled by the same statement, no separate branch needed.
            await db.execute(
                update(NotificationPreference)
                .where(NotificationPreference.id == prefs.id)
                .values(
                    last_inbound_at=func.greatest(NotificationPreference.last_inbound_at, occurred)
                )
            )
        if commit:
            await db.commit()
        else:
            await db.flush()
        await db.refresh(msg)

        if commit:
            await NotificationGateway.publish_reply_received(msg)
        return msg

    @staticmethod
    async def publish_reply_received(msg: CommunicationMessage) -> None:
        """Publish ``NOTIFICATION_REPLY_RECEIVED`` for an already-durable inbound row.

        Used internally by ``record_inbound_reply`` when ``commit=True``
        (right after its own commit succeeds). A ``commit=False`` caller
        (e.g. ``whatsapp_kapso.service.process_staged_events``, which runs
        this inside a per-item `SAVEPOINT` of its own wider, batch-level
        transaction) must call this itself, only once it knows its own
        outer transaction has actually committed — see
        ``record_inbound_reply``'s own docstring for why (GitHub #120).
        """
        await event_bus.publish(
            EventType.NOTIFICATION_REPLY_RECEIVED,
            {
                "clinic_id": str(msg.clinic_id),
                "patient_id": str(msg.patient_id) if msg.patient_id else None,
                "message_id": str(msg.id),
                "channel": msg.channel,
                "from_address": msg.to_address,
                "reply_text": msg.body_text,
                "occurred_at": (msg.sent_at or msg.created_at).isoformat(),
            },
        )

    @staticmethod
    async def resolve_patient_by_phone(db: AsyncSession, clinic_id: UUID, phone: str) -> list:
        """Resolve a clinic patient by phone, ignoring formatting. Clinic-scoped.

        **Always returns a list — never a single guess** (GitHub #119,
        DF-116). ``Patient.phone`` has no uniqueness constraint and never
        should: a shared household/family line legitimately maps to more
        than one real patient. The old version used ``scalar_one_or_none()``
        for the exact match (raising `MultipleResultsFound` on a genuine
        shared number) and ``.first()`` with no deterministic order for the
        suffix fallback (silently picking an arbitrary patient on a
        formatting-only collision) — both let an inbound reply land on the
        wrong chart, flip the wrong patient's `do_not_contact`, or open a
        reply window for the wrong person. Every caller must now handle
        all three cases explicitly: ``[]`` (no match — genuinely unknown
        sender), one element (unambiguous), or more than one (ambiguous —
        must route to the unassigned inbox, never pick arbitrarily).

        Exact match first; only when that finds *nothing* does a
        last-9-digits match run so ``+34 600 11 22 33`` finds a patient
        stored as ``600112233``. The two tiers are never merged — an exact
        match (even an ambiguous one) is strictly more precise evidence
        than a suffix collision, so a suffix match is only ever consulted
        as a fallback, not added on top.
        """
        from app.modules.patients.models import Patient

        exact = (
            (
                await db.execute(
                    select(Patient)
                    .where(Patient.clinic_id == clinic_id, Patient.phone == phone)
                    .order_by(Patient.id)
                )
            )
            .scalars()
            .all()
        )
        if exact:
            return list(exact)

        digits = re.sub(r"\D", "", phone or "")
        if len(digits) < 6:
            return []
        suffix = digits[-9:]
        return list(
            (
                await db.execute(
                    select(Patient)
                    .where(
                        Patient.clinic_id == clinic_id,
                        Patient.phone.is_not(None),
                        func.regexp_replace(Patient.phone, r"\D", "", "g").like(f"%{suffix}"),
                    )
                    .order_by(Patient.id)
                )
            )
            .scalars()
            .all()
        )

    # ------------------------------------------------------------------ helpers
    @staticmethod
    async def _load_patient(db: AsyncSession, clinic_id: UUID, patient_id: UUID | None):
        if not patient_id:
            return None
        from app.modules.patients.models import Patient

        return (
            await db.execute(
                select(Patient).where(Patient.clinic_id == clinic_id, Patient.id == patient_id)
            )
        ).scalar_one_or_none()

    @staticmethod
    async def _clinic_channels(
        db: AsyncSession, clinic_id: UUID, notification_type: str | None = None
    ) -> list[str]:
        """Per-type channel order when configured (GitHub #54); otherwise
        the clinic-wide ``preferred_channel``/``fallback_enabled`` pair,
        unchanged.

        ``preferred_channel`` first; when ``fallback_enabled``, the other
        installed-and-connected channel follows. Never fan-out — the resolver
        picks the first viable entry.

        GitHub #54 (DF-53 · B33): ``settings[notification_type]
        .channel_order`` lets a clinic express e.g. "invoices via email,
        reminders via WhatsApp" instead of one order for everything.
        Restricted to ``email``/``whatsapp`` — SMS is a paid, rate-limited
        channel (``_sms_within_limit`` above) the acceptance criteria
        deliberately keeps out of this per-type override; an admin wanting
        SMS for a specific send still reaches it via the explicit
        ``channels=`` param on a manual send, which this function is never
        consulted for at all. An override with no valid entries (bad config,
        or every entry filtered out) falls through to the clinic-wide pair
        below rather than resolving to nothing.

        Bug A5: this used to read via the non-creating ``get_clinic_settings``
        and silently treat a missing row as permanent email-only. Reading via
        ``get_or_create_clinic_settings`` instead makes a missing row
        self-healing — the row is created with the exact same email-only
        defaults the old fallback assumed, but as a real row other readers
        (the settings page, future callers) also see, rather than a
        permanent, un-correctable default baked into this one function. This
        is the same fix for clinics created before this landed as for new
        ones — no backfill migration needed, idempotent by construction.
        """
        settings = await NotificationService.get_or_create_clinic_settings(db, clinic_id)

        if notification_type is not None:
            type_settings = (settings.settings or {}).get(notification_type) or {}
            override = type_settings.get("channel_order")
            if override:
                valid = [c for c in override if c in ("email", "whatsapp")]
                if valid:
                    return valid

        preferred = settings.preferred_channel or "email"
        order = [preferred]
        if settings.fallback_enabled:
            for channel in Channel:
                if channel.value == preferred:
                    continue
                if (
                    await NotificationGateway._supporting_adapter(db, clinic_id, channel)
                    is not None
                ):
                    order.append(channel.value)
        return order

    @staticmethod
    async def _resolve_channel(
        db,
        clinic_id,
        notification_type,
        patient,
        prefs,
        locale,
        requested,
        to_address,
        requested_kind=None,
        recipient_user_id=None,
    ):
        for name in requested:
            try:
                channel = Channel(name)
            except ValueError:
                continue
            adapter = await NotificationGateway._supporting_adapter(db, clinic_id, channel)
            if adapter is None:
                continue

            if channel == Channel.EMAIL:
                addr = (patient.email if patient else None) or to_address
                if not addr:
                    continue
                if prefs is not None and not prefs.email_enabled:
                    continue
                return channel, addr, "template", None

            if channel == Channel.WHATSAPP:
                # B35a-dep.multichannel: a staff recipient (patient is
                # None) has no phone preferences or conversation state
                # to consult — the caller-supplied to_address is the
                # only identity, mirroring email's own
                # patient-else-to_address fallback. The 24h session
                # window is a patient-initiated-conversation concept
                # with no staff equivalent, so a staff send always
                # takes the proactive (approved-template) path, same
                # as any other proactive WhatsApp send — never a
                # free-form text fallback, same restriction patient
                # sends already have.
                addr = (patient.phone if patient else None) or (to_address if not patient else None)
                if not addr:
                    continue
                if patient is not None:
                    # Free-form reply: allowed only inside the 24h session
                    # window the patient's last inbound message opened. No
                    # opt-in needed (the patient initiated), no template
                    # required.
                    if requested_kind == "session":
                        if _session_window_open(prefs):
                            return channel, addr, "session", None
                        continue
                    # Proactive: opt-out like email — an explicit
                    # whatsapp_enabled=False blocks (even force_send,
                    # exactly like email_enabled above: the reminder cron
                    # and staff Send buttons pass force_send, and neither
                    # may override a recorded opt-out); a missing prefs
                    # row does not block.
                    if prefs is not None and not prefs.whatsapp_enabled:
                        continue
                # An approved Meta template (HSM) is always required for
                # proactive sends — never fall back to direct text.
                tmpl = await NotificationService.get_template(
                    db, clinic_id, notification_type, locale, channel="whatsapp"
                )
                if (
                    not tmpl
                    or tmpl.provider_template_status != "approved"
                    or not tmpl.provider_template_name
                ):
                    continue
                return channel, addr, "template", tmpl.provider_template_name

            if channel == Channel.SMS:
                # SMS rides patients.phone (E.164 single source of truth —
                # no separate sms_phone column in v1). Text-only: no
                # template approval, no session window, so both
                # message kinds resolve directly. B35a-dep.multichannel:
                # a staff recipient has no phone preference row — the
                # caller-supplied to_address is the only identity, same
                # fallback shape as email/WhatsApp above.
                addr = (patient.phone if patient else None) or (to_address if not patient else None)
                if not addr:
                    continue
                # Opt-out like email/whatsapp: an explicit
                # sms_enabled=False blocks (even force_send); a missing
                # prefs row does not block. Staff sends have no prefs
                # row at all (prefs is patient-keyed), so this never
                # blocks a staff send.
                if prefs is not None and not prefs.sms_enabled:
                    continue
                return channel, addr, requested_kind or "template", None
            if channel == Channel.PUSH:
                # Viable when the recipient holds at least one browser
                # subscription; explicit push_enabled=False opts out (missing
                # prefs row does not block, like email/WhatsApp). The row's
                # to_address is a count label — delivery itself fans out
                # to subscriptions in the adapter. B35a-dep.multichannel:
                # a staff recipient (patient is None) resolves by
                # `recipient_user_id` instead — opt-out (`prefs`) is
                # patient-keyed and has no staff equivalent, so it never
                # blocks a staff send, same reasoning as SMS/WhatsApp above.
                from .push import PushSubscriptionService

                if patient is not None:
                    subs = await PushSubscriptionService.active_for_patient(
                        db, clinic_id, patient.id
                    )
                    if not subs:
                        continue
                    if prefs is not None and not prefs.push_enabled:
                        continue
                elif recipient_user_id is not None:
                    subs = await PushSubscriptionService.active_for_user(
                        db, clinic_id, recipient_user_id
                    )
                    if not subs:
                        continue
                else:
                    continue
                addr = f"push:{len(subs)}"
                return channel, addr, "template", None
        return None

    @staticmethod
    async def _skip(
        db,
        clinic_id,
        notification_type,
        patient_id,
        to_address,
        reason,
        triggered_by_event,
        triggered_by_user_id,
        requested_channel: str | None = None,
        recipient_user_id: UUID | None = None,
        body_text: str | None = None,
        subject: str | None = None,
        dedup_key: str | None = None,
        context: dict[str, Any] | None = None,
    ) -> CommunicationMessage:
        """Record a never-attempted send.

        GitHub #59/staff-push-infra follow-up: a skip used to drop
        ``recipient_user_id``/``body_text``/``dedup_key`` on the floor —
        fine while this row was only ever an audit log, but wrong once a
        staff-targeted skip (no VAPID key, no subscription yet) is also
        the persistent in-app notification's own backing row: without
        ``recipient_user_id`` it could never resolve a "my alerts" query,
        and without ``dedup_key`` a *second* ``enqueue()`` call sharing
        the same key would not find this row (the module-level dedup
        check at the top of ``enqueue`` matches on ``dedup_key`` alone)
        and would create another, unbounded skip row per repeat call.
        Every existing caller leaves these new kwargs at their default
        (``None``), so a patient-facing skip is unaffected.
        """
        logger.info("skip notification %s: %s", notification_type, reason)
        # GitHub #382: when the caller explicitly named a channel (e.g. a
        # staff send picking WhatsApp), the skip must be labelled with
        # *that* channel — a caller-less, auto-routed send (no explicit
        # ``channels``) has no single "the" channel, so only then do we
        # fall back to the clinic's preferred one as a best-effort label.
        if requested_channel:
            channel = requested_channel
        else:
            settings = await NotificationService.get_clinic_settings(db, clinic_id)
            channel = (settings.preferred_channel if settings else None) or "none"
        msg = CommunicationMessage(
            clinic_id=clinic_id,
            channel=channel,
            to_address=to_address or "",
            patient_id=patient_id,
            recipient_user_id=recipient_user_id,
            template_key=notification_type,
            status="skipped",
            error_message=reason,
            subject=subject,
            body_text=body_text,
            context_data=_sanitize(context) if context else None,
            triggered_by_event=triggered_by_event,
            triggered_by_user_id=triggered_by_user_id,
            dedup_key=dedup_key,
        )
        db.add(msg)
        await db.flush()
        return msg

    @staticmethod
    async def _publish(msg: CommunicationMessage, event_type: str) -> None:
        # GitHub #121 (DF-118): this used to always pick sent_at ahead
        # of delivered_at and never selected read_at at all — so a
        # NOTIFICATION_DELIVERED event for a "read" message still
        # reported its original send time as occurred_at, never the
        # actual delivery/read moment. Status-aware selection (same
        # pattern as whatsapp_kapso/readiness.py's own `_ts` fix for the
        # identical class of defect): the timestamp that actually
        # corresponds to the message's current outcome, not whichever
        # field happens to be set first in a fixed fallback chain.
        if msg.status == "read":
            occurred = msg.read_at or msg.delivered_at or msg.sent_at or msg.created_at
        elif msg.status == "delivered":
            occurred = msg.delivered_at or msg.sent_at or msg.created_at
        else:
            occurred = msg.sent_at or msg.delivered_at or msg.created_at
        payload = {
            "clinic_id": str(msg.clinic_id),
            "patient_id": str(msg.patient_id) if msg.patient_id else None,
            "message_id": str(msg.id),
            "channel": msg.channel,
            "template_key": msg.template_key,
            "subject": msg.subject,
            "status": msg.status,
            "error_message": msg.error_message,
            "occurred_at": occurred.isoformat() if occurred else None,
            # GitHub #95 (DF-94): a template test-send's own failure must
            # never be mistaken for an operational one by a subscriber —
            # `enqueue_test_send` marks the row `is_test_send=True` at
            # enqueue time, but this payload used to drop the flag,
            # so a failed test looked identical to a real production
            # failure to every NOTIFICATION_FAILED subscriber.
            "is_test_send": msg.is_test_send,
        }
        await event_bus.publish(event_type, payload)

        # Dual-publish the legacy EMAIL_* events for one release so
        # patient_timeline keeps recording email comms unchanged.
        if msg.channel == Channel.EMAIL:
            legacy = {**payload, "email_log_id": str(msg.id), "recipient_email": msg.to_address}
            if event_type == EventType.NOTIFICATION_SENT:
                await event_bus.publish(EventType.EMAIL_SENT, legacy)
            elif event_type == EventType.NOTIFICATION_FAILED:
                await event_bus.publish(EventType.EMAIL_FAILED, legacy)


def _locale_of(msg: CommunicationMessage) -> str:
    ctx = msg.context_data or {}
    return ctx.get("locale") or "es"
