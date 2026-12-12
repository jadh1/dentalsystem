"""KapsoAdapter — delivers the WhatsApp channel via Kapso.

Implements the notifications ``ChannelAdapter`` contract (the only cross-module
import; legal because ``notifications`` is in this module's ``depends``). Pure
wire: load per-clinic creds, build the Kapso payload, map the response to an
``AdapterResult``. No business logic.
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING
from uuid import UUID

from sqlalchemy import select

from app.core.auth.models import Clinic
from app.modules.notifications.channels import (
    AdapterResult,
    Channel,
    OutboundMessage,
    SendStatus,
)

from . import client, template_registry
from .models import WhatsappKapsoSettings
from .service import KapsoNotConfiguredError, KapsoService, OrganizationWhatsappQuotaGuard

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession

logger = logging.getLogger(__name__)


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

        # Organization-level WhatsApp quota (platform administration
        # foundation, Stage 3). organization_id is resolved server-side
        # from the clinic's own FK — never client-supplied — closing the
        # cross-tenant-attribution requirement by construction. Checked
        # BEFORE credential resolution: this is a data-integrity refusal,
        # not a credential problem, and must never surface as one (nor
        # depend on whether this deployment happens to have a central
        # KAPSO_API_KEY configured at all).
        organization_id = await db.scalar(
            select(Clinic.organization_id).where(Clinic.id == msg.clinic_id)
        )
        if organization_id is None:
            # clinics.organization_id is NOT NULL in the real production
            # schema (migration 0011) — nullable only in the ORM/test-
            # fixture surface for minimal test doubles. Reaching this
            # branch for a real clinic is a genuine data-integrity
            # violation, not a normal "no quota row yet" case: refuse the
            # send outright rather than silently bypass quota enforcement.
            logger.error(
                "whatsapp_kapso: clinic %s has no organization_id — refusing to send "
                "(data integrity violation)",
                msg.clinic_id,
            )
            return AdapterResult(
                status=SendStatus.FAILED,
                provider=self.adapter_name,
                error_message="clinic has no organization_id — refusing to send "
                "(data integrity violation)",
            )

        try:
            api_key, _ = KapsoService.resolve_credentials(settings)
        except KapsoNotConfiguredError as exc:
            return AdapterResult(
                status=SendStatus.FAILED,
                provider=self.adapter_name,
                error_message=str(exc),
            )

        credential_mode = settings.credential_mode
        reserved = await OrganizationWhatsappQuotaGuard.check_and_reserve(
            db, organization_id, credential_mode
        )
        if not reserved:
            return AdapterResult(
                status=SendStatus.FAILED,
                provider=self.adapter_name,
                error_message="organization WhatsApp quota exhausted",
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
            # Kapso never billed this attempt — reconcile the quota
            # reservation `check_and_reserve` already made, under the
            # same lock, so a failed send never permanently consumes
            # quota it didn't actually use.
            await OrganizationWhatsappQuotaGuard.record_failure(
                db, organization_id, credential_mode
            )
            return AdapterResult(
                status=SendStatus.FAILED,
                provider=self.adapter_name,
                error_message=str(exc)[:500],
                retry_after_seconds=exc.retry_after_seconds,
            )
        except client.KapsoError as exc:
            await OrganizationWhatsappQuotaGuard.record_failure(
                db, organization_id, credential_mode
            )
            return AdapterResult(
                status=SendStatus.FAILED, provider=self.adapter_name, error_message=str(exc)[:500]
            )

        wamid = ((data.get("messages") or [{}])[0] or {}).get("id")
        return AdapterResult(
            status=SendStatus.SENT, provider=self.adapter_name, provider_message_id=wamid
        )
