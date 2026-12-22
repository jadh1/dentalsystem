"""Email service facade.

This service provides a unified interface for sending emails using
any configured provider. It handles template rendering and provider
selection.
"""

import logging
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from enum import StrEnum
from pathlib import Path
from uuid import UUID

from jinja2 import FileSystemLoader, meta, select_autoescape
from jinja2.sandbox import SandboxedEnvironment
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.email.providers.base import (
    EmailMessage,
    EmailProvider,
    EmailResult,
    EmailStatus,
)
from app.core.email.providers.console import ConsoleProvider
from app.core.email.providers.resend import ResendProvider
from app.core.email.providers.smtp import SMTPProvider

logger = logging.getLogger(__name__)

# Template directory path
TEMPLATES_DIR = Path(__file__).parent.parent.parent.parent / "templates" / "email"

#: Context keys ``send_templated`` (and ``_render_template``'s own render
#: call) always injects before a template ever sees its context — never a
#: "required variable" a caller must supply, so the Communications Repair
#: Program's required-variable introspection (``EmailService
#: .required_variables``) subtracts exactly this set rather than a
#: hand-maintained duplicate of it.
_ALWAYS_PROVIDED_CONTEXT_KEYS = frozenset(
    {
        "product_name",
        "currency",
        "clinic_logo",
        "brand_color",
        "clinic_email",
        "clinic_phone",
        "clinic_address",
        "locale",
        "rtl",
    }
)


_MAX_DOMAIN_STALENESS = timedelta(hours=48)


async def is_allowed_sender_domain(
    db: AsyncSession, organization_id: UUID, from_email: str
) -> bool:
    """SUB-J task 4 / SUB-K task 7: domain-gated, positively-authorized
    organization sender identity.

    Two ways a domain is allowed:

    1. It equals the platform's own ``RESEND_SENDING_DOMAIN``. An org
       may still customize the local part and display name
       (``billing@{platform-domain}``, from_name ``"Acme Dental"``),
       just never the domain itself. A missing/empty
       ``RESEND_SENDING_DOMAIN`` means nothing can ever pass this way
       — never silently allowed.
    2. It matches one of the organization's own
       ``OrganizationEmailDomain`` rows (SUB-K), **and** that row is
       currently ``status == "verified"`` **and** was reconfirmed
       within ``_MAX_DOMAIN_STALENESS`` (48h — longer than the
       monitoring sweep's own 24h verified-recheck interval, so a
       healthy system never trips this, but short enough that a
       broken refresh job is caught rather than trusted indefinitely).
       This is explicit positive authorization: the absence of fresh,
       positive proof is itself sufficient reason to deny — a
       ``verified`` status with no recent reconfirmation is treated
       exactly the same as unverified.

       GitHub #101 (DF-100): staleness is judged by
       ``last_verified_at`` — the one field only ever advanced when a
       write genuinely observed ``status == "verified"`` from Resend
       itself (see ``notifications.domain_refresh
       .apply_domain_status_evidence``) — never ``last_checked_at``,
       which a status-free provider response or an unrelated
       metadata-only webhook event can renew without proving the
       domain is still verified at all.
    """
    from app.config import settings as app_settings

    if "@" not in from_email:
        return False
    domain = from_email.rsplit("@", 1)[-1].strip().lower()

    platform_domain = app_settings.RESEND_SENDING_DOMAIN.strip().lower()
    if platform_domain and domain == platform_domain:
        return True

    from sqlalchemy import select

    from app.modules.notifications.models import OrganizationEmailDomain

    row = (
        await db.execute(
            select(OrganizationEmailDomain).where(
                OrganizationEmailDomain.organization_id == organization_id,
                OrganizationEmailDomain.hostname == domain,
            )
        )
    ).scalar_one_or_none()
    if row is None or row.status != "verified" or row.last_verified_at is None:
        return False

    staleness = datetime.now(UTC) - row.last_verified_at
    if staleness > _MAX_DOMAIN_STALENESS:
        logger.warning(
            f"Organization {organization_id} domain {domain!r} is verified but stale "
            f"(last verified {row.last_verified_at.isoformat()}); treating as unverified "
            "for send-time purposes."
        )
        return False
    return True


@dataclass
class RenderedEmail:
    """A template rendered to its final subject/HTML/plaintext, without
    being sent. Returned by ``EmailService.render_templated`` -- the one
    rendering seam shared by ``send_templated`` (operational delivery),
    the Communications Repair Program Stage 2 preview endpoint, and
    test-send, so none of the three can drift from the others.
    """

    subject: str
    body_html: str
    body_text: str | None
    #: The fully-built context actually handed to the template (after
    #: product_name/branding/currency injection) -- Stage 2's preview
    #: endpoint diffs this against ``required_variables()`` to report
    #: which required variables the caller's context didn't cover.
    context: dict


class EmailAvailability(StrEnum):
    """The one authoritative classification of "can this clinic send email
    right now, and through what", shared by channel-availability checks
    (``EmailAdapter.supports()``), actual delivery (``EmailService.send()``),
    and connection testing (``/test``, ``/smtp-settings/test``).

    Resolving these as one shared enum — instead of each caller re-deriving
    its own notion of "available" from ``ClinicSmtpSettings`` — is what
    closes bugs A1/A1c/A7 together: every caller that needs to know
    whether email is viable for a clinic asks this one function, so they
    cannot disagree with each other again.
    """

    AVAILABLE = "available"
    """Clinic has its own configured, complete provider settings."""

    GLOBAL_FALLBACK = "global_fallback"
    """Clinic has no override (no row, or an inactive row) — the
    deployment's global default provider is the *authorized* choice, not
    a bug. Distinct from DISABLED, which must never reach this state."""

    DISABLED = "disabled"
    """Clinic explicitly turned email off (``provider="disabled"``), or
    the deployment's global ``EMAIL_ENABLED`` is false. Must never fall
    back to the global provider — that was the A1 bug."""

    UNCONFIGURED = "unconfigured"
    """No clinic override and no usable global provider either (e.g. the
    global provider is itself ``console`` in a context that requires a
    real send) — distinct from GLOBAL_FALLBACK, which assumes the global
    provider is a legitimate choice to use."""

    INVALID_CONFIG = "invalid_config"
    """Clinic selected a provider type (e.g. ``smtp``) but is missing
    required fields (e.g. no host). Must never silently fall back to the
    global provider — that would send from a different, unexpected
    identity for a clinic that explicitly tried to configure its own.
    Must be loud (logged, surfaced), not silent."""

    TEMPORARILY_UNAVAILABLE = "temporarily_unavailable"
    """Clinic's own provider is configured and was previously verified,
    but its most recent ``health_check()`` failed. Diagnostic-only today
    (surfaced by ``describe_availability`` for the integration-health view
    and connection testing) — the hot send path treats a configured
    provider as AVAILABLE regardless, since falling back to global for a
    transient failure would itself send from an unexpected identity; a
    transient failure should retry the clinic's own provider, not swap
    providers underneath the clinic."""


class EmailService:
    """Facade for sending emails through configured providers.

    This service:
    - Selects the appropriate provider based on configuration
    - Renders email templates using Jinja2
    - Provides a simple interface for sending templated emails
    """

    def __init__(self) -> None:
        """Initialize the email service."""
        self._provider: EmailProvider | None = None
        self._jinja_env: SandboxedEnvironment | None = None
        self._initialized = False

    def _initialize(self) -> None:
        """Lazy initialization of provider and template engine."""
        if self._initialized:
            return

        from app.config import settings

        # Initialize provider based on settings
        if settings.TESTING or not settings.EMAIL_ENABLED:
            self._provider = ConsoleProvider()
            logger.info("Email service using console provider (testing/disabled mode)")
        elif settings.EMAIL_PROVIDER == "console":
            self._provider = ConsoleProvider()
            if settings.ENVIRONMENT == "production":
                # Misconfiguration, reached by omission: the console
                # provider is metadata-only here and reports FAILED, so
                # nothing is delivered and nothing claims it was (#614).
                logger.error(
                    "Email is not configured: no email will be delivered. "
                    "Set EMAIL_PROVIDER=smtp (or EMAIL_ENABLED=false to "
                    "silence this)."
                )
            else:
                logger.info("Email service using console provider")
        elif settings.EMAIL_PROVIDER == "smtp":
            self._provider = SMTPProvider(
                host=settings.EMAIL_SMTP_HOST,
                port=settings.EMAIL_SMTP_PORT,
                username=settings.EMAIL_SMTP_USER.get_secret_value() or None,
                password=settings.EMAIL_SMTP_PASSWORD.get_secret_value() or None,
                use_tls=settings.EMAIL_SMTP_TLS,
                default_from_email=settings.EMAIL_FROM_ADDRESS,
                default_from_name=settings.EMAIL_FROM_NAME,
            )
            logger.info(
                f"Email service using SMTP provider: {settings.EMAIL_SMTP_HOST}:{settings.EMAIL_SMTP_PORT}"
            )
        elif settings.EMAIL_PROVIDER == "resend":
            self._provider = ResendProvider(
                sending_api_key=settings.RESEND_API_KEY.get_secret_value(),
                webhook_secret=settings.RESEND_WEBHOOK_SECRET.get_secret_value(),
                sending_domain=settings.RESEND_SENDING_DOMAIN,
                default_from_email=settings.EMAIL_FROM_ADDRESS,
                default_from_name=settings.EMAIL_FROM_NAME,
                test_recipient_allowlist=settings.RESEND_TEST_RECIPIENT_ALLOWLIST,
                environment=settings.ENVIRONMENT,
            )
            logger.info("Email service using Resend provider")
        else:
            # Fallback to console if unknown provider
            self._provider = ConsoleProvider()
            if settings.ENVIRONMENT == "production":
                logger.error(
                    f"Unknown email provider '{settings.EMAIL_PROVIDER}': no email "
                    "will be delivered. Set EMAIL_PROVIDER=smtp (or "
                    "EMAIL_ENABLED=false to silence this)."
                )
            else:
                logger.warning(
                    f"Unknown email provider '{settings.EMAIL_PROVIDER}', falling back to console"
                )

        # Initialize Jinja2 environment for templates.
        #
        # GitHub #155 (and its own prior exposure, Stage 1/2): this one
        # Environment instance renders both the trusted, file-based system
        # templates AND clinic-authored overrides/custom templates via
        # ``from_string()`` (same class, same sandbox settings — see
        # ``_render_template``). A plain ``Environment`` has no defense
        # against a template *author* — only against untrusted *data*
        # (autoescape) — so any account holding `notifications.templates
        # .write` could already plant a classic Jinja2 SSTI payload (e.g.
        # walking `''.__class__.__mro__[1].__subclasses__()`) that runs
        # arbitrary Python the next time that template renders, server-side,
        # at actual send time. `SandboxedEnvironment` blocks unsafe
        # attribute/item access and unsafe operations on template-supplied
        # expressions while leaving ordinary `{{ patient.first_name }}`-
        # style access and every registered filter working exactly as
        # before. Regression: `tests/test_email_template_sandboxing.py`.
        if TEMPLATES_DIR.exists():
            self._jinja_env = SandboxedEnvironment(
                loader=FileSystemLoader(str(TEMPLATES_DIR)),
                autoescape=select_autoescape(["html", "xml"]),
                trim_blocks=True,
                lstrip_blocks=True,
            )
            from app.core.email.formatting import register_filters

            register_filters(self._jinja_env)
            logger.info(f"Email templates loaded from {TEMPLATES_DIR}")
        else:
            logger.warning(f"Email templates directory not found: {TEMPLATES_DIR}")

        self._initialized = True

    @property
    def provider(self) -> EmailProvider:
        """Get the current email provider."""
        self._initialize()
        if self._provider is None:
            raise RuntimeError("Email service not properly initialized")
        return self._provider

    async def resolve_email_availability(
        self,
        db: AsyncSession,
        clinic_id: UUID,
    ) -> tuple[EmailAvailability, EmailProvider | None]:
        """The one authoritative resolution of a clinic's email availability.

        Returns the classification *and* the provider to use for AVAILABLE
        (the clinic's own) — callers needing only the classification
        (``supports()``, connection-testing) can ignore the provider;
        ``send()`` uses both. Never returns a provider for DISABLED,
        UNCONFIGURED, or INVALID_CONFIG — those must never silently use the
        global provider (that was bug A1/A1c's shared root cause with A7).

        Args:
            db: Database session.
            clinic_id: Clinic UUID.

        Returns:
            ``(EmailAvailability, EmailProvider | None)``.
        """
        from sqlalchemy import select

        from app.config import settings as app_settings
        from app.core.email.encryption import decrypt_password
        from app.modules.notifications.models import ClinicSmtpSettings

        # Get clinic SMTP settings
        result = await db.execute(
            select(ClinicSmtpSettings).where(ClinicSmtpSettings.clinic_id == clinic_id)
        )
        settings = result.scalar_one_or_none()

        # SUB-J task 4: the clinic's organization, if any — resolves the
        # new org tier inserted between the clinic row and the global
        # default. A clinic with no organization (nullable at the ORM
        # level for test-fixture convenience, per Clinic's own docstring)
        # behaves exactly as if no org tier existed at all.
        organization_id = await self._clinic_organization_id(db, clinic_id)

        if not settings or not settings.is_active:
            # No override (or an administrator deactivated one without
            # deleting it) — consult the org tier before falling to the
            # deployment's global default.
            return await self._resolve_org_or_global(db, organization_id)

        if settings.provider == "disabled":
            # Email explicitly disabled for this clinic. Never falls back
            # to global or the org tier — that silent fallback was the A1
            # bug; the org tier never overrides an explicit clinic opt-out.
            logger.info(f"Email disabled for clinic {clinic_id}")
            return EmailAvailability.DISABLED, None

        if settings.provider == "console":
            if not await self._clinic_smtp_override_allowed(db, organization_id):
                return await self._resolve_org_or_global(db, organization_id)
            return EmailAvailability.AVAILABLE, ConsoleProvider()

        if settings.provider == "smtp" and not settings.host:
            # Clinic selected SMTP but never finished configuring it.
            # Never falls back to global or the org tier — that would
            # send from a different, unexpected identity than the clinic
            # set up. The org tier is never consulted for an explicitly
            # broken clinic config.
            logger.warning(
                f"Clinic {clinic_id} has an incomplete SMTP configuration "
                "(provider=smtp, no host) — email will not be sent, and "
                "will not fall back to the global provider."
            )
            return EmailAvailability.INVALID_CONFIG, None

        if settings.provider == "smtp" and settings.host:
            if not await self._clinic_smtp_override_allowed(db, organization_id):
                return await self._resolve_org_or_global(db, organization_id)

            # Decrypt password if set
            password = None
            if settings.password_encrypted:
                password = decrypt_password(settings.password_encrypted)

            return EmailAvailability.AVAILABLE, SMTPProvider(
                host=settings.host,
                port=settings.port,
                username=settings.username,
                password=password,
                use_tls=settings.use_tls,
                use_ssl=settings.use_ssl,
                default_from_email=settings.from_email or "",
                default_from_name=settings.from_name or app_settings.EMAIL_FROM_NAME,
            )

        # Unrecognized provider value — a genuine misconfiguration, not an
        # authorized "no override" case. Never silently uses global.
        logger.warning(f"Clinic {clinic_id} has an unrecognized email provider value")
        return EmailAvailability.INVALID_CONFIG, None

    async def clinic_smtp_override_in_effect(self, db: AsyncSession, clinic_id: UUID) -> bool:
        """Whether a clinic's own ``ClinicSmtpSettings`` row (active,
        not disabled) is actually the row governing its email resolution
        — i.e. organization policy hasn't overridden it away.

        GitHub #108 (DF-107): the integration-health view used to read
        ``settings.is_verified`` directly off the clinic's own row
        whenever one existed, with no check that the row was actually
        IN USE — an organization that disallows the clinic override
        (``OrganizationEmailSettings.allow_clinic_smtp_override=False``)
        makes ``resolve_email_availability`` route to the org/global tier
        instead, so a verified-looking clinic row can be sitting
        completely unused. Callers needing a meaningful "verified" value
        must gate it on this returning ``True`` first — never inherit
        verification from an unused override.
        """
        from sqlalchemy import select

        from app.modules.notifications.models import ClinicSmtpSettings

        settings = (
            await db.execute(
                select(ClinicSmtpSettings).where(ClinicSmtpSettings.clinic_id == clinic_id)
            )
        ).scalar_one_or_none()
        if settings is None or not settings.is_active or settings.provider == "disabled":
            return False
        organization_id = await self._clinic_organization_id(db, clinic_id)
        return await self._clinic_smtp_override_allowed(db, organization_id)

    @staticmethod
    async def _clinic_organization_id(db: AsyncSession, clinic_id: UUID) -> UUID | None:
        from sqlalchemy import select

        from app.core.auth.models import Clinic

        return await db.scalar(select(Clinic.organization_id).where(Clinic.id == clinic_id))

    @staticmethod
    async def _clinic_smtp_override_allowed(db: AsyncSession, organization_id: UUID | None) -> bool:
        """Whether a clinic under ``organization_id`` may keep using its
        own ``ClinicSmtpSettings`` row. ``True`` when there is no
        organization, or the organization has no settings row yet — "no
        policy exists yet" is never treated as an implicit disable."""
        if organization_id is None:
            return True

        from sqlalchemy import select

        from app.modules.notifications.models import OrganizationEmailSettings

        org_settings = await db.scalar(
            select(OrganizationEmailSettings).where(
                OrganizationEmailSettings.organization_id == organization_id
            )
        )
        if org_settings is None:
            return True
        return org_settings.allow_clinic_smtp_override

    async def _resolve_org_or_global(
        self, db: AsyncSession, organization_id: UUID | None
    ) -> tuple[EmailAvailability, EmailProvider | None]:
        """The org tier itself — consulted whenever the clinic row is
        absent/inactive, or its override has been disabled by the
        organization. ``None`` organization (no org tier at all) behaves
        exactly as the pre-SUB-J GLOBAL_FALLBACK return (Review Focus #5)."""
        if organization_id is None:
            return EmailAvailability.GLOBAL_FALLBACK, None

        from sqlalchemy import select

        from app.config import settings as app_settings
        from app.core.email.encryption import decrypt_password
        from app.modules.notifications.models import OrganizationEmailSettings

        org_settings = await db.scalar(
            select(OrganizationEmailSettings).where(
                OrganizationEmailSettings.organization_id == organization_id
            )
        )
        if org_settings is None or not org_settings.smtp_host:
            # Org absent, or identity-only (no SMTP of its own): the org's
            # from_name/from_email/reply_to — if any — are applied by
            # send() itself, gated by the domain rule; availability stays
            # GLOBAL_FALLBACK either way.
            return EmailAvailability.GLOBAL_FALLBACK, None

        password = None
        if org_settings.smtp_password_encrypted:
            password = decrypt_password(org_settings.smtp_password_encrypted)

        return EmailAvailability.AVAILABLE, SMTPProvider(
            host=org_settings.smtp_host,
            port=org_settings.smtp_port,
            username=org_settings.smtp_username,
            password=password,
            use_tls=org_settings.smtp_use_tls,
            use_ssl=org_settings.smtp_use_ssl,
            default_from_email=org_settings.from_email or "",
            default_from_name=org_settings.from_name or app_settings.EMAIL_FROM_NAME,
        )

    async def _org_sender_identity_for_global_fallback(
        self, db: AsyncSession, clinic_id: UUID
    ) -> tuple[str | None, str, str | None] | None:
        """The identity-only case of the resolution matrix: an org with
        no SMTP of its own but its own sender identity. Returns
        ``(from_name, from_email, reply_to)`` or ``None`` when no such
        identity applies — including when it exists but fails the
        domain gate (defense-in-depth: enforced again here even though
        Task 5's write boundary is the primary enforcement point, so a
        row written before that validation existed can never result in
        sending from an unauthorized domain)."""
        organization_id = await self._clinic_organization_id(db, clinic_id)
        if organization_id is None:
            return None

        from sqlalchemy import select

        from app.modules.notifications.models import OrganizationEmailSettings

        org_settings = await db.scalar(
            select(OrganizationEmailSettings).where(
                OrganizationEmailSettings.organization_id == organization_id
            )
        )
        if org_settings is None or org_settings.smtp_host or not org_settings.from_email:
            return None

        if not await is_allowed_sender_domain(db, organization_id, org_settings.from_email):
            logger.warning(
                f"Organization {organization_id} sender identity rejected: "
                "from_email domain is not the platform's own sending domain "
                "and no verified custom domain exists."
            )
            return None

        return org_settings.from_name, org_settings.from_email, org_settings.reply_to

    async def describe_availability(self, db: AsyncSession, clinic_id: UUID) -> EmailAvailability:
        """Classification only, for callers that don't need a provider:
        ``EmailAdapter.supports()`` and connection-testing endpoints. One
        extra check this adds beyond ``resolve_email_availability``:
        health-checking a clinic's own, otherwise-AVAILABLE provider, so a
        previously-working provider that is currently failing reports
        TEMPORARILY_UNAVAILABLE rather than a plain AVAILABLE a caller
        might misread as "definitely works right now".
        """
        from app.config import settings as app_settings

        if not app_settings.EMAIL_ENABLED:
            return EmailAvailability.DISABLED

        availability, provider = await self.resolve_email_availability(db, clinic_id)
        if availability is EmailAvailability.AVAILABLE and provider is not None:
            try:
                healthy = await provider.health_check()
            except Exception:  # noqa: BLE001 — a broken health check must not look like a crash
                healthy = False
            if not healthy:
                return EmailAvailability.TEMPORARILY_UNAVAILABLE
        return availability

    @staticmethod
    def _disabled_result() -> EmailResult:
        """Result for a globally disabled instance: nothing sent, nothing failed."""
        return EmailResult(
            status=EmailStatus.SKIPPED,
            provider="disabled",
            error_message="Email is disabled (EMAIL_ENABLED=false)",
        )

    async def send(
        self,
        message: EmailMessage,
        db: AsyncSession | None = None,
        clinic_id: UUID | None = None,
        idempotency_key: str | None = None,
        template_key: str | None = None,
        is_test_send: bool = False,
    ) -> EmailResult:
        """Send an email message.

        Args:
            message: The email message to send.
            db: Database session (required for clinic-specific config).
            clinic_id: Clinic UUID for per-clinic SMTP settings.
            idempotency_key: SUB-A task 7 — forwarded verbatim to
                ``provider.send()``. Stable across every retry of the
                same outbox row (the caller derives it from the row's
                own id), so a retry after an ambiguous outcome (e.g. a
                timeout) reuses the identical key instead of looking
                like a fresh send to a provider that supports idempotent
                retries.
            template_key: Which purpose-based platform sender address to
                fall back to (see ``sender_purpose.py``) when neither the
                caller nor an organization's own sender identity already
                set ``message.from_email``. ``None`` (the default, used by
                every caller that isn't ``send_templated``) keeps the old
                single-address fallback — this only changes behavior for
                templated sends.
            is_test_send: Communications Repair Program Stage 2 — set only
                by ``NotificationGateway.enqueue_test_send``'s dispatch
                path, never accepted from a request body. Skips the
                organization monthly quota reservation below: a test
                send still goes through the real outbox/idempotency-key
                machinery (so retries behave identically to a real send),
                it just must not consume an organization's real email
                allowance or count toward operational stats.

        Returns:
            EmailResult with the status of the operation.
        """
        self._initialize()

        from app.config import settings

        if not settings.EMAIL_ENABLED:
            # Global opt-out: this instance is not meant to deliver mail, so
            # skip without resolving the per-clinic provider or touching the
            # network. The outbox records this as a skip, not a failure.
            return self._disabled_result()

        # SUB-A task 6: suppression enforcement at the one authoritative
        # send chokepoint — not merely recorded by the webhook (Task 3).
        # Checked before resolving any provider (clinic, org, or global):
        # suppression is a fact about the recipient, not about which
        # provider would have been used, so it must gate every path
        # uniformly (Review Focus — a clinic with its own SMTP override
        # gets the same skip as the global/Resend path). Only checkable
        # when a db session is available — the identity/security email
        # path (password reset, email verification) never threads one
        # through, and a lookup that cannot run must never block a
        # mandatory send.
        if db is not None:
            from sqlalchemy import select

            from app.modules.notifications.models import EmailSuppression
            from app.modules.notifications.webhook_support import normalize_email_address

            normalized_recipient = normalize_email_address(message.to_email)
            suppression = (
                await db.execute(
                    select(EmailSuppression).where(
                        EmailSuppression.email_address == normalized_recipient,
                        # GitHub #93 (DF-92): a lifted suppression now
                        # keeps its row (as a tombstone for ordering),
                        # it no longer disappears — the send gate must
                        # check the row's current state, not just
                        # whether a row exists at all.
                        EmailSuppression.active.is_(True),
                    )
                )
            ).scalar_one_or_none()
            if suppression is not None:
                # Never log the raw recipient address (CLAUDE.md: no raw
                # patient email addresses in operational logs).
                logger.info(f"Email send skipped: recipient is suppressed ({suppression.reason})")
                return EmailResult(
                    status=EmailStatus.SKIPPED,
                    provider="suppressed",
                    error_message=f"recipient is suppressed: {suppression.reason}",
                )

        # Resolve provider via the one shared availability policy. Calls
        # with no db/clinic_id (e.g. password-reset — an identity/security
        # concern, never a per-clinic notification preference) are
        # deliberately out of scope for this resolution and always use the
        # global provider, gated only by the global EMAIL_ENABLED check
        # above — exactly today's behavior, unchanged.
        provider = self.provider  # Default to global
        # GitHub #104 (DF-103): whether `provider` ends up being a
        # validated custom SMTP connection (the clinic's own
        # ClinicSmtpSettings, or the organization's own
        # OrganizationEmailSettings SMTP) — gates the platform-default
        # fallback below. That fallback used to apply unconditionally
        # whenever the caller left `from_email` unset (the ordinary case
        # for every templated send), so a correctly-resolved custom SMTP
        # connection almost always transmitted the platform's own
        # address/name instead of the one it was configured to send as:
        # `SMTPProvider._build_message`/`send()` only fall back to their
        # own configured `default_from_email`/`default_from_name` when
        # `message.from_email` is still empty by the time they run.
        used_validated_custom_provider = False
        if db and clinic_id:
            availability, clinic_provider = await self.resolve_email_availability(db, clinic_id)
            if availability in (
                EmailAvailability.DISABLED,
                EmailAvailability.INVALID_CONFIG,
                EmailAvailability.UNCONFIGURED,
            ):
                # Never fall back to global here — that silent fallback
                # was bugs A1/A1c's shared root cause. A clinic that
                # disabled email, or whose own config is incomplete, gets
                # a skip, not a send from an identity it never chose.
                return EmailResult(
                    status=EmailStatus.SKIPPED,
                    provider="none",
                    error_message=f"email not available for clinic {clinic_id} ({availability.value})",
                )
            if availability is EmailAvailability.AVAILABLE and clinic_provider is not None:
                provider = clinic_provider
                used_validated_custom_provider = True
                logger.info(f"Using clinic-specific email provider for clinic {clinic_id}")
                # The organization's own Reply-To is an organizational
                # identity preference, not tied to which specific tier
                # (clinic's own SMTP vs. the org's own SMTP) actually
                # transmits — previously only applied in the
                # GLOBAL_FALLBACK branch below, so it was silently
                # dropped whenever either SMTP tier actually sent.
                organization_id = await self._clinic_organization_id(db, clinic_id)
                if organization_id is not None and not message.reply_to:
                    from app.modules.notifications.models import OrganizationEmailSettings

                    org_settings = await db.scalar(
                        select(OrganizationEmailSettings).where(
                            OrganizationEmailSettings.organization_id == organization_id
                        )
                    )
                    if org_settings is not None and org_settings.reply_to:
                        message.reply_to = org_settings.reply_to
            elif availability is EmailAvailability.GLOBAL_FALLBACK:
                # SUB-J task 4: the identity-only row of the resolution
                # matrix — the global provider is still used to actually
                # send, but an organization with its own sender identity
                # (and no SMTP of its own) may still customize who it's
                # sent as, gated by the domain rule.
                org_identity = await self._org_sender_identity_for_global_fallback(db, clinic_id)
                if org_identity is not None:
                    org_from_name, org_from_email, org_reply_to = org_identity
                    if not message.from_email:
                        message.from_email = org_from_email
                    if not message.from_name:
                        message.from_name = org_from_name
                    if not message.reply_to and org_reply_to:
                        message.reply_to = org_reply_to

            # SUB-J task 6: reserve against the organization's monthly
            # email quota — just before provider.send(), regardless of
            # which tier (clinic's own SMTP, the org's own SMTP, or the
            # global default) ends up actually delivering it: the quota
            # is a governance concept about this organization's total
            # email volume, not about which specific provider handled
            # one send. Only checkable when a stable message identity
            # exists to reserve against — ``idempotency_key`` already
            # carries the outbox row's own id (SUB-A task 7), reused
            # here rather than threading a second, redundant id through
            # this call. A call with no idempotency_key (e.g. a manual
            # connection-test send) has no message to key an idempotent
            # reservation on, so it is not quota-checked — the real
            # notification volume always flows through the outbox and
            # always carries one. Stage 2: a template test-send *does*
            # flow through the outbox (so it still carries one) but must
            # not consume the organization's real allowance -- excluded
            # via ``is_test_send`` instead of by lacking an idempotency_key.
            organization_id = await self._clinic_organization_id(db, clinic_id)
            if organization_id is not None and idempotency_key and not is_test_send:
                try:
                    reservation_id = UUID(idempotency_key)
                except (ValueError, AttributeError, TypeError):
                    reservation_id = None
                if reservation_id is not None:
                    from app.modules.notifications.org_email_quota import (
                        OrganizationEmailQuotaGuard,
                    )

                    allowed = await OrganizationEmailQuotaGuard.check_and_reserve(
                        db, organization_id, reservation_id
                    )
                    if not allowed:
                        return EmailResult(
                            status=EmailStatus.SKIPPED,
                            provider="org_quota_exceeded",
                            error_message=(
                                f"organization {organization_id} has reached its email "
                                "quota for this period"
                            ),
                        )

        # Apply default from address if not set. Precedence, highest first:
        # an explicit message.from_email from the caller (untouched above);
        # a validated custom SMTP identity — the clinic's own or the
        # organization's own, applied by the provider itself once this
        # stays empty (GitHub #104/DF-103 — never overridden here); an
        # organization's own sender identity for the global-fallback,
        # identity-only case (just above, gated by the domain rule); only
        # then this platform default — purpose-routed when a template_key
        # is known, the historical single address otherwise (every
        # non-templated send, unchanged).
        if not message.from_email and not used_validated_custom_provider:
            resolved_from = settings.EMAIL_FROM_ADDRESS
            if template_key:
                # Same "platform domain" concept as is_allowed_sender_domain
                # above: RESEND_SENDING_DOMAIN first (the actual verified
                # domain when using Resend), falling back to
                # EMAIL_FROM_ADDRESS's own domain for SMTP/console
                # deployments that have no Resend domain configured at all.
                domain = settings.RESEND_SENDING_DOMAIN.strip()
                if not domain and "@" in settings.EMAIL_FROM_ADDRESS:
                    domain = settings.EMAIL_FROM_ADDRESS.rsplit("@", 1)[-1]
                if domain:
                    from app.core.email.sender_purpose import sender_address_for_template

                    resolved_from = sender_address_for_template(template_key, domain)
            message.from_email = resolved_from
            message.from_name = message.from_name or settings.EMAIL_FROM_NAME

        result = await provider.send(message, idempotency_key=idempotency_key)

        # GitHub #38 (DF-37): opportunistically persist whichever quota/
        # rate-limit headers the provider returned, so GET /email-usage
        # can report a real, multi-worker-safe platform-wide number
        # instead of the previous always-None stub. Best-effort and
        # non-blocking — `db=None` callers (e.g. identity/security email)
        # simply skip this, same posture as the suppression check above.
        if db is not None and provider.name == "resend" and result.provider_metadata:
            from app.modules.notifications.usage import PlatformEmailProviderUsageService

            await PlatformEmailProviderUsageService.record(
                db, provider.name, result.provider_metadata
            )

        return result

    async def render_templated(
        self,
        template_key: str,
        context: dict,
        subject: str,
        locale: str = "es",
        template_html: str | None = None,
        template_text: str | None = None,
        db: AsyncSession | None = None,
        clinic_id: UUID | None = None,
    ) -> RenderedEmail | None:
        """Render a template's subject/HTML/plaintext body -- never sends.

        This is the one rendering seam ``send_templated`` (below),
        Stage 2's preview endpoint, and test-send all call -- so there is
        exactly one place that builds the branding/currency context and
        resolves override-vs-file-default content. ``template_html``/
        ``template_text`` already double as the "render an unsaved draft"
        mechanism (via ``_render_template``'s ``custom_template`` param):
        passing a draft's own in-progress HTML/text here renders it
        without writing it anywhere.

        Deliberately does not check ``settings.EMAIL_ENABLED`` -- a
        disabled deployment can still preview what a template would look
        like; ``send_templated`` keeps that guard on its own send path.

        Returns ``None`` if neither a custom template nor any file-backed
        default exists for ``template_key``/``locale``.
        """
        self._initialize()

        from app.config import settings

        # Single authoritative branding source for every template's
        # ``default('Dentisflow')``-style fallback — not a literal baked
        # into each template. A caller-supplied ``context`` never collides
        # with this key today, but caller values still win if it ever does.
        context = {
            "product_name": settings.DENTISFLOW_PRODUCT_NAME,
            **context,
        }

        # SUB-F: clinic_logo/brand_color/email/phone/address/currency
        # injected here, once, instead of threading them through every
        # one of handlers.py's ~13 call sites the way clinic_name is
        # today — same "single authoritative source" reasoning as
        # product_name above. Caller-supplied values still win (identical
        # precedence rule). clinic_email/clinic_phone/clinic_address
        # close the "patient communication template variables" gap
        # (clinic location contact details weren't available to any
        # template before this).
        #
        # Stage 1 acceptance review, 2026-12-14: currency used to be a
        # bare hardcoded "EUR" here, regardless of what the clinic
        # actually has configured (``Clinic.currency``, e.g. a Lebanese
        # clinic billing in LBP) -- confirmed live at the time:
        # invoice_sent/budget_sent/credit_note_issued never passed their
        # own `currency` (only payment_recorded did, snapshotting
        # Payment.currency), so those three financial emails were
        # silently mislabeling real money amounts in the wrong currency
        # for any clinic that isn't on EUR. This fallback (the clinic's
        # *current* setting) is correct only when the document genuinely
        # has no currency of its own to snapshot -- it is NOT, by itself,
        # correct for every financial email forever: a document's own
        # issued currency can differ from the clinic's current one if
        # the clinic's base currency changes later (CUR-08). **Correction
        # (GitHub #380, closed): Invoice gained its own `currency` column
        # (CUR-08, `billing/models.py`) after this comment was written --
        # the claim "Neither Invoice nor Budget has its own currency
        # column" is now false for Invoice specifically (still true for
        # Budget, which has none).** `credit_note_issued` now passes its
        # own `currency` (the issued document's CUR-08 snapshot) from
        # `billing/workflow.py`, so this fallback is only reached for
        # that event on a genuinely legacy/missing value. `invoice_sent`/
        # `budget_sent` were not in #380's scope and still rely on this
        # fallback unconditionally -- fixing those the same way is a
        # separate, not-yet-authorized item, not an oversight here.
        # "USD" is only reached when no clinic context exists at all
        # (e.g. a transactional/own-session call with no db/clinic_id),
        # not a silent default that overrides a clinic's real setting.
        _branding_keys = (
            "clinic_logo",
            "brand_color",
            "clinic_email",
            "clinic_phone",
            "clinic_address",
            "currency",
        )
        if (
            db is not None
            and clinic_id is not None
            and any(k not in context for k in _branding_keys)
        ):
            from sqlalchemy import func as _func
            from sqlalchemy import select as _select

            from app.core.auth.models import Clinic as _Clinic
            from app.core.auth.models import Organization as _Organization

            clinic_branding = (
                await db.execute(
                    _select(
                        _Clinic.logo,
                        _Clinic.brand_color,
                        _Clinic.email,
                        _Clinic.phone,
                        _Clinic.address,
                        # Effective currency (Clinic.currency is an optional
                        # override of Organization.base_currency, financial
                        # architecture program F2) — same COALESCE shape as
                        # effective_clinic_currency(), inlined so this stays
                        # one query alongside the other branding fields.
                        _func.coalesce(_Clinic.currency, _Organization.base_currency, "USD"),
                    )
                    .outerjoin(_Organization, _Organization.id == _Clinic.organization_id)
                    .where(_Clinic.id == clinic_id)
                )
            ).first()
            if clinic_branding is not None:
                (
                    logo_value,
                    brand_color_value,
                    email_value,
                    phone_value,
                    address_value,
                    currency_value,
                ) = clinic_branding
                context.setdefault("clinic_logo", logo_value)
                context.setdefault("brand_color", brand_color_value)
                context.setdefault("clinic_email", email_value)
                context.setdefault("clinic_phone", phone_value)
                context.setdefault("clinic_address", address_value or {})
                context.setdefault("currency", currency_value or "USD")
        context.setdefault("currency", "USD")

        # Render HTML template
        body_html = self._render_template(
            template_key=template_key,
            locale=locale,
            context=context,
            extension="html",
            custom_template=template_html,
        )

        if not body_html:
            logger.error(f"Failed to render HTML template: {template_key}")
            return None

        # Render text template (optional)
        body_text = self._render_template(
            template_key=template_key,
            locale=locale,
            context=context,
            extension="txt",
            custom_template=template_text,
        )
        if not body_text:
            # SUB-F: no hand-written .txt for this template/locale — derive
            # one from the HTML body that just rendered correctly, instead
            # of shipping an email with no plain-text part at all.
            from app.core.email.html_to_text import html_to_plain_text

            body_text = html_to_plain_text(body_html) or None

        # Render subject if it contains template syntax
        rendered_subject = subject
        if "{{" in subject or "{%" in subject:
            try:
                rendered_subject = self._jinja_env.from_string(subject).render(context)
            except Exception as e:
                logger.warning(f"Failed to render subject template: {e}")

        return RenderedEmail(
            subject=rendered_subject, body_html=body_html, body_text=body_text, context=context
        )

    async def send_templated(
        self,
        to_email: str,
        template_key: str,
        context: dict,
        subject: str,
        locale: str = "es",
        to_name: str | None = None,
        from_email: str | None = None,
        from_name: str | None = None,
        reply_to: str | None = None,
        cc: list[str] | None = None,
        bcc: list[str] | None = None,
        template_html: str | None = None,
        template_text: str | None = None,
        attachments: list[dict] | None = None,
        db: AsyncSession | None = None,
        clinic_id: UUID | None = None,
        idempotency_key: str | None = None,
        is_test_send: bool = False,
    ) -> EmailResult:
        """Send an email using a template.

        Renders via ``render_templated`` (the shared rendering seam) and
        hands the result to ``send()``.

        Args:
            to_email: Recipient email address.
            template_key: Template identifier (e.g., 'appointment_confirmation').
            context: Template context variables.
            subject: Email subject (can include template variables).
            locale: Language code for template selection (default 'es').
            to_name: Recipient name (optional).
            from_email: Sender email (optional, uses default).
            from_name: Sender name (optional, uses default).
            reply_to: Reply-to address (optional).
            cc: CC recipients (optional).
            bcc: BCC recipients (optional).
            template_html: Custom HTML template content (overrides file template).
            template_text: Custom text template content (overrides file template).
            db: Database session (required for clinic-specific config).
            clinic_id: Clinic UUID for per-clinic SMTP settings.
            idempotency_key: forwarded verbatim to ``send()`` — see its own docstring.
            is_test_send: forwarded verbatim to ``send()`` — Stage 2's template
                test-send skips organization quota reservation when set.

        Returns:
            EmailResult with the status of the operation.
        """
        self._initialize()

        from app.config import settings

        if not settings.EMAIL_ENABLED:
            # Guarded here too: a disabled instance must not render (and then
            # fail on) a template it is never going to deliver.
            return self._disabled_result()

        rendered = await self.render_templated(
            template_key=template_key,
            context=context,
            subject=subject,
            locale=locale,
            template_html=template_html,
            template_text=template_text,
            db=db,
            clinic_id=clinic_id,
        )
        if rendered is None:
            return EmailResult(
                status=EmailStatus.FAILED,
                provider=self.provider.name,
                error_message=f"Template not found: {template_key}",
            )

        message = EmailMessage(
            to_email=to_email,
            to_name=to_name,
            subject=rendered.subject,
            body_html=rendered.body_html,
            body_text=rendered.body_text,
            from_email=from_email,
            from_name=from_name,
            reply_to=reply_to,
            cc=cc or [],
            bcc=bcc or [],
            attachments=attachments or [],
        )

        return await self.send(
            message,
            db=db,
            clinic_id=clinic_id,
            idempotency_key=idempotency_key,
            template_key=template_key,
            is_test_send=is_test_send,
        )

    def _render_template(
        self,
        template_key: str,
        locale: str,
        context: dict,
        extension: str = "html",
        custom_template: str | None = None,
    ) -> str | None:
        """Render a Jinja2 template.

        Args:
            template_key: Template identifier.
            locale: Language code.
            context: Template context.
            extension: File extension (html or txt).
            custom_template: Custom template string (overrides file).

        Returns:
            Rendered template string, or None if template not found.
        """
        # If custom template provided, use it directly
        if custom_template:
            try:
                return self._jinja_env.from_string(custom_template).render(context)
            except Exception as e:
                logger.error(f"Failed to render custom template: {e}")
                return None

        if not self._jinja_env:
            logger.warning("Jinja2 environment not initialized")
            return None

        # Try locale-specific template first, then base locale(if overlay locale),
        # then fallback to default
        template_paths = [
            f"{locale}/{template_key}.{extension}",
        ]
        if locale == "pt-BR":
            template_paths.append(f"pt/{template_key}.{extension}")
        template_paths.extend(
            [
                f"en/{template_key}.{extension}",
                f"default/{template_key}.{extension}",
                f"{template_key}.{extension}",
            ]
        )

        for template_path in template_paths:
            try:
                template = self._jinja_env.get_template(template_path)
                # base.html reads ``locale`` for ``lang``/``dir``; the
                # table-based macros (``_macros.html``) read ``rtl``
                # directly rather than re-deriving it from ``locale`` in
                # every macro — one source, computed once, here.
                return template.render({"locale": locale, "rtl": locale == "ar", **context})
            except Exception:
                continue

        logger.warning(f"Template not found: {template_key}.{extension} for locale {locale}")
        return None

    def render_default_subject(self, template_key: str, locale: str) -> str | None:
        """Render a template's own ``{% block title %}`` as its default
        subject line — the Communications Repair Program's Stage 1 fix for
        a real bug: the gateway's subject fallback (``gateway.py``'s
        ``enqueue``) was ``None`` for every notification type with no
        ``NotificationTemplate`` DB row (today, nearly all of them), which
        ``channels/email_adapter.py`` then papered over with a hardcoded,
        unlocalized ``"Notificación: {template_key}"``.

        Every one of the 22 real templates already carries a well-written,
        per-locale subject in its own ``title`` block — this reads THAT,
        through the one Jinja environment every other render goes through,
        instead of adding a second, hand-maintained subject registry that
        could drift from the template content. ``clinic_name`` is left
        unset so the template's own ``| default(product_name)`` fallback
        applies, exactly as it does for a real send missing that key.
        """
        self._initialize()
        if not self._jinja_env:
            return None
        try:
            template = self._jinja_env.get_template(f"{locale}/{template_key}.html")
        except Exception:
            return None
        if "title" not in template.blocks:
            return None
        from app.config import settings

        context = {
            "product_name": settings.DENTISFLOW_PRODUCT_NAME,
            "locale": locale,
            "rtl": locale == "ar",
        }
        try:
            ctx = template.new_context(context)
            return "".join(template.blocks["title"](ctx)).strip() or None
        except Exception:
            logger.warning(f"Failed to render title block for {template_key}/{locale}")
            return None

    def read_source(self, template_key: str, locale: str, extension: str = "html") -> str | None:
        """The literal, unrendered file content for ``{locale}/{template_key}
        .{extension}`` -- used to seed a clinic's override with the real
        current default instead of a blank form (Communications Repair
        Program, Stage 1: "editing a system template must create the
        appropriate scoped override... seeded from the real file-based
        content"). Safe to store verbatim as a ``NotificationTemplate
        .body_html``/``body_text`` override: both are later rendered via
        ``self._jinja_env.from_string(...)`` (see ``_render_template``'s
        ``custom_template`` branch), the same environment and loader this
        method reads from, so a literal ``{% extends "base.html" %}`` or
        macro import in the source resolves identically either way.
        """
        self._initialize()
        if not self._jinja_env or not self._jinja_env.loader:
            return None
        try:
            source, _, _ = self._jinja_env.loader.get_source(
                self._jinja_env, f"{locale}/{template_key}.{extension}"
            )
        except Exception:
            return None
        return source

    def _undeclared_variables_in_ast(self, ast) -> set[str]:
        """Shared by ``required_variables`` (a known file's source) and
        ``required_variables_from_source`` (GitHub #155 — arbitrary,
        not-yet-saved source, e.g. a custom clinic template) — the same
        AST-walking correction either way.

        ``find_undeclared_variables`` is a conservative heuristic, not a
        real scope analyzer (the Jinja docs say as much) -- confirmed
        live: every one of this project's templates does
        ``{% import "_macros.html" as c %}`` plus
        ``{% set lines %}...{% endset %}``-style capture blocks, and both
        the import alias and the capture-block target came back flagged
        as "undeclared" even though they're plainly assigned within the
        template itself. Walked the AST directly for
        ``Assign``/``AssignBlock``/``Import`` targets and subtract those
        too, rather than accept the false positives.
        """
        from jinja2 import nodes

        declared: set[str] = set()
        for node in ast.find_all((nodes.Assign, nodes.AssignBlock)):
            if isinstance(node.target, nodes.Name):
                declared.add(node.target.name)
        for node in ast.find_all(nodes.Import):
            # Jinja's own `Import.target` is a plain `str` (the alias),
            # not a `Name` node -- unlike Assign/AssignBlock above.
            if isinstance(node.target, str):
                declared.add(node.target)

        return meta.find_undeclared_variables(ast) - _ALWAYS_PROVIDED_CONTEXT_KEYS - declared

    def required_variables(self, template_key: str, locale: str) -> set[str] | None:
        """The context keys ``{locale}/{template_key}.html`` actually
        references, derived from the template's own source via Jinja's
        static analyzer rather than a second, hand-written manifest that
        could silently drift from the real file. Returns ``None`` when
        the file doesn't exist (so a caller can distinguish "no variables
        needed" from "no such template") rather than an empty set for
        both.
        """
        self._initialize()
        if not self._jinja_env or not self._jinja_env.loader:
            return None
        try:
            source, _, _ = self._jinja_env.loader.get_source(
                self._jinja_env, f"{locale}/{template_key}.html"
            )
        except Exception:
            return None
        try:
            ast = self._jinja_env.parse(source)
        except Exception:
            logger.warning(f"Failed to parse {template_key}/{locale} for variable introspection")
            return None
        return self._undeclared_variables_in_ast(ast)

    def required_variables_from_source(self, *sources: str | None) -> set[str]:
        """GitHub #155: the union of variable names referenced across one
        or more arbitrary Jinja source strings (typically a custom
        template's own subject/body_html/body_text, none of which has a
        file on disk to introspect) — the typed, AST-based counterpart to
        ``notifications.service.validate_required_variables``'s substring
        check, which only ever worked for a catalog key with a real file.
        Parsing untrusted source is itself safe (it never executes
        anything); only ``render()`` needs the sandbox. A source that
        fails to parse is skipped for that one piece rather than raising
        — the caller's own publish-time Jinja syntax check (a real
        ``.render()`` against sample data) is what should surface a
        genuine syntax error, not this introspection pass.
        """
        self._initialize()
        if not self._jinja_env:
            return set()
        found: set[str] = set()
        for source in sources:
            if not source:
                continue
            try:
                ast = self._jinja_env.parse(source)
            except Exception:
                continue
            found |= self._undeclared_variables_in_ast(ast)
        return found

    async def health_check(self) -> bool:
        """Check if the email service is healthy.

        Returns:
            True if the service can send emails, False otherwise.
        """
        self._initialize()
        return await self.provider.health_check()

    def get_provider_name(self) -> str:
        """Get the name of the current provider.

        Returns:
            Provider name string.
        """
        self._initialize()
        return self.provider.name


# Global singleton instance
email_service = EmailService()
