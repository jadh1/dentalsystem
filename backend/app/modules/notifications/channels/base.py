"""Channel adapter contract — the public surface vendor modules import.

A *channel* is a way of reaching a patient (email, WhatsApp, …). The
``notifications`` gateway owns the routing, consent and outbox logic; an
*adapter* only knows how to put one rendered message on the wire for one
channel. Vendor modules (e.g. ``whatsapp_kapso``) depend on
``notifications`` and register their adapter into :mod:`.registry`.

This module is the stable contract: vendors import ``Channel``,
``OutboundMessage``, ``AdapterResult`` and ``ChannelAdapter`` from here and
nothing else from the notifications internals.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum
from typing import TYPE_CHECKING, Literal, Protocol, runtime_checkable
from uuid import UUID

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession


class Channel(StrEnum):
    """Delivery channels the gateway can route to."""

    EMAIL = "email"
    WHATSAPP = "whatsapp"
    SMS = "sms"
    PUSH = "push"


class SendStatus(StrEnum):
    """Terminal-ish outcome of a single adapter ``send`` attempt.

    Mirrors ``app.core.email.providers.base.EmailStatus`` so the email
    path maps 1:1, but uses ``sent`` (the value persisted on
    ``communication_messages``) rather than ``success``.
    """

    SENT = "sent"
    FAILED = "failed"
    SKIPPED = "skipped"
    SIMULATED = "simulated"
    """Bug A6: a dev/test placeholder provider (``sms_gateway``'s ``log``
    backend) accepted the message locally but never transmitted it to a
    real carrier. Distinct from SENT so this can never be represented, in
    the UI, the API, or the audit trail, as a message that was genuinely
    delivered — the placeholder's legitimate dev/test purpose stays
    intact (it still lets the outbox pipeline be exercised end to end),
    but its outcome can no longer be mistaken for a real one."""


@dataclass
class OutboundMessage:
    """A rendered message handed to an adapter for delivery.

    Superset of ``app.core.email.providers.base.EmailMessage``: it carries
    both the email-shaped fields (``subject``/``body_html``/``body_text``)
    and the WhatsApp-shaped fields (``provider_template_name`` + ordered
    ``context``). An adapter uses whichever its channel needs.
    """

    channel: Channel
    to_address: str  # email address or E.164 phone number
    clinic_id: UUID
    template_key: str
    # SUB-A task 7: the outbox row's own id (CommunicationMessage.id),
    # stable across every retry of the same row — an adapter that wants
    # provider-side idempotent retries derives its idempotency key from
    # this. None only for a call site that never had a persisted outbox
    # row to begin with (none exist in this codebase today; kept
    # optional rather than required so adding this field is additive).
    id: UUID | None = None
    locale: str = "es"
    context: dict = field(default_factory=dict)
    to_name: str | None = None
    patient_id: UUID | None = None
    # B35a-dep.multichannel: the staff recipient, when this send targets
    # one (always None for a patient send). Push needs this to resolve
    # which subscriptions to fan out to — WhatsApp/SMS/email can do it
    # from `to_address` alone (see `PushAdapter.send`).
    user_id: UUID | None = None
    # "template" = pre-approved template (the only kind allowed for proactive
    # WhatsApp, outside the 24h session window); "session" = free-form.
    message_kind: str = "template"
    provider_template_name: str | None = None
    subject: str | None = None
    body_html: str | None = None
    body_text: str | None = None
    metadata: dict = field(default_factory=dict)
    # Communications Repair Program Stage 2: set from
    # ``CommunicationMessage.is_test_send`` by ``_dispatch_one`` — lets
    # ``EmailChannelAdapter`` skip organization quota reservation for a
    # template test-send while still going through the real send path.
    is_test_send: bool = False


@dataclass
class AdapterResult:
    """Outcome of an adapter ``send``. Mirrors ``EmailResult``."""

    status: SendStatus
    provider: str
    provider_message_id: str | None = None
    error_message: str | None = None
    sent_at: datetime | None = None
    # A provider-suggested delay before retrying (e.g. a 429's `Retry-After`
    # header), in seconds. Any adapter may set this on a FAILED result;
    # the gateway's backoff uses it verbatim instead of its own schedule
    # when present, and falls through to the usual exponential backoff
    # otherwise — no adapter is required to know or care about that detail.
    retry_after_seconds: float | None = None
    # SUB-A task 7: precise failure classification (mirrors
    # EmailResult.failure_classification) — read by the gateway's retry
    # loop to decide HOW to retry, not just whether to. Any adapter may
    # set this on a FAILED result; one that doesn't (WhatsApp, SMS, Push
    # today) leaves it None and gets the existing generic backoff
    # unchanged.
    failure_classification: (
        Literal["permanent", "transient", "rate_limited", "ambiguous"] | None
    ) = None

    @property
    def is_sent(self) -> bool:
        return self.status == SendStatus.SENT


@runtime_checkable
class ChannelAdapter(Protocol):
    """What a module must implement to deliver one channel.

    Adapters are stateless and registered process-wide; per-clinic
    activation is decided by :meth:`supports` (reads the clinic's config),
    never by the adapter's mere presence.
    """

    channel: Channel
    adapter_name: str  # unique, e.g. "email", "whatsapp_kapso"

    async def supports(self, db: AsyncSession, clinic_id: UUID) -> bool:
        """Is this channel configured and active for the clinic?"""
        ...

    async def send(self, db: AsyncSession, msg: OutboundMessage) -> AdapterResult:
        """Deliver one message. Must not raise for delivery failures —
        return ``AdapterResult(status=FAILED, ...)`` instead."""
        ...
