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

from app.config import settings as app_settings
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
from app.modules.notifications.service import NotificationService

from . import client, shared_sender, template_registry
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


async def _shared_sender_context(db: AsyncSession, clinic_id: UUID):
    """GitHub #389: the shared-sender fallback, checked only when
    ``_active_settings`` found no dedicated row — a dedicated number
    always wins when one exists, exactly mirroring how ``credential_mode``
    already prefers self-managed over centrally-managed. Returns
    ``(platform_number, participation)`` only when every one of three
    independent gates agrees: the global ``WHATSAPP_KAPSO_SHARED_SENDER_
    ENABLED`` flag, the platform number's own ``is_enabled`` (the
    activation/kill-switch flag), and the clinic's own authorized+active
    participation row. Any one gate being closed returns ``None`` — never
    partially proceeds."""
    if not app_settings.WHATSAPP_KAPSO_SHARED_SENDER_ENABLED:
        return None
    participation = await shared_sender.SharedSenderParticipationAdmin.get_participation(
        db, clinic_id
    )
    if (
        participation is None
        or not participation.contractually_authorized
        or not participation.is_active
    ):
        return None
    platform_number = await db.get(
        shared_sender.WhatsappKapsoPlatformNumber, participation.platform_number_id
    )
    if platform_number is None or not platform_number.is_enabled:
        return None
    return platform_number, participation


class KapsoAdapter:
    """WhatsApp delivery via Kapso (Meta Cloud API)."""

    channel = Channel.WHATSAPP
    adapter_name = "whatsapp_kapso"

    async def supports(self, db: AsyncSession, clinic_id: UUID) -> bool:
        if await _active_settings(db, clinic_id) is not None:
            return True
        return await _shared_sender_context(db, clinic_id) is not None

    async def send(self, db: AsyncSession, msg: OutboundMessage) -> AdapterResult:
        settings = await _active_settings(db, msg.clinic_id)
        if settings is None:
            shared_ctx = await _shared_sender_context(db, msg.clinic_id)
            if shared_ctx is None:
                return AdapterResult(
                    status=SendStatus.FAILED,
                    provider=self.adapter_name,
                    error_message="whatsapp_kapso not configured for this clinic",
                )
            platform_number, participation = shared_ctx
            return await self._send_shared(db, msg, platform_number, participation)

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

    async def _send_shared(
        self,
        db: AsyncSession,
        msg: OutboundMessage,
        platform_number,
        participation,
    ) -> AdapterResult:
        """GitHub #389: send via the shared Dentisflow-owned number.

        Three hard gates already passed before this is even called (see
        ``_shared_sender_context``). This method enforces the two
        remaining, message-specific ones: patient opt-in (never implied
        by clinic-level authorization) and the mandatory Dentisflow+
        clinic disclosure.

        **Template (HSM) sends go through a real check, corrected
        2026-12-23 (GitHub #389 reconciliation) from an earlier, imprecise
        blanket refusal.** The registry's own templates already declare
        ``clinic_name`` as a NAMED parameter, and Meta never re-reviews a
        NAMED parameter's runtime VALUE — only the approved body text/
        placeholder structure (exactly how ``patient_name`` already works
        for every dedicated-number send today, unapproved per message, by
        design). Disclosure was never actually blocked by template
        content. The real, narrower prerequisite: a template must be
        approved against the SENDING number's own WABA, and the shared
        platform number's WABA is necessarily different from any
        clinic's — so none of the per-clinic approved templates exist on
        it regardless of parameter content.
        ``shared_sender.SharedSenderTemplateAdmin.get_active_template`` is
        the real gate (mirrors the dedicated path's own single gate,
        ``NotificationTemplate.provider_template_status == "approved"``);
        only once a template is actually approved on this platform
        number's own WABA does a template-kind send proceed.
        """
        if msg.patient_id is None:
            return AdapterResult(
                status=SendStatus.FAILED,
                provider=self.adapter_name,
                error_message="shared sender never applies to a non-patient recipient",
            )

        prefs = await NotificationService.get_patient_preferences(db, msg.clinic_id, msg.patient_id)
        if prefs is None or not prefs.whatsapp_shared_sender_opt_in:
            return AdapterResult(
                status=SendStatus.FAILED,
                provider=self.adapter_name,
                error_message="patient has not opted into the shared WhatsApp sender",
            )

        allowed = await shared_sender.SharedSenderLimitGuard.check_and_reserve(db, platform_number)
        if not allowed:
            return AdapterResult(
                status=SendStatus.FAILED,
                provider=self.adapter_name,
                error_message="shared sender daily message limit reached",
            )

        api_key = app_settings.KAPSO_API_KEY
        if not api_key:
            return AdapterResult(
                status=SendStatus.FAILED,
                provider=self.adapter_name,
                error_message="central KAPSO_API_KEY not configured",
            )

        clinic_name = (
            participation.disclosure_name
            or await db.scalar(select(Clinic.name).where(Clinic.id == msg.clinic_id))
            or "your clinic"
        )

        if msg.message_kind == "session":
            disclosed_body = shared_sender.DISCLOSURE_TEMPLATE.format(
                clinic=clinic_name, body=msg.body_text or ""
            )
            payload = client.text_payload(msg.to_address, disclosed_body)
        else:
            template_row = await shared_sender.SharedSenderTemplateAdmin.get_active_template(
                db, platform_number.id, msg.template_key, msg.locale
            )
            if template_row is None:
                return AdapterResult(
                    status=SendStatus.FAILED,
                    provider=self.adapter_name,
                    error_message=(
                        f"no approved shared-sender template for {msg.template_key!r}/"
                        f"{msg.locale!r} yet — provision and approve one against this "
                        "platform number's own WABA first (POST "
                        "/platform/shared-sender/numbers/{id}/templates/provision)"
                    ),
                )
            context = await _formatted_template_context(db, msg)
            if "clinic_name" in context:
                context = {**context, "clinic_name": f"Dentisflow, on behalf of {clinic_name}"}
            payload = client.template_payload(
                to=msg.to_address,
                name=msg.template_key,
                language=msg.locale,
                components=client.build_named_components(context),
            )

        try:
            data = await client.send_message(api_key, platform_number.phone_number_id, payload)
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
