"""Built-in email adapter.

Thin wrapper over the existing ``app.core.email.email_service`` — no SMTP
logic moves here; per-clinic provider resolution stays in
``email_service.resolve_email_availability``. This makes email "just
another channel" behind :class:`ChannelAdapter` with no behavioural change.
"""

from __future__ import annotations

from typing import TYPE_CHECKING
from uuid import UUID

from app.core.email.providers.base import EmailStatus
from app.core.email.service import EmailAvailability, email_service

from .base import AdapterResult, Channel, OutboundMessage, SendStatus

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession

_STATUS_MAP = {
    EmailStatus.SUCCESS: SendStatus.SENT,
    EmailStatus.FAILED: SendStatus.FAILED,
    EmailStatus.SKIPPED: SendStatus.SKIPPED,
}


class EmailAdapter:
    """Delivers the ``email`` channel via the core email service."""

    channel = Channel.EMAIL
    adapter_name = "email"

    async def supports(self, db: AsyncSession, clinic_id: UUID) -> bool:
        # Bugs A1/A7: this used to unconditionally return True, so the
        # channel resolver never knew to skip to the next eligible channel
        # when email was actually disabled or misconfigured for the
        # clinic. Delegates to the same classification send() itself
        # uses (resolve_email_availability, not describe_availability —
        # this runs during enqueue(), inside a request, and must not make
        # a live health-check network call; see notifications/CLAUDE.md's
        # "no outbound network calls during a request").
        availability, _provider = await email_service.resolve_email_availability(db, clinic_id)
        return availability in (
            EmailAvailability.AVAILABLE,
            EmailAvailability.GLOBAL_FALLBACK,
        )

    async def send(self, db: AsyncSession, msg: OutboundMessage) -> AdapterResult:
        # SUB-A task 7: a stable key derived from the outbox row's own id,
        # so a retry of this exact row reuses the same idempotency key
        # every attempt — never a fresh one.
        idempotency_key = str(msg.id) if msg.id is not None else None
        # Convention, not a first-class OutboundMessage field: a context
        # builder that wants an attachment (today: the ICS calendar
        # invite on appointment emails — see
        # app/core/email/ics.py's appointment_calendar_context) sets
        # `_ics_attachment` in the context dict it already builds.
        # Scoped to this one adapter deliberately — SMS/WhatsApp have no
        # concept of an email attachment, so this never needs to be a
        # cross-channel OutboundMessage field.
        attachments = None
        ics_attachment = msg.context.get("_ics_attachment") if msg.context else None
        # GAP-01 (financial architecture program F5): same convention,
        # second named key — see payments.receipt.receipt_attachment.
        receipt_attachment = msg.context.get("_receipt_attachment") if msg.context else None
        if ics_attachment or receipt_attachment:
            attachments = [a for a in (ics_attachment, receipt_attachment) if a]
        result = await email_service.send_templated(
            to_email=msg.to_address,
            template_key=msg.template_key,
            context=msg.context,
            subject=msg.subject or f"Notificación: {msg.template_key}",
            locale=msg.locale,
            to_name=msg.to_name,
            template_html=msg.body_html,
            template_text=msg.body_text,
            attachments=attachments,
            db=db,
            clinic_id=msg.clinic_id,
            idempotency_key=idempotency_key,
            is_test_send=msg.is_test_send,
        )
        retry_after_seconds = None
        if result.provider_metadata:
            retry_after = result.provider_metadata.get("retry_after")
            if retry_after is not None:
                try:
                    retry_after_seconds = float(retry_after)
                except (TypeError, ValueError):
                    retry_after_seconds = None
        # GitHub #94 (DF-93): EmailStatus.SUCCESS always mapped to
        # SendStatus.SENT regardless of which provider produced it — the
        # console provider's "success" is only a local log render (dev
        # misconfiguration or deliberate dev-mode use), never a real
        # transmission, so it could look like a genuinely sent email in
        # the outbox/audit trail. Same distinction sms_gateway's adapter
        # already makes for its own simulated backend (SendStatus.
        # SIMULATED, bug A6) — console is unconditionally simulated
        # (ConsoleProvider never makes a real network call), so no
        # per-provider flag is needed, unlike sms_gateway's opt-in one.
        status = (
            SendStatus.SIMULATED
            if result.provider == "console" and result.status == EmailStatus.SUCCESS
            else _STATUS_MAP.get(result.status, SendStatus.FAILED)
        )
        return AdapterResult(
            status=status,
            provider=result.provider,
            provider_message_id=result.message_id,
            error_message=result.error_message,
            sent_at=result.sent_at,
            retry_after_seconds=retry_after_seconds,
            failure_classification=result.failure_classification,
        )
