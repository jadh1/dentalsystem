"""KapsoAdapter — delivers the WhatsApp channel via Kapso.

Implements the notifications ``ChannelAdapter`` contract (the only cross-module
import; legal because ``notifications`` is in this module's ``depends``). Pure
wire: load per-clinic creds, build the Kapso payload, map the response to an
``AdapterResult``. No business logic.
"""

from __future__ import annotations

import logging
from decimal import Decimal
from typing import TYPE_CHECKING
from uuid import UUID

from sqlalchemy import select

from app.core.auth.models import Clinic
from app.core.utils.currency import (
    effective_clinic_currency,
    format_currency,
    format_currency_amount,
)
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

#: CUR-07 (financial architecture program F4): WhatsApp HSM parameters are
#: plain text substitutions (``client.build_named_components``'s own bare
#: ``str(v)``) -- unlike email, there is no Jinja ``money`` filter chain to
#: catch an unformatted number before it reaches the patient. Two
#: conventions across the template registry:
#: - "merged" (symbol+amount in one placeholder, e.g. budget_sent's
#:   ``{{total}}`` rendering "$350.00") -- formatted via ``format_currency``.
#: - "bare" (a plain number alongside the template's own separate
#:   ``{{currency}}`` placeholder, e.g. payment_recorded's
#:   ``"{{amount}} {{currency}}"``) -- formatted via
#:   ``format_currency_amount`` (still currency-precision-correct, just no
#:   symbol/code, which the template already renders on its own).
_MERGED_MONEY_PARAMS = frozenset({"total"})
_BARE_MONEY_PARAMS = frozenset({"amount"})


async def _formatted_template_context(db: AsyncSession, msg: OutboundMessage) -> dict:
    raw = _template_context(msg)
    money_keys = [
        k for k in raw if k in (_MERGED_MONEY_PARAMS | _BARE_MONEY_PARAMS) and raw[k] is not None
    ]
    if not money_keys:
        return raw

    currency = raw.get("currency") or await effective_clinic_currency(db, msg.clinic_id)
    locale = msg.locale or "en"

    formatted = dict(raw)
    for key in money_keys:
        try:
            amount = Decimal(str(raw[key]))
        except Exception:  # noqa: BLE001 — never fail a send over formatting
            continue
        try:
            if key in _MERGED_MONEY_PARAMS:
                formatted[key] = format_currency(amount, currency, locale=locale)
            else:
                formatted[key] = format_currency_amount(amount, currency, locale=locale)
        except Exception:  # noqa: BLE001 — a bad/unknown currency code must not crash a send
            logger.warning(
                "whatsapp_kapso: failed to format money parameter %r (currency=%r) for "
                "template %r — sending the raw value instead",
                key,
                currency,
                msg.template_key,
            )
    return formatted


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
                components=client.build_named_components(
                    await _formatted_template_context(db, msg)
                ),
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
