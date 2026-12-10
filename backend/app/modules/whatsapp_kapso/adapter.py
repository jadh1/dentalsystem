"""KapsoAdapter — delivers the WhatsApp channel via Kapso.

Implements the notifications ``ChannelAdapter`` contract (the only cross-module
import; legal because ``notifications`` is in this module's ``depends``). Pure
wire: load per-clinic creds, build the Kapso payload, map the response to an
``AdapterResult``. No business logic.
"""

from __future__ import annotations

from typing import TYPE_CHECKING
from uuid import UUID

from sqlalchemy import select

from app.modules.notifications.channels import (
    AdapterResult,
    Channel,
    OutboundMessage,
    SendStatus,
)

from . import client, template_registry
from .models import WhatsappKapsoSettings
from .service import KapsoNotConfiguredError, KapsoService

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession


def _template_context(msg: OutboundMessage) -> dict:
    """PII minimization + a real correctness fix (Phase 4 — "fully
    managed WhatsApp" mandate): ``build_named_components`` turns EVERY
    key in whatever dict it's given into a named WhatsApp parameter, with
    no awareness of what the approved template on the other end actually
    declares. Before this, a template-kind send forwarded every context
    key a handler happened to build — for several notification types
    that is strictly more than the registry's own templates reference
    (free-text staff notes, full clinic address, etc.), which both over-
    exposes patient-adjacent data and risks Meta's own NAMED-parameter
    validation rejecting a send that supplies a parameter with no
    matching placeholder in the template.

    Only filters when the registry has an entry for this exact
    ``template_key`` — an admin-mapped custom template outside the
    registry (today's only mode before this phase) keeps today's
    unfiltered behavior unchanged, never silently broken by a registry
    that was never told about it.
    """
    declared = template_registry.parameters_for(msg.template_key)
    if declared is None:
        return msg.context
    return {key: value for key, value in msg.context.items() if key in declared}


async def _active_settings(db: AsyncSession, clinic_id: UUID) -> WhatsappKapsoSettings | None:
    # phone_number_id required: a centrally-managed clinic defaults
    # is_active=True immediately at customer-creation, before a number
    # exists — without this, "supports" (and therefore channel resolution)
    # would wrongly claim this clinic can send during that pending window.
    return (
        await db.execute(
            select(WhatsappKapsoSettings).where(
                WhatsappKapsoSettings.clinic_id == clinic_id,
                WhatsappKapsoSettings.is_active.is_(True),
                WhatsappKapsoSettings.phone_number_id.is_not(None),
            )
        )
    ).scalar_one_or_none()


class KapsoAdapter:
    """WhatsApp delivery via Kapso (Meta Cloud API)."""

    channel = Channel.WHATSAPP
    adapter_name = "whatsapp_kapso"

    async def supports(self, db: AsyncSession, clinic_id: UUID) -> bool:
        return await _active_settings(db, clinic_id) is not None

    async def send(self, db: AsyncSession, msg: OutboundMessage) -> AdapterResult:
        settings = await _active_settings(db, msg.clinic_id)
        if settings is None:
            return AdapterResult(
                status=SendStatus.FAILED,
                provider=self.adapter_name,
                error_message="whatsapp_kapso not configured for this clinic",
            )

        try:
            api_key, _ = KapsoService.resolve_credentials(settings)
        except KapsoNotConfiguredError as exc:
            return AdapterResult(
                status=SendStatus.FAILED,
                provider=self.adapter_name,
                error_message=str(exc),
            )

        if msg.message_kind == "session":
            payload = client.text_payload(msg.to_address, msg.body_text or "")
        else:
            payload = client.template_payload(
                to=msg.to_address,
                name=msg.provider_template_name or msg.template_key,
                language=msg.locale,
                components=client.build_named_components(_template_context(msg)),
            )

        try:
            data = await client.send_message(api_key, settings.phone_number_id, payload)
        except client.KapsoRateLimitedError as exc:
            return AdapterResult(
                status=SendStatus.FAILED,
                provider=self.adapter_name,
                error_message=str(exc)[:500],
                retry_after_seconds=exc.retry_after_seconds,
            )
        except client.KapsoError as exc:
            return AdapterResult(
                status=SendStatus.FAILED, provider=self.adapter_name, error_message=str(exc)[:500]
            )

        wamid = ((data.get("messages") or [{}])[0] or {}).get("id")
        return AdapterResult(
            status=SendStatus.SENT, provider=self.adapter_name, provider_message_id=wamid
        )
