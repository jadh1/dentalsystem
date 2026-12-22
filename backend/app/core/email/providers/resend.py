"""Resend email provider.

Sends email through Resend's HTTP API (https://resend.com) using a
*sending-scoped* API key. See the credential-scoping note on
``RESEND_API_KEY`` / ``RESEND_DOMAINS_API_KEY`` in ``app/config.py``:
this provider is constructed with (and only ever reads) the
sending-scoped key — it never accepts or reads the separate
domain-management-scoped key (``RESEND_DOMAINS_API_KEY``), which exists
for a different, future client (SUB-K's ``ResendDomainsClient``). Kept
least-privileged on purpose: a leaked sending key should never be able
to touch domain/DNS configuration.
"""

import logging
import uuid
from datetime import UTC, datetime
from typing import Any

import httpx

from app.core.email.providers.base import (
    EmailMessage,
    EmailProvider,
    EmailResult,
    EmailStatus,
)

logger = logging.getLogger(__name__)

RESEND_API_URL = "https://api.resend.com/emails"
_TIMEOUT = 30.0

# Resend documents 429 as its rate-limit/quota status; 401/403 are both
# "the key does not authorize this call" (missing, revoked, or scoped
# too narrowly) and are treated as a terminal auth failure rather than a
# transient one — retrying the exact same request with the exact same
# key will never succeed.
_RATE_LIMIT_STATUS_CODE = 429
_AUTH_FAILURE_STATUS_CODES = frozenset({401, 403})

# GitHub #38 (DF-37): Resend documents these on every API response
# (confirmed against Resend's own current API reference, 2026-12-22) —
# `x-resend-daily-quota`/`x-resend-monthly-quota` are the account's real
# sending allowance, the `ratelimit-*` trio is the request-rate limit.
# Both are account-wide (this deployment has one shared RESEND_API_KEY,
# see `app/config.py`), never a per-clinic figure — callers must report
# them as platform-wide, same rule as copilot's shared-OpenRouter-key fix.
_QUOTA_HEADER_NAMES = (
    "x-resend-daily-quota",
    "x-resend-monthly-quota",
    "ratelimit-limit",
    "ratelimit-remaining",
    "ratelimit-reset",
)


def _quota_headers(response: httpx.Response) -> dict[str, str]:
    """Extract whichever of Resend's documented quota/rate-limit headers
    are present on this response, keyed by their own header name."""
    return {
        name: response.headers[name] for name in _QUOTA_HEADER_NAMES if name in response.headers
    }


class ResendProvider(EmailProvider):
    """Email provider using Resend's HTTP API.

    Construct with the deployment's sending-scoped ``RESEND_API_KEY``
    (never the domain-management-scoped ``RESEND_DOMAINS_API_KEY`` — see
    the module docstring). ``environment`` and
    ``test_recipient_allowlist`` together implement the Global Constraint
    that no live Resend call outside production may reach a real
    (non-allowlisted) recipient address.
    """

    def __init__(
        self,
        sending_api_key: str,
        webhook_secret: str,
        sending_domain: str,
        default_from_email: str,
        default_from_name: str,
        test_recipient_allowlist: list[str] | None = None,
        environment: str = "production",
    ) -> None:
        """Initialize the Resend provider.

        Args:
            sending_api_key: Resend API key with sending-only scope. Used
                as the ``Authorization: Bearer`` credential for every
                ``send()`` call. Never logged.
            webhook_secret: Resend webhook signing secret. Not used by
                ``send()`` itself (a future inbound-webhook verifier reads
                it) — carried here so every Resend credential is wired
                through one place.
            sending_domain: The verified sending domain emails are sent
                from. Not currently validated against ``from_email`` by
                this provider (that validation, if any, belongs to
                SUB-K's domain-management client) — carried for parity
                with the other constructor args and future use.
            default_from_email: Default sender address when a message
                doesn't set its own.
            default_from_name: Default sender display name.
            test_recipient_allowlist: Recipient addresses allowed to
                receive a real Resend send while ``environment`` is not
                ``"production"``. Enforced before any network call.
            environment: The deployment's ``ENVIRONMENT`` setting value.
                Only ``"production"`` skips the allowlist enforcement.
        """
        self._sending_api_key = sending_api_key
        self._webhook_secret = webhook_secret
        self._sending_domain = sending_domain
        self._default_from_email = default_from_email
        self._default_from_name = default_from_name
        self._test_recipient_allowlist = list(test_recipient_allowlist or [])
        self._environment = environment

    @property
    def name(self) -> str:
        return "resend"

    def _build_payload(self, message: EmailMessage) -> dict[str, Any]:
        """Build the JSON payload Resend's ``POST /emails`` expects."""
        from_email = message.from_email or self._default_from_email
        from_name = message.from_name or self._default_from_name

        payload: dict[str, Any] = {
            "from": f"{from_name} <{from_email}>" if from_name else from_email,
            "to": [message.to_email],
            "subject": message.subject,
            "html": message.body_html,
        }
        if message.body_text:
            payload["text"] = message.body_text
        if message.cc:
            payload["cc"] = list(message.cc)
        if message.bcc:
            payload["bcc"] = list(message.bcc)
        if message.reply_to:
            payload["reply_to"] = message.reply_to
        if message.headers:
            payload["headers"] = dict(message.headers)
        if message.attachments:
            payload["attachments"] = [
                {
                    "filename": attachment.get("filename", "attachment"),
                    "content": attachment.get("content", ""),
                }
                for attachment in message.attachments
            ]
        return payload

    def _reject_non_allowlisted_recipient(self, message: EmailMessage) -> EmailResult | None:
        """Enforce the test-recipient allowlist outside production.

        Checked first, before any network call, so a misconfigured
        non-production environment can never reach Resend's API with a
        real patient address — see the Global Constraint in the SUB-A
        plan ("never send to a real patient address; any live Resend call
        in a test must use an address from RESEND_TEST_RECIPIENT_ALLOWLIST,
        enforced in code").

        Returns:
            A FAILED ``EmailResult`` if the recipient is rejected, else
            ``None`` (caller should proceed to send).
        """
        if self._environment == "production":
            return None
        if message.to_email in self._test_recipient_allowlist:
            return None

        logger.error(
            "Resend send rejected: recipient is not in "
            "RESEND_TEST_RECIPIENT_ALLOWLIST for environment=%s. Refusing "
            "to risk sending a real email from a non-production environment.",
            self._environment,
        )
        return EmailResult(
            status=EmailStatus.FAILED,
            provider=self.name,
            message_id=f"resend-rejected-{uuid.uuid4()}",
            error_message=(
                "Recipient is not in RESEND_TEST_RECIPIENT_ALLOWLIST: refusing "
                f"to send from a non-production environment ({self._environment})."
            ),
            provider_metadata={"retryable": False, "reason": "recipient_not_allowlisted"},
            # GitHub #92 (DF-91): provider_metadata["retryable"] alone
            # never stopped retries — gateway.py only reads the
            # top-level failure_classification field (same convention
            # the auth-failure branch below already uses). Without it,
            # a definitively blocked non-allowlisted recipient was
            # retried as if transient, burning worker capacity on a
            # request that will never reach a provider submission no
            # matter how many times it's retried.
            failure_classification="permanent",
        )

    async def send(self, message: EmailMessage, idempotency_key: str | None = None) -> EmailResult:
        """Send an email via Resend's HTTP API.

        Args:
            message: The email message to send.
            idempotency_key: When provided, sent as Resend's
                ``Idempotency-Key`` request header so a retried call with
                the same key does not result in a duplicate send. ``None``
                (the default) omits the header entirely — Task 7 is what
                supplies a real value from the outbox/retry layer.

        Returns:
            EmailResult with the status of the operation. Non-2xx
            responses are classified: 429 (rate limit/quota) and any
            other non-2xx are retryable; 401/403 (auth failure) are not.
        """
        rejection = self._reject_non_allowlisted_recipient(message)
        if rejection is not None:
            return rejection

        message_id = f"resend-{uuid.uuid4()}"
        headers = {
            "Authorization": f"Bearer {self._sending_api_key}",
            "Content-Type": "application/json",
        }
        if idempotency_key is not None:
            headers["Idempotency-Key"] = idempotency_key

        payload = self._build_payload(message)

        try:
            async with httpx.AsyncClient(timeout=_TIMEOUT) as client:
                response = await client.post(RESEND_API_URL, json=payload, headers=headers)
        except httpx.HTTPError as exc:
            logger.error(f"Resend request failed: {exc}")
            return EmailResult(
                status=EmailStatus.FAILED,
                provider=self.name,
                message_id=message_id,
                error_message=f"Resend request failed: {exc}",
                provider_metadata={"retryable": True, "reason": "request_error"},
                # A network-level failure (timeout, connection error) means
                # we genuinely do not know whether Resend received and
                # accepted the request before the failure — "ambiguous",
                # not "transient": a retry here must go through the
                # idempotent path (Task 7), never a bare fresh send.
                failure_classification="ambiguous",
            )

        # GitHub #38: captured once, merged into every branch's own
        # provider_metadata below (including the success path) — never
        # dropped just because a particular status code already had its
        # own metadata shape before this fix.
        quota_meta = _quota_headers(response)

        if response.status_code == _RATE_LIMIT_STATUS_CODE:
            retry_after = response.headers.get("retry-after")
            logger.warning(f"Resend rate limit exceeded (429); retry-after={retry_after}")
            return EmailResult(
                status=EmailStatus.FAILED,
                provider=self.name,
                message_id=message_id,
                error_message="Resend rate limit exceeded (429)",
                provider_metadata={
                    **quota_meta,
                    "retryable": True,
                    "status_code": response.status_code,
                    "retry_after": retry_after,
                },
                failure_classification="rate_limited",
            )

        if response.status_code in _AUTH_FAILURE_STATUS_CODES:
            # Resend returns 403 for two very different problems that must
            # not be reported identically (EA-4 app-path verification,
            # 2026-12-13, found this conflating a real misconfiguration
            # with a key problem): `name: "validation_error"` means the
            # request itself is rejected — most commonly the From
            # address's domain isn't verified in this account — the key is
            # fine. An actually revoked/wrong-scope key reports a
            # different `name` (e.g. "authentication_error" /
            # "restricted_api_key"). Both are non-retryable, but only the
            # second should ever point someone at rotating the key.
            try:
                error_body = response.json()
            except ValueError:
                error_body = {}
            error_name = error_body.get("name") if isinstance(error_body, dict) else None
            error_detail = error_body.get("message") if isinstance(error_body, dict) else None

            if error_name == "validation_error":
                message = f"Resend rejected the request (status {response.status_code}): {error_detail or 'validation_error'}"
                logger.error(message)
                return EmailResult(
                    status=EmailStatus.FAILED,
                    provider=self.name,
                    message_id=message_id,
                    error_message=message,
                    provider_metadata={
                        **quota_meta,
                        "retryable": False,
                        "status_code": response.status_code,
                        "resend_error_name": error_name,
                    },
                    # Not an auth problem — don't let a caller interpret
                    # this as "retry won't help because of the key"; it
                    # needs a config fix (From address / sending domain),
                    # not a key rotation.
                    failure_classification="permanent",
                )

            logger.error(f"Resend authentication failed (status {response.status_code})")
            return EmailResult(
                status=EmailStatus.FAILED,
                provider=self.name,
                message_id=message_id,
                error_message=f"Resend authentication failed (status {response.status_code})",
                provider_metadata={
                    **quota_meta,
                    "retryable": False,
                    "status_code": response.status_code,
                },
                # 401/403: the exact same request will never succeed by
                # retrying — a misconfigured/revoked key, not a transient
                # condition. Stops the outbox from burning retry budget
                # on it (Task 7).
                failure_classification="permanent",
            )

        if response.status_code >= 400:
            logger.error(f"Resend returned an error (status {response.status_code})")
            return EmailResult(
                status=EmailStatus.FAILED,
                provider=self.name,
                message_id=message_id,
                error_message=f"Resend returned an error (status {response.status_code})",
                provider_metadata={
                    **quota_meta,
                    "retryable": True,
                    "status_code": response.status_code,
                },
                failure_classification="transient",
            )

        try:
            data = response.json()
        except ValueError:
            data = {}
        resend_message_id = data.get("id") if isinstance(data, dict) else None

        # SUB-A task 9: never log the raw recipient address or subject
        # (CLAUDE.md: no raw patient email addresses or sensitive
        # subjects in operational logs) — the provider's own message_id
        # is enough to correlate this send in the logs.
        logger.info(f"Email sent via Resend (message_id={resend_message_id or message_id})")
        return EmailResult(
            status=EmailStatus.SUCCESS,
            provider=self.name,
            message_id=resend_message_id or message_id,
            sent_at=datetime.now(UTC),
            provider_metadata=quota_meta or None,
        )

    async def health_check(self) -> bool:
        """Report configured-and-ready without a network call.

        Resend's API keys support a restricted "sending access" scope
        distinct from full/domain-management access, and Resend does not
        clearly document a lightweight endpoint guaranteed available to a
        sending-only-scoped key as of this writing. The original design
        for this method (``GET /domains``) is a domain-management
        operation a sending-only key may not be authorized to call at
        all — using it here would make a *correctly* least-privileged
        production deployment report permanently unhealthy, which is
        worse than not network-verifying health at all. Rather than guess
        at an undocumented endpoint (or fall back to ``/domains`` and risk
        exactly that false-unhealthy outcome), this intentionally matches
        ``EmailProvider``'s own abstract default: report healthy whenever
        the provider is constructed (i.e. configured), with no network
        call. This is a final decision for this provider, not a
        placeholder.
        """
        return True
