"""Base email provider interface and data classes."""

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum
from typing import Literal


class EmailHeaderInjectionError(ValueError):
    """Raised when an email header field contains newline characters that could enable header injection attacks."""

    pass


def _reject_crlf(value: str | None, field: str) -> None:
    """Validate that a field value does not contain CR or LF characters.

    Args:
        value: The value to validate (None values are ignored).
        field: The name of the field being validated (used in error messages).

    Raises:
        EmailHeaderInjectionError: If the value contains '\r' or '\n'.
    """
    if value is not None and ("\r" in value or "\n" in value):
        raise EmailHeaderInjectionError(f"{field} contains a header-breaking newline")


class EmailStatus(StrEnum):
    """Status of an email send operation."""

    SUCCESS = "success"
    FAILED = "failed"
    SKIPPED = "skipped"


@dataclass
class EmailMessage:
    """Represents an email message to be sent.

    Attributes:
        to_email: Recipient email address.
        to_name: Recipient name (optional).
        subject: Email subject line.
        body_html: HTML body content.
        body_text: Plain text body content (optional, auto-generated if not provided).
        from_email: Sender email address (optional, uses default if not provided).
        from_name: Sender name (optional, uses default if not provided).
        reply_to: Reply-to email address (optional).
        cc: List of CC recipients.
        bcc: List of BCC recipients.
        headers: Additional email headers.
        attachments: List of attachment dictionaries with 'filename', 'content', 'mime_type'.
    """

    to_email: str
    subject: str
    body_html: str
    to_name: str | None = None
    body_text: str | None = None
    from_email: str | None = None
    from_name: str | None = None
    reply_to: str | None = None
    cc: list[str] = field(default_factory=list)
    bcc: list[str] = field(default_factory=list)
    headers: dict[str, str] = field(default_factory=dict)
    attachments: list[dict] = field(default_factory=list)

    def __post_init__(self) -> None:
        """Validate that header fields do not contain CRLF characters that could enable injection attacks."""
        _reject_crlf(self.subject, "subject")
        _reject_crlf(self.to_name, "to_name")
        _reject_crlf(self.from_name, "from_name")
        _reject_crlf(self.reply_to, "reply_to")

        # Validate header keys and values
        for key, value in self.headers.items():
            _reject_crlf(key, f"headers.{key} (key)")
            _reject_crlf(value, f"headers.{key} (value)")


@dataclass
class EmailResult:
    """Result of an email send operation.

    Attributes:
        status: The status of the operation (success, failed, skipped).
        message_id: Provider-assigned message ID (if successful).
        error_message: Error description (if failed).
        provider: Name of the provider that handled the email.
        sent_at: Timestamp when the email was sent.
        provider_metadata: Provider-specific diagnostic data (e.g. HTTP
            status code, rate-limit/retry-after headers) that a caller may
            use to decide whether a failed send is worth retrying. Never
            populated with request/response bodies or credentials — only
            small, non-PII scalars (status codes, retry hints).
    """

    status: EmailStatus
    provider: str
    message_id: str | None = None
    error_message: str | None = None
    sent_at: datetime | None = None
    provider_metadata: dict | None = None
    # SUB-A task 7: precise failure classification, read by the outbox's
    # retry loop (NotificationGateway._mark_failed) to decide how to
    # retry, not just whether to. "permanent" (e.g. 401/403 — the exact
    # same request will never succeed) stops further retry attempts
    # immediately rather than burning the retry budget on a
    # misconfiguration; "rate_limited" is honored via the existing
    # provider_metadata retry_after mechanism; "transient"/"ambiguous"
    # use the normal backoff. None means "no provider opinion" (e.g.
    # ConsoleProvider, or SUCCESS/SKIPPED results, where this is moot).
    failure_classification: (
        Literal["permanent", "transient", "rate_limited", "ambiguous"] | None
    ) = None

    @property
    def is_success(self) -> bool:
        """Check if the email was sent successfully."""
        return self.status == EmailStatus.SUCCESS


class EmailProvider(ABC):
    """Abstract base class for email providers.

    All email providers must implement this interface to be compatible
    with the email service.
    """

    @property
    @abstractmethod
    def name(self) -> str:
        """Return the name of this provider."""
        pass

    @abstractmethod
    async def send(self, message: EmailMessage, idempotency_key: str | None = None) -> EmailResult:
        """Send an email message.

        Args:
            message: The email message to send.
            idempotency_key: When provided, a stable identifier (SUB-A
                task 7: the outbox row's own id) a provider that supports
                idempotent retries may use so a retried call after an
                ambiguous outcome (e.g. a request timeout) does not
                produce a duplicate send. A provider with no such
                mechanism (``ConsoleProvider``, ``SMTPProvider``) ignores
                this parameter.

        Returns:
            EmailResult with the status of the operation.
        """
        pass

    async def health_check(self) -> bool:
        """Check if the provider is healthy and can send emails.

        Returns:
            True if the provider is operational, False otherwise.
        """
        return True

    async def close(self) -> None:
        """Clean up any resources used by the provider."""
        pass
