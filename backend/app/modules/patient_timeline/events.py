"""Event handlers for the patient_timeline module.

Every handler follows the same contract:

- Signature ``async def on_*(data: dict) -> None`` — matches the event bus
  calling convention (``handler(data)``).
- Opens its own DB session via :func:`async_session_maker`, commits on
  success and rolls back on failure — deliberately own-session (ADR 0019,
  audited in issue #183): the timeline is a log and must never be able to
  fail the event it is logging.
- Never imports models from other modules. Everything it needs must come in
  the ``data`` dict. Keeps the timeline module removable in isolation — the
  whole point of the patient_timeline split in Fase B.3.
- Skips events without a ``patient_id`` (administrative/clinic-scoped events
  have nowhere to land in the ficha del paciente).

Localization (GitHub #105 follow-up, 2026-12-19): every handler's ``title``
is a frontend i18n key under ``patients.timeline.titles.*`` in
``frontend/i18n/locales/{en,ar,fr}.json`` — never literal display text.
``PatientTimeline.vue`` resolves it via ``t(entry.title, entry.event_data)``,
so a title renders in whichever of this product's three supported locales
(English default, Arabic, French) the viewer has selected, not whatever
locale the handler happened to write it in. Interpolation params live
directly in ``event_data`` (already a flat dict; several of its keys are
also read independently by the frontend's meta-chip rendering, so adding a
title param to an existing key is safe and reuses it). Two small local
helpers, ``_titled`` and ``_title_or_generic``, cover the two repeating
shapes (an optional "treatment type" qualifier, and an optional single
named value) — they pick between a key and its ``...Generic`` sibling so
the *template text itself* changes per-locale when the param is absent,
rather than interpolating an empty/placeholder value into a fixed string.
``description`` stays literal, un-translated text everywhere in this file —
every current use (``reply_text``, ``error_message``, clinical note
excerpts, appointment notes, the medical-update ``summary``) is genuine
freeform content authored by a patient, a provider, or another module at
event-publish time, not boilerplate this module writes itself; translating
someone else's words would misrepresent what was actually said.
"""

from __future__ import annotations

import asyncio
import logging
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

from app.core.events import EventType
from app.database import async_session_maker

from .service import TimelineService

logger = logging.getLogger(__name__)

# GitHub #23 (DF-22/CL-02): the enqueue commit below is the only place an
# event's existence on the timeline is ever durably recorded. A transient
# failure here (pool exhaustion, a momentary connection drop, a deadlock)
# previously meant the row was simply never written — the retry sweep
# (``TimelineService.process_outbox``) has nothing to retrieve because
# nothing was ever enqueued. A few bounded, fresh-session retries turn a
# transient failure into a successful enqueue without changing the
# "never fail the thing being logged" contract: only a late event, not a
# lost one.
_ENQUEUE_MAX_ATTEMPTS = 3
_ENQUEUE_RETRY_DELAY_SECONDS = 0.1


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _parse_dt(value: Any) -> datetime:
    """Parse an ISO timestamp; fall back to now if missing/invalid."""
    if isinstance(value, datetime):
        return value
    if isinstance(value, str):
        try:
            return datetime.fromisoformat(value)
        except ValueError:
            pass
    return datetime.now(UTC)


def _required_ids(data: dict, *keys: str) -> tuple[UUID, ...] | None:
    """Return tuple of UUIDs for the given keys, or None if any are missing/invalid."""
    try:
        return tuple(UUID(data[k]) for k in keys)
    except (KeyError, TypeError, ValueError):
        return None


async def _record(
    event_type: str,
    event_category: str,
    source_table: str,
    data: dict,
    *,
    source_id_key: str,
    title: str,
    description: str | None = None,
    event_data: dict | None = None,
    occurred_at_key: str = "occurred_at",
    created_by_key: str | None = None,
) -> None:
    """Generic helper: durably enqueue one timeline row and commit (B15).

    Centralizes session management + error handling so each specific
    handler stays declarative. Writes a ``patient_timeline_outbox`` row
    rather than inserting into ``patient_timeline`` directly — the
    scheduled sweep (``TimelineService.process_outbox``) applies it.
    This is the handler's own enqueue commit, not the final row: fast,
    own-session, same reliability contract as before (issue #183) —
    the timeline must not be able to fail the thing it is logging.

    own-session (issue #183): every handler in this module is payload-only —
    the timeline records what the payload says happened and never re-reads
    the publisher's rows, and ``source_id`` is polymorphic with no FK. The
    timeline is a log: it must not be able to fail the thing it is logging.
    """
    ids = _required_ids(data, "clinic_id", "patient_id", source_id_key)
    if ids is None:
        # Not enough info to attach to a patient — silently skip. These events
        # are valid at the clinic level (e.g. admin emails without a patient)
        # and simply don't belong on any single ficha.
        return
    clinic_id, patient_id, source_id = ids

    created_by: UUID | None = None
    if created_by_key and data.get(created_by_key):
        try:
            created_by = UUID(data[created_by_key])
        except (TypeError, ValueError):
            created_by = None

    payload = {
        "clinic_id": str(clinic_id),
        "patient_id": str(patient_id),
        "source_id": str(source_id),
        "event_category": event_category,
        "source_table": source_table,
        "title": title,
        "description": description,
        "event_data": event_data,
        "occurred_at": _parse_dt(data.get(occurred_at_key)).isoformat(),
        "created_by": str(created_by) if created_by else None,
    }

    last_exc: Exception | None = None
    for attempt in range(1, _ENQUEUE_MAX_ATTEMPTS + 1):
        async with async_session_maker() as db:
            try:
                await TimelineService.enqueue_outbox(
                    db=db,
                    clinic_id=clinic_id,
                    event_type=event_type,
                    payload=payload,
                )
                await db.commit()
                return
            except Exception as exc:  # noqa: BLE001 — retried below, logged if exhausted
                await db.rollback()
                last_exc = exc
                if attempt < _ENQUEUE_MAX_ATTEMPTS:
                    await asyncio.sleep(_ENQUEUE_RETRY_DELAY_SECONDS * attempt)

    logger.exception(
        "patient_timeline: failed to enqueue %s after %d attempts",
        event_type,
        _ENQUEUE_MAX_ATTEMPTS,
        exc_info=last_exc,
    )


# ---------------------------------------------------------------------------
# Visits
# ---------------------------------------------------------------------------


def _titled(key: str, treatment: str | None, **extra_event_data: Any) -> dict:
    """Build the (title, event_data) pair for a treatment-qualified timeline
    title (GitHub #105 follow-up: no hardcoded display text in this file —
    see the module docstring's "Localization" note). ``key`` is the locale
    sub-key stem under ``patients.timeline.titles.*`` in the frontend's
    i18n catalogs (``en``/``ar``/``fr`` — this product's three supported
    locales); the ``...Generic`` sibling key is used when no treatment type
    was given, since the title text itself (not just the ``{treatment}``
    value) must be chosen per-locale, not interpolated with a Spanish/
    English fallback word baked in here.
    """
    title = (
        f"patients.timeline.titles.{key}" if treatment else f"patients.timeline.titles.{key}Generic"
    )
    return {"title": title, "event_data": {"treatment": treatment, **extra_event_data}}


async def on_appointment_scheduled(data: dict) -> None:
    fields = _titled(
        "appointmentScheduled",
        data.get("treatment_type"),
        cabinet=data.get("cabinet"),
        professional_id=data.get("professional_id"),
        start_time=data.get("start_time"),
    )
    await _record(
        event_type=EventType.APPOINTMENT_SCHEDULED,
        event_category="visit",
        source_table="appointments",
        data=data,
        source_id_key="appointment_id",
        occurred_at_key="start_time",
        **fields,
    )


async def on_appointment_completed(data: dict) -> None:
    fields = _titled(
        "appointmentCompleted",
        data.get("treatment_type"),
        cabinet=data.get("cabinet"),
        professional_id=data.get("professional_id"),
    )
    await _record(
        event_type=EventType.APPOINTMENT_COMPLETED,
        event_category="visit",
        source_table="appointments",
        data=data,
        source_id_key="appointment_id",
        description=data.get("notes"),
        occurred_at_key="end_time",
        **fields,
    )


async def on_appointment_cancelled(data: dict) -> None:
    fields = _titled(
        "appointmentCancelled",
        data.get("treatment_type"),
        professional_id=data.get("professional_id"),
    )
    await _record(
        event_type=EventType.APPOINTMENT_CANCELLED,
        event_category="visit",
        source_table="appointments",
        data=data,
        source_id_key="appointment_id",
        **fields,
    )


async def on_appointment_no_show(data: dict) -> None:
    fields = _titled(
        "appointmentNoShow",
        data.get("treatment_type"),
        cabinet=data.get("cabinet"),
        professional_id=data.get("professional_id"),
    )
    await _record(
        event_type=EventType.APPOINTMENT_NO_SHOW,
        event_category="visit",
        source_table="appointments",
        data=data,
        source_id_key="appointment_id",
        occurred_at_key="start_time",
        **fields,
    )


async def on_appointment_confirmed(data: dict) -> None:
    fields = _titled(
        "appointmentConfirmed",
        data.get("treatment_type"),
        professional_id=data.get("professional_id"),
    )
    await _record(
        event_type=EventType.APPOINTMENT_CONFIRMED,
        event_category="visit",
        source_table="appointments",
        data=data,
        source_id_key="appointment_id",
        occurred_at_key="changed_at",
        created_by_key="changed_by",
        **fields,
    )


async def on_appointment_checked_in(data: dict) -> None:
    fields = _titled(
        "appointmentCheckedIn",
        data.get("treatment_type"),
        cabinet=data.get("cabinet"),
        professional_id=data.get("professional_id"),
    )
    await _record(
        event_type=EventType.APPOINTMENT_CHECKED_IN,
        event_category="visit",
        source_table="appointments",
        data=data,
        source_id_key="appointment_id",
        occurred_at_key="changed_at",
        created_by_key="changed_by",
        **fields,
    )


async def on_appointment_in_treatment(data: dict) -> None:
    fields = _titled(
        "appointmentInTreatment",
        data.get("treatment_type"),
        cabinet=data.get("cabinet"),
        professional_id=data.get("professional_id"),
    )
    await _record(
        event_type=EventType.APPOINTMENT_IN_TREATMENT,
        event_category="visit",
        source_table="appointments",
        data=data,
        source_id_key="appointment_id",
        occurred_at_key="changed_at",
        created_by_key="changed_by",
        **fields,
    )


# ---------------------------------------------------------------------------
# Treatments
# ---------------------------------------------------------------------------


def _title_or_generic(key: str, param_name: str, value: str | None) -> dict:
    """Same disambiguation as ``_titled`` above, for the common one-param
    "X: {value}" / generic-"X" shape shared by most of the remaining
    handlers below."""
    title = f"patients.timeline.titles.{key}" if value else f"patients.timeline.titles.{key}Generic"
    return {"title": title, "event_data": {param_name: value}}


async def on_tooth_treatment_performed(data: dict) -> None:
    name = data.get("treatment_name") or data.get("clinical_type")
    teeth = data.get("tooth_numbers") or []
    fields = _title_or_generic("treatmentPerformed", "name", name)
    fields["event_data"].update(
        {"clinical_type": data.get("clinical_type"), "tooth_numbers": teeth}
    )
    await _record(
        event_type=EventType.ODONTOGRAM_TREATMENT_PERFORMED,
        event_category="treatment",
        source_table="treatments",
        data=data,
        source_id_key="treatment_id",
        # No separate "Teeth: ..." description — the same tooth_numbers
        # already renders as its own meta chip (patients.timeline.meta.teeth)
        # in the frontend, so duplicating it here would just repeat the
        # same information twice on one timeline card.
        occurred_at_key="performed_at",
        created_by_key="performed_by",
        **fields,
    )


async def on_plan_created(data: dict) -> None:
    plan_name = data.get("plan_name") or data.get("plan_number")
    fields = _title_or_generic("planCreated", "name", plan_name)
    fields["event_data"]["plan_number"] = data.get("plan_number")
    await _record(
        event_type=EventType.TREATMENT_PLAN_CREATED,
        event_category="treatment",
        source_table="treatment_plans",
        data=data,
        source_id_key="plan_id",
        created_by_key="created_by",
        **fields,
    )


async def on_plan_item_completed(data: dict) -> None:
    fields = _title_or_generic("planItemCompleted", "name", data.get("item_name"))
    fields["event_data"]["plan_id"] = data.get("plan_id")
    await _record(
        event_type=EventType.TREATMENT_PLAN_TREATMENT_COMPLETED,
        event_category="treatment",
        source_table="planned_treatment_items",
        data=data,
        source_id_key="item_id",
        created_by_key="completed_by",
        **fields,
    )


# ---------------------------------------------------------------------------
# Financial
# ---------------------------------------------------------------------------


async def on_budget_sent(data: dict) -> None:
    number = data.get("budget_number")
    fields = _title_or_generic("budgetSent", "number", number)
    fields["event_data"].update(
        {
            "budget_number": number,
            "total": data.get("total"),
            "send_method": data.get("send_method"),
        }
    )
    await _record(
        event_type=EventType.BUDGET_SENT,
        event_category="financial",
        source_table="budgets",
        data=data,
        source_id_key="budget_id",
        **fields,
    )


async def on_budget_accepted(data: dict) -> None:
    number = data.get("budget_number")
    fields = _title_or_generic("budgetAccepted", "number", number)
    fields["event_data"].update(
        {
            "budget_number": number,
            "total": data.get("total"),
            "accepted_via": data.get("accepted_via"),
        }
    )
    await _record(
        event_type=EventType.BUDGET_ACCEPTED,
        event_category="financial",
        source_table="budgets",
        data=data,
        source_id_key="budget_id",
        **fields,
    )


async def on_budget_rejected(data: dict) -> None:
    number = data.get("budget_number")
    fields = _title_or_generic("budgetRejected", "number", number)
    fields["event_data"].update(
        {
            "budget_number": number,
            "rejection_reason": data.get("rejection_reason"),
            "rejection_note": data.get("rejection_note"),
        }
    )
    await _record(
        event_type=EventType.BUDGET_REJECTED,
        event_category="financial",
        source_table="budgets",
        data=data,
        source_id_key="budget_id",
        **fields,
    )


async def on_budget_expired(data: dict) -> None:
    number = data.get("budget_number")
    fields = _title_or_generic("budgetExpired", "number", number)
    fields["event_data"].update(
        {
            "budget_number": number,
            "days_overdue": data.get("days_overdue"),
        }
    )
    await _record(
        event_type=EventType.BUDGET_EXPIRED,
        event_category="financial",
        source_table="budgets",
        data=data,
        source_id_key="budget_id",
        **fields,
    )


async def on_budget_renegotiated(data: dict) -> None:
    await _record(
        event_type=EventType.BUDGET_RENEGOTIATED,
        event_category="financial",
        source_table="budgets",
        data=data,
        source_id_key="budget_id",
        title="patients.timeline.titles.budgetRenegotiated",
        event_data={"plan_id": data.get("plan_id")},
    )


async def on_budget_viewed(data: dict) -> None:
    await _record(
        event_type=EventType.BUDGET_VIEWED,
        event_category="financial",
        source_table="budgets",
        data=data,
        source_id_key="budget_id",
        title="patients.timeline.titles.budgetViewed",
        occurred_at_key="viewed_at",
    )


async def on_budget_reminder_sent(data: dict) -> None:
    """Records that a reminder *dispatch was triggered* for this budget
    milestone — never that it was actually delivered (GitHub #105,
    DF-104). ``budget.reminder_sent`` fires the instant `BudgetWorkflow
    Service.send_reminder` stamps the milestone-eligibility columns
    (`reminder_Xd_sent_at`), strictly before `notifications.handlers
    .on_budget_reminder_sent` (a separate subscriber to the same event)
    even attempts to queue a message — let alone before that message is
    actually sent, skipped (no contact, opted out, disabled channel) or
    fails. The real delivery outcome lands on the timeline separately and
    later, via the generic ``on_notification_sent``/``on_notification_
    failed`` handlers below (tagged `triggered_by_event="budget.reminder_
    sent"`) — a skip currently lands in the communications log
    (`communication_messages.status='skipped'`) but not yet on this
    per-patient timeline (no generic "skipped" event exists for any
    notification type to subscribe to). Titling this "enviado" (sent)
    previously overclaimed delivery for every one of those non-delivered
    outcomes, including the missing-contact case, which used to vanish
    with no CommunicationMessage row at all.
    """
    milestone = data.get("milestone_days")
    fields = _title_or_generic("budgetReminderRequested", "milestone_days", milestone)
    await _record(
        event_type=EventType.BUDGET_REMINDER_SENT,
        event_category="financial",
        source_table="budgets",
        data=data,
        source_id_key="budget_id",
        occurred_at_key="sent_at",
        **fields,
    )


async def on_treatment_plan_confirmed(data: dict) -> None:
    plan_number = data.get("plan_number")
    fields = _title_or_generic("planConfirmed", "number", plan_number)
    fields["event_data"]["total_estimated"] = data.get("total_estimated")
    await _record(
        event_type=EventType.TREATMENT_PLAN_CONFIRMED,
        event_category="treatment",
        source_table="treatment_plans",
        data=data,
        source_id_key="plan_id",
        occurred_at_key="confirmed_at",
        created_by_key="confirmed_by_user_id",
        **fields,
    )


async def on_treatment_plan_closed(data: dict) -> None:
    # `reason` is one of treatment_plan.service.VALID_CLOSURE_REASONS — an
    # ASCII enum code (e.g. "rejected_by_patient"), not display text, so
    # interpolating it directly into the translated title is the same
    # thing the original Spanish-only version already did (it never had a
    # human-language label for this either).
    reason = data.get("closure_reason") or "other"
    await _record(
        event_type=EventType.TREATMENT_PLAN_CLOSED,
        event_category="treatment",
        source_table="treatment_plans",
        data=data,
        source_id_key="plan_id",
        title="patients.timeline.titles.planClosed",
        occurred_at_key="closed_at",
        created_by_key="closed_by_user_id",
        event_data={
            "closure_reason": reason,
            "closure_note": data.get("closure_note"),
            "previous_status": data.get("previous_status"),
        },
    )


async def on_treatment_plan_reactivated(data: dict) -> None:
    await _record(
        event_type=EventType.TREATMENT_PLAN_REACTIVATED,
        event_category="treatment",
        source_table="treatment_plans",
        data=data,
        source_id_key="plan_id",
        title="patients.timeline.titles.planReactivated",
        occurred_at_key="reactivated_at",
        created_by_key="reactivated_by_user_id",
        event_data={
            "previous_closure_reason": data.get("previous_closure_reason"),
        },
    )


async def on_invoice_issued(data: dict) -> None:
    number = data.get("invoice_number")
    fields = _title_or_generic("invoiceIssued", "number", number)
    fields["event_data"].update({"invoice_number": number, "total": data.get("total")})
    await _record(
        event_type=EventType.INVOICE_ISSUED,
        event_category="financial",
        source_table="invoices",
        data=data,
        source_id_key="invoice_id",
        **fields,
    )


async def on_invoice_paid(data: dict) -> None:
    number = data.get("invoice_number")
    fields = _title_or_generic("invoicePaid", "number", number)
    fields["event_data"].update({"invoice_number": number, "total": data.get("total")})
    await _record(
        event_type=EventType.INVOICE_PAID,
        event_category="financial",
        source_table="invoices",
        data=data,
        source_id_key="invoice_id",
        **fields,
    )


# ---------------------------------------------------------------------------
# Communications
# ---------------------------------------------------------------------------


# Channel labels are proper nouns (brand names) — identical across every
# locale this product ships, so these are not translation keys. An unknown
# channel gets no label at all (``None``) rather than a hardcoded generic
# word — ``_notification_title`` below picks the right locale key for that
# case instead of interpolating a Spanish/English noun into a title.
_CHANNEL_LABELS = {"email": "Email", "whatsapp": "WhatsApp"}


def _notification_title(key_stem: str, data: dict) -> dict:
    """Shared title-selection for ``on_notification_sent``/``_failed``:
    four locale keys covering channel-known × subject-known, so the
    verb/noun text is never baked in here — only ``channel_label``
    (a brand name, safe to interpolate as-is) and the raw ``subject``/
    ``template_key`` values are.
    """
    channel = data.get("channel")
    channel_label = _CHANNEL_LABELS.get(channel or "")
    subject = data.get("subject") or data.get("template_key")
    if channel_label and subject:
        key = key_stem
    elif channel_label:
        key = f"{key_stem}NoSubject"
    elif subject:
        key = f"{key_stem}GenericChannel"
    else:
        key = f"{key_stem}Generic"
    return {
        "title": f"patients.timeline.titles.{key}",
        "event_data": {
            "channel": channel,
            "channel_label": channel_label,
            "subject": subject,
        },
    }


async def on_notification_sent(data: dict) -> None:
    """Record any outbound send (every channel) from ``notification.sent``.

    Replaces the legacy ``email.sent`` subscription: the gateway publishes
    the generic event for email AND WhatsApp, so subscribing to both would
    double-record email sends (issue #287 bug 12).
    """
    fields = _notification_title("notificationSent", data)
    fields["event_data"]["template_key"] = data.get("template_key")
    await _record(
        event_type=EventType.NOTIFICATION_SENT,
        event_category="communication",
        source_table="communication_messages",
        data=data,
        source_id_key="message_id",
        **fields,
    )


async def on_notification_reply_received(data: dict) -> None:
    await _record(
        event_type=EventType.NOTIFICATION_REPLY_RECEIVED,
        event_category="communication",
        source_table="communication_messages",
        data=data,
        source_id_key="message_id",
        title="patients.timeline.titles.notificationReplyReceived",
        description=data.get("reply_text"),
        event_data={
            "channel": data.get("channel"),
            "from_address": data.get("from_address"),
        },
    )


async def on_notification_failed(data: dict) -> None:
    """Record a failed outbound send (every channel) from ``notification.failed``."""
    fields = _notification_title("notificationFailed", data)
    fields["event_data"]["template_key"] = data.get("template_key")
    fields["event_data"]["error_message"] = data.get("error_message")
    await _record(
        event_type=EventType.NOTIFICATION_FAILED,
        event_category="communication",
        source_table="communication_messages",
        data=data,
        source_id_key="message_id",
        description=data.get("error_message"),
        **fields,
    )


# ---------------------------------------------------------------------------
# Medical history
# ---------------------------------------------------------------------------


async def on_medical_updated(data: dict) -> None:
    # patient_timeline uses patient_id as the source_id for medical updates —
    # there is no per-update row to point to. Inject it so the generic helper
    # passes the required-ids check.
    data = {**data, "source_id": data.get("patient_id")}
    section = data.get("section")
    # ``summary`` is caller-supplied free text (the medical_updates module's
    # own human-readable description of what changed) — passed through
    # as-is, never a translation key, same as reply_text/error_message/
    # notes elsewhere in this file. Only the fallback (no summary given)
    # needs a locale key. The event_category badge already shows the
    # translated "Medical history" category, so this title stays short and
    # never leaks internal section slugs like "history" / "context".
    summary = data.get("summary")
    title = summary or "patients.timeline.titles.medicalUpdatedGeneric"
    await _record(
        event_type=EventType.PATIENT_MEDICAL_UPDATED,
        event_category="medical",
        source_table="patients",
        data=data,
        source_id_key="source_id",
        title=title,
        event_data={"section": section},
        created_by_key="user_id",
    )


# ---------------------------------------------------------------------------
# Documents
# ---------------------------------------------------------------------------


async def on_document_uploaded(data: dict) -> None:
    doc_title = data.get(
        "title"
    )  # the document's own stored name — free text, not ours to translate
    media_kind = data.get("media_kind") or "document"
    # Photos / X-rays get their own dedicated card via on_photo_uploaded.
    # Skip the generic document row to avoid duplicate timeline entries.
    if media_kind in ("photo", "xray"):
        return
    fields = _title_or_generic("documentUploaded", "title", doc_title)
    fields["event_data"]["document_type"] = data.get("document_type")
    await _record(
        event_type=EventType.DOCUMENT_UPLOADED,
        event_category="document",
        source_table="documents",
        data=data,
        source_id_key="document_id",
        **fields,
    )


async def on_photo_uploaded(data: dict) -> None:
    """Photo / X-ray-aware variant — surfaces thumbnail-friendly metadata."""
    doc_title = data.get("title")  # free text, not ours to translate
    media_kind = data.get("media_kind") or "photo"
    category = data.get("media_category")
    subtype = data.get("media_subtype")
    is_xray = media_kind == "xray"
    key_stem = "photoUploadedXray" if is_xray else "photoUploadedPhoto"
    fields = _title_or_generic(key_stem, "title", doc_title)
    # `chip` is pre-joined English/Spanish-free metadata for a consumer
    # that reads `event_data.chip` directly — no current frontend consumer
    # does (grepped; the UI derives its own meta chips from media_kind/
    # media_category/media_subtype below), so this stays a plain label
    # built from the already-neutral ASCII fields, not a translation
    # concern. label_kind/chip_parts are deliberately NOT in the
    # translated title itself (that's `fields["title"]` above).
    label_kind = "xray" if is_xray else "photo"
    chip_parts = [label_kind]
    if subtype:
        chip_parts.append(subtype)
    elif category:
        chip_parts.append(category)
    fields["event_data"].update(
        {
            "media_kind": media_kind,
            "media_category": category,
            "media_subtype": subtype,
            "captured_at": data.get("captured_at"),
            "chip": " · ".join(chip_parts),
        }
    )
    await _record(
        event_type=EventType.PHOTO_UPLOADED,
        event_category="document",
        source_table="documents",
        data=data,
        source_id_key="document_id",
        occurred_at_key="captured_at",
        **fields,
    )


async def on_pair_created(data: dict) -> None:
    await _record(
        event_type=EventType.PAIR_CREATED,
        event_category="document",
        source_table="documents",
        data=data,
        source_id_key="document_a_id",
        title="patients.timeline.titles.pairCreated",
        event_data={
            "document_a_id": data.get("document_a_id"),
            "document_b_id": data.get("document_b_id"),
        },
    )


# ---------------------------------------------------------------------------
# Clinical notes
# ---------------------------------------------------------------------------


_NOTE_TYPE_KEYS = {
    "administrative": "noteAdministrative",
    "diagnosis": "noteDiagnosis",
    "treatment": "noteTreatment",
    "treatment_plan": "notePlan",
}


async def on_clinical_note_created(data: dict) -> None:
    """Record any clinical_notes-module note on the patient timeline.

    A single handler covers all four note_types (administrative, diagnosis,
    treatment, treatment_plan). The event_type field stays specific so the
    timeline UI can filter by note category.
    """
    event_type_str = f"clinical_notes.{data.get('note_type', 'note')}_created"
    note_type = data.get("note_type") or "note"
    key_stem = _NOTE_TYPE_KEYS.get(note_type, "noteGeneric")
    tooth = data.get("tooth_number")
    if note_type == "diagnosis" and tooth:
        key_stem = "noteDiagnosisWithTooth"

    data = {**data, "source_id": data.get("note_id")}
    excerpt = data.get("body_excerpt") or ""
    await _record(
        event_type=event_type_str,
        event_category="note",
        source_table="clinical_notes",
        data=data,
        source_id_key="source_id",
        title=f"patients.timeline.titles.{key_stem}",
        description=excerpt or None,
        event_data={
            "note_type": note_type,
            "owner_type": data.get("owner_type"),
            "owner_id": data.get("owner_id"),
            "tooth_number": tooth,
        },
        created_by_key="user_id",
    )


async def on_visit_note_updated(data: dict) -> None:
    """Record a visit-level clinical note (AppointmentTreatment.notes)."""
    data = {**data, "source_id": data.get("appointment_treatment_id")}
    excerpt = data.get("body_excerpt") or ""
    await _record(
        event_type=EventType.AGENDA_VISIT_NOTE_UPDATED,
        event_category="note",
        source_table="appointment_treatments",
        data=data,
        source_id_key="source_id",
        title="patients.timeline.titles.visitNoteUpdated",
        description=excerpt or None,
        event_data={
            "appointment_id": data.get("appointment_id"),
            "plan_item_id": data.get("plan_item_id"),
        },
        created_by_key="user_id",
    )


async def on_item_completed_without_note(data: dict) -> None:
    """Audit a plan-item completion where the clinician skipped the note."""
    data = {**data, "source_id": data.get("plan_item_id")}
    fields = _title_or_generic("itemCompletedWithoutNote", "name", data.get("item_name"))
    fields["event_data"]["plan_id"] = data.get("plan_id")
    await _record(
        event_type=EventType.TREATMENT_PLAN_ITEM_COMPLETED_WITHOUT_NOTE,
        event_category="treatment",
        source_table="planned_treatment_items",
        data=data,
        source_id_key="source_id",
        created_by_key="user_id",
        **fields,
    )


# ---------------------------------------------------------------------------
# Prescriptions
# ---------------------------------------------------------------------------


async def on_prescription_issued(data: dict) -> None:
    data = {**data, "source_id": data.get("prescription_id")}
    await _record(
        event_type=EventType.PRESCRIPTION_ISSUED,
        event_category="treatment",
        source_table="prescriptions",
        data=data,
        source_id_key="source_id",
        title="patients.timeline.titles.prescriptionIssued",
    )


async def on_prescription_cancelled(data: dict) -> None:
    data = {**data, "source_id": data.get("prescription_id")}
    await _record(
        event_type=EventType.PRESCRIPTION_CANCELLED,
        event_category="treatment",
        source_table="prescriptions",
        data=data,
        source_id_key="source_id",
        title="patients.timeline.titles.prescriptionCancelled",
    )


async def on_imaging_study_indexed(data: dict) -> None:
    data = {**data, "source_id": data.get("study_id")}
    await _record(
        event_type=EventType.IMAGING_STUDY_INDEXED,
        event_category="treatment",
        source_table="imaging_studies",
        data=data,
        source_id_key="source_id",
        title="patients.timeline.titles.imagingStudyIndexed",
    )


# ---------------------------------------------------------------------------
# Orthodontics
# ---------------------------------------------------------------------------


async def on_ortho_case_created(data: dict) -> None:
    data = {**data, "source_id": data.get("case_id")}
    await _record(
        event_type=EventType.ORTHODONTICS_CASE_CREATED,
        event_category="treatment",
        source_table="ortho_cases",
        data=data,
        source_id_key="source_id",
        title="patients.timeline.titles.orthoCaseCreated",
    )


async def on_ortho_case_status_changed(data: dict) -> None:
    data = {**data, "source_id": data.get("case_id")}
    await _record(
        event_type=EventType.ORTHODONTICS_CASE_STATUS_CHANGED,
        event_category="treatment",
        source_table="ortho_cases",
        data=data,
        source_id_key="source_id",
        title="patients.timeline.titles.orthoCaseStatusChanged",
    )


async def on_ortho_control_registered(data: dict) -> None:
    data = {**data, "source_id": data.get("control_id")}
    await _record(
        event_type=EventType.ORTHODONTICS_CONTROL_REGISTERED,
        event_category="treatment",
        source_table="ortho_controls",
        data=data,
        source_id_key="source_id",
        title="patients.timeline.titles.orthoControlRegistered",
    )
