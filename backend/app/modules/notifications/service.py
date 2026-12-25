"""Notifications module business logic."""

import logging
from datetime import UTC, datetime, timedelta
from uuid import UUID

from sqlalchemy import and_, func, or_, select, text, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings as app_settings
from app.core.email import EmailResult, email_service
from app.core.i18n_names import catalog_name

from .channels import channel_registry
from .email_template_catalog import EMAIL_LOCALES, EMAIL_TEMPLATE_KEYS
from .models import (
    ClinicNotificationSettings,
    ClinicSmtpSettings,
    CommunicationMessage,
    NotificationPreference,
    NotificationTemplate,
    NotificationTemplateVersion,
)

# Default locale used for patient-facing communications when neither a
# clinic preference nor a patient preference is set.
#
# Corrected 2026-12-19: this was "es", on the stale assumption that
# Spain was the project's primary user base. Root CLAUDE.md's own
# standing correction ("Default UI language is English, not Spanish")
# already applies this project-wide for UI copy; budget's PDF locale
# fallback was independently fixed the same way for issue #485
# ("English is the fallback for a locale we have not translated yet").
# This constant was the one place that correction never reached —
# a clinic with no `communication_language` set defaulted every
# patient-facing email to Spanish regardless of the clinic's actual
# locale. English is the correct default absent any clinic/patient
# preference; the clinic's own setting (read above this constant in
# the resolution order) always wins when present.
DEFAULT_COMMUNICATION_LOCALE = "en"

# Locale strings for NotificationService.test_email_connection (GitHub #31,
# DF-30 · A1c-L). Same per-locale-dict shape as payments.receipt._LABELS.
_TEST_CONNECTION_COPY: dict[str, dict[str, str]] = {
    "es": {
        "subject": "Test de conexión de email",
        "heading": "¡Conexión exitosa!",
        "intro": "Este es un email de prueba de {product}.",
        "body": "Si has recibido este mensaje, la configuración de email está funcionando correctamente.",
        "footer": "Enviado desde {product}",
    },
    "en": {
        "subject": "Email connection test",
        "heading": "Connection successful!",
        "intro": "This is a test email from {product}.",
        "body": "If you received this message, your email configuration is working correctly.",
        "footer": "Sent from {product}",
    },
    "fr": {
        "subject": "Test de connexion email",
        "heading": "Connexion réussie !",
        "intro": "Ceci est un email de test de {product}.",
        "body": "Si vous avez reçu ce message, la configuration de l'email fonctionne correctement.",
        "footer": "Envoyé depuis {product}",
    },
    "ar": {
        "subject": "اختبار اتصال البريد الإلكتروني",
        "heading": "تم الاتصال بنجاح!",
        "intro": "هذه رسالة بريد إلكتروني تجريبية من {product}.",
        "body": "إذا تلقيت هذه الرسالة، فإن إعدادات البريد الإلكتروني تعمل بشكل صحيح.",
        "footer": "تم الإرسال من {product}",
    },
}


async def resolve_clinic_communication_locale(
    db: AsyncSession,
    clinic_id: UUID,
) -> str:
    """Read ``clinics.settings.communication_language`` for the given
    clinic. Falls back to :data:`DEFAULT_COMMUNICATION_LOCALE` when the
    clinic row is missing or the key isn't set.

    Used as the default locale for outbound communications — patient
    preferences (``NotificationPreference.preferred_locale``) override
    when present.
    """
    row = (
        await db.execute(
            text("SELECT settings FROM clinics WHERE id = :id"),
            {"id": clinic_id},
        )
    ).first()
    if not row:
        return DEFAULT_COMMUNICATION_LOCALE
    settings = row.settings or {}
    lang = settings.get("communication_language") if isinstance(settings, dict) else None
    return lang or DEFAULT_COMMUNICATION_LOCALE


def safe_internal_destination(path: str | None) -> str | None:
    """Normalize a notification's click-through target to a genuinely
    internal app route, or ``None`` if it isn't one.

    Staff-push-infra follow-up (GitHub #59): a push payload's
    ``destination_path`` is attacker-adjacent — it rides in a browser
    push message and is read back by the service worker's
    ``notificationclick`` handler to decide where to navigate. A caller
    passing a scheme-qualified or protocol-relative value (``https://
    evil.example``, ``//evil.example``) must never reach the payload,
    or a compromised/careless handler could turn an arrival alert into
    an open redirect. Only a path starting with exactly one ``/`` is
    accepted; everything else (including empty/whitespace) is dropped.
    Possessing a valid path here is still never authorization by
    itself — the destination route re-checks access the normal way once
    loaded (the frontend never trusts the payload for that).
    """
    if not path or not path.startswith("/") or path.startswith("//"):
        return None
    return path


logger = logging.getLogger(__name__)


class NotificationService:
    """Service for managing notifications and sending emails."""

    # ========================================================================
    # Email Template Management
    # ========================================================================

    @staticmethod
    def _row_to_dict(row: NotificationTemplate) -> dict:
        return {
            "id": row.id,
            "clinic_id": row.clinic_id,
            "channel": row.channel,
            "template_key": row.template_key,
            "locale": row.locale,
            "subject": row.subject,
            "body_html": row.body_html,
            "body_text": row.body_text,
            "provider_template_name": row.provider_template_name,
            "variables": row.variables,
            "description": row.description,
            "is_active": row.is_active,
            "is_system": row.is_system,
            "status": row.status,
            "required_variables": row.required_variables,
            "trigger_event": row.trigger_event,
            "source": "override" if row.clinic_id is not None else "db_system",
            "created_at": row.created_at,
            "updated_at": row.updated_at,
        }

    @staticmethod
    def _virtual_email_entry(template_key: str, locale: str) -> dict:
        """A catalog entry for an (email) template key/locale with no DB
        row at all -- the Communications Repair Program Stage 1 fix for
        the admin UI showing nothing for email (it only ever queried
        ``notification_templates``, which has zero email rows today).
        ``body_html``/``body_text`` carry the real file's literal source
        (not a rendered preview) so editing one seeds the override with
        actual content instead of a blank form.
        """
        return {
            "id": None,
            "clinic_id": None,
            "channel": "email",
            "template_key": template_key,
            "locale": locale,
            "subject": email_service.render_default_subject(template_key, locale),
            "body_html": email_service.read_source(template_key, locale, "html"),
            "body_text": email_service.read_source(template_key, locale, "txt"),
            "provider_template_name": None,
            "variables": None,
            "description": None,
            "is_active": True,
            "is_system": True,
            "status": "published",
            "required_variables": None,
            "trigger_event": None,
            "source": "file",
            "created_at": None,
            "updated_at": None,
        }

    @staticmethod
    async def list_templates(
        db: AsyncSession,
        clinic_id: UUID,
        page: int = 1,
        page_size: int = 20,
        locale: str | None = None,
        include_system: bool = True,
        channel: str = "email",
    ) -> tuple[list[dict], int]:
        """List templates for a clinic.

        For ``channel="email"`` (the admin Email Templates page -- its
        only caller) this is the Stage 1 authoritative catalog: every one
        of the 22 known template keys, for each of the 3 supported
        locales (``email_template_catalog.EMAIL_LOCALES``), always
        appears -- backed by a clinic override or a system DB row when
        one exists, and by the real file content otherwise. A caller
        asking for a locale outside that set still sees any real DB rows
        that happen to exist for it (there are none today), just no
        virtual entries synthesized for it.

        Any other channel (today: none use this function -- WhatsApp's
        own provider-template rows are managed through
        ``upsert_provider_template``/the whatsapp_kapso module's own
        router, never this one) falls back to the original plain-DB-query
        behavior, unchanged, so a future caller for a different channel
        is not silently handed email-shaped virtual rows.
        """
        conditions = [NotificationTemplate.channel == channel]
        if include_system:
            conditions.append(
                (NotificationTemplate.clinic_id == clinic_id)
                | (NotificationTemplate.clinic_id.is_(None))
            )
        else:
            conditions.append(NotificationTemplate.clinic_id == clinic_id)
        if locale:
            conditions.append(NotificationTemplate.locale == locale)

        query = select(NotificationTemplate)
        for condition in conditions:
            query = query.where(condition)
        rows = list((await db.execute(query)).scalars().all())

        if channel != "email":
            total = len(rows)
            paged = rows[(page - 1) * page_size : (page - 1) * page_size + page_size]
            return [NotificationService._row_to_dict(t) for t in paged], total

        by_key_locale: dict[tuple[str, str], NotificationTemplate] = {}
        for row in rows:
            existing = by_key_locale.get((row.template_key, row.locale))
            # A clinic-owned override always wins over a system row for
            # the same (key, locale) -- matches get_template's own
            # clinic-specific-before-system precedence.
            if existing is None or (existing.clinic_id is None and row.clinic_id is not None):
                by_key_locale[(row.template_key, row.locale)] = row

        catalog: dict[tuple[str, str], dict] = {
            key_locale: NotificationService._row_to_dict(row)
            for key_locale, row in by_key_locale.items()
        }
        for key in EMAIL_TEMPLATE_KEYS:
            for loc in EMAIL_LOCALES:
                if locale and loc != locale:
                    continue
                if (key, loc) not in catalog:
                    catalog[(key, loc)] = NotificationService._virtual_email_entry(key, loc)

        items = sorted(catalog.values(), key=lambda d: (d["template_key"], d["locale"]))
        total = len(items)
        paged = items[(page - 1) * page_size : (page - 1) * page_size + page_size]
        return paged, total

    @staticmethod
    async def get_template(
        db: AsyncSession,
        clinic_id: UUID,
        template_key: str,
        locale: str = "es",
        channel: str = "email",
    ) -> NotificationTemplate | None:
        """Get a template by key, locale and channel.

        Priority: clinic-specific > system template.

        GitHub #155: also requires ``status == "published"`` — a draft
        (a brand-new custom template an admin is still authoring) must
        never be picked up for a real send. Every pre-#155 row defaults
        to "published" (model + migration backfill), so this is a no-op
        for every existing override/system template.
        """
        # First try clinic-specific
        result = await db.execute(
            select(NotificationTemplate).where(
                NotificationTemplate.clinic_id == clinic_id,
                NotificationTemplate.template_key == template_key,
                NotificationTemplate.locale == locale,
                NotificationTemplate.channel == channel,
                NotificationTemplate.is_active == True,  # noqa: E712
                NotificationTemplate.status == "published",
            )
        )
        template = result.scalar_one_or_none()
        if template:
            return template

        # Fallback to system template
        result = await db.execute(
            select(NotificationTemplate).where(
                NotificationTemplate.clinic_id.is_(None),
                NotificationTemplate.template_key == template_key,
                NotificationTemplate.locale == locale,
                NotificationTemplate.channel == channel,
                NotificationTemplate.is_active == True,  # noqa: E712
                NotificationTemplate.status == "published",
            )
        )
        return result.scalar_one_or_none()

    @staticmethod
    async def get_template_by_id(
        db: AsyncSession,
        clinic_id: UUID,
        template_id: UUID,
    ) -> NotificationTemplate | None:
        """Get a template by ID."""
        result = await db.execute(
            select(NotificationTemplate).where(
                NotificationTemplate.id == template_id,
                (NotificationTemplate.clinic_id == clinic_id)
                | (NotificationTemplate.clinic_id.is_(None)),
            )
        )
        return result.scalar_one_or_none()

    @staticmethod
    def validate_required_variables(
        template_key: str, locale: str, body_html: str | None, subject: str | None
    ) -> list[str]:
        """Missing required-variable names, or ``[]`` if none are missing.

        Only meaningful for an (email) key/locale this program's catalog
        actually covers (``EMAIL_LOCALES``) -- ``required_variables``
        introspects the real file template, so there is nothing to check
        a customization against outside that set, and this returns ``[]``
        (not an error) rather than block a locale Stage 1 was never
        scoped to validate.

        A substring check against the rendered ``{{ name }}``/
        ``{{name}}`` spelling is a deliberately simple proxy for "this
        override actually uses the variable" -- exact re-parsing of the
        clinic's own edited Jinja would duplicate ``required_variables``
        itself; this just needs to catch the real failure mode (an admin
        deletes a line referencing ``{{ patient_name }}`` and the
        rendered email quietly addresses no one).
        """
        if locale not in EMAIL_LOCALES:
            return []
        required = email_service.required_variables(template_key, locale)
        if not required:
            return []
        haystack = (body_html or "") + (subject or "")
        return sorted(
            name
            for name in required
            if f"{{{{ {name}" not in haystack and f"{{{{{name}" not in haystack
        )

    @staticmethod
    def validate_custom_variable_schema(
        required_variables: list[str] | None,
        subject: str | None,
        body_html: str | None,
        body_text: str | None,
    ) -> list[str]:
        """Undeclared variable names a custom (non-catalog) template's own
        content actually references but its declared ``required_variables``
        schema doesn't list (GitHub #155) — a typed, AST-based check (via
        ``EmailService.required_variables_from_source``), not the
        substring proxy ``validate_required_variables`` above uses (that
        one only ever works for a catalog key with a real file to
        introspect; a custom key has no file at all).

        The declared schema is the *complete* allow-list — anything the
        template references outside it is flagged, so an admin either
        adds the variable to the schema or removes it from the template,
        rather than shipping a template that silently renders a variable
        no caller will ever supply.
        """
        referenced = email_service.required_variables_from_source(subject, body_html, body_text)
        declared = set(required_variables or [])
        return sorted(referenced - declared)

    @staticmethod
    def _validate_for_activation(
        template_key: str,
        locale: str,
        channel: str,
        body_html: str | None,
        body_text: str | None,
        subject: str | None,
        required_variables: list[str] | None,
    ) -> None:
        """Shared by create/update/publish — raises ``ValueError`` if this
        content isn't safe to go live. Catalog keys get the existing
        substring check against the real file's own required variables;
        a custom (non-catalog) key gets the new, typed, AST-based check
        against its own declared schema instead (GitHub #155) — the two
        are mutually exclusive by construction (a catalog key already has
        a file-derived schema and never needs an admin-declared one)."""
        if channel != "email":
            return
        if template_key in EMAIL_TEMPLATE_KEYS:
            missing = NotificationService.validate_required_variables(
                template_key, locale, body_html, subject
            )
            if missing:
                raise ValueError(
                    f"Cannot activate template: missing required variable(s): {', '.join(missing)}"
                )
        else:
            undeclared = NotificationService.validate_custom_variable_schema(
                required_variables, subject, body_html, body_text
            )
            if undeclared:
                raise ValueError(
                    "Cannot activate template: references undeclared variable(s) "
                    f"not in its own required_variables schema: {', '.join(undeclared)}"
                )

    @staticmethod
    def _snapshot_version(
        db: AsyncSession, template: NotificationTemplate, created_by_user_id: UUID | None
    ) -> None:
        """One append-only content snapshot (GitHub #155) — call with the
        content *about to be in effect* (the new state on create/duplicate,
        the pre-change state right before applying an update so the prior
        content is recoverable)."""
        db.add(
            NotificationTemplateVersion(
                template_id=template.id,
                subject=template.subject,
                body_html=template.body_html,
                body_text=template.body_text,
                description=template.description,
                required_variables=template.required_variables,
                created_by_user_id=created_by_user_id,
            )
        )

    @staticmethod
    async def create_template(
        db: AsyncSession,
        clinic_id: UUID,
        data: dict,
        created_by_user_id: UUID | None = None,
    ) -> NotificationTemplate:
        """Create a new email template for a clinic.

        ``data["status"]`` defaults to "published" (the model's own
        column default) when omitted — the existing "override a system
        template" edit flow never sets it and must keep creating a live
        row immediately. The new "New"/"Duplicate" actions explicitly
        pass ``status="draft"``, in which case activation validation is
        skipped entirely (nothing can send a draft yet; forcing a fully
        valid draft from the first keystroke defeats the point of
        drafting) — it's enforced for real at publish time instead, by
        ``publish_template`` below.

        ``data`` arrives from ``EmailTemplateCreate.model_dump()`` — a
        plain (non-``exclude_none``) dump, so a field the client never
        mentioned is present as an explicit ``None``, not absent. A
        bare ``data.get("status", "published")`` would never see that
        default, since ``.get``'s fallback only fires on a genuinely
        *missing* key — an explicit ``None`` short-circuits it to
        ``None == "published"`` (always false), silently skipping
        activation validation for every normal override-creation call
        that never mentions ``status`` at all. Normalizing it before
        anything else closes that, and also means the ORM constructor
        below never passes an explicit ``status=None`` that would
        override the column's own "published" default the same way.
        """
        if data.get("status") is None:
            data["status"] = "published"

        if data["status"] == "published" and data.get("is_active", True):
            NotificationService._validate_for_activation(
                data["template_key"],
                data["locale"],
                data.get("channel", "email"),
                data.get("body_html"),
                data.get("body_text"),
                data.get("subject"),
                data.get("required_variables"),
            )

        template = NotificationTemplate(
            clinic_id=clinic_id,
            is_system=False,
            **data,
        )
        db.add(template)
        await db.flush()
        NotificationService._snapshot_version(db, template, created_by_user_id)
        await db.commit()
        await db.refresh(template)
        return template

    @staticmethod
    async def update_template(
        db: AsyncSession,
        template: NotificationTemplate,
        data: dict,
        created_by_user_id: UUID | None = None,
    ) -> NotificationTemplate:
        """Update an email template."""
        if template.is_system:
            raise ValueError("Cannot modify system templates")

        merged = {
            "body_html": template.body_html,
            "body_text": template.body_text,
            "subject": template.subject,
            "is_active": template.is_active,
            "required_variables": template.required_variables,
            "status": template.status,
            **{k: v for k, v in data.items() if v is not None},
        }
        if merged["status"] == "published" and merged["is_active"]:
            NotificationService._validate_for_activation(
                template.template_key,
                template.locale,
                template.channel,
                merged["body_html"],
                merged["body_text"],
                merged["subject"],
                merged["required_variables"],
            )

        content_changed = any(
            data.get(field) is not None and data[field] != getattr(template, field)
            for field in ("subject", "body_html", "body_text", "description", "required_variables")
        )
        if content_changed:
            # Snapshot the state as it was *before* this update -- the
            # point of a version history is recovering what it used to
            # say, not re-recording what it's about to become (the live
            # row itself already is that).
            NotificationService._snapshot_version(db, template, created_by_user_id)

        for key, value in data.items():
            if value is not None:
                setattr(template, key, value)

        await db.commit()
        await db.refresh(template)
        return template

    @staticmethod
    async def delete_template(
        db: AsyncSession,
        template: NotificationTemplate,
    ) -> None:
        """Delete an email template."""
        if template.is_system:
            raise ValueError("Cannot delete system templates")

        await db.delete(template)
        await db.commit()

    @staticmethod
    async def duplicate_template(
        db: AsyncSession,
        clinic_id: UUID,
        source: NotificationTemplate,
        new_template_key: str | None = None,
        new_locale: str | None = None,
        created_by_user_id: UUID | None = None,
    ) -> NotificationTemplate:
        """Copy a template's content into a new row (GitHub #155's
        "Duplicate" action) — a new ``template_key`` and/or ``locale``
        must be given (the unique constraint on
        (clinic_id, template_key, locale, channel) otherwise forbids an
        exact in-place copy). Common real use: duplicating an existing
        locale's content to seed a new one, or branching a custom
        template under a related key. Always starts as a draft,
        regardless of the source's own status — a duplicate is a new
        authoring act, never an instant republish of someone else's
        content.
        """
        if new_template_key is None and new_locale is None:
            raise ValueError("duplicate requires a new template_key and/or locale")
        target_key = new_template_key or source.template_key
        target_locale = new_locale or source.locale
        if target_key == source.template_key and target_locale == source.locale:
            raise ValueError("duplicate target must differ from the source (key or locale)")

        existing = await db.execute(
            select(NotificationTemplate).where(
                NotificationTemplate.clinic_id == clinic_id,
                NotificationTemplate.template_key == target_key,
                NotificationTemplate.locale == target_locale,
                NotificationTemplate.channel == source.channel,
            )
        )
        if existing.scalar_one_or_none() is not None:
            raise ValueError(
                f"a template already exists for ({target_key}, {target_locale}, {source.channel})"
            )

        duplicate = NotificationTemplate(
            clinic_id=clinic_id,
            is_system=False,
            status="draft",
            channel=source.channel,
            template_key=target_key,
            locale=target_locale,
            subject=source.subject,
            body_html=source.body_html,
            body_text=source.body_text,
            description=source.description,
            required_variables=source.required_variables,
            trigger_event=source.trigger_event,
        )
        db.add(duplicate)
        await db.flush()
        NotificationService._snapshot_version(db, duplicate, created_by_user_id)
        await db.commit()
        await db.refresh(duplicate)
        return duplicate

    @staticmethod
    async def publish_template(
        db: AsyncSession,
        clinic_id: UUID,
        template: NotificationTemplate,
    ) -> NotificationTemplate:
        """Move a draft (or a previously archived template) to
        "published" — the one place draft content is actually validated
        against activation rules, since authoring a draft deliberately
        skips that check (see ``create_template``'s own docstring)."""
        if template.is_system:
            raise ValueError("Cannot modify system templates")
        if template.clinic_id != clinic_id:
            raise LookupError("Template not found")

        NotificationService._validate_for_activation(
            template.template_key,
            template.locale,
            template.channel,
            template.body_html,
            template.body_text,
            template.subject,
            template.required_variables,
        )
        template.status = "published"
        await db.commit()
        await db.refresh(template)
        return template

    @staticmethod
    async def archive_template(
        db: AsyncSession,
        clinic_id: UUID,
        template: NotificationTemplate,
        force: bool = False,
    ) -> NotificationTemplate:
        """Retire a template without deleting it (GitHub #155) — keeps
        its version history intact, unlike ``delete_template``.

        Warns (raises, unless ``force=True``) when archiving would leave
        this (key, locale, channel) with no other published row anywhere
        this clinic can reach — for a catalog key that's harmless (the
        file-based default takes back over), but for a custom key (no
        file fallback exists at all) it means nothing could ever resolve
        for that key again.
        """
        if template.is_system:
            raise ValueError("Cannot modify system templates")
        if template.clinic_id != clinic_id:
            raise LookupError("Template not found")

        if not force and template.template_key not in EMAIL_TEMPLATE_KEYS:
            other_published = await db.execute(
                select(NotificationTemplate.id).where(
                    NotificationTemplate.id != template.id,
                    NotificationTemplate.template_key == template.template_key,
                    NotificationTemplate.locale == template.locale,
                    NotificationTemplate.channel == template.channel,
                    NotificationTemplate.status == "published",
                    (NotificationTemplate.clinic_id == clinic_id)
                    | (NotificationTemplate.clinic_id.is_(None)),
                )
            )
            if other_published.first() is None:
                raise ValueError(
                    f"'{template.template_key}' ({template.locale}) has no file-based default — "
                    "archiving this would leave it unsendable. Pass force=true to confirm."
                )

        template.status = "archived"
        await db.commit()
        await db.refresh(template)
        return template

    @staticmethod
    async def list_versions(
        db: AsyncSession,
        clinic_id: UUID,
        template: NotificationTemplate,
    ) -> list[NotificationTemplateVersion]:
        if template.clinic_id != clinic_id:
            raise LookupError("Template not found")
        result = await db.execute(
            select(NotificationTemplateVersion)
            .where(NotificationTemplateVersion.template_id == template.id)
            .order_by(NotificationTemplateVersion.created_at.desc())
        )
        return list(result.scalars().all())

    @staticmethod
    async def restore_version(
        db: AsyncSession,
        clinic_id: UUID,
        template: NotificationTemplate,
        version: NotificationTemplateVersion,
        created_by_user_id: UUID | None = None,
    ) -> NotificationTemplate:
        """Copy a past version's content back onto the live row. Snapshots
        the pre-restore content first — restoring is itself a content
        change, same as any other edit, so it must be undoable too."""
        if template.is_system:
            raise ValueError("Cannot modify system templates")
        if template.clinic_id != clinic_id:
            raise LookupError("Template not found")
        if version.template_id != template.id:
            raise LookupError("Version not found")

        NotificationService._snapshot_version(db, template, created_by_user_id)
        template.subject = version.subject
        template.body_html = version.body_html
        template.body_text = version.body_text
        template.description = version.description
        template.required_variables = version.required_variables
        await db.commit()
        await db.refresh(template)
        return template

    @staticmethod
    async def upsert_provider_template(
        db: AsyncSession,
        clinic_id: UUID,
        *,
        template_key: str,
        locale: str,
        provider_template_name: str,
        provider_template_status: str,
        channel: str = "whatsapp",
    ) -> NotificationTemplate:
        """Map a notification type to a provider (e.g. WhatsApp HSM) template.

        Public seam so a vendor module (whatsapp_kapso) can register the
        approved-template mapping the gateway resolves, without touching the
        notifications tables directly. Idempotent per
        ``(clinic, key, locale, channel)``.
        """
        tmpl = (
            await db.execute(
                select(NotificationTemplate).where(
                    NotificationTemplate.clinic_id == clinic_id,
                    NotificationTemplate.template_key == template_key,
                    NotificationTemplate.locale == locale,
                    NotificationTemplate.channel == channel,
                )
            )
        ).scalar_one_or_none()
        if tmpl is None:
            tmpl = NotificationTemplate(
                clinic_id=clinic_id,
                template_key=template_key,
                locale=locale,
                channel=channel,
                is_system=False,
                is_active=True,
            )
            db.add(tmpl)
        tmpl.provider_template_name = provider_template_name
        tmpl.provider_template_status = provider_template_status
        tmpl.is_active = True
        await db.commit()
        await db.refresh(tmpl)
        return tmpl

    # ========================================================================
    # Notification Preferences
    # ========================================================================

    @staticmethod
    async def get_patient_preferences(
        db: AsyncSession,
        clinic_id: UUID,
        patient_id: UUID,
    ) -> NotificationPreference | None:
        """Get notification preferences for a patient."""
        result = await db.execute(
            select(NotificationPreference).where(
                NotificationPreference.clinic_id == clinic_id,
                NotificationPreference.patient_id == patient_id,
            )
        )
        return result.scalar_one_or_none()

    @staticmethod
    async def get_or_create_patient_preferences(
        db: AsyncSession,
        clinic_id: UUID,
        patient_id: UUID,
        *,
        commit: bool = True,
    ) -> NotificationPreference:
        """Get or create notification preferences for a patient.

        ``commit=False`` flushes instead of committing — for a caller
        already inside a wider transaction of its own (e.g. a batch
        processor's `SAVEPOINT`); an inner `commit()` would end that
        transaction out from under it, not just this row's insert.
        """
        prefs = await NotificationService.get_patient_preferences(db, clinic_id, patient_id)
        if prefs:
            return prefs

        # Create default preferences. Two first reads for the same patient
        # (two tabs, an inbound message) race on
        # uq_notification_pref_clinic_patient; the loser reads the winner's row.
        prefs = NotificationPreference(
            clinic_id=clinic_id,
            patient_id=patient_id,
        )
        try:
            async with db.begin_nested():
                db.add(prefs)
        except IntegrityError:
            existing = await NotificationService.get_patient_preferences(db, clinic_id, patient_id)
            if existing is None:
                raise
            return existing
        if commit:
            await db.commit()
        else:
            await db.flush()
        await db.refresh(prefs)
        return prefs

    @staticmethod
    async def update_patient_preferences(
        db: AsyncSession,
        clinic_id: UUID,
        patient_id: UUID,
        data: dict,
    ) -> NotificationPreference:
        """Update notification preferences for a patient."""
        prefs = await NotificationService.get_or_create_patient_preferences(
            db, clinic_id, patient_id
        )

        for key, value in data.items():
            if value is None:
                continue
            if key == "preferences":
                # Merge, never replace: recording one opt-out must not
                # discard the patient's other recorded choices (#683).
                value = {**(prefs.preferences or {}), **value}
            setattr(prefs, key, value)
            # GitHub #389: stamp the consent timestamp the moment this
            # specific opt-in flips True — the compliance-relevant
            # evidence of WHEN a patient consented to the shared sender,
            # not just that they currently are. Never cleared on a
            # False→already-False no-op or on an opt-out (the opt-out
            # is itself evidenced by whatsapp_shared_sender_opt_in being
            # False again; the original consent timestamp stays as the
            # historical record of the prior opt-in).
            if key == "whatsapp_shared_sender_opt_in" and value:
                prefs.whatsapp_shared_sender_opt_in_at = datetime.now(UTC)

        await db.commit()
        await db.refresh(prefs)
        return prefs

    # ========================================================================
    # Clinic Settings
    # ========================================================================

    @staticmethod
    async def get_clinic_settings(
        db: AsyncSession,
        clinic_id: UUID,
    ) -> ClinicNotificationSettings | None:
        """Get notification settings for a clinic."""
        result = await db.execute(
            select(ClinicNotificationSettings).where(
                ClinicNotificationSettings.clinic_id == clinic_id
            )
        )
        return result.scalar_one_or_none()

    @staticmethod
    async def get_or_create_clinic_settings(
        db: AsyncSession,
        clinic_id: UUID,
    ) -> ClinicNotificationSettings:
        """Get or create notification settings for a clinic — idempotent,
        concurrency-safe, and the single authoritative initialization path
        (bug A5).

        Two complementary callers rely on this being safe to call
        repeatedly and concurrently:
        - the ``clinic.created`` handler (the common case: a row exists
          before anything else needs one), and
        - every hot-path reader that used to call the non-creating
          ``get_clinic_settings`` (``_clinic_channels``, notably) — so a
          clinic created *before* this fix shipped, or one whose creation
          handler failed (own-session, logged-not-raised by design — see
          ``core/auth/router.py``'s ``clinic.created`` publish), still
          self-heals the moment anything actually resolves its channels,
          rather than being permanently stuck on "no row ⇒ email-only".

        ``clinic_id`` carries a unique constraint, so a genuine race
        between two concurrent callers resolves via the loser's insert
        failing, not a silent duplicate — caught here and re-read, rather
        than surfacing as an unhandled 500.

        Never commits or rolls back the caller's own transaction: a
        prior version called ``db.commit()`` directly, which — called
        from inside ``NotificationGateway._clinic_channels``, itself
        invoked mid-transaction by whatever business action triggered the
        notification (recall creation, patient creation, a budget/invoice
        event, leads routing, ...) — ended a transaction the caller
        further up the stack still expected open, breaking the very next
        statement on that session (``sqlalchemy.exc.InvalidRequestError:
        Can't operate on closed transaction inside context manager``).
        ``begin_nested()`` (a ``SAVEPOINT``) + ``flush()`` makes the new
        row visible to the immediately-following ``refresh()`` without
        ending anything — whoever owns the actual transaction boundary
        (the request handler, the own-session caller, ...) commits it,
        same as every other write this function's callers make. This is
        strictly more correct than before, not just differently
        structured: the settings row now commits atomically with the
        rest of whatever business transaction triggered it, instead of
        durably persisting alone, early, even if that transaction later
        fails and rolls back.
        """
        settings = await NotificationService.get_clinic_settings(db, clinic_id)
        if settings:
            return settings

        # Same, safe, email-only-equivalent defaults the model's columns
        # already carry — this is a data-completeness fix, never a
        # feature-activation step. No channel this clinic hasn't
        # configured becomes newly "on" by this row existing.
        #
        # GitHub #33 (DF-32, A5-T): `Session.begin_nested()` auto-flushes
        # any already-pending (added-but-not-flushed) objects as part of
        # establishing the SAVEPOINT itself (`SessionTransaction.
        # _take_snapshot`) — *before* the SAVEPOINT SQL is even issued.
        # The previous version called `db.add(settings)` BEFORE entering
        # `begin_nested()`, so on a genuine race the conflicting INSERT
        # happened during that pre-savepoint auto-flush: no "SAVEPOINT"
        # was ever sent to Postgres, so there was nothing for a rollback
        # to scope to. `db.add()` now happens *inside* the nested block,
        # after the SAVEPOINT is actually established, confirmed via
        # `echo=True` SQL logging (a real `SAVEPOINT sa_savepoint_N` /
        # `ROLLBACK TO SAVEPOINT sa_savepoint_N` pair now appears).
        #
        # The explicit `await db.rollback()` this block used to call
        # after catching the exception is also gone — `Session.rollback()`
        # is documented to unconditionally roll back to the *root*
        # transaction, discarding any nested transaction regardless of
        # whether one already resolved the error (confirmed directly
        # against its docstring and its `_to_root=True` implementation).
        # Calling it here, even after a correctly-scoped SAVEPOINT
        # rollback, is what discarded the caller's own earlier work —
        # not a bookkeeping nicety. `begin_nested()`'s own `__aexit__`
        # already leaves the Session immediately usable once the
        # exception has propagated past it; nothing further is needed.
        try:
            async with db.begin_nested():
                settings = ClinicNotificationSettings(clinic_id=clinic_id)
                db.add(settings)
                await db.flush()
        except IntegrityError:
            settings = await NotificationService.get_clinic_settings(db, clinic_id)
            if settings is None:
                raise  # genuinely unexpected — not the race this guards
            return settings
        await db.refresh(settings)
        return settings

    @staticmethod
    async def available_channels(db: AsyncSession, clinic_id: UUID) -> list[str]:
        """Channels this clinic can actually use right now.

        Computed from the process-wide ``channel_registry`` plus each
        adapter's per-clinic ``supports`` check (e.g. WhatsApp appears only
        when a vendor adapter is registered AND connected for the clinic).
        Never imports a vendor module (ADR 0016).
        """
        available: list[str] = []
        for channel in channel_registry.available_channels():
            for adapter in channel_registry.adapters_for_channel(channel):
                if await adapter.supports(db, clinic_id):
                    available.append(channel.value)
                    break
        return available

    @staticmethod
    async def update_clinic_settings(
        db: AsyncSession,
        clinic_id: UUID,
        data: dict,
    ) -> ClinicNotificationSettings:
        """Update notification settings for a clinic."""
        settings = await NotificationService.get_or_create_clinic_settings(db, clinic_id)

        for field in (
            "preferred_channel",
            "fallback_enabled",
            "manual_channels",
            "sms_daily_limit",
            "email_daily_limit",
        ):
            if data.get(field) is not None:
                setattr(settings, field, data[field])

        if data.get("quiet_hours") is not None:
            # Merge, not replace — a client omitting a sub-key (e.g.
            # only toggling "enabled") must not silently wipe the rest.
            settings.quiet_hours = {**(settings.quiet_hours or {}), **data["quiet_hours"]}

        if data.get("settings") is not None:
            # Merge settings instead of replacing
            # Create a copy to ensure SQLAlchemy detects the change
            current_settings = dict(settings.settings) if settings.settings else {}
            for key, value in data["settings"].items():
                if key in current_settings:
                    # Create a new dict with merged values
                    current_settings[key] = {**current_settings[key], **value}
                else:
                    current_settings[key] = value
            settings.settings = current_settings

        await db.commit()
        await db.refresh(settings)
        return settings

    # ========================================================================
    # SMTP Settings
    # ========================================================================

    @staticmethod
    async def get_smtp_settings(
        db: AsyncSession,
        clinic_id: UUID,
    ) -> ClinicSmtpSettings | None:
        """Get SMTP settings for a clinic."""
        result = await db.execute(
            select(ClinicSmtpSettings).where(ClinicSmtpSettings.clinic_id == clinic_id)
        )
        return result.scalar_one_or_none()

    @staticmethod
    async def get_or_create_smtp_settings(
        db: AsyncSession,
        clinic_id: UUID,
    ) -> ClinicSmtpSettings:
        """Get or create SMTP settings for a clinic."""
        settings = await NotificationService.get_smtp_settings(db, clinic_id)
        if settings:
            return settings

        # Create default settings (disabled by default)
        settings = ClinicSmtpSettings(
            clinic_id=clinic_id,
            provider="disabled",
        )
        db.add(settings)
        await db.commit()
        await db.refresh(settings)
        return settings

    @staticmethod
    async def update_smtp_settings(
        db: AsyncSession,
        clinic_id: UUID,
        data: dict,
    ) -> ClinicSmtpSettings:
        """Update SMTP settings for a clinic.

        Handles password encryption if a new password is provided.
        """
        from app.core.email.encryption import encrypt_password

        settings = await NotificationService.get_or_create_smtp_settings(db, clinic_id)

        # Handle password separately - encrypt if provided
        if "password" in data:
            password = data.pop("password")
            if password:
                settings.password_encrypted = encrypt_password(password)
            # If password is None/empty, don't change existing password

        # Reset verification if connection settings change
        connection_fields = {"host", "port", "username", "use_tls", "use_ssl"}
        if any(field in data for field in connection_fields):
            settings.is_verified = False
            settings.last_verified_at = None

        # Update other fields
        for key, value in data.items():
            if hasattr(settings, key) and value is not None:
                setattr(settings, key, value)

        await db.commit()
        await db.refresh(settings)
        return settings

    @staticmethod
    async def test_smtp_settings(
        db: AsyncSession,
        clinic_id: UUID,
        host: str,
        port: int,
        username: str | None,
        password: str | None,
        use_tls: bool,
        use_ssl: bool,
        from_email: str,
        to_email: str,
    ) -> EmailResult:
        """Test SMTP connection with specific settings.

        Creates a temporary SMTP provider and sends a test email.
        On success, marks the clinic's SMTP settings as verified.
        """
        from app.core.email.encryption import decrypt_password
        from app.core.email.providers.base import EmailMessage
        from app.core.email.providers.smtp import SMTPProvider

        # If no password provided, try to use existing one from DB
        actual_password = password
        if not actual_password:
            settings = await NotificationService.get_smtp_settings(db, clinic_id)
            if settings and settings.password_encrypted:
                actual_password = decrypt_password(settings.password_encrypted)

        # Create a temporary SMTP provider with the test settings
        provider = SMTPProvider(
            host=host,
            port=port,
            username=username,
            password=actual_password,
            use_tls=use_tls,
            use_ssl=use_ssl,
            default_from_email=from_email,
            default_from_name=app_settings.DENTISFLOW_PRODUCT_NAME,
        )

        # Send test email
        message = EmailMessage(
            to_email=to_email,
            subject=f"{app_settings.DENTISFLOW_PRODUCT_NAME} - Test de conexión SMTP",
            body_html=f"""
            <html>
            <body style="font-family: sans-serif; padding: 20px;">
                <h2>Conexión SMTP exitosa</h2>
                <p>Este es un email de prueba de la configuración SMTP de tu clínica.</p>
                <p>Si has recibido este mensaje, la configuración está funcionando correctamente.</p>
                <hr>
                <p style="color: #666; font-size: 12px;">
                    Enviado desde {app_settings.DENTISFLOW_PRODUCT_NAME}
                </p>
            </body>
            </html>
            """,
            body_text="Conexión SMTP exitosa. La configuración está funcionando correctamente.",
            from_email=from_email,
        )

        result = await provider.send(message)

        # Mark as verified if successful
        if result.is_success:
            settings = await NotificationService.get_or_create_smtp_settings(db, clinic_id)
            settings.is_verified = True
            settings.last_verified_at = datetime.now(UTC)
            await db.commit()

        return result

    # ========================================================================
    # Email Logs
    # ========================================================================

    @staticmethod
    async def list_logs(
        db: AsyncSession,
        clinic_id: UUID,
        page: int = 1,
        page_size: int = 20,
        patient_id: UUID | None = None,
        status: str | None = None,
        template_key: str | None = None,
    ) -> tuple[list[CommunicationMessage], int]:
        """List email logs with optional filters."""
        conditions = [CommunicationMessage.clinic_id == clinic_id]

        if patient_id:
            conditions.append(CommunicationMessage.patient_id == patient_id)
        if status:
            conditions.append(CommunicationMessage.status == status)
        if template_key:
            conditions.append(CommunicationMessage.template_key == template_key)

        # Count total
        count_query = select(func.count()).select_from(CommunicationMessage)
        for condition in conditions:
            count_query = count_query.where(condition)
        total_result = await db.execute(count_query)
        total = total_result.scalar() or 0

        # Get items
        query = select(CommunicationMessage).order_by(
            CommunicationMessage.created_at.desc(), CommunicationMessage.id
        )
        for condition in conditions:
            query = query.where(condition)

        query = query.offset((page - 1) * page_size).limit(page_size)
        result = await db.execute(query)
        items = list(result.scalars().all())

        return items, total

    #: Window B24's unified health view reports counts over. Short enough
    #: that a stuck-days-ago failure doesn't drown recent activity, long
    #: enough to span a quiet weekend without reading as "no activity".
    HEALTH_WINDOW_DAYS = 7

    @staticmethod
    async def message_counts_by_status(
        db: AsyncSession, clinic_id: UUID, channel: str
    ) -> dict[str, int]:
        """Status -> count for ``channel``, over the last
        :data:`HEALTH_WINDOW_DAYS`. Shared by every module that owns a
        channel flowing through ``communication_messages`` (this module
        for email; ``whatsapp_kapso``/``sms_gateway``, which both already
        depend on this one, for their own channels) — B24's unified
        health view."""
        since = datetime.now(UTC) - timedelta(days=NotificationService.HEALTH_WINDOW_DAYS)
        rows = (
            await db.execute(
                select(CommunicationMessage.status, func.count())
                .where(
                    CommunicationMessage.clinic_id == clinic_id,
                    CommunicationMessage.channel == channel,
                    CommunicationMessage.created_at >= since,
                    # Communications Repair Program Stage 2: a template
                    # test-send is real provider traffic, but it must
                    # never inflate this clinic's operational delivery
                    # health picture.
                    CommunicationMessage.is_test_send.is_(False),
                )
                .group_by(CommunicationMessage.status)
            )
        ).all()
        return {status: count for status, count in rows}

    @staticmethod
    async def last_message_at(db: AsyncSession, clinic_id: UUID, channel: str) -> datetime | None:
        """Most recent ``communication_messages`` row for ``channel``, any
        status — same sharing rationale as :meth:`message_counts_by_status`."""
        return await db.scalar(
            select(func.max(CommunicationMessage.created_at)).where(
                CommunicationMessage.clinic_id == clinic_id,
                CommunicationMessage.channel == channel,
                CommunicationMessage.is_test_send.is_(False),
            )
        )

    @staticmethod
    async def resolve_manual_review(
        db: AsyncSession,
        clinic_id: UUID,
        message_id: UUID,
        action: str,
        resolved_by_user_id: UUID,
    ) -> CommunicationMessage:
        """Resolve a `needs_manual_review` row (bug A2 closure).

        ``action``:
        - ``confirmed_sent``: an administrator checked the real provider/
          mail log and confirmed the message genuinely went out. Status
          becomes ``sent`` (no retry, no second send attempt — this is a
          record correction, not a new dispatch).
        - ``confirmed_not_sent_requeued``: confirmed it did NOT go out.
          Status becomes ``queued`` with ``next_attempt_at`` reset to now,
          so the existing outbox tick picks it up and sends it through
          the normal path — never requeued on a different channel than it
          was originally resolved for.

        Never automatic, never a channel switch — both are explicit,
        named, human decisions. Row-locked (``FOR UPDATE``) and
        clinic-scoped so two admins (or an admin racing a scheduler tick
        that somehow still holds the row) cannot both resolve the same
        ambiguous send differently.

        GitHub #127 (DF-123): a row only ever reaches ``needs_manual_
        review`` via ``recover_stuck_sending`` — i.e. it crashed *after*
        ``_dispatch_one`` had already committed ``attempts += 1`` for
        that attempt, but before the network call's own terminal-status
        commit. If that crashed attempt was the row's last allowed one
        (``attempts == max_attempts``), requeuing used to leave
        ``attempts`` untouched — ``dispatch_outbox``'s own ``attempts <
        max_attempts`` selection guard then excludes the row forever, so
        it sits ``queued`` in the UI (and to a confused operator) while
        never actually being picked up again. A human has just
        explicitly confirmed, by name and timestamp
        (``resolved_by_user_id``/``resolved_at``/``resolution_action``,
        set below), that this specific attempt never left the building —
        that confirmation is itself the audit trail justifying exactly
        one more real attempt, so ``attempts`` is clamped down by at most
        one (never increased, never reset to 0) to guarantee the next
        tick can select it. A row resolved before exhausting its budget
        (e.g. attempt 4 of 5) is untouched — it already had room and gets
        no bonus attempt from this path.
        """
        if action not in ("confirmed_sent", "confirmed_not_sent_requeued"):
            raise ValueError(f"unknown resolution action: {action}")

        msg = (
            await db.execute(
                select(CommunicationMessage)
                .where(
                    CommunicationMessage.id == message_id,
                    CommunicationMessage.clinic_id == clinic_id,
                )
                .with_for_update()
                .execution_options(populate_existing=True)
            )
        ).scalar_one_or_none()
        if msg is None:
            raise LookupError("message not found for this clinic")
        if msg.status != "needs_manual_review":
            raise ValueError(f"message is not awaiting manual review (status={msg.status})")

        msg.resolved_by_user_id = resolved_by_user_id
        msg.resolved_at = datetime.now(UTC)
        msg.resolution_action = action
        if action == "confirmed_sent":
            msg.status = "sent"
            msg.error_message = None
        else:
            msg.status = "queued"
            msg.next_attempt_at = datetime.now(UTC)
            msg.error_message = None
            # Grant exactly one more real attempt when the crashed send
            # had already exhausted the budget — never more than one,
            # never for a row that still had room of its own.
            if msg.attempts >= msg.max_attempts:
                msg.attempts = msg.max_attempts - 1
        await db.commit()
        await db.refresh(msg)
        return msg

    # ========================================================================
    # Unassigned inbox (GitHub #119, DF-116)
    # ========================================================================

    @staticmethod
    async def list_unassigned_messages(
        db: AsyncSession,
        clinic_id: UUID,
        page: int = 1,
        page_size: int = 20,
    ) -> tuple[list[CommunicationMessage], int]:
        """Clinic-scoped inbound replies never attributed to a patient —
        either genuinely unknown senders or ones ambiguous across more
        than one patient (``ambiguous_candidate_ids`` set). Excludes
        ``dismissed`` rows (staff already reviewed and closed them out).
        Newest first, same shape as :meth:`list_logs`.
        """
        conditions = [
            CommunicationMessage.clinic_id == clinic_id,
            CommunicationMessage.direction == "inbound",
            CommunicationMessage.patient_id.is_(None),
            CommunicationMessage.status != "dismissed",
        ]

        count_query = select(func.count()).select_from(CommunicationMessage)
        for condition in conditions:
            count_query = count_query.where(condition)
        total = (await db.execute(count_query)).scalar() or 0

        query = select(CommunicationMessage).order_by(
            CommunicationMessage.created_at.desc(), CommunicationMessage.id
        )
        for condition in conditions:
            query = query.where(condition)
        query = query.offset((page - 1) * page_size).limit(page_size)
        items = list((await db.execute(query)).scalars().all())

        return items, total

    @staticmethod
    async def assign_unassigned_message(
        db: AsyncSession,
        clinic_id: UUID,
        message_id: UUID,
        patient_id: UUID,
        assigned_by_user_id: UUID,
    ) -> CommunicationMessage:
        """A human has identified who an ambiguous/unknown inbound reply
        actually came from. Row-locked and clinic-scoped (mirrors
        ``resolve_manual_review``'s own concurrency-safety shape) so two
        staff cannot assign the same message to two different patients.

        Sets ``patient_id`` (so the message now appears in that patient's
        own conversation thread/timeline, same as if it had resolved
        unambiguously at ingestion), opens the 24h session window, and —
        only now that the sender is actually known — applies
        ``do_not_contact`` if the original body was an opt-out keyword
        (``is_opt_out_keyword``, recorded at ingestion but never guessed
        onto a patient until this point). Publishes
        ``NOTIFICATION_REPLY_RECEIVED`` so the timeline records it
        retroactively, dated by the message's own ``sent_at`` — not the
        (possibly much later) moment it was assigned.
        """
        from app.modules.patients.models import Patient

        msg = (
            await db.execute(
                select(CommunicationMessage)
                .where(
                    CommunicationMessage.id == message_id,
                    CommunicationMessage.clinic_id == clinic_id,
                )
                .with_for_update()
                .execution_options(populate_existing=True)
            )
        ).scalar_one_or_none()
        if msg is None:
            raise LookupError("message not found for this clinic")
        if msg.direction != "inbound" or msg.patient_id is not None:
            raise ValueError("message is not an unassigned inbound reply")

        patient = (
            await db.execute(
                select(Patient).where(Patient.id == patient_id, Patient.clinic_id == clinic_id)
            )
        ).scalar_one_or_none()
        if patient is None:
            raise LookupError("patient not found for this clinic")

        msg.patient_id = patient.id
        msg.assigned_by_user_id = assigned_by_user_id
        msg.assigned_at = datetime.now(UTC)

        if msg.is_opt_out_keyword and not patient.do_not_contact:
            patient.do_not_contact = True
            logger.info(
                "patient %s opted out via a previously-unassigned inbound message, "
                "applied on assignment",
                patient.id,
            )

        prefs = await NotificationService.get_or_create_patient_preferences(
            db, clinic_id, patient.id, commit=False
        )
        occurred = msg.sent_at or msg.created_at
        await db.execute(
            update(NotificationPreference)
            .where(NotificationPreference.id == prefs.id)
            .values(last_inbound_at=func.greatest(NotificationPreference.last_inbound_at, occurred))
        )
        await db.commit()
        await db.refresh(msg)

        from app.modules.notifications.gateway import NotificationGateway

        await NotificationGateway.publish_reply_received(msg)
        return msg

    @staticmethod
    async def dismiss_unassigned_message(
        db: AsyncSession,
        clinic_id: UUID,
        message_id: UUID,
        dismissed_by_user_id: UUID,
    ) -> CommunicationMessage:
        """Staff reviewed an unassigned message and determined it will
        never be assignable (wrong number, spam, a one-off misdial) —
        removes it from the inbox without guessing a patient. Never
        deletes the row: it stays the audit record of what arrived."""
        msg = (
            await db.execute(
                select(CommunicationMessage)
                .where(
                    CommunicationMessage.id == message_id,
                    CommunicationMessage.clinic_id == clinic_id,
                )
                .with_for_update()
                .execution_options(populate_existing=True)
            )
        ).scalar_one_or_none()
        if msg is None:
            raise LookupError("message not found for this clinic")
        if msg.direction != "inbound" or msg.patient_id is not None:
            raise ValueError("message is not an unassigned inbound reply")

        msg.status = "dismissed"
        msg.assigned_by_user_id = dismissed_by_user_id
        msg.assigned_at = datetime.now(UTC)
        await db.commit()
        await db.refresh(msg)
        return msg

    @staticmethod
    async def list_conversation(
        db: AsyncSession,
        clinic_id: UUID,
        patient_id: UUID,
        channel: str | None = None,
        limit: int = 200,
        before_id: UUID | None = None,
    ) -> tuple[list[CommunicationMessage], bool]:
        """Return one page of a patient's message thread (inbound +
        outbound), oldest-first within the page, plus whether an older
        page exists.

        GitHub #128 (DF-124): the old unconditional ``ORDER BY
        created_at ASC LIMIT`` always returned the SAME oldest ``limit``
        messages for a thread past that size — the newest activity in a
        long-running conversation was permanently unreachable, with no
        way to page further. Pagination now walks backward from the
        newest message: no ``before_id`` returns the latest ``limit``
        messages (so recent activity is reachable by default); passing
        the id of the oldest message already seen fetches the next page
        further into history. ``(created_at, id)`` is the deterministic
        cursor — ``id`` breaks ties between messages sharing a timestamp,
        which a plain ``created_at`` cursor alone could skip or repeat.
        """
        conditions = [
            CommunicationMessage.clinic_id == clinic_id,
            CommunicationMessage.patient_id == patient_id,
        ]
        if channel:
            conditions.append(CommunicationMessage.channel == channel)

        if before_id is not None:
            anchor = await db.get(CommunicationMessage, before_id)
            if (
                anchor is not None
                and anchor.clinic_id == clinic_id
                and anchor.patient_id == patient_id
            ):
                conditions.append(
                    or_(
                        CommunicationMessage.created_at < anchor.created_at,
                        and_(
                            CommunicationMessage.created_at == anchor.created_at,
                            CommunicationMessage.id < anchor.id,
                        ),
                    )
                )

        # Fetch one extra row to learn whether an older page exists
        # without a second COUNT query.
        query = (
            select(CommunicationMessage)
            .where(*conditions)
            .order_by(CommunicationMessage.created_at.desc(), CommunicationMessage.id.desc())
            .limit(limit + 1)
        )
        result = await db.execute(query)
        rows = list(result.scalars().all())
        has_more = len(rows) > limit
        page = rows[:limit]
        page.reverse()  # chronological (oldest-first) within the page
        return page, has_more

    # ========================================================================
    # Persistent staff-facing alert inbox (GitHub #59/staff-push-infra)
    # ========================================================================
    #
    # Reuses CommunicationMessage — the existing outbox/audit row — rather
    # than a new table: every staff-targeted send (``recipient_user_id``
    # set) already persists subject/body_text/context_data regardless of
    # whether push itself could be delivered (``_skip`` was fixed to do
    # this as part of this same program; see gateway.py). This is "the
    # smallest shared persistent notification capability necessary to
    # satisfy #59" the module's own CLAUDE.md describes — not a parallel
    # notification system.

    @staticmethod
    async def list_my_alerts(
        db: AsyncSession,
        clinic_id: UUID,
        user_id: UUID,
        limit: int = 50,
        before_id: UUID | None = None,
    ) -> tuple[list[CommunicationMessage], int, bool]:
        """Newest-first page of alerts addressed to ``user_id`` in this
        clinic, plus the unread count. Same cursor shape as
        ``list_conversation`` — no ``before_id`` returns the most recent
        page; passing the id of the oldest alert already seen pages
        further into history.
        """
        conditions = [
            CommunicationMessage.clinic_id == clinic_id,
            CommunicationMessage.recipient_user_id == user_id,
        ]
        if before_id is not None:
            anchor = await db.get(CommunicationMessage, before_id)
            if (
                anchor is not None
                and anchor.clinic_id == clinic_id
                and anchor.recipient_user_id == user_id
            ):
                conditions.append(
                    or_(
                        CommunicationMessage.created_at < anchor.created_at,
                        and_(
                            CommunicationMessage.created_at == anchor.created_at,
                            CommunicationMessage.id < anchor.id,
                        ),
                    )
                )

        query = (
            select(CommunicationMessage)
            .where(*conditions)
            .order_by(CommunicationMessage.created_at.desc(), CommunicationMessage.id.desc())
            .limit(limit + 1)
        )
        rows = list((await db.execute(query)).scalars().all())
        has_more = len(rows) > limit
        page = rows[:limit]

        unread_count = (
            await db.execute(
                select(func.count())
                .select_from(CommunicationMessage)
                .where(
                    CommunicationMessage.clinic_id == clinic_id,
                    CommunicationMessage.recipient_user_id == user_id,
                    CommunicationMessage.read_at.is_(None),
                )
            )
        ).scalar_one()
        return page, unread_count, has_more

    @staticmethod
    async def mark_alert_read(
        db: AsyncSession,
        clinic_id: UUID,
        user_id: UUID,
        message_id: UUID,
    ) -> CommunicationMessage:
        """Mark one of ``user_id``'s own alerts read. Ownership-scoped —
        raises :class:`LookupError` for a missing id, another clinic's
        row, or (most importantly) another staff member's alert, so one
        account can never mark-read on another's behalf. ``status`` is
        deliberately untouched: "read" here is this inbox's own concept,
        independent of the row's actual delivery outcome (a ``skipped``
        push attempt is just as markable-read as a ``sent`` one).
        """
        row = (
            await db.execute(
                select(CommunicationMessage).where(
                    CommunicationMessage.id == message_id,
                    CommunicationMessage.clinic_id == clinic_id,
                    CommunicationMessage.recipient_user_id == user_id,
                )
            )
        ).scalar_one_or_none()
        if row is None:
            raise LookupError("Alert not found")
        if row.read_at is None:
            row.read_at = datetime.now(UTC)
            await db.flush()
        return row

    # ========================================================================
    # Consent gate (used by the gateway)
    # ========================================================================

    @staticmethod
    async def should_send_notification(
        db: AsyncSession,
        clinic_id: UUID,
        notification_type: str,
        patient_id: UUID | None = None,
        check_auto_send: bool = True,
    ) -> tuple[bool, str]:
        """Check if a notification should be sent.

        Returns (should_send, reason).
        """
        # Check clinic settings
        clinic_settings = await NotificationService.get_clinic_settings(db, clinic_id)
        if clinic_settings:
            type_settings = clinic_settings.settings.get(notification_type, {})

            # Check if enabled
            if not type_settings.get("enabled", True):
                return False, "disabled_at_clinic_level"

            # Check auto_send if required
            if check_auto_send and not type_settings.get("auto_send", True):
                return False, "manual_send_required"

        # Check patient preferences. The channel toggles (email_enabled,
        # whatsapp_enabled, ...) are not read here: each one opts out of its
        # own channel, which the gateway's channel resolution enforces.
        if patient_id:
            prefs = await NotificationService.get_patient_preferences(db, clinic_id, patient_id)
            if NotificationService.opted_out_of_type(prefs, notification_type):
                return False, f"patient_opted_out_of_{notification_type}"

        return True, "ok"

    @staticmethod
    def opted_out_of_type(prefs: NotificationPreference | None, notification_type: str) -> bool:
        """The patient explicitly declined this type. An absent key is consent."""
        if prefs is None:
            return False
        return not (prefs.preferences or {}).get(notification_type, True)

    @staticmethod
    async def test_email_connection(
        to_email: str, db: AsyncSession, clinic_id: UUID
    ) -> EmailResult:
        """Send a test email, through this clinic's own resolved email
        availability. Bug A1c: this used to call ``email_service.send()``
        with no ``db``/``clinic_id`` at all, so it always exercised the
        global provider — a clinic admin verifying "is email working for
        my clinic" got a misleading success from the global/console
        provider while their own broken per-clinic SMTP went untested.

        GitHub #31 (DF-30, A1c-L): subject/HTML/text used to be hardcoded
        in Spanish regardless of the clinic's configured communication
        language, so an admin couldn't use this to check the patient-facing
        language. Now rendered via :func:`resolve_clinic_communication_locale`,
        same locale-table shape as ``payments.receipt._LABELS``.
        """
        from app.core.email.providers.base import EmailMessage

        locale = await resolve_clinic_communication_locale(db, clinic_id)
        copy = _TEST_CONNECTION_COPY.get(
            locale, _TEST_CONNECTION_COPY[DEFAULT_COMMUNICATION_LOCALE]
        )
        product = app_settings.DENTISFLOW_PRODUCT_NAME

        message = EmailMessage(
            to_email=to_email,
            subject=f"{product} - {copy['subject']}",
            body_html=f"""
            <html>
            <body style="font-family: sans-serif; padding: 20px;">
                <h2>{copy["heading"]}</h2>
                <p>{copy["intro"].format(product=product)}</p>
                <p>{copy["body"]}</p>
                <hr>
                <p style="color: #666; font-size: 12px;">
                    {copy["footer"].format(product=product)}
                </p>
            </body>
            </html>
            """,
            body_text=f"{copy['heading']} {copy['intro'].format(product=product)}",
        )

        return await email_service.send(message, db=db, clinic_id=clinic_id)


async def budget_treatments_context(db: AsyncSession, budget_id: UUID) -> list[dict]:
    """The ``treatments`` table every locale's ``budget_sent.html`` renders.

    Lived twice — once in ``handlers.py`` for the event-driven enqueue and
    once in ``router.py`` for the manual send. The copies diverged: #287
    fixed the handler's ``catalog_item.name`` (the model has no such
    attribute, only a per-locale ``names`` dict) and left the router's
    alone, so manual ``budget_sent`` raised ``AttributeError`` for any
    budget with items (#527). One implementation cannot drift from itself.

    Catalog names are fetched in a single ``IN`` query rather than one per
    line — a treatment plan commonly carries 5-30 of them.
    """
    from app.modules.budget.models import BudgetItem
    from app.modules.catalog.models import TreatmentCatalogItem

    items = (
        (
            await db.execute(
                select(BudgetItem)
                .where(BudgetItem.budget_id == budget_id)
                .order_by(BudgetItem.display_order)
            )
        )
        .scalars()
        .all()
    )
    if not items:
        return []

    catalog_ids = {item.catalog_item_id for item in items if item.catalog_item_id}
    names_by_id: dict[UUID, dict] = {}
    if catalog_ids:
        rows = (
            (
                await db.execute(
                    select(TreatmentCatalogItem.id, TreatmentCatalogItem.names).where(
                        TreatmentCatalogItem.id.in_(catalog_ids)
                    )
                )
            )
            .tuples()
            .all()
        )
        names_by_id = {row_id: names or {} for row_id, names in rows}

    return [
        {
            "name": catalog_name(names_by_id.get(item.catalog_item_id, {})) or "Tratamiento",
            "tooth": item.tooth_number,
            "price": float(item.line_total),
        }
        for item in items
    ]
