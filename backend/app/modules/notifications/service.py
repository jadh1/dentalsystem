"""Notifications module business logic."""

import logging
from datetime import UTC, datetime, timedelta
from uuid import UUID

from sqlalchemy import func, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings as app_settings
from app.core.email import EmailResult, email_service
from app.core.i18n_names import catalog_name

from .channels import channel_registry
from .models import (
    ClinicNotificationSettings,
    ClinicSmtpSettings,
    CommunicationMessage,
    NotificationPreference,
    NotificationTemplate,
)

# Default locale used for patient-facing communications when neither a
# clinic preference nor a patient preference is set. Matches the
# project's primary user base (Spain).
DEFAULT_COMMUNICATION_LOCALE = "es"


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


logger = logging.getLogger(__name__)


class NotificationService:
    """Service for managing notifications and sending emails."""

    # ========================================================================
    # Email Template Management
    # ========================================================================

    @staticmethod
    async def list_templates(
        db: AsyncSession,
        clinic_id: UUID,
        page: int = 1,
        page_size: int = 20,
        locale: str | None = None,
        include_system: bool = True,
    ) -> tuple[list[NotificationTemplate], int]:
        """List email templates for a clinic.

        Returns clinic-specific templates and optionally system templates.
        """
        # Build base query
        conditions = []

        if include_system:
            # Include system templates and clinic templates
            conditions.append(
                (NotificationTemplate.clinic_id == clinic_id)
                | (NotificationTemplate.clinic_id.is_(None))
            )
        else:
            conditions.append(NotificationTemplate.clinic_id == clinic_id)

        if locale:
            conditions.append(NotificationTemplate.locale == locale)

        # Count total
        count_query = select(func.count()).select_from(NotificationTemplate)
        for condition in conditions:
            count_query = count_query.where(condition)
        total_result = await db.execute(count_query)
        total = total_result.scalar() or 0

        # Get items
        query = select(NotificationTemplate).order_by(
            NotificationTemplate.template_key, NotificationTemplate.locale, NotificationTemplate.id
        )
        for condition in conditions:
            query = query.where(condition)

        query = query.offset((page - 1) * page_size).limit(page_size)
        result = await db.execute(query)
        items = list(result.scalars().all())

        return items, total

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
        """
        # First try clinic-specific
        result = await db.execute(
            select(NotificationTemplate).where(
                NotificationTemplate.clinic_id == clinic_id,
                NotificationTemplate.template_key == template_key,
                NotificationTemplate.locale == locale,
                NotificationTemplate.channel == channel,
                NotificationTemplate.is_active == True,  # noqa: E712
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
    async def create_template(
        db: AsyncSession,
        clinic_id: UUID,
        data: dict,
    ) -> NotificationTemplate:
        """Create a new email template for a clinic."""
        template = NotificationTemplate(
            clinic_id=clinic_id,
            is_system=False,
            **data,
        )
        db.add(template)
        await db.commit()
        await db.refresh(template)
        return template

    @staticmethod
    async def update_template(
        db: AsyncSession,
        template: NotificationTemplate,
        data: dict,
    ) -> NotificationTemplate:
        """Update an email template."""
        if template.is_system:
            raise ValueError("Cannot modify system templates")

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
        settings = ClinicNotificationSettings(clinic_id=clinic_id)
        db.add(settings)
        try:
            async with db.begin_nested():
                await db.flush()
        except IntegrityError:
            # `begin_nested()`'s own `__aexit__` already issued ROLLBACK
            # TO SAVEPOINT — this second `rollback()` is the Session's
            # own required bookkeeping reset after a failed flush (its
            # own error message names this exact call), not a second,
            # wider rollback: with an active SAVEPOINT already resolved,
            # `Session.rollback()` here resolves to it, not to the start
            # of the caller's own outer transaction — verified by
            # `test_concurrent_settings_creation_never_rolls_back_the_
            # callers_earlier_work` below.
            await db.rollback()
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
    ) -> list[CommunicationMessage]:
        """Return a patient's message thread (inbound + outbound) in order."""
        conditions = [
            CommunicationMessage.clinic_id == clinic_id,
            CommunicationMessage.patient_id == patient_id,
        ]
        if channel:
            conditions.append(CommunicationMessage.channel == channel)
        query = (
            select(CommunicationMessage)
            .where(*conditions)
            .order_by(CommunicationMessage.created_at.asc())
            .limit(limit)
        )
        result = await db.execute(query)
        return list(result.scalars().all())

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
        """
        from app.core.email.providers.base import EmailMessage

        message = EmailMessage(
            to_email=to_email,
            subject=f"{app_settings.DENTISFLOW_PRODUCT_NAME} - Test de conexión de email",
            body_html=f"""
            <html>
            <body style="font-family: sans-serif; padding: 20px;">
                <h2>¡Conexión exitosa!</h2>
                <p>Este es un email de prueba de {app_settings.DENTISFLOW_PRODUCT_NAME}.</p>
                <p>Si has recibido este mensaje, la configuración de email está funcionando correctamente.</p>
                <hr>
                <p style="color: #666; font-size: 12px;">
                    Enviado desde {app_settings.DENTISFLOW_PRODUCT_NAME}
                </p>
            </body>
            </html>
            """,
            body_text=f"¡Conexión exitosa! Este es un email de prueba de {app_settings.DENTISFLOW_PRODUCT_NAME}.",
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
