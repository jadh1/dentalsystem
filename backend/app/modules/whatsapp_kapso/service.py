"""whatsapp_kapso business logic: credentials, template sync, webhook verify."""

from __future__ import annotations

import hashlib
import hmac
import json
import logging
import secrets
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, ClassVar
from uuid import UUID, uuid4

from sqlalchemy import func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.core.auth.models import Organization, PlatformAuditLog, PlatformSetting
from app.core.email.encryption import decrypt_password, encrypt_password
from app.core.utils.dates import usage_period_start_utc
from app.modules.notifications.gateway import NotificationGateway
from app.modules.notifications.service import NotificationService

from . import client
from .models import (
    WhatsappContactIdentity,
    WhatsappKapsoInboundEvent,
    WhatsappKapsoPlatformEvent,
    WhatsappKapsoSettings,
    WhatsappKapsoTemplate,
    WhatsappOrganizationQuota,
)

if TYPE_CHECKING:
    from app.modules.notifications.models import CommunicationMessage

    # Deferred at runtime (imported inside RealOrganizationQuotaProvider
    # .check) to avoid a readiness<->service import cycle — readiness.py
    # already imports KapsoService from this module.
    from .readiness import DimensionStatus

logger = logging.getLogger(__name__)

_PROCESS_BATCH = 20
# Per-clinic fairness: no single clinic's backlog can claim more than this
# many slots in one tick, however large it is — the remaining slots in
# _PROCESS_BATCH stay available to every other clinic with due events.
_PER_CLINIC_BATCH = 5


def _parse_ts(value) -> datetime | None:
    try:
        return datetime.fromtimestamp(int(value), tz=UTC)
    except (TypeError, ValueError):
        return None


def _parse_iso(value: str | None) -> datetime | None:
    """Kapso's platform API (setup links) returns ISO-8601 timestamps —
    a different wire shape than the webhook payloads' Unix timestamps
    ``_parse_ts`` above handles. ``None`` for anything unparseable rather
    than raising: a setup link's expiry tracking is a reconciliation
    convenience, not load-bearing for onboarding to succeed."""
    if not value:
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None


class KapsoNotConfiguredError(Exception):
    """Neither self-managed nor centrally-managed credentials are usable."""


class KapsoService:
    """All clinic-scoped. Secrets encrypted at rest (Fernet)."""

    @staticmethod
    def resolve_credentials(kapso_settings: WhatsappKapsoSettings) -> tuple[str, str | None]:
        """The single authoritative (api_key, webhook_secret) resolution.

        Precedence, atomic per clinic (never a partial mix across modes):
        the clinic's own encrypted credentials win when present
        (``self_managed`` — today's only mode, zero behavior change for
        every pre-2026-12-07 row); otherwise the platform's central
        ``KAPSO_API_KEY``/``KAPSO_WEBHOOK_SECRET``, only when this row also
        carries a ``kapso_customer_id`` (``centrally_managed`` — proves this
        clinic was actually onboarded through the central flow, not an
        accident of a blank row). Every caller that today decrypts
        ``api_key_encrypted`` directly must go through this instead.

        Only ``api_key`` is guaranteed non-empty on success — a missing
        webhook secret never raises here. 4 of this function's 5 call
        sites (sending, template sync/provisioning, connection testing)
        discard the secret entirely; only ``verify_signature`` needs it,
        and it already treats a falsy secret as "cannot verify" on its
        own. Found during the comprehensive system-wide audit, 2026-12-11:
        requiring both together meant a centrally-managed clinic with a
        real ``KAPSO_API_KEY`` but no webhook secret configured anywhere
        could not even send a message, though sending has nothing to do
        with webhook-signature verification.
        """
        mode = kapso_settings.credential_mode
        if mode == "self_managed":
            api_key = decrypt_password(kapso_settings.api_key_encrypted)
            webhook_secret = decrypt_password(kapso_settings.webhook_secret_encrypted)
            if not api_key:
                raise KapsoNotConfiguredError(
                    "self-managed credentials present but failed to decrypt"
                )
            return api_key, webhook_secret
        if mode == "centrally_managed":
            if not settings.KAPSO_API_KEY:
                raise KapsoNotConfiguredError(
                    "clinic is centrally managed but KAPSO_API_KEY is not configured "
                    "on this deployment"
                )
            # Platform administration foundation, Stage 1 (per-clinic
            # webhook secret isolation, 2026-12-10): a row onboarded after
            # this fix carries its own generated secret in the same
            # webhook_secret_encrypted column a self-managed row already
            # uses for its own — prefer it. A row connected before this
            # fix (webhook_secret_encrypted still NULL) falls back to the
            # shared KAPSO_WEBHOOK_SECRET exactly as before: this keeps
            # every already-working production registration verifying
            # correctly without a forced, live re-registration — closing
            # that gap for an already-connected clinic is a deliberate,
            # separate, explicitly-authorized action
            # (rotate_centrally_managed_webhook_secret), never automatic.
            if kapso_settings.webhook_secret_encrypted:
                webhook_secret = decrypt_password(kapso_settings.webhook_secret_encrypted)
            else:
                webhook_secret = settings.KAPSO_WEBHOOK_SECRET
            return settings.KAPSO_API_KEY, webhook_secret
        raise KapsoNotConfiguredError("whatsapp_kapso not configured for this clinic")

    @staticmethod
    async def get_settings(db: AsyncSession, clinic_id: UUID) -> WhatsappKapsoSettings | None:
        return (
            await db.execute(
                select(WhatsappKapsoSettings).where(WhatsappKapsoSettings.clinic_id == clinic_id)
            )
        ).scalar_one_or_none()

    @staticmethod
    async def resolve_by_phone_number_id(
        db: AsyncSession, phone_number_id: str
    ) -> WhatsappKapsoSettings | None:
        """Webhook tenant resolution — NEVER trust a clinic_id in the payload."""
        return (
            await db.execute(
                select(WhatsappKapsoSettings).where(
                    WhatsappKapsoSettings.phone_number_id == phone_number_id
                )
            )
        ).scalar_one_or_none()

    @staticmethod
    async def upsert_settings(
        db: AsyncSession, clinic_id: UUID, data: dict
    ) -> WhatsappKapsoSettings:
        settings = await KapsoService.get_settings(db, clinic_id)
        if settings is None:
            settings = WhatsappKapsoSettings(
                clinic_id=clinic_id, api_key_encrypted="", webhook_secret_encrypted=""
            )
            db.add(settings)

        if data.get("api_key"):
            settings.api_key_encrypted = encrypt_password(data["api_key"])
        if data.get("webhook_secret"):
            settings.webhook_secret_encrypted = encrypt_password(data["webhook_secret"])
        for field in ("phone_number_id", "business_account_id", "display_phone_number"):
            if data.get(field) is not None:
                setattr(settings, field, data[field])
        if "is_active" in data and data["is_active"] is not None:
            settings.is_active = data["is_active"]
        # Credential change resets verification.
        if data.get("api_key") or data.get("phone_number_id"):
            settings.is_verified = False
        # The model's own docstring documents this: "a self-managed clinic
        # goes straight from unconfigured to connected once PUT /settings
        # is called with valid values" — but this method never actually
        # did it, so every self-managed row's connection_status sat at its
        # 'unconfigured' default forever, even while actively sending.
        # Only touched for self_managed rows: a centrally-managed row's
        # connection_status is exclusively driven by the platform webhook
        # (_on_phone_number_created et al.) and must never be overwritten
        # here, including mid-onboarding before credentials are even set.
        if settings.credential_mode == "self_managed":
            settings.connection_status = "connected" if settings.phone_number_id else "unconfigured"
        await db.commit()
        await db.refresh(settings)
        return settings

    @staticmethod
    def verify_signature(settings: WhatsappKapsoSettings, raw_body: bytes, signature: str) -> bool:
        """HMAC-SHA256(raw_body, webhook_secret), constant-time compare.

        Resolves the secret the same way outbound credentials resolve —
        the clinic's own secret for self-managed, else the central
        ``KAPSO_WEBHOOK_SECRET`` for a centrally-managed clinic.
        """
        try:
            _, secret = KapsoService.resolve_credentials(settings)
        except KapsoNotConfiguredError:
            return False
        if not secret or not signature:
            return False
        expected = hmac.new(secret.encode(), raw_body, hashlib.sha256).hexdigest()
        return hmac.compare_digest(signature, expected)

    @staticmethod
    async def sync_templates(db: AsyncSession, clinic_id: UUID) -> list[WhatsappKapsoTemplate]:
        settings = await KapsoService.get_settings(db, clinic_id)
        if settings is None or not settings.business_account_id:
            raise ValueError("Kapso no configurado (falta business_account_id).")
        api_key, _ = KapsoService.resolve_credentials(settings)
        raw = await client.list_templates(api_key, settings.business_account_id)

        now = datetime.now(UTC)
        out: list[WhatsappKapsoTemplate] = []
        for t in raw:
            name, lang = t.get("name"), t.get("language")
            if not name or not lang:
                continue
            existing = (
                await db.execute(
                    select(WhatsappKapsoTemplate).where(
                        WhatsappKapsoTemplate.clinic_id == clinic_id,
                        WhatsappKapsoTemplate.name == name,
                        WhatsappKapsoTemplate.language == lang,
                    )
                )
            ).scalar_one_or_none()
            if existing is None:
                existing = WhatsappKapsoTemplate(clinic_id=clinic_id, name=name, language=lang)
                db.add(existing)
            existing.status = (t.get("status") or "").lower()
            existing.category = t.get("category")
            existing.synced_at = now
            out.append(existing)
        settings.last_template_sync_at = now
        await db.commit()
        return out

    @staticmethod
    async def map_template(
        db: AsyncSession,
        clinic_id: UUID,
        *,
        notification_type: str,
        locale: str,
        template_name: str,
    ) -> None:
        """Bind a notification type to a synced template, writing the mapping
        into notifications via its public seam (the gateway resolves it).

        ``locale`` here is ALWAYS our internal 2-letter code (what the
        gateway's own channel-resolution actually looks `NotificationTemplate`
        up by — ``prefs.preferred_locale``/``resolve_clinic_communication_
        locale``, confirmed directly in gateway.py) — not necessarily the
        same string Meta's own API uses for ``WhatsappKapsoTemplate
        .language`` (confirmed English specifically differs: "en" vs
        "en_US"; French/Arabic/Spanish happen to coincide, which is
        exactly why this went unnoticed and untested until Phase 5's
        activation work exercised English directly).

        Real pre-existing defect fixed here, found as a direct byproduct
        of building Phase 5: this lookup used to compare
        ``WhatsappKapsoTemplate.language == locale`` with the two values
        drawn from different code systems — for English specifically it
        could never match, so mapping an English template always wrote
        ``status='pending'`` into ``NotificationTemplate`` regardless of
        the template's real, possibly-approved status, silently keeping
        WhatsApp unavailable for English notifications no matter what.
        Translated via the same ``LOCALE_TO_META_LANGUAGE`` table Phase 4
        already defined — falling back to the locale unchanged for
        anything outside the three Meta languages this investigation
        confirmed, so an already-coincidentally-working locale (Spanish,
        or any other an admin manually mapped) is never affected.
        """
        from . import template_registry

        meta_language = template_registry.LOCALE_TO_META_LANGUAGE.get(locale, locale)
        tmpl = (
            await db.execute(
                select(WhatsappKapsoTemplate).where(
                    WhatsappKapsoTemplate.clinic_id == clinic_id,
                    WhatsappKapsoTemplate.name == template_name,
                    WhatsappKapsoTemplate.language == meta_language,
                )
            )
        ).scalar_one_or_none()
        status = tmpl.status if tmpl else "pending"
        await NotificationService.upsert_provider_template(
            db,
            clinic_id,
            template_key=notification_type,
            locale=locale,
            provider_template_name=template_name,
            provider_template_status=status,
            channel="whatsapp",
        )

    # ------------------------------------------------------------------ #
    # Template provisioning (Phase 4 — "fully managed WhatsApp" mandate).
    # Turns template_registry.TEMPLATE_REGISTRY into real submissions
    # against one clinic's own WABA, discovering and reusing an already-
    # matching approved/pending template before ever creating a new one.
    # Deliberately does NOT activate anything (map a notification type to
    # a template for live sending) — that is explicitly Phase 5's
    # "automatic approval-driven activation" responsibility; this only
    # tracks provisioning state in the existing WhatsappKapsoTemplate
    # cache, the same table sync_templates/readiness.py already read.
    # ------------------------------------------------------------------ #

    @staticmethod
    def _body_matches(raw_components: list[dict] | None, expected_body: str) -> bool:
        """Normalized comparison (collapsed whitespace) — Meta/Kapso may
        reformat incidental whitespace without changing meaning, and this
        must not misreport a genuine content match as a conflict."""
        if not raw_components:
            return False
        body_component = next(
            (c for c in raw_components if c.get("type", "").upper() == "BODY"), None
        )
        if body_component is None:
            return False
        actual = " ".join((body_component.get("text") or "").split())
        expected = " ".join(expected_body.split())
        return actual == expected

    @staticmethod
    async def _upsert_template_cache(
        db: AsyncSession,
        clinic_id: UUID,
        *,
        name: str,
        language: str,
        status: str,
        category: str | None,
        provider_template_id: str | None,
        rejection_reason: str | None,
        registry_notification_type: str | None,
        registry_version: int | None,
    ) -> WhatsappKapsoTemplate:
        row = (
            await db.execute(
                select(WhatsappKapsoTemplate).where(
                    WhatsappKapsoTemplate.clinic_id == clinic_id,
                    WhatsappKapsoTemplate.name == name,
                    WhatsappKapsoTemplate.language == language,
                )
            )
        ).scalar_one_or_none()
        if row is None:
            row = WhatsappKapsoTemplate(clinic_id=clinic_id, name=name, language=language)
            db.add(row)
        row.status = status
        row.category = category
        row.synced_at = datetime.now(UTC)
        row.provider_template_id = provider_template_id
        row.rejection_reason = rejection_reason
        row.registry_notification_type = registry_notification_type
        row.registry_version = registry_version
        try:
            await db.flush()
        except IntegrityError:
            # Concurrent provisioning run (another request/tick) created
            # the exact same (clinic_id, name, language) row first — this
            # is the "prevent duplicate submissions under concurrency"
            # guarantee's backstop, same idiom as
            # NotificationGateway.record_inbound_reply's dedup_key race.
            await db.rollback()
            existing = (
                await db.execute(
                    select(WhatsappKapsoTemplate).where(
                        WhatsappKapsoTemplate.clinic_id == clinic_id,
                        WhatsappKapsoTemplate.name == name,
                        WhatsappKapsoTemplate.language == language,
                    )
                )
            ).scalar_one()
            return existing
        return row

    @staticmethod
    async def _resolve_or_create_on_waba(
        api_key: str,
        business_account_id: str,
        spec,
        locale: str,
        meta_language: str,
        body: str,
    ) -> tuple[str, dict | None]:
        """Pure Meta/Kapso interaction for one (spec, locale) pair against
        a given WABA — no DB cache reads or writes. Extracted (GitHub
        #389) so the identical adopt-or-conflict-or-create decision isn't
        duplicated between the clinic-scoped cache (``WhatsappKapsoTemplate
        .clinic_id``) and the platform-number-scoped one
        (``WhatsappSharedSenderTemplate.platform_number_id``) —
        ``business_account_id`` is the only thing that actually
        distinguishes "whose WABA," and this function already took it as a
        plain parameter even before the extraction.

        Returns ``(outcome, raw)``: outcome is ``'adopted'`` (an existing
        template's content already matches), ``'conflict'`` (same name+
        language, different content — never overwritten/duplicated),
        ``'created'`` (a genuine new submission), or ``'failed'`` (the
        create call itself failed). ``raw`` is Meta's own template dict for
        ``'adopted'``/``'created'``, ``None`` otherwise — the caller decides
        how to shape its own cache row from it.
        """
        raw_templates = await client.list_templates(api_key, business_account_id)
        raw_match = next(
            (
                t
                for t in raw_templates
                if t.get("name") == spec.notification_type and t.get("language") == meta_language
            ),
            None,
        )

        if raw_match is not None:
            content_matches = raw_match.get(
                "category"
            ) == spec.category and KapsoService._body_matches(raw_match.get("components"), body)
            if content_matches:
                return "adopted", raw_match
            # Same (name, language) but different content/category — a
            # real conflict (e.g. an operator's own hand-edited template
            # occupying this slot). Never overwritten, never duplicated.
            logger.error(
                "whatsapp_kapso template provisioning: WABA %s already has a "
                "'%s'/%s template that does not match the registry definition "
                "(category=%s) - not touching it",
                business_account_id,
                spec.notification_type,
                meta_language,
                raw_match.get("category"),
            )
            return "conflict", None

        # Genuinely new - create it.
        try:
            created = await client.create_message_template(
                api_key,
                business_account_id,
                name=spec.notification_type,
                language=meta_language,
                category=spec.category,
                body_text=body,
                parameter_names=list(spec.parameters),
                examples=spec.examples(locale),
            )
        except client.KapsoError as exc:
            logger.error(
                "whatsapp_kapso template provisioning failed for WABA %s (%s/%s): %s",
                business_account_id,
                spec.notification_type,
                meta_language,
                exc,
            )
            return "failed", None
        return "created", created

    @staticmethod
    async def _provision_one(
        db: AsyncSession,
        clinic_id: UUID,
        business_account_id: str,
        api_key: str,
        spec,
        locale: str,
    ) -> tuple[str, WhatsappKapsoTemplate | None]:
        """Returns ``(outcome, row)``. ``outcome`` is one of: ``'adopted'``
        (an already-matching template exists, reused — nothing submitted),
        ``'created'`` (a genuinely new submission), ``'conflict'`` (a
        template with this name+language exists but its content doesn't
        match the registry — never overwritten, never duplicated),
        ``'failed'`` (the create call itself failed)."""
        from . import template_registry

        meta_language = template_registry.LOCALE_TO_META_LANGUAGE[locale]
        body = spec.bodies[locale]

        # Fast path: our own cache already has this exact registry
        # version provisioned - nothing to do, no API call at all.
        cached = (
            await db.execute(
                select(WhatsappKapsoTemplate).where(
                    WhatsappKapsoTemplate.clinic_id == clinic_id,
                    WhatsappKapsoTemplate.name == spec.notification_type,
                    WhatsappKapsoTemplate.language == meta_language,
                )
            )
        ).scalar_one_or_none()
        if (
            cached is not None
            and cached.registry_notification_type == spec.notification_type
            and cached.registry_version == spec.version
        ):
            return "adopted", cached

        outcome, raw = await KapsoService._resolve_or_create_on_waba(
            api_key, business_account_id, spec, locale, meta_language, body
        )
        if outcome in ("conflict", "failed"):
            return outcome, None

        row = await KapsoService._upsert_template_cache(
            db,
            clinic_id,
            name=spec.notification_type,
            language=meta_language,
            status=(raw.get("status") or ("pending" if outcome == "created" else "")).lower(),
            category=raw.get("category") or spec.category,
            provider_template_id=raw.get("id"),
            rejection_reason=raw.get("rejected_reason"),
            registry_notification_type=spec.notification_type,
            registry_version=spec.version,
        )
        return outcome, row

    @staticmethod
    async def provision_templates_for_clinic(db: AsyncSession, clinic_id: UUID) -> dict[str, str]:
        """Provision every applicable registry template, every supported
        language, for one clinic's own WABA. Returns ``{"notification_
        type:locale": outcome}`` (see ``_provision_one``'s docstring for
        the outcome vocabulary) — resumable by construction: each
        (type, locale) pair is independently discovered-or-created, so a
        prior partial run (crash, timeout) is picked up exactly where it
        left off on the next call, never re-submitting what already
        succeeded.
        """
        from . import template_registry

        settings_row = await KapsoService.get_settings(db, clinic_id)
        if settings_row is None or not settings_row.business_account_id:
            raise KapsoNotConfiguredError(
                "cannot provision templates: no business_account_id configured for this clinic"
            )
        api_key, _ = KapsoService.resolve_credentials(settings_row)

        results: dict[str, str] = {}
        for spec in template_registry.TEMPLATE_REGISTRY:
            for locale in template_registry.SUPPORTED_LOCALES:
                outcome, _ = await KapsoService._provision_one(
                    db, clinic_id, settings_row.business_account_id, api_key, spec, locale
                )
                results[f"{spec.notification_type}:{locale}"] = outcome
        await db.commit()
        return results

    # ------------------------------------------------------------------ #
    # Approval-driven activation + scheduled approval reconciliation
    # (Phase 5 — "fully managed WhatsApp" mandate). The ONLY real gate
    # that decides whether a WhatsApp send is actually attempted for a
    # notification type is ``NotificationTemplate.provider_template_
    # status == 'approved'`` (notifications/gateway.py's own channel-
    # resolution check) — this reuses that exact existing gate rather
    # than inventing a second "is this active" concept. "Activation" is
    # therefore just: keep that field mirrored to Meta's real, current
    # status for every registry-managed template, automatically, on a
    # schedule — through map_template, the same write path POST
    # /templates/map already uses, so there is no second mapping
    # mechanism either.
    # ------------------------------------------------------------------ #

    @staticmethod
    async def sync_and_activate_registry_templates(db: AsyncSession, limit: int = 20) -> int:
        """For every clinic with at least one registry-managed template:
        re-sync from Meta (``sync_templates`` — unchanged, reused as-is),
        then mirror each registry-managed row's current status into
        ``NotificationTemplate`` via ``map_template``. Works in both
        directions by construction, with no extra branching needed: a
        template that just became ``approved`` makes WhatsApp viable for
        that notification type + locale on the very next send attempt
        (the gateway re-reads the row fresh every time — no caching to
        invalidate); a previously-approved template Meta later revokes
        (status reverts to ``pending``/``rejected``) stops WhatsApp being
        offered the same way, automatically, without new gateway code.

        Returns the number of clinics processed (not the number of
        templates activated — a clinic with zero status changes this
        tick still counts, since it was still correctly reconciled).
        """
        from . import template_registry

        clinic_ids = (
            (
                await db.execute(
                    select(WhatsappKapsoTemplate.clinic_id)
                    .where(WhatsappKapsoTemplate.registry_notification_type.is_not(None))
                    .distinct()
                    .limit(limit)
                )
            )
            .scalars()
            .all()
        )
        if not clinic_ids:
            return 0

        processed = 0
        for clinic_id in clinic_ids:
            try:
                await KapsoService.sync_templates(db, clinic_id)
            except (KapsoNotConfiguredError, ValueError, client.KapsoError) as exc:
                logger.error(
                    "whatsapp_kapso approval-reconciliation: sync failed for clinic %s: %s",
                    clinic_id,
                    exc,
                )
                continue

            # Read every needed scalar up front, into plain Python values —
            # map_template -> upsert_provider_template commits internally
            # per call, which expires every ORM instance still held in
            # this session (SQLAlchemy's default expire_on_commit), not
            # just the one being written. Re-touching an expired
            # attribute on a LATER loop iteration's row would trigger a
            # lazy reload mid-async-session — the exact MissingGreenlet
            # footgun this module has hit before (see
            # _dispatch_platform_event's own docstring).
            registry_rows = (
                await db.execute(
                    select(
                        WhatsappKapsoTemplate.registry_notification_type,
                        WhatsappKapsoTemplate.language,
                        WhatsappKapsoTemplate.name,
                    ).where(
                        WhatsappKapsoTemplate.clinic_id == clinic_id,
                        WhatsappKapsoTemplate.registry_notification_type.is_not(None),
                    )
                )
            ).all()
            for notification_type, meta_language, name in registry_rows:
                locale = template_registry.META_LANGUAGE_TO_LOCALE.get(meta_language)
                if locale is None:
                    continue  # a language outside this phase's 3 — nothing to activate
                await KapsoService.map_template(
                    db,
                    clinic_id,
                    notification_type=notification_type,
                    locale=locale,
                    template_name=name,
                )
            processed += 1
        return processed

    @staticmethod
    async def auto_provision_newly_connected(db: AsyncSession, limit: int = 20) -> int:
        """ "Design provisioning to run automatically following successful
        customer onboarding" — a scheduled sweep, not a hook wired
        directly into ``_on_phone_number_created``: that function always
        runs inside a caller-owned nested transaction (a staged-event
        ``SAVEPOINT``), and ``provision_templates_for_clinic`` commits on
        its own, which would improperly end that outer transaction scope
        early. A sweep sidesteps this cleanly and is itself the standard,
        already-used shape in this module for "react to a state
        transition eventually, safely" (mirrors
        ``reconcile_pending_onboarding``).

        Gated by ``settings.WHATSAPP_KAPSO_AUTO_PROVISION_TEMPLATES``
        (default ``False``) — returns 0 immediately otherwise. **This
        flag staying off is this phase's "do not submit live templates
        yet."** The mechanism below is fully real and tested; nothing
        about this function pretends otherwise.

        Eligibility: ``connection_status == 'connected'`` (a phone number
        actually exists to own a WABA's templates) with a
        ``business_account_id`` on file, not yet attempted
        (``templates_auto_provisioned_at IS NULL``) — attempted exactly
        once per clinic, regardless of each individual template's
        outcome, so a persistently-failing clinic doesn't retry every
        tick forever (its status stays visible via the readiness
        mechanism's own ``templates`` dimension).
        """
        if not settings.WHATSAPP_KAPSO_AUTO_PROVISION_TEMPLATES:
            return 0
        candidate_ids = (
            (
                await db.execute(
                    select(WhatsappKapsoSettings.id)
                    .where(
                        WhatsappKapsoSettings.connection_status == "connected",
                        WhatsappKapsoSettings.business_account_id.is_not(None),
                        WhatsappKapsoSettings.templates_auto_provisioned_at.is_(None),
                    )
                    .limit(limit)
                )
            )
            .scalars()
            .all()
        )
        if not candidate_ids:
            return 0

        processed = 0
        for settings_id in candidate_ids:
            row = (
                await db.execute(
                    select(WhatsappKapsoSettings)
                    .where(WhatsappKapsoSettings.id == settings_id)
                    .with_for_update()
                    .execution_options(populate_existing=True)
                )
            ).scalar_one_or_none()
            if (
                row is None
                or row.templates_auto_provisioned_at is not None
                or row.connection_status != "connected"
            ):
                continue  # resolved/disconnected concurrently
            clinic_id = row.clinic_id
            try:
                await KapsoService.provision_templates_for_clinic(db, clinic_id)
            except Exception as exc:  # noqa: BLE001 — isolate one clinic's failure
                logger.error(
                    "whatsapp_kapso auto-provisioning failed for clinic %s: %s",
                    clinic_id,
                    exc,
                    exc_info=True,
                )
            # Plain UPDATE by primary key, not the ORM instance above —
            # provision_templates_for_clinic's own commit just expired
            # it, and re-touching an expired attribute mid-async-session
            # is the exact MissingGreenlet footgun this module has hit
            # before (see _dispatch_platform_event's own docstring).
            await db.execute(
                update(WhatsappKapsoSettings)
                .where(WhatsappKapsoSettings.id == settings_id)
                .values(templates_auto_provisioned_at=datetime.now(UTC))
            )
            await db.commit()
            processed += 1
        return processed

    @staticmethod
    async def test_connection(
        db: AsyncSession, clinic_id: UUID, to_number: str, template_name: str, language: str = "es"
    ) -> tuple[bool, str | None]:
        settings = await KapsoService.get_settings(db, clinic_id)
        if settings is None:
            return False, "no configurado"
        try:
            api_key, _ = KapsoService.resolve_credentials(settings)
        except KapsoNotConfiguredError as exc:
            return False, str(exc)
        payload = client.template_payload(to_number, template_name, language, [])
        try:
            await client.send_message(api_key, settings.phone_number_id, payload)
        except client.KapsoError as exc:
            return False, str(exc)[:300]
        settings.is_verified = True
        settings.last_verified_at = datetime.now(UTC)
        await db.commit()
        return True, None

    # ------------------------------------------------------------------ #
    # Durable inbound staging (Phase A) — a scheduler job (Phase B, below)
    # drains these. Additive: the webhook's existing synchronous processing
    # is untouched; this is the "inbox" counterpart to notifications'
    # "outbox" (``dispatch_outbox``), not a replacement for anything yet.
    # ------------------------------------------------------------------ #

    @staticmethod
    async def stage_event(
        db: AsyncSession, clinic_id: UUID, raw_body: bytes, headers: dict[str, str]
    ) -> WhatsappKapsoInboundEvent:
        """Durably persist a signature-verified webhook delivery.

        Header names are lower-cased at staging time so the processor can
        look them up case-insensitively later without re-parsing a
        ``Headers`` object (headers are case-insensitive over HTTP; a plain
        dict is not).
        """
        event = WhatsappKapsoInboundEvent(
            clinic_id=clinic_id,
            raw_body=raw_body,
            headers={k.lower(): v for k, v in headers.items()},
            received_at=datetime.now(UTC),
        )
        db.add(event)
        await db.flush()
        return event

    @staticmethod
    async def purge_processed_inbound_events(
        db: AsyncSession,
        retention_days: int | None = None,
        failed_retention_days: int | None = None,
    ) -> int:
        """Redact ``raw_body``/``headers`` on events past their retention
        window. Returns the number of rows redacted. Two independent
        policies, not one:

        1. ``status == 'done'`` (successfully processed) past
           ``retention_days`` (default ``WHATSAPP_KAPSO_INBOUND_RETENTION_
           DAYS``) — the common case, redacted promptly.
        2. ``status == 'failed'`` AND ``attempts >= max_attempts``
           (permanently failed — exhausted retries, so no longer
           retryable) past ``failed_retention_days`` (default
           ``WHATSAPP_KAPSO_FAILED_EVENT_RETENTION_DAYS``, deliberately
           longer) — these still carry the same patient-shaped payload
           and would otherwise never be redacted at all (a prior gap: the
           original policy only ever covered `done` rows, leaving
           permanently-failed ones retained forever with no explicit
           policy). ``error_message`` is left alone even here — it is the
           operator's diagnostic signal for *why* the row is dead letter,
           and redacting it would defeat the purpose of keeping the row.

        Either policy set to 0 disables it independently. Redacts, never
        deletes: the row itself (status, timestamps, attempts, clinic_id,
        error_message) is the audit trail and stays indefinitely — only
        the payload, which can carry patient message content, is cleared
        once it is no longer needed. A row with `raw_body` already empty
        is left alone (nothing to do), which also makes this safe to call
        repeatedly.

        Never touches a `pending`/`processing` row, nor a `failed` row
        that still has retry attempts remaining, regardless of age — a
        `done` row only exists once its processing transaction commits,
        and a permanently-`failed` row is (by construction) one the
        staged-event processor's own query (`attempts < max_attempts`)
        will never select again. The two never contend for the same row.
        """
        now = datetime.now(UTC)
        days = (
            settings.WHATSAPP_KAPSO_INBOUND_RETENTION_DAYS
            if retention_days is None
            else retention_days
        )
        failed_days = (
            settings.WHATSAPP_KAPSO_FAILED_EVENT_RETENTION_DAYS
            if failed_retention_days is None
            else failed_retention_days
        )

        conditions = []
        if days > 0:
            cutoff = now - timedelta(days=days)
            conditions.append(
                (WhatsappKapsoInboundEvent.status == "done")
                & (WhatsappKapsoInboundEvent.processed_at < cutoff)
            )
        if failed_days > 0:
            failed_cutoff = now - timedelta(days=failed_days)
            conditions.append(
                (WhatsappKapsoInboundEvent.status == "failed")
                & (WhatsappKapsoInboundEvent.attempts >= WhatsappKapsoInboundEvent.max_attempts)
                & (WhatsappKapsoInboundEvent.updated_at < failed_cutoff)
            )
        if not conditions:
            return 0

        combined = conditions[0]
        for cond in conditions[1:]:
            combined = combined | cond

        result = await db.execute(
            update(WhatsappKapsoInboundEvent)
            .where(combined, WhatsappKapsoInboundEvent.raw_body != b"")
            .values(raw_body=b"", headers={})
        )
        await db.commit()
        return result.rowcount or 0

    @staticmethod
    async def process_staged_events(
        db: AsyncSession,
        limit: int = _PROCESS_BATCH,
        per_clinic_limit: int = _PER_CLINIC_BATCH,
    ) -> int:
        """Drain due staged events, fairly across clinics. Returns the count
        attempted.

        Mirrors ``notifications.gateway.dispatch_outbox``'s poller shape:
        the whole due batch is locked ``FOR UPDATE SKIP LOCKED`` up front —
        safe across multiple application instances, since Postgres grants
        the lock per-connection and a concurrent tick simply skips rows
        already locked — and committed once at the end, so a crash or kill
        mid-tick rolls the *entire* uncommitted transaction back: every row
        in the batch (including ones this tick had already marked 'done' in
        memory) reverts to its pre-tick state and the lock releases, ready
        for the next tick to pick up cleanly. No claimed_by/heartbeat
        bookkeeping needed — recovery is a property of the transaction, not
        of extra state this code would have to maintain correctly itself.

        Fairness: a window function caps each clinic to at most
        ``per_clinic_limit`` of its own oldest-due rows *before* the overall
        ``limit`` is applied — one clinic's backlog, however large, can
        never crowd every other clinic's due events out of a tick.

        Each row's processing runs in its own `SAVEPOINT` (`begin_nested`)
        so one poisoned row's failure never touches its siblings' already-
        written side effects within the same batch. Within a single row
        that expands to a batch envelope, each *inner item* gets its own
        sibling `SAVEPOINT` in turn (below) — a permanently malformed item
        can't roll back its already-processed siblings' writes, and can't
        block them from ever being recorded: they're durable after this
        tick's commit regardless of how many more times the still-bad
        item gets retried.

        An inbound-reply item's ``NOTIFICATION_REPLY_RECEIVED`` publish is
        deferred the same way, for the same reason (GitHub #120, DF-117):
        ``_process_item`` returns the newly-recorded ``CommunicationMessage``
        instead of publishing inline, collected into ``pending_reply_events``
        and only published once *this whole tick's* ``db.commit()`` below
        has actually succeeded. Publishing inline (inside the per-item
        SAVEPOINT, before this function's own outer commit) would let
        `patient_timeline`'s own-session subscriber durably record a
        timeline entry that pointed at a `CommunicationMessage` row which
        could still be rolled back by a later sibling's failure or a crash
        before this tick's commit — an orphaned timeline entry with no
        matching source message.
        """
        due = (
            select(
                WhatsappKapsoInboundEvent.id,
                WhatsappKapsoInboundEvent.received_at,
                func.row_number()
                .over(
                    partition_by=WhatsappKapsoInboundEvent.clinic_id,
                    order_by=WhatsappKapsoInboundEvent.received_at,
                )
                .label("rn"),
            )
            .where(
                WhatsappKapsoInboundEvent.status.in_(("pending", "failed")),
                WhatsappKapsoInboundEvent.attempts < WhatsappKapsoInboundEvent.max_attempts,
            )
            .subquery()
        )
        eligible_ids = (
            select(due.c.id)
            .where(due.c.rn <= per_clinic_limit)
            .order_by(due.c.received_at)
            .limit(limit)
        )
        rows = (
            (
                await db.execute(
                    select(WhatsappKapsoInboundEvent)
                    .where(WhatsappKapsoInboundEvent.id.in_(eligible_ids))
                    .with_for_update(skip_locked=True)
                    .execution_options(populate_existing=True)
                )
            )
            .scalars()
            .all()
        )

        attempted = 0
        pending_reply_events: list[CommunicationMessage] = []
        for event in rows:
            attempted += 1
            try:
                items, headers = KapsoService._expand_staged_event(event)
            except Exception as exc:  # noqa: BLE001 — the envelope itself is unparseable
                # Fail fast and permanently: no number of retries will ever
                # make malformed JSON parse. Wasting up to max_attempts
                # ticks on it would just delay noticing (and would delay
                # unrelated due rows behind it in the fairness window for
                # no benefit) — this skips straight to the terminal state
                # the row would otherwise only reach after N retries.
                logger.error(
                    "staged whatsapp_kapso event %s has an unparseable envelope, "
                    "failing permanently without retry: %s",
                    event.id,
                    exc,
                    exc_info=True,
                )
                event.attempts = event.max_attempts
                event.error_message = f"unparseable envelope: {exc}"[:2000]
                event.status = "failed"
                continue

            errors: list[str] = []
            for item in items:
                try:
                    # A sibling SAVEPOINT per item, not one wrapping the
                    # whole row: if this item fails, only ITS OWN partial
                    # writes roll back. An already-processed sibling's
                    # SAVEPOINT already released into this tick's open
                    # transaction and is untouched by a later sibling's
                    # rollback — durable once this tick's final commit
                    # below runs, however many more times the still-bad
                    # item gets retried on future ticks.
                    async with db.begin_nested():
                        reply_msg = await KapsoService._process_item(
                            db, event.clinic_id, item, headers
                        )
                    if reply_msg is not None:
                        pending_reply_events.append(reply_msg)
                except Exception as exc:  # noqa: BLE001 — isolate one poisoned item
                    logger.error(
                        "processing failed for one item in staged whatsapp_kapso event %s: %s",
                        event.id,
                        exc,
                        exc_info=True,
                    )
                    errors.append(str(exc)[:500])

            if errors:
                event.attempts += 1
                event.error_message = "; ".join(errors)[:2000]
                event.status = "failed"
            else:
                event.status = "done"
                event.processed_at = datetime.now(UTC)
                event.error_message = None
        await db.commit()
        # Only now that this tick's whole transaction is durably committed
        # is it safe to tell patient_timeline's own-session subscriber
        # about each inbound reply — see this function's own docstring and
        # NotificationGateway.record_inbound_reply's (GitHub #120, DF-117).
        for reply_msg in pending_reply_events:
            await NotificationGateway.publish_reply_received(reply_msg)
        return attempted

    @staticmethod
    def _expand_staged_event(event: WhatsappKapsoInboundEvent) -> tuple[list[dict], dict]:
        """Parse the envelope and return `(items, headers)`.

        Kapso's buffered-delivery envelope is ``{batch: true, data: [...]}``;
        an unbatched delivery is just the event itself. Either way this
        yields a flat list of one-event payloads for ``_process_item``.
        Pure parsing, no DB access — raises on malformed JSON, which the
        caller treats as a permanent (non-retryable) failure.
        """
        payload = json.loads(event.raw_body)
        headers = event.headers or {}
        is_batch = bool(payload.get("batch")) or headers.get("x-webhook-batch") == "true"
        items = payload.get("data") if is_batch else [payload]
        return items or [], headers

    @staticmethod
    async def _process_item(
        db: AsyncSession, clinic_id: UUID, item: dict, headers: dict[str, str]
    ) -> CommunicationMessage | None:
        """Returns a newly-recorded inbound-reply message, if this item was
        one — ``None`` otherwise (identity-change/status items, or a
        duplicate inbound reply). The caller (``process_staged_events``)
        defers publishing ``NOTIFICATION_REPLY_RECEIVED`` for whatever this
        returns until its own outer transaction has actually committed —
        see that function's own docstring (GitHub #120, DF-117).
        """
        event_type = item.get("type")
        if event_type == "whatsapp.contact.identity_changed":
            await KapsoService._handle_identity_changed(db, clinic_id, item)
            return None

        message = item.get("message") or {}
        kapso = message.get("kapso") or {}
        direction = kapso.get("direction")

        if direction == "inbound":
            return await KapsoService._process_inbound_message(db, clinic_id, item, message, kapso)

        status_value = kapso.get("status")
        wamid = message.get("id")
        if status_value in ("delivered", "read", "failed") and wamid:
            # commit=False: this runs inside process_staged_events' own
            # SAVEPOINT — an inner commit() would end that outer transaction
            # out from under it, not just this row's change.
            await NotificationGateway.record_delivery_status(
                db, clinic_id, wamid, status_value, commit=False
            )
        return None

    @staticmethod
    async def _process_inbound_message(
        db: AsyncSession,
        clinic_id: UUID,
        item: dict,
        message: dict,
        kapso: dict,
    ) -> CommunicationMessage | None:
        phone = message.get("from") or None
        # Per Kapso's documented BSUID match order, a phone-free payload
        # carries the identity in `from_user_id` instead.
        bsuid = message.get("from_user_id") or kapso.get("business_scoped_user_id") or None
        body = (message.get("text") or {}).get("body") or kapso.get("content") or ""
        idem_key = KapsoService._resolve_idempotency_key(clinic_id, item, message)

        ambiguous_ids: list[UUID] | None = None
        if phone:
            # Phone present — the existing, already-proven resolution path.
            # Untouched regardless of whether a BSUID also happens to be
            # present; the identity table only matters when phone is
            # absent. GitHub #119 (DF-116): a shared family/household
            # number can resolve to more than one patient — never guess,
            # land it in the unassigned inbox instead (patient_id=None,
            # candidates recorded).
            candidates = await NotificationGateway.resolve_patient_by_phone(db, clinic_id, phone)
            if len(candidates) == 1:
                patient_id = candidates[0].id
            else:
                patient_id = None
                if len(candidates) > 1:
                    ambiguous_ids = [p.id for p in candidates]
            from_addr = phone
        else:
            # "Do not reject the webhook because the phone identity is
            # missing" — resolve via the identity table instead, creating
            # an unlinked row (patient_id=None) if this BSUID is new. Never
            # auto-merged into an existing patient from an unverified
            # identifier alone.
            identity = await KapsoService._find_identity_by_bsuid(db, clinic_id, bsuid)
            if identity is None and bsuid:
                identity = await KapsoService._create_identity(
                    db, clinic_id, phone=None, bsuid=bsuid
                )
            patient_id = identity.patient_id if identity else None
            from_addr = bsuid or ""

        # commit=False: see the record_delivery_status call above — same
        # reasoning, this also runs inside process_staged_events' SAVEPOINT.
        # Its NOTIFICATION_REPLY_RECEIVED publish is deliberately NOT
        # triggered here — see record_inbound_reply's own docstring and
        # process_staged_events' (GitHub #120, DF-117). The returned
        # message (None on a duplicate) is what the caller defers
        # publishing for.
        return await NotificationGateway.record_inbound_reply(
            db,
            clinic_id,
            channel="whatsapp",
            from_address=from_addr,
            body=body,
            patient_id=patient_id,
            ambiguous_candidate_ids=ambiguous_ids,
            provider_message_id=message.get("id"),
            dedup_key=idem_key,
            occurred_at=_parse_ts(message.get("timestamp")),
            commit=False,
        )

    @staticmethod
    def _resolve_idempotency_key(clinic_id: UUID, item: dict, message: dict) -> str:
        """The ONE authoritative key resolver — called by both this
        processor and the legacy synchronous path (`router._process_event`)
        with identical inputs, so the two paths can never disagree on what
        a given message's dedup key is.

        Precedence:
        1. `message.id` (Meta's wamid) — a provider-verified, unique-per-
           message identifier; this is what the legacy path has always
           keyed on, unchanged.
        2. A deterministic hash of the item's own content, scoped by
           clinic — only when no message.id exists. Retries resend
           byte-identical content, so this is stable across redelivery
           without needing the item's position in a batch (which isn't
           safe to rely on unless ordering is guaranteed).

        The request-level `X-Idempotency-Key` header is deliberately NOT
        part of this precedence: Kapso sends one per HTTP delivery — it
        identifies the whole request/envelope, not any one logical item
        inside it. Using it as a per-item key is exactly what caused a
        shared batch header to collapse distinct messages into one. The
        raw header is still captured on the staged event's `headers`
        column for any future envelope-level use; it just never enters
        per-item dedup.

        Status events (delivered/read/failed) never call this: they key
        on `wamid` via a direct state-machine update
        (`NotificationGateway.record_delivery_status`) that is already
        idempotent by construction — re-applying "delivered" is a no-op,
        and "read" after "delivered" is a distinct, legitimate transition,
        not a duplicate. Giving status events a dedup_key here would
        incorrectly collapse those distinct transitions into one.
        """
        wamid = message.get("id")
        if wamid:
            return wamid
        return hashlib.sha256(
            f"{clinic_id}:{json.dumps(item, sort_keys=True)}".encode()
        ).hexdigest()

    @staticmethod
    async def _find_identity_by_bsuid(
        db: AsyncSession, clinic_id: UUID, bsuid: str | None
    ) -> WhatsappContactIdentity | None:
        if not bsuid:
            return None
        return (
            await db.execute(
                select(WhatsappContactIdentity).where(
                    WhatsappContactIdentity.clinic_id == clinic_id,
                    WhatsappContactIdentity.business_scoped_user_id == bsuid,
                )
            )
        ).scalar_one_or_none()

    @staticmethod
    async def _create_identity(
        db: AsyncSession,
        clinic_id: UUID,
        *,
        phone: str | None,
        bsuid: str | None,
        patient_id: UUID | None = None,
    ) -> WhatsappContactIdentity | None:
        """Create an identity row, unlinked unless ``patient_id`` is given.

        A concurrent request can race to create the same identifier's row;
        the partial-unique indexes are the real guard. Losing that race
        just means another request already recorded it — refetch instead
        of failing. The attempt runs in its own `SAVEPOINT`: a caller may
        itself be inside a wider transaction (the staged-event processor's
        own `SAVEPOINT`), and a bare ``db.rollback()`` here would end that
        outer transaction too, not just undo this one insert.
        """
        identity = WhatsappContactIdentity(
            clinic_id=clinic_id,
            patient_id=patient_id,
            phone_number=phone,
            business_scoped_user_id=bsuid,
        )
        try:
            async with db.begin_nested():
                db.add(identity)
                await db.flush()
        except IntegrityError:
            if bsuid:
                return await KapsoService._find_identity_by_bsuid(db, clinic_id, bsuid)
            return None
        return identity

    @staticmethod
    async def _handle_identity_changed(db: AsyncSession, clinic_id: UUID, item: dict) -> None:
        """Best-effort handling of Kapso's identity-reconciliation event.

        NOT VERIFIED against a live Kapso delivery — the exact payload shape
        for this event type wasn't confirmed in documentation, only that it
        exists. This links identifiers (a provider-verified continuity
        signal) without ever touching ``patient_id`` — that stays a
        separate, explicit, human-driven action regardless of what this
        event says.
        """
        data = item.get("data") or item.get("contact") or {}
        bsuid = data.get("business_scoped_user_id")
        phone = data.get("phone_number") or data.get("wa_id")
        if not bsuid:
            return
        identity = await KapsoService._find_identity_by_bsuid(db, clinic_id, bsuid)
        if identity is None:
            await KapsoService._create_identity(db, clinic_id, phone=phone, bsuid=bsuid)
        elif phone and not identity.phone_number:
            identity.phone_number = phone

    # ------------------------------------------------------------------ #
    # Central-credential onboarding (2026-12-07): a clinic connects its own
    # WhatsApp number through Dentisflow without ever touching Kapso
    # directly. See whatsapp_kapso/CLAUDE.md "Standing architecture note".
    # ------------------------------------------------------------------ #

    @staticmethod
    def _external_customer_id(clinic_id: UUID) -> str:
        """Deterministic, server-derived — NEVER accepted from a request
        body, so a caller cannot make the platform credential authorize an
        arbitrary customer/number. Environment-prefixed so two deployments
        that ever shared one Kapso project by misconfiguration could not
        collide on one customer id (clinic UUIDs are already globally
        unique in practice; this is defense in depth, not load-bearing)."""
        return f"{settings.ENVIRONMENT}:{clinic_id}"

    #: The only two connection types Kapso's multi-tenant setup-link API
    #: actually supports (confirmed against Kapso's own docs, 2026-12-09 —
    #: docs.kapso.ai/api/platform/v1/setup-links/create-setup-link). There
    #: is deliberately no third "migration" value: Kapso's documented
    #: WABA-preserving migration process (docs.kapso.ai/docs/migrate/
    #: from-another-provider) is explicitly single-tenant, provider-
    #: initiated embedded signup — a different mechanism this centrally-
    #: managed, multi-tenant architecture does not use and cannot invoke.
    #: See the module CLAUDE.md's "Phase 3" section for what this means
    #: for a clinic with an existing WhatsApp Business Platform number.
    VALID_CONNECTION_TYPES: ClassVar[tuple[str, ...]] = ("dedicated", "coexistence")

    @staticmethod
    async def onboard_clinic(
        db: AsyncSession,
        clinic_id: UUID,
        *,
        success_redirect_url: str | None = None,
        failure_redirect_url: str | None = None,
        connection_type: str = "dedicated",
    ) -> tuple[WhatsappKapsoSettings, str]:
        """Idempotent: ensure a central Kapso customer exists for this
        clinic, then issue a fresh hosted setup link. Returns (settings, url).

        ``connection_type``: ``"dedicated"`` (API-only — a brand-new
        number, or an existing number the clinic has already released
        from any other provider/WhatsApp Business App registration) or
        ``"coexistence"`` (an existing WhatsApp Business App number stays
        usable in the app while Kapso also delivers/receives via the
        API). Validated here, not left to Meta's hosted flow to silently
        ignore a typo.

        Concurrency: the row is locked ``FOR UPDATE`` for the duration of
        customer creation, so two concurrent onboarding requests for the
        same clinic serialize — the second observes the first's committed
        ``kapso_customer_id`` and skips straight to issuing its own setup
        link (harmless: several active links for one customer are fine,
        each just an alternate URL to the same destination).

        Partial-failure recovery: always search for an existing customer by
        our own deterministic ``external_customer_id`` before creating one
        (Kapso's create-customer call has no idempotency key of its own) —
        recovers correctly if a prior attempt crashed after the Kapso-side
        create succeeded but before our own commit landed, and makes a
        repeated onboarding request naturally idempotent too.
        """
        if connection_type not in KapsoService.VALID_CONNECTION_TYPES:
            raise ValueError(
                f"connection_type must be one of {KapsoService.VALID_CONNECTION_TYPES}, "
                f"got {connection_type!r}"
            )
        if not settings.KAPSO_API_KEY:
            raise KapsoNotConfiguredError(
                "central onboarding is not available on this deployment "
                "(KAPSO_API_KEY not configured)"
            )

        row = (
            await db.execute(
                select(WhatsappKapsoSettings)
                .where(WhatsappKapsoSettings.clinic_id == clinic_id)
                .with_for_update()
                .execution_options(populate_existing=True)
            )
        ).scalar_one_or_none()
        if row is None:
            row = WhatsappKapsoSettings(clinic_id=clinic_id)
            db.add(row)
            await db.flush()

        if row.credential_mode == "self_managed":
            raise KapsoNotConfiguredError(
                "this clinic already has a self-managed Kapso connection; "
                "remove it before switching to centrally-managed onboarding"
            )
        if row.connection_status == "connected":
            raise KapsoNotConfiguredError(
                "this clinic is already connected; disconnect it first to re-onboard"
            )

        if row.kapso_customer_id is None:
            # GitHub #389 engineering item 2: block a brand-new centrally-
            # managed connection once the configured Kapso plan capacity is
            # already consumed/reserved, rather than silently attempting a
            # Kapso API call that would either fail or exceed what's
            # actually paid for. A clinic already mid-onboarding (handled
            # above, via the self_managed/connected guards) or retrying with
            # an existing customer never reaches this branch at all, so a
            # retry/resume is never blocked by this check — only a
            # genuinely new onboarding attempt is.
            #
            # Platform-wide serialization (same idiom as
            # notifications.domain_reconciliation's "email_domain_create:
            # platform" lock): no single row always exists to lock here —
            # capacity is reserved by a *new* row not created yet — so an
            # advisory lock keyed by a fixed namespace stands in. Held
            # only until this method's own first commit just below
            # (xact-scoped, released automatically there), so two
            # concurrent onboarding attempts for two different clinics
            # can never both read the same "capacity available" snapshot
            # and both proceed — the second genuinely sees the first's
            # committed reservation, not a stale read.
            await db.execute(
                select(
                    func.pg_advisory_xact_lock(func.hashtextextended("whatsapp_kapso_capacity", 0))
                )
            )
            capacity = await KapsoCapacityAdmin.get_platform_capacity(db)
            try:
                current = await KapsoCapacityAdmin.provisioned_or_pending_count(db)
            except client.KapsoError as exc:
                # Fail closed: a provider-side failure (timeout, 5xx, rate
                # limit, transport error) must never be read as "capacity
                # available." See provisioned_or_pending_count's own
                # docstring for why the local-only count this replaced
                # was provably unsafe to fall back to here.
                raise KapsoNotConfiguredError(
                    "could not verify WhatsApp number capacity against Kapso "
                    f"right now ({exc}); please retry — onboarding is refused "
                    "rather than risk exceeding the real plan limit."
                ) from exc
            if current >= capacity:
                raise KapsoNotConfiguredError(
                    f"centrally-managed WhatsApp capacity exhausted: {current}/{capacity} "
                    "numbers already provisioned or in progress under the current Kapso plan. "
                    "A platform admin must raise the configured capacity after actually "
                    "upgrading the Kapso subscription before another clinic can onboard."
                )

            from app.core.auth.models import Clinic

            clinic = await db.get(Clinic, clinic_id)
            external_id = KapsoService._external_customer_id(clinic_id)

            existing = await client.list_customers(
                settings.KAPSO_API_KEY, external_customer_id=external_id
            )
            if existing:
                customer_id = existing["id"]
            else:
                created = await client.create_customer(
                    settings.KAPSO_API_KEY,
                    name=clinic.name if clinic else str(clinic_id),
                    external_customer_id=external_id,
                )
                customer_id = created["id"]

            row.kapso_customer_id = customer_id
            # Durable checkpoint BEFORE the next external call: if
            # create_setup_link fails below, the customer id is never lost
            # or recreated on a retry of this whole method.
            await db.commit()
            await db.refresh(row)

        link = await client.create_setup_link(
            settings.KAPSO_API_KEY,
            row.kapso_customer_id,
            success_redirect_url=success_redirect_url,
            failure_redirect_url=failure_redirect_url,
            meta_billing_mode="partner_managed",
            allowed_connection_types=[connection_type],
        )
        # Set unconditionally on every successful link issuance — not just
        # the first time a customer is created — so a retry after an
        # earlier link went 'expired' correctly flips the clinic back to
        # 'pending' instead of leaving it stuck on the stale terminal state.
        row.connection_type = connection_type
        row.connection_status = "pending"
        row.setup_link_id = link["id"]
        row.setup_link_expires_at = _parse_iso(link.get("expires_at"))
        await db.commit()
        return row, link["url"]

    @staticmethod
    async def disconnect_centrally_managed(
        db: AsyncSession, clinic_id: UUID
    ) -> WhatsappKapsoSettings:
        """Disconnect a centrally-managed clinic's number, locally only.

        Clears the local ``phone_number_id``/``business_account_id`` and
        flips ``connection_status`` to ``'disconnected'`` — does NOT delete
        the customer or phone number on Kapso's own platform (that stays an
        explicit, separate, human action on Kapso's own dashboard; this
        call only ever changes Dentisflow's own routing). Re-onboarding
        later reuses the same ``kapso_customer_id`` (never recreated) —
        confirmed by ``onboard_clinic``'s own idempotent check above.
        """
        row = await KapsoService.get_settings(db, clinic_id)
        if row is None or row.credential_mode != "centrally_managed":
            raise KapsoNotConfiguredError("this clinic has no centrally-managed connection")
        row.phone_number_id = None
        row.business_account_id = None
        row.display_phone_number = None
        row.verified_business_name = None
        # Stage 1 (per-clinic webhook secret isolation, 2026-12-10): clear
        # the old registration's bookkeeping too, not just the number —
        # otherwise _on_phone_number_created's own idempotency check
        # ("webhook_id already set ⇒ skip re-registering") would wrongly
        # skip registering a *fresh* webhook/secret for whatever number
        # this clinic connects next after reconnecting. The old
        # registration on Kapso's own side is untouched by this (same as
        # the number itself) — only this row's local bookkeeping resets.
        row.webhook_id = None
        row.webhook_secret_encrypted = None
        row.is_active = False
        row.is_verified = False
        row.connection_status = "disconnected"
        await db.commit()
        return row

    @staticmethod
    async def rotate_centrally_managed_webhook_secret(db: AsyncSession, clinic_id: UUID) -> None:
        """Platform administration foundation, Stage 1 (per-clinic
        webhook secret isolation, 2026-12-10): generate a fresh secret
        for a centrally-managed clinic's existing number-scoped webhook
        and re-register it with Kapso via the PATCH rotation endpoint.

        This is the explicit, separately-authorized action the per-
        clinic-secret fix's own backward-compatible fallback
        (``resolve_credentials``, see its docstring) deliberately leaves
        for a clinic connected before this fix existed — never triggered
        automatically by anything in this module. It touches a live
        Kapso webhook registration; callers must hold their own explicit
        authorization before invoking it, same as any other live-
        provider-mutating action in this module.
        """
        row = await KapsoService.get_settings(db, clinic_id)
        if row is None or row.credential_mode != "centrally_managed":
            raise KapsoNotConfiguredError("this clinic has no centrally-managed connection")
        if not row.phone_number_id or not row.webhook_id:
            raise ValueError(
                "this clinic has no existing webhook registration to rotate — "
                "it connects (and registers one for the first time) through the "
                "ordinary onboarding flow instead"
            )
        new_secret = secrets.token_urlsafe(32)
        await client.update_number_webhook(
            settings.KAPSO_API_KEY,
            row.phone_number_id,
            row.webhook_id,
            secret_key=new_secret,
        )
        row.webhook_secret_encrypted = encrypt_password(new_secret)
        await db.commit()

    @staticmethod
    async def list_clinics_needing_webhook_secret_rotation(db: AsyncSession) -> list[UUID]:
        """The migration strategy for existing shared-secret connections
        (Stage 1, per-clinic webhook secret isolation, 2026-12-10):
        every centrally-managed, already-connected clinic whose row still
        has no per-clinic secret of its own (``webhook_secret_encrypted
        IS NULL``) — i.e. still verifying against the shared
        ``KAPSO_WEBHOOK_SECRET`` via ``resolve_credentials``'s fallback.

        Deliberately read-only and NOT wired into ``get_scheduled_jobs``
        — per the standing instruction not to modify a live Kapso
        webhook registration without explicit authorization, closing
        this gap for an already-connected clinic is a deliberate,
        one-at-a-time, explicitly-authorized action
        (``rotate_centrally_managed_webhook_secret`` per clinic id this
        returns), never an automatic sweep. Clinics connected after the
        Stage 1 fix already have their own secret and never appear here.
        """
        rows = (
            (
                await db.execute(
                    select(WhatsappKapsoSettings.clinic_id).where(
                        WhatsappKapsoSettings.kapso_customer_id.is_not(None),
                        WhatsappKapsoSettings.phone_number_id.is_not(None),
                        WhatsappKapsoSettings.webhook_id.is_not(None),
                        WhatsappKapsoSettings.webhook_secret_encrypted.is_(None),
                    )
                )
            )
            .scalars()
            .all()
        )
        return list(rows)

    @staticmethod
    async def request_assisted_onboarding(db: AsyncSession, clinic_id: UUID) -> datetime:
        """Record that a clinic asked, from the doctor-facing UI, to move
        an existing WhatsApp API-provider number onto Dentisflow.

        Deliberately does nothing beyond durably recording the request
        and the moment it was made: per ``docs/checklists/whatsapp-
        existing-number-assisted-onboarding.md``, this is a disconnect-
        and-reconnect process requiring explicit written authorization
        from the product owner and informed clinic consent before any
        human, let alone this codebase, touches a real number. There is
        no automation to trigger here, and none should be added without
        a separate, explicit decision.
        """
        row = await KapsoService.get_settings(db, clinic_id)
        if row is None:
            row = WhatsappKapsoSettings(clinic_id=clinic_id)
            db.add(row)
        requested_at = datetime.now(UTC)
        row.assisted_onboarding_requested_at = requested_at
        await db.commit()
        logger.info(
            "whatsapp_kapso: clinic %s requested assisted onboarding for an existing "
            "number — needs manual operator follow-up, nothing automated here",
            clinic_id,
        )
        return requested_at

    @staticmethod
    async def reconcile_pending_onboarding(db: AsyncSession, limit: int = 50) -> int:
        """Catch an onboarding session that never reported back via
        webhook — Kapso's own documented reconciliation pattern: "read
        the link when you need to reconcile state or debug a setup that
        never reported back" (docs.kapso.ai/docs/platform/setup-links/
        detect-connection). Only polls rows genuinely due: ``pending``
        with a tracked ``setup_link_id`` whose ``setup_link_expires_at``
        has actually passed — never every pending row on every tick.

        Two outcomes:

        1. Kapso reports the link's own ``status`` as ``expired``/
           ``revoked``, or ``whatsapp_setup_status`` as ``failed`` — the
           clinic's ``connection_status`` moves to ``'expired'`` so a
           stale "waiting for the clinic" state doesn't sit forever. The
           clinic can simply re-onboard afterward (the same Kapso
           customer is reused, never recreated).
        2. Kapso reports ``whatsapp_setup_status == 'completed'`` but the
           ``phone_number.created`` webhook never arrived (dropped,
           delayed, or lost) — recovered via ``GET .../whatsapp/
           phone_numbers?customer_id=...`` (confirmed via Kapso's own API
           reference, 2026-12-09: each entry's ``id``/``phone_number_id``
           fields are explicitly documented as the real Meta phone-number
           id — the SAME identifier webhook payloads and
           ``/{phone_number_id}/messages`` use — a deliberately different,
           separately-named field from ``internal_id``/a setup link's
           ``provisioned_phone_number.id``, which this module never
           treats as interchangeable with it). The ``customer_id`` query
           filter is itself the ownership/tenant-binding check: Kapso
           sets it server-side at provisioning time. Recovery reuses
           ``_on_phone_number_created`` directly — the exact same
           authoritative code path a real webhook drives, including its
           own cross-organization collision guard — so there is no
           second, competing completion mechanism. The row is re-fetched
           ``FOR UPDATE`` immediately before applying it and rechecked
           for ``phone_number_id is None``/``connection_status ==
           'pending'``, so a real webhook winning the race (between this
           tick's initial scan and the lock) is detected and skipped,
           never double-applied. Each row's recovery runs in its own
           ``SAVEPOINT`` (mirrors ``process_staged_platform_events``) so
           one row's failure can never roll back another's.
        """
        if not settings.KAPSO_API_KEY:
            return 0
        now = datetime.now(UTC)
        candidate_ids = (
            (
                await db.execute(
                    select(WhatsappKapsoSettings.id)
                    .where(
                        WhatsappKapsoSettings.connection_status == "pending",
                        WhatsappKapsoSettings.setup_link_id.is_not(None),
                        WhatsappKapsoSettings.setup_link_expires_at.is_not(None),
                        WhatsappKapsoSettings.setup_link_expires_at <= now,
                    )
                    .limit(limit)
                )
            )
            .scalars()
            .all()
        )
        if not candidate_ids:
            return 0

        reconciled = 0
        for settings_id in candidate_ids:
            row = (
                await db.execute(
                    select(WhatsappKapsoSettings).where(WhatsappKapsoSettings.id == settings_id)
                )
            ).scalar_one_or_none()
            if row is None or row.connection_status != "pending" or row.setup_link_id is None:
                continue  # resolved by something else since the scan above

            try:
                links = await client.list_setup_links(settings.KAPSO_API_KEY, row.kapso_customer_id)
            except client.KapsoError as exc:
                logger.warning(
                    "whatsapp_kapso onboarding reconciliation: failed to list setup "
                    "links for clinic %s: %s",
                    row.clinic_id,
                    exc,
                )
                continue
            link = next((item for item in links if item.get("id") == row.setup_link_id), None)
            if link is None:
                continue

            try:
                async with db.begin_nested():
                    if link.get("status") in ("expired", "revoked") or (
                        link.get("whatsapp_setup_status") == "failed"
                    ):
                        applied = await KapsoService._reconcile_expire(db, settings_id)
                    elif link.get("whatsapp_setup_status") == "completed":
                        applied = await KapsoService._reconcile_completed_without_webhook(
                            db, settings_id
                        )
                    else:
                        applied = False
            except Exception as exc:  # noqa: BLE001 — isolate one poisoned row
                logger.error(
                    "whatsapp_kapso onboarding reconciliation failed for clinic %s: %s",
                    row.clinic_id,
                    exc,
                    exc_info=True,
                )
                continue
            if applied:
                reconciled += 1
        await db.commit()
        return reconciled

    @staticmethod
    async def _reconcile_expire(db: AsyncSession, settings_id: UUID) -> bool:
        row = (
            await db.execute(
                select(WhatsappKapsoSettings)
                .where(WhatsappKapsoSettings.id == settings_id)
                .with_for_update()
                .execution_options(populate_existing=True)
            )
        ).scalar_one_or_none()
        if row is None or row.connection_status != "pending":
            return False  # resolved concurrently (e.g. a webhook won the race)
        row.connection_status = "expired"
        row.setup_link_id = None
        row.setup_link_expires_at = None
        return True

    @staticmethod
    async def _reconcile_completed_without_webhook(db: AsyncSession, settings_id: UUID) -> bool:
        """Dropped-webhook recovery — see ``reconcile_pending_onboarding``'s
        own docstring for the full identifier-safety reasoning. Re-locks
        and rechecks immediately before applying, so a real webhook that
        wins the race against this tick is detected and skipped."""
        row = (
            await db.execute(
                select(WhatsappKapsoSettings)
                .where(WhatsappKapsoSettings.id == settings_id)
                .with_for_update()
                .execution_options(populate_existing=True)
            )
        ).scalar_one_or_none()
        if row is None or row.connection_status != "pending" or row.phone_number_id is not None:
            return False  # resolved concurrently

        numbers = await client.list_phone_numbers(
            settings.KAPSO_API_KEY, customer_id=row.kapso_customer_id
        )
        if not numbers:
            # Kapso's own "completed" flag can momentarily lead its own
            # phone-number-listing consistency — not an error, just not
            # ready yet. Leave pending; the next tick (15 min) tries again.
            logger.debug(
                "whatsapp_kapso: clinic %s's setup link is 'completed' but no phone "
                "number is visible yet for customer %s - will retry next tick",
                row.clinic_id,
                row.kapso_customer_id,
            )
            return False
        if len(numbers) > 1:
            # Genuinely anomalous under this architecture's one-number-
            # per-customer assumption — investigate, never guess which one.
            logger.error(
                "whatsapp_kapso: clinic %s's Kapso customer %s has %d phone numbers - "
                "expected exactly one. Not auto-resolving; investigate directly.",
                row.clinic_id,
                row.kapso_customer_id,
                len(numbers),
            )
            return False

        number = numbers[0]
        phone_number_id = number.get("id") or number.get("phone_number_id")
        if not phone_number_id:
            logger.error(
                "whatsapp_kapso: clinic %s's recovered phone-number record from Kapso "
                "has no id/phone_number_id field - cannot recover safely: %r",
                row.clinic_id,
                number,
            )
            return False

        try:
            await KapsoService._on_phone_number_created(
                db,
                row,
                {
                    "phone_number_id": phone_number_id,
                    "business_account_id": number.get("business_account_id"),
                    # Phase 7 fix: ``name`` is this number's own internal
                    # *label* per Kapso's documented schema, not the phone
                    # number — ``display_phone_number`` is the correct
                    # field (confirmed 2026-12-10). The prior code read
                    # ``name`` here, which would have stored a label
                    # string (or nothing) as the clinic's displayed number
                    # for any clinic recovered through this dropped-
                    # webhook path specifically.
                    "display_phone_number": number.get("display_phone_number"),
                    "verified_name": number.get("verified_name") or number.get("display_name"),
                },
            )
        except ValueError:
            # The cross-organization collision guard tripped — a genuine
            # data problem, not something this reconciliation pass should
            # paper over. Let the exception surface to the caller's own
            # per-row isolation/logging.
            raise
        logger.info(
            "whatsapp_kapso onboarding reconciliation: recovered a dropped "
            "phone_number.created webhook for clinic %s (phone_number_id=%s)",
            row.clinic_id,
            phone_number_id,
        )
        return True

    # ------------------------------------------------------------------ #
    # Central platform webhook: project-level lifecycle events (number
    # created/disconnected/reconnected, account disabled/restricted/
    # reinstated/violation) — confirmed via Kapso's own docs to be a
    # DIFFERENT event set than the per-number message webhook above, never
    # message/conversation events. Same staged-then-processed split as
    # inbound message events, own table since clinic_id isn't known until
    # the customer id is resolved during processing.
    # ------------------------------------------------------------------ #

    @staticmethod
    def verify_platform_signature(raw_body: bytes, signature: str) -> bool:
        """Project-level webhook: always the central ``KAPSO_WEBHOOK_SECRET``
        — there is no per-clinic secret to resolve here, unlike the
        per-number message webhook (``verify_signature`` above). Confirmed
        via Kapso's own docs: identical hex-HMAC-SHA256 scheme for both
        webhook kinds; only the secret differs, never the algorithm."""
        secret = settings.KAPSO_WEBHOOK_SECRET
        if not secret or not signature:
            return False
        expected = hmac.new(secret.encode(), raw_body, hashlib.sha256).hexdigest()
        return hmac.compare_digest(signature, expected)

    @staticmethod
    async def stage_platform_event(
        db: AsyncSession, raw_body: bytes, headers: dict[str, str]
    ) -> WhatsappKapsoPlatformEvent | None:
        """Durably persist a signature-verified platform webhook delivery.

        Idempotent on Kapso's own event id, checked explicitly (not via a
        unique-violation catch) so a duplicate delivery can be logged
        precisely rather than inferred from a generic DB error. Returns
        ``None`` for an unparseable payload or one missing ``id``/``event``
        — the caller still acks 200, since retrying a malformed payload can
        never help, and Kapso has no way to resend a *corrected* one.
        """
        try:
            payload = json.loads(raw_body)
        except json.JSONDecodeError:
            logger.error("platform webhook payload is not valid JSON, dropping")
            return None
        event_id = payload.get("id")
        event_type = payload.get("event")
        if not event_id or not event_type:
            logger.error("platform webhook payload missing id/event, dropping: %s", payload)
            return None

        existing = (
            await db.execute(
                select(WhatsappKapsoPlatformEvent.id).where(
                    WhatsappKapsoPlatformEvent.kapso_event_id == event_id
                )
            )
        ).scalar_one_or_none()
        if existing:
            logger.info(
                "platform webhook event %s (%s) already staged, skipping duplicate delivery",
                event_id,
                event_type,
            )
            return None

        event = WhatsappKapsoPlatformEvent(
            kapso_event_id=event_id,
            event_type=event_type,
            raw_body=raw_body,
            headers={k.lower(): v for k, v in headers.items()},
            received_at=datetime.now(UTC),
        )
        db.add(event)
        await db.flush()
        return event

    @staticmethod
    async def process_staged_platform_events(db: AsyncSession, limit: int = 50) -> int:
        """Drain due staged platform events. Mirrors ``process_staged_events``'s
        batch-lock-then-commit-once shape; no per-clinic fairness window is
        needed here — these are occasional lifecycle events, not
        high-volume per-clinic message traffic."""
        rows = (
            (
                await db.execute(
                    select(WhatsappKapsoPlatformEvent)
                    .where(
                        WhatsappKapsoPlatformEvent.status.in_(("pending", "failed")),
                        WhatsappKapsoPlatformEvent.attempts
                        < WhatsappKapsoPlatformEvent.max_attempts,
                    )
                    .order_by(WhatsappKapsoPlatformEvent.received_at)
                    .limit(limit)
                    .with_for_update(skip_locked=True)
                    .execution_options(populate_existing=True)
                )
            )
            .scalars()
            .all()
        )

        attempted = 0
        for event in rows:
            attempted += 1
            event_id, event_type = event.id, event.event_type  # captured before any I/O below —
            # a handler failure rolls back the nested SAVEPOINT it ran in,
            # which expires every attribute this tick touched on `event`;
            # reading these two afterward for the log line would otherwise
            # silently trigger a lazy (sync-context) reload and crash with
            # MissingGreenlet, confirmed by a live test failure before this
            # fix — not a hypothetical.
            payload = json.loads(event.raw_body)
            customer_id = (payload.get("customer") or {}).get("id")
            row = None
            if customer_id:
                row = (
                    await db.execute(
                        select(WhatsappKapsoSettings).where(
                            WhatsappKapsoSettings.kapso_customer_id == customer_id
                        )
                    )
                ).scalar_one_or_none()
            # Bookkeeping, not business effect: set outside the nested
            # transaction below so a handler failure's rollback never
            # undoes knowing which clinic this event was even about.
            event.clinic_id = row.clinic_id if row else None

            try:
                async with db.begin_nested():
                    await KapsoService._dispatch_platform_event(db, row, event_type, payload)
            except Exception as exc:  # noqa: BLE001 — isolate one poisoned event
                logger.error(
                    "processing failed for staged platform event %s (%s): %s",
                    event_id,
                    event_type,
                    exc,
                    exc_info=True,
                )
                event.attempts += 1
                event.error_message = str(exc)[:2000]
                event.status = "failed"
                continue
            event.status = "done"
            event.processed_at = datetime.now(UTC)
            event.error_message = None
        await db.commit()
        return attempted

    @staticmethod
    async def _dispatch_platform_event(
        db: AsyncSession,
        row: WhatsappKapsoSettings | None,
        event_type: str,
        payload: dict,
    ) -> None:
        """Pure dispatch — ``row`` resolution and ``event.clinic_id``
        bookkeeping happen in the caller, deliberately outside the nested
        transaction this call runs in (see ``process_staged_platform_events``:
        a handler failure must roll back only the business effect, never
        the record of which clinic the event was even about)."""
        if row is None:
            # Not a processing error — durably recorded for operator
            # reconciliation (e.g. a customer created directly on Kapso's
            # dashboard, outside Dentisflow's own onboarding flow). Marked
            # done, not failed: retrying can never resolve an identifier
            # this system was never told about.
            logger.warning(
                "platform event (%s) references an unresolvable Kapso customer %s",
                event_type,
                (payload.get("customer") or {}).get("id"),
            )
            return

        handler = _PLATFORM_EVENT_HANDLERS.get(event_type)
        if handler is None:
            logger.info("platform event type %s has no handler, acknowledged only", event_type)
            return
        await handler(db, row, payload)

    @staticmethod
    async def _best_effort_verified_name(
        customer_id: str | None, phone_number_id: str
    ) -> str | None:
        """Phase 7: fetch Meta's ``verified_name`` for a just-connected
        number so the doctor-facing UI can show a real business name
        instead of a raw identifier. Never raises — a Kapso hiccup here
        must not block onboarding completion, which already happened by
        the time this runs; the UI simply shows no business name yet,
        same as any clinic connected before this field existed."""
        if not customer_id:
            return None
        try:
            numbers = await client.list_phone_numbers(
                settings.KAPSO_API_KEY, customer_id=customer_id
            )
        except Exception as exc:  # noqa: BLE001 — best-effort, never blocks onboarding
            logger.warning(
                "whatsapp_kapso: could not fetch verified_name for phone_number_id %s: %s",
                phone_number_id,
                exc,
            )
            return None
        for entry in numbers:
            if (entry.get("id") or entry.get("phone_number_id")) == phone_number_id:
                return entry.get("verified_name") or entry.get("display_name")
        return None

    @staticmethod
    async def _on_phone_number_created(
        db: AsyncSession, row: WhatsappKapsoSettings, payload: dict
    ) -> None:
        """A customer completed hosted setup. Fill in the number, then
        automatically register the number-scoped message webhook — the
        entire point of central onboarding is that no human ever has to
        perform this step by hand on Kapso's dashboard."""
        phone_number_id = payload.get("phone_number_id")
        if not phone_number_id:
            raise ValueError("phone_number.created payload missing phone_number_id")

        # Cross-organization collision guard, defense in depth alongside
        # the DB's own unique index: if another clinic already owns this
        # number, fail loud rather than silently reassigning it.
        collision = (
            await db.execute(
                select(WhatsappKapsoSettings.clinic_id).where(
                    WhatsappKapsoSettings.phone_number_id == phone_number_id,
                    WhatsappKapsoSettings.clinic_id != row.clinic_id,
                )
            )
        ).scalar_one_or_none()
        if collision:
            raise ValueError(
                f"phone_number_id {phone_number_id} is already owned by clinic {collision}"
            )

        if not settings.KAPSO_WEBHOOK_BASE_URL:
            raise KapsoNotConfiguredError(
                "KAPSO_WEBHOOK_BASE_URL is not configured — cannot auto-register "
                "the number-scoped message webhook for this deployment"
            )

        row.phone_number_id = phone_number_id
        row.business_account_id = payload.get("business_account_id")
        row.display_phone_number = payload.get("display_phone_number")
        # Phase 7: the platform webhook payload itself never carries a
        # business name (confirmed against Kapso's docs, 2026-12-10) —
        # best-effort fetch it from the phone-number listing instead.
        # Never blocks completion: a transient Kapso error here just
        # means the doctor-facing UI shows no business name yet, not
        # that onboarding failed.
        if "verified_name" in payload:
            row.verified_business_name = payload.get("verified_name")
        else:
            row.verified_business_name = await KapsoService._best_effort_verified_name(
                row.kapso_customer_id, phone_number_id
            )

        # Platform administration foundation, Stage 1 (per-clinic webhook
        # secret isolation, 2026-12-10): skip re-registering an already-
        # registered number. Without this, a duplicate/retried
        # phone_number.created completion event (Kapso's own webhook
        # retry, or this function reused by the dropped-webhook
        # reconciliation path) would call create_number_webhook again —
        # Kapso's API creates rather than upserts, so a second call risks
        # a second live registration with a *different* freshly-generated
        # secret, silently orphaning the first. webhook_id existing is
        # the authoritative "already done" signal; it is only ever set
        # right after a successful registration below.
        #
        # Re-lock and recheck immediately before deciding: the caller
        # (process_staged_platform_events) resolves `row` via a plain,
        # unlocked SELECT, so two distinct staged events for the same
        # clinic (a genuinely duplicate delivery under a different event
        # id, or this function reused concurrently by the dropped-webhook
        # reconciliation path) could otherwise both observe
        # `webhook_id is None` and each register a *different* secret —
        # exactly the corruption this fix must not introduce. Mirrors
        # `_reconcile_completed_without_webhook`'s own re-lock-and-
        # recheck discipline. Same session/transaction, same primary
        # key ⇒ SQLAlchemy's identity map returns this same `row`
        # object, now with the lock held and freshly re-read.
        row = (
            await db.execute(
                select(WhatsappKapsoSettings)
                .where(WhatsappKapsoSettings.id == row.id)
                .with_for_update()
                .execution_options(populate_existing=True)
            )
        ).scalar_one()
        if not row.webhook_id:
            webhook_secret = secrets.token_urlsafe(32)
            webhook = await client.create_number_webhook(
                settings.KAPSO_API_KEY,
                phone_number_id,
                url=f"{settings.KAPSO_WEBHOOK_BASE_URL}/api/v1/whatsapp_kapso/webhook",
                secret_key=webhook_secret,
                events=[
                    "whatsapp.message.received",
                    "whatsapp.message.sent",
                    "whatsapp.message.delivered",
                    "whatsapp.message.read",
                    "whatsapp.message.failed",
                ],
            )
            row.webhook_id = webhook.get("id")
            row.webhook_secret_encrypted = encrypt_password(webhook_secret)
        row.connection_status = "connected"
        # The setup link that got this clinic here has served its purpose —
        # clearing it keeps the reconciliation job's query (connection_status
        # == 'pending') from ever needing to consider a connected row, and
        # avoids a dangling reference to a now-'used' link.
        row.setup_link_id = None
        row.setup_link_expires_at = None

    @staticmethod
    async def _on_phone_number_disconnected(
        db: AsyncSession, row: WhatsappKapsoSettings, payload: dict
    ) -> None:
        row.connection_status = "disconnected"
        row.is_active = False

    @staticmethod
    async def _on_phone_number_reconnected(
        db: AsyncSession, row: WhatsappKapsoSettings, payload: dict
    ) -> None:
        row.connection_status = "connected"
        row.is_active = True

    @staticmethod
    async def _on_account_restricted(
        db: AsyncSession, row: WhatsappKapsoSettings, payload: dict
    ) -> None:
        row.connection_status = "error"

    @staticmethod
    async def _on_account_disabled(
        db: AsyncSession, row: WhatsappKapsoSettings, payload: dict
    ) -> None:
        row.connection_status = "error"
        row.is_active = False

    @staticmethod
    async def _on_account_reinstated(
        db: AsyncSession, row: WhatsappKapsoSettings, payload: dict
    ) -> None:
        if row.phone_number_id:
            row.connection_status = "connected"
            row.is_active = True

    @staticmethod
    async def count_dead_lettered_events(db: AsyncSession, clinic_id: UUID) -> dict[str, int]:
        """Counts of this clinic's permanently-failed staged webhook rows.

        "Phase 6 — monitoring" gap flagged (not built) during Phases 1/2:
        a row that exhausts ``max_attempts`` in ``process_staged_platform_events``/
        the inbound-event poller is correctly never retried again, but
        until now nothing surfaced that fact anywhere — a clinic's
        ``phone_number.created`` webhook could dead-letter permanently and
        the clinic would sit silently stuck at ``connection_status=
        'pending'`` with no visible signal for up to 30 days (until
        :meth:`reconcile_pending_onboarding`'s setup-link-expiry sweep
        happens to notice). This is read-only visibility — detection, not
        auto-recovery or alerting/escalation (the latter needs platform
        RBAC to know who to notify, which is the dedicated
        whatsapp-platform-admin worktree's exclusive territory).
        """
        dead_inbound = await db.scalar(
            select(func.count())
            .select_from(WhatsappKapsoInboundEvent)
            .where(
                WhatsappKapsoInboundEvent.clinic_id == clinic_id,
                WhatsappKapsoInboundEvent.status == "failed",
                WhatsappKapsoInboundEvent.attempts >= WhatsappKapsoInboundEvent.max_attempts,
            )
        )
        dead_platform = await db.scalar(
            select(func.count())
            .select_from(WhatsappKapsoPlatformEvent)
            .where(
                WhatsappKapsoPlatformEvent.clinic_id == clinic_id,
                WhatsappKapsoPlatformEvent.status == "failed",
                WhatsappKapsoPlatformEvent.attempts >= WhatsappKapsoPlatformEvent.max_attempts,
            )
        )
        return {
            "dead_lettered_inbound_events": dead_inbound or 0,
            "dead_lettered_platform_events": dead_platform or 0,
        }


#: Platform setting key for how many centrally-managed numbers the current
#: Kapso subscription actually includes (GitHub #389 engineering item 2).
#: Read fresh on every onboarding attempt, no caching — same posture as
#: ``QUOTA_DEFAULT_SETTING_KEY`` below. A platform admin raises this only
#: after actually upgrading the real Kapso plan; this code never purchases
#: or upgrades anything itself, it only ever blocks exceeding whatever
#: number a human already paid for.
CAPACITY_SETTING_KEY = "whatsapp_kapso.dedicated_number_capacity"
#: Matches Kapso's real Free-plan limit (1 connected production number)
#: confirmed against kapso.com/pricing — the safest default for a fresh
#: deployment that hasn't explicitly recorded its actual plan yet.
_DEFAULT_DEDICATED_NUMBER_CAPACITY = 1

#: Platform setting key read by :class:`OrganizationWhatsappQuotaGuard`.
#: A platform admin edits this via ``PUT /platform/whatsapp/quota/default``
#: (Stage 4) — read fresh on every check, no caching, so an edit is live
#: on the very next request with no restart (same "unconditionally
#: DB-backed" posture ``rbac.py`` already committed to post Q.25.4/Q.27).
QUOTA_DEFAULT_SETTING_KEY = "whatsapp_kapso.default_monthly_quota"
#: Used only when no ``PlatformSetting`` row exists yet — the product
#: default before any platform admin has ever touched the setting, not a
#: silently-hardcoded commercial allowance: a platform admin can change
#: it at any time via the key above, and this constant only ever governs
#: the gap between a fresh deployment and that first edit.
_DEFAULT_MONTHLY_ALLOWANCE = 200


class OrganizationWhatsappQuotaGuard:
    """Row-locked organization-level WhatsApp send quota (platform
    administration foundation, Stage 3, 2026-12-10). Mirrors
    ``copilot.service.ClinicBudgetGuard`` exactly — same reasoning, same
    ``SELECT ... FOR UPDATE`` shape: a plain read-then-increment lets two
    concurrent sends for the same organization both pass the check
    before either commits. The lock is held across the Kapso send call
    (the same accepted trade-off Copilot already made for its own
    provider round-trip) so a failed send can be reconciled — not
    counted — inside the same transaction that would have recorded a
    success.

    ``credential_mode='self_managed'`` always returns ``True`` (tracked,
    never enforced) but still increments ``self_managed_messages_used``
    under the same lock, for an accurate, race-free count.
    ``credential_mode='centrally_managed'`` checks the effective limit;
    under the limit, increments ``centrally_managed_messages_used`` and
    returns ``True``; at or over the limit, returns ``False`` WITHOUT
    incrementing (reserve-on-success only — see :meth:`record_failure`).
    ``'unconfigured'`` never reaches this guard at all — the adapter
    already refuses to send with no settings row, same as before this
    stage.
    """

    @staticmethod
    async def _get_or_create_row(
        db: AsyncSession, organization_id: UUID
    ) -> WhatsappOrganizationQuota:
        row = await db.get(WhatsappOrganizationQuota, organization_id, with_for_update=True)
        if row is None:
            row = WhatsappOrganizationQuota(
                organization_id=organization_id,
                period_start=usage_period_start_utc(),
            )
            db.add(row)
            try:
                await db.flush()
            except IntegrityError:
                # Lost a create race against a concurrent first-send for
                # this same organization — the same idiom
                # CopilotSettingsService.get_or_create already uses for
                # the identical shape of race. Re-fetch under the lock
                # this time so the winner's row (and lock) is what we
                # actually use.
                await db.rollback()
                row = await db.get(WhatsappOrganizationQuota, organization_id, with_for_update=True)
                if row is None:
                    raise
        return OrganizationWhatsappQuotaGuard._roll_period(row)

    @staticmethod
    def _roll_period(row: WhatsappOrganizationQuota) -> WhatsappOrganizationQuota:
        """Reset the period's counters when the calendar month has
        changed — lazy-on-read, same shape as
        ``CopilotSettingsService._roll_period``, no cron dependency."""
        first_of_month = usage_period_start_utc()
        if row.period_start != first_of_month:
            row.period_start = first_of_month
            row.centrally_managed_messages_used = 0
            row.self_managed_messages_used = 0
            row.bonus_allowance_this_period = 0
        return row

    @staticmethod
    async def _platform_default_allowance(db: AsyncSession) -> int:
        setting = await db.get(PlatformSetting, QUOTA_DEFAULT_SETTING_KEY)
        if setting is None:
            return _DEFAULT_MONTHLY_ALLOWANCE
        try:
            return int(setting.value["amount"])
        except (KeyError, TypeError, ValueError):
            return _DEFAULT_MONTHLY_ALLOWANCE

    @staticmethod
    async def _effective_limit(db: AsyncSession, row: WhatsappOrganizationQuota) -> int | None:
        """``None`` means unlimited."""
        if row.is_unlimited:
            return None
        base = (
            row.monthly_allowance_override
            if row.monthly_allowance_override is not None
            else await OrganizationWhatsappQuotaGuard._platform_default_allowance(db)
        )
        return base + row.bonus_allowance_this_period

    @staticmethod
    async def check_and_reserve(
        db: AsyncSession, organization_id: UUID, credential_mode: str
    ) -> bool:
        row = await OrganizationWhatsappQuotaGuard._get_or_create_row(db, organization_id)

        if credential_mode == "self_managed":
            row.self_managed_messages_used += 1
            return True

        limit = await OrganizationWhatsappQuotaGuard._effective_limit(db, row)
        if limit is not None and row.centrally_managed_messages_used >= limit:
            return False
        row.centrally_managed_messages_used += 1
        return True

    @staticmethod
    async def record_failure(db: AsyncSession, organization_id: UUID, credential_mode: str) -> None:
        """Called when ``check_and_reserve`` returned ``True`` but the
        Kapso API call itself then failed — decrements the counter it
        just incremented, under the same lock, so a failed send never
        permanently consumes quota it didn't actually use. Kapso doesn't
        bill a rejected/failed send, so neither does this guard."""
        row = await db.get(WhatsappOrganizationQuota, organization_id, with_for_update=True)
        if row is None:
            return
        if credential_mode == "self_managed":
            row.self_managed_messages_used = max(0, row.self_managed_messages_used - 1)
        else:
            row.centrally_managed_messages_used = max(0, row.centrally_managed_messages_used - 1)


class KapsoCapacityAdmin:
    """Platform-admin control + enforcement for how many centrally-managed
    numbers the current Kapso subscription actually includes (GitHub #389
    engineering item 2 — "implement subscription capacity checks and
    prevent unauthorized provisioning"). Mirrors
    :class:`OrganizationWhatsappQuotaAdmin`'s own PlatformSetting +
    PlatformAuditLog shape exactly. This never purchases, upgrades, or
    downgrades anything on Kapso's side — it only ever blocks
    ``onboard_clinic`` from starting a brand-new centrally-managed
    connection once the configured number is already consumed/reserved,
    and reports the current count for the platform-admin UI."""

    @staticmethod
    async def get_platform_capacity(db: AsyncSession) -> int:
        setting = await db.get(PlatformSetting, CAPACITY_SETTING_KEY)
        if setting is None:
            return _DEFAULT_DEDICATED_NUMBER_CAPACITY
        try:
            return int(setting.value["capacity"])
        except (KeyError, TypeError, ValueError):
            return _DEFAULT_DEDICATED_NUMBER_CAPACITY

    @staticmethod
    async def set_platform_capacity(db: AsyncSession, capacity: int, *, actor_user_id: UUID) -> int:
        if capacity < 0:
            raise ValueError("capacity must be >= 0")
        existing = await db.get(PlatformSetting, CAPACITY_SETTING_KEY)
        old_capacity = await KapsoCapacityAdmin.get_platform_capacity(db)
        if existing is None:
            db.add(
                PlatformSetting(
                    key=CAPACITY_SETTING_KEY,
                    value={"capacity": capacity},
                    updated_by_user_id=actor_user_id,
                )
            )
        else:
            existing.value = {"capacity": capacity}
            existing.updated_by_user_id = actor_user_id
        db.add(
            PlatformAuditLog(
                id=uuid4(),
                actor_user_id=actor_user_id,
                action="whatsapp_kapso.capacity.set",
                details={"old": old_capacity, "new": capacity},
            )
        )
        await db.commit()
        return capacity

    @staticmethod
    async def _local_pending_unattached_count(db: AsyncSession) -> int:
        """Local-only reservations invisible to Kapso's own number list:
        a Kapso customer already created for a clinic, but no real Meta
        phone number has attached yet (``phone_number_id IS NULL``).
        Additive to the live count below, never a substitute for it —
        see ``provisioned_or_pending_count``.

        **Found by a genuine two-session concurrency test, not assumed
        correct**: an earlier version of this filter required
        ``connection_status == "pending"`` — but ``onboard_clinic``
        commits right after setting ``kapso_customer_id`` (the point
        where the advisory lock below releases), and
        ``connection_status`` doesn't actually flip to ``"pending"``
        until a LATER commit, after the ``create_setup_link`` call. A
        second transaction racing in between saw ``kapso_customer_id``
        already set but ``connection_status`` still at its default
        (``"unconfigured"``) — missed by the ``"pending"``-only filter —
        and incorrectly proceeded past a capacity=1 check that should
        have blocked it. Both transactions committed a reservation
        before either one reached ``"pending"``. Fixed: count ANY row
        with ``kapso_customer_id`` set and no ``phone_number_id`` yet,
        excluding only the terminal states that genuinely release the
        slot (``disconnected``/``expired``/``error`` — confirmed against
        every value this module's code ever assigns to
        ``connection_status``, grepped directly, not guessed).

        A row that already HAS a ``phone_number_id`` (``connected``, or
        the brief window between ``_on_phone_number_created`` firing and
        ``connection_status`` catching up) is excluded here regardless of
        status — it's already visible in Kapso's own number list by that
        same ``phone_number_id``, so counting it here too would
        double-count one physical number.

        ``credential_mode`` is a derived Python property, not a column
        (see ``WhatsappKapsoSettings.credential_mode``'s own docstring) —
        filter on ``kapso_customer_id IS NOT NULL`` directly, which is
        exactly what that property checks for the ``centrally_managed``
        case, and is mutually exclusive with ``api_key_encrypted`` by the
        table's own ``ck_whatsapp_kapso_settings_single_credential_mode``
        constraint.
        """
        return (
            await db.execute(
                select(func.count())
                .select_from(WhatsappKapsoSettings)
                .where(
                    WhatsappKapsoSettings.kapso_customer_id.is_not(None),
                    WhatsappKapsoSettings.phone_number_id.is_(None),
                    WhatsappKapsoSettings.connection_status.not_in(
                        ("disconnected", "expired", "error")
                    ),
                )
            )
        ).scalar_one()

    @staticmethod
    async def provisioned_or_pending_count(db: AsyncSession) -> int:
        """Authoritative capacity consumption: Kapso's own live,
        project-wide number list — the ground truth — plus local
        in-flight reservations Kapso can't see yet.

        **Root cause this replaces (GitHub #389 live-audit reconciliation,
        2026-12-23)**: the original version of this method counted ONLY
        local ``WhatsappKapsoSettings`` rows. A live Kapso MCP audit found
        a real, Meta-approved production number connected to this exact
        project with **zero** matching local rows — it was connected
        directly against Kapso (dashboard/API) during an earlier live-
        verification session and never reconciled into this app's own
        database. Against that real account, the local-only version of
        this method reported "0 of 1 provisioned" and would have let a
        brand-new onboarding attempt proceed even though the real account
        was already at its Free-plan number limit externally. Counting
        only what Dentisflow's own code happens to know about is provably
        insufficient — Kapso's own number list is the one source that
        cannot drift from reality, so it is now the primary source, not a
        fallback.

        Three sources, combined without double counting:
        1. Kapso's own ``list_all_phone_numbers`` (project-wide,
           unscoped) — every entry with ``kind == "production"`` consumes
           a real plan slot. ``kind == "sandbox"`` (the shared test
           number every Kapso project gets) is excluded by construction:
           it is never a connected, plan-counted number — confirmed via
           Kapso's own live project data (the sandbox entry's
           ``customer_id``/``status`` are both null, distinct from any
           real connected number).
        2. Local ``pending`` rows with no ``phone_number_id`` yet
           (:meth:`_local_pending_unattached_count`) — additive, since
           these are invisible to #1 until a real number attaches.
        3. A local row's own ``phone_number_id``, if set, is NEVER added
           on top of #1 — it is already counted there by construction
           (the same physical number), which is exactly why
           :meth:`_local_pending_unattached_count` filters to
           ``phone_number_id IS NULL`` only.

        **Fails closed, never silently available**: if the live Kapso
        call fails for any reason (timeout, 5xx, rate limit, auth,
        transport error — ``client.KapsoError``, including the
        ``KapsoRateLimitedError`` subclass), this re-raises rather than
        falling back to the local-only count, which has already been
        proven to under-report real capacity. The caller
        (``onboard_clinic``) must treat that as "capacity could not be
        verified" and refuse to proceed — never as "capacity available."
        """
        live_numbers = await client.list_all_phone_numbers(settings.KAPSO_API_KEY)
        live_production_count = sum(1 for n in live_numbers if n.get("kind") == "production")
        local_pending_unattached = await KapsoCapacityAdmin._local_pending_unattached_count(db)
        return live_production_count + local_pending_unattached


class OrganizationWhatsappQuotaAdmin:
    """Read/write operations behind the platform-admin WhatsApp-quota
    endpoints (``platform.whatsapp_quota.*``/``platform.whatsapp_usage.read``)
    — deliberately separate from :class:`OrganizationWhatsappQuotaGuard`,
    which only ever enforces; this class only ever reports/administers.
    Every write here commits its own transaction and records a
    :class:`PlatformAuditLog` row — these are called directly from
    ``router.py``, not from inside another transaction's scope."""

    @staticmethod
    async def get_platform_default(db: AsyncSession) -> int:
        return await OrganizationWhatsappQuotaGuard._platform_default_allowance(db)

    @staticmethod
    async def set_platform_default(db: AsyncSession, amount: int, *, actor_user_id: UUID) -> int:
        existing = await db.get(PlatformSetting, QUOTA_DEFAULT_SETTING_KEY)
        old_amount = await OrganizationWhatsappQuotaGuard._platform_default_allowance(db)
        if existing is None:
            db.add(
                PlatformSetting(
                    key=QUOTA_DEFAULT_SETTING_KEY,
                    value={"amount": amount},
                    updated_by_user_id=actor_user_id,
                )
            )
        else:
            existing.value = {"amount": amount}
            existing.updated_by_user_id = actor_user_id
        db.add(
            PlatformAuditLog(
                id=uuid4(),
                actor_user_id=actor_user_id,
                action="whatsapp_quota.default.set",
                details={"old": old_amount, "new": amount},
            )
        )
        await db.commit()
        return amount

    @staticmethod
    async def list_organizations(
        db: AsyncSession,
    ) -> list[tuple[Organization, WhatsappOrganizationQuota | None]]:
        rows = (
            await db.execute(
                select(Organization, WhatsappOrganizationQuota).outerjoin(
                    WhatsappOrganizationQuota,
                    WhatsappOrganizationQuota.organization_id == Organization.id,
                )
            )
        ).all()
        return [(org, quota) for org, quota in rows]

    @staticmethod
    async def effective_allowance_for_display(
        db: AsyncSession, quota: WhatsappOrganizationQuota | None
    ) -> int | None:
        """``None`` means unlimited. A ``None`` ``quota`` row (never
        created — this organization has never sent a centrally-managed
        message) reports the current platform default, matching what
        ``check_and_reserve`` would actually apply on its first send.
        Read-only — never creates a row, unlike :meth:`OrganizationWhatsappQuotaGuard
        .admin_view`, so the bulk listing endpoint stays side-effect-free."""
        if quota is None:
            return await OrganizationWhatsappQuotaGuard._platform_default_allowance(db)
        if quota.is_unlimited:
            return None
        base = (
            quota.monthly_allowance_override
            if quota.monthly_allowance_override is not None
            else await OrganizationWhatsappQuotaGuard._platform_default_allowance(db)
        )
        return base + quota.bonus_allowance_this_period

    @staticmethod
    async def usage_totals(db: AsyncSession) -> dict:
        rows = (await db.execute(select(WhatsappOrganizationQuota))).scalars().all()
        total_central = sum(r.centrally_managed_messages_used for r in rows)
        total_self = sum(r.self_managed_messages_used for r in rows)
        with_usage = sum(1 for r in rows if r.centrally_managed_messages_used > 0)
        period_start = rows[0].period_start if rows else usage_period_start_utc()
        return {
            "period_start": period_start,
            "total_centrally_managed_messages_used": total_central,
            "total_self_managed_messages_used": total_self,
            "organizations_with_usage": with_usage,
        }

    @staticmethod
    async def clinic_view(db: AsyncSession, organization_id: UUID) -> dict:
        """``GET /whatsapp_kapso/quota``'s own data — the caller's own
        organization's current allowance/usage, no platform permission
        needed (design §9.4). Goes through the same lazy-create/rollover
        path a real send would (``OrganizationWhatsappQuotaGuard
        ._get_or_create_row``) so this never shows a stale pre-rollover
        count. Commits — the lazy-create is a real write, same as any
        other first-read-creates-a-row shape in this codebase
        (``CopilotSettingsService.get_or_create``)."""
        row = await OrganizationWhatsappQuotaGuard._get_or_create_row(db, organization_id)
        limit = await OrganizationWhatsappQuotaGuard._effective_limit(db, row)
        remaining = None if limit is None else max(0, limit - row.centrally_managed_messages_used)
        await db.commit()
        return {
            "organization_id": organization_id,
            "is_unlimited": row.is_unlimited,
            "allowance": limit,
            "used": row.centrally_managed_messages_used,
            "remaining": remaining,
            "period_start": row.period_start,
        }

    @staticmethod
    async def set_organization_override(
        db: AsyncSession,
        organization_id: UUID,
        *,
        monthly_allowance_override: int | None,
        is_unlimited: bool | None,
        bonus_allowance_this_period: int | None,
        set_fields: set[str],
        actor_user_id: UUID,
    ) -> WhatsappOrganizationQuota:
        """Apply a platform admin's edit to one organization's quota row
        (lazy-creating it if this is the first override ever set),
        writing a ``PlatformAuditLog`` row with before/after values in
        the same transaction — the concrete mechanism behind "auditable
        administrative allowance changes." Only fields actually present
        in ``set_fields`` (the request's own ``model_fields_set``) are
        changed — ``monthly_allowance_override: null`` explicitly clears
        an override back to the platform default, distinct from "field
        omitted, leave unchanged.\""""
        row = await OrganizationWhatsappQuotaGuard._get_or_create_row(db, organization_id)
        before = {
            "monthly_allowance_override": row.monthly_allowance_override,
            "is_unlimited": row.is_unlimited,
            "bonus_allowance_this_period": row.bonus_allowance_this_period,
        }
        if "monthly_allowance_override" in set_fields:
            row.monthly_allowance_override = monthly_allowance_override
        if "is_unlimited" in set_fields:
            row.is_unlimited = bool(is_unlimited)
        if "bonus_allowance_this_period" in set_fields:
            row.bonus_allowance_this_period = bonus_allowance_this_period or 0
        after = {
            "monthly_allowance_override": row.monthly_allowance_override,
            "is_unlimited": row.is_unlimited,
            "bonus_allowance_this_period": row.bonus_allowance_this_period,
        }
        db.add(
            PlatformAuditLog(
                id=uuid4(),
                actor_user_id=actor_user_id,
                action="whatsapp_quota.organization.set",
                target_organization_id=organization_id,
                details={"before": before, "after": after},
            )
        )
        await db.commit()
        await db.refresh(row)
        return row


class RealOrganizationQuotaProvider:
    """The real ``OrganizationQuotaEligibilityProvider`` implementation
    (platform administration foundation, Stage 4) — registered into
    ``readiness.organization_quota_provider_registry`` from this
    module's own ``on_activate()``, closing the seam Phase 2 left
    inert. Deliberately read-only: no ``FOR UPDATE`` lock and no
    lazy-create — a readiness/connection poll must never contend with,
    or itself create rows ahead of, a real send's own row lock in
    :class:`OrganizationWhatsappQuotaGuard`. Read fresh on every call,
    no caching — the same "unconditionally DB-backed" posture
    ``rbac.py`` already committed to, for the identical reason.

    ``credential_mode`` (resolved by the caller from the clinic's own
    ``WhatsappKapsoSettings.credential_mode``, since the registry's own
    ``organization_id``-only interface has no clinic context) decides
    applicability: a ``self_managed``/``unconfigured`` connection is
    never gated by this allowance at all — reporting anything but
    ``not_applicable`` for one would let a single organization-wide
    ``BLOCKED`` state incorrectly stop a self-managed clinic's sends
    too, since ``readiness._rollup`` treats ``organization_quota ==
    BLOCKED`` as an unconditional blocker, by design, for whichever
    clinic happens to be asking.
    """

    async def check(
        self, db: AsyncSession, organization_id: UUID, credential_mode: str
    ) -> DimensionStatus:
        from .readiness import DimensionStatus, ReadinessState

        if credential_mode != "centrally_managed":
            return DimensionStatus(
                ReadinessState.NOT_APPLICABLE,
                f"Organization-level WhatsApp quota enforcement does not apply to a "
                f"{credential_mode} connection — only centrally-managed sends are ever "
                "counted against an organization's allowance.",
            )

        now = datetime.now(UTC)
        row = await db.get(WhatsappOrganizationQuota, organization_id)
        if row is None:
            return DimensionStatus(
                ReadinessState.VERIFIED,
                "This organization has never sent a centrally-managed message yet — "
                "the full platform-default allowance is available.",
                evidence_at=now,
            )

        first_of_month = now.date().replace(day=1)
        still_current_period = row.period_start == first_of_month
        used = row.centrally_managed_messages_used if still_current_period else 0
        if row.is_unlimited:
            limit = None
        else:
            base = (
                row.monthly_allowance_override
                if row.monthly_allowance_override is not None
                else await OrganizationWhatsappQuotaGuard._platform_default_allowance(db)
            )
            bonus = row.bonus_allowance_this_period if still_current_period else 0
            limit = base + bonus

        if limit is not None and used >= limit:
            return DimensionStatus(
                ReadinessState.BLOCKED,
                f"Organization's centrally-managed WhatsApp allowance is exhausted "
                f"({used}/{limit} this period).",
                evidence_at=now,
            )
        return DimensionStatus(
            ReadinessState.VERIFIED,
            "Organization has remaining centrally-managed WhatsApp allowance "
            f"({used}/{limit if limit is not None else 'unlimited'} used this period).",
            evidence_at=now,
        )


class KapsoProviderUsageService:
    """GitHub #38 (DF-37): reconcile this deployment's own locally-
    incremented WhatsApp counters against Kapso's real, Meta-billed
    usage for a clinic's own WABA.

    **Centrally-managed clinics only.** Confirmed against Kapso's own
    current API reference (2026-12-22) that
    ``GET /platform/v1/whatsapp/accounts/{waba_id}/usage`` exists and
    reports real billed usage per WABA — correcting this module's own
    earlier claim (``CLAUDE.md``'s "Known gaps" section, written during
    Phase 2/3) that "Kapso's managed billing doesn't expose per-customer
    spend." That claim is now stale; left in place with a dated
    correction rather than silently rewritten, per this module's own
    documentation conventions. Every ``KAPSO_PLATFORM_BASE`` call is
    authenticated with the central ``KAPSO_API_KEY`` (see ``client.py``'s
    own module docstring) — a self-managed clinic owns its own separate
    Kapso project, which that key has no visibility into at all, so
    reconciliation is reported as unavailable for that credential mode
    rather than attempted.
    """

    @staticmethod
    async def refresh(db: AsyncSession, clinic_id: UUID) -> WhatsappKapsoSettings:
        """Live-check Kapso's own usage endpoint for this clinic's WABA
        over the current calendar month so far, and cache the result.

        Never fabricates a number: on any failure (not centrally
        managed, no WABA on record yet, auth rejected, network/shape
        error) only ``provider_usage_sync_error`` changes — the numeric
        fields and ``provider_usage_synced_at`` (last *successful* sync)
        are left exactly as they were, same convention as
        ``copilot.service.ClinicBudgetGuard``'s sibling
        ``refresh_provider_usage``.
        """
        row = await KapsoService.get_settings(db, clinic_id)
        if row is None:
            raise ValueError(f"No whatsapp_kapso settings row for clinic {clinic_id}")

        if row.credential_mode != "centrally_managed":
            row.provider_usage_sync_error = (
                "Provider-reported usage reconciliation is only available for a "
                "centrally-managed (Dentisflow-hosted) WhatsApp connection — a "
                "self-managed clinic's own Kapso project is not visible to this "
                "deployment's platform key."
            )
            await db.flush()
            return row

        if not row.business_account_id:
            row.provider_usage_sync_error = (
                "No WhatsApp Business Account on record yet for this clinic — "
                "connect a number before usage can be reconciled."
            )
            await db.flush()
            return row

        period_start = datetime.combine(usage_period_start_utc(), datetime.min.time(), tzinfo=UTC)
        now = datetime.now(UTC)

        try:
            data = await client.get_waba_usage(
                settings.KAPSO_API_KEY,
                row.business_account_id,
                start_time=period_start.isoformat(),
                end_time=now.isoformat(),
            )
        except client.KapsoError as exc:
            row.provider_usage_sync_error = f"Kapso usage check failed: {exc}"
            await db.flush()
            return row

        messaging = next(
            (b for b in (data.get("breakdown") or []) if b.get("usage_kind") == "messaging"),
            {},
        )
        row.provider_usage_billable_messages = messaging.get("billable_messages") or 0
        row.provider_usage_charge_micro_usd = (data.get("totals") or {}).get(
            "customer_charge_micro_usd"
        ) or 0
        row.provider_usage_period_start = period_start
        row.provider_usage_period_end = now
        row.provider_usage_synced_at = now
        row.provider_usage_sync_error = None
        await db.flush()
        return row


_PLATFORM_EVENT_HANDLERS = {
    "whatsapp.phone_number.created": KapsoService._on_phone_number_created,
    "whatsapp.phone_number.disconnected": KapsoService._on_phone_number_disconnected,
    "whatsapp.phone_number.reconnected": KapsoService._on_phone_number_reconnected,
    "whatsapp.account.disabled": KapsoService._on_account_disabled,
    "whatsapp.account.restricted": KapsoService._on_account_restricted,
    "whatsapp.account.reinstated": KapsoService._on_account_reinstated,
    # whatsapp.account.violation deliberately has no automatic state change
    # — it's a policy warning, not necessarily a loss of service; recorded
    # via the staged row itself (event_type, raw_body) for operator review,
    # never silently auto-escalated to 'error'.
}
