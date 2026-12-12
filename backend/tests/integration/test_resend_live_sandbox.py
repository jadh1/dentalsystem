"""Guarded live Resend sandbox test (SUB-A task 10).

This is the one test in the suite allowed to make a real network call to
Resend's live API. It is gated two independent ways, and both must be
cleared before a single byte goes over the wire:

1. `pytestmark` skips the whole module unless an operator has explicitly
   exported `RESEND_LIVE_TEST_RECIPIENT` — never set by CI, never set by
   `.env`, only by a human running this one test by hand.
2. Even past that gate, the test's own first line of logic asserts
   `settings.ENVIRONMENT != "production"` before touching the network —
   defense-in-depth so a misconfigured environment variable alone can
   never be sufficient to fire a real send against a production-configured
   `settings` object, regardless of what `RESEND_LIVE_TEST_RECIPIENT` names.

Do not run this automatically as part of the regression suite. It is not
invoked by this session's own verification steps, and must not be wired
into CI without separate, explicit authorization (see CLAUDE.md's
authorization boundaries on live email sends).
"""

import os

import pytest

from app.config import settings
from app.core.email.providers.base import EmailMessage, EmailStatus
from app.core.email.providers.resend import ResendProvider

pytestmark = pytest.mark.skipif(
    not os.environ.get("RESEND_LIVE_TEST_RECIPIENT"),
    reason="live Resend sandbox test requires RESEND_LIVE_TEST_RECIPIENT "
    "to be exported by hand; never set in CI or .env",
)


async def test_real_send_to_authorized_recipient_only():
    assert settings.ENVIRONMENT != "production", (
        "refusing to run a live-send test against a production-configured settings object"
    )

    recipient = os.environ["RESEND_LIVE_TEST_RECIPIENT"]
    assert recipient in settings.RESEND_TEST_RECIPIENT_ALLOWLIST, (
        f"{recipient!r} is not in RESEND_TEST_RECIPIENT_ALLOWLIST — "
        "refusing to send a live email to an unlisted recipient"
    )

    provider = ResendProvider(
        sending_api_key=settings.RESEND_API_KEY.get_secret_value(),
        webhook_secret=settings.RESEND_WEBHOOK_SECRET.get_secret_value(),
        sending_domain=settings.RESEND_SENDING_DOMAIN,
        default_from_email=settings.EMAIL_FROM_ADDRESS,
        default_from_name=settings.EMAIL_FROM_NAME,
        test_recipient_allowlist=settings.RESEND_TEST_RECIPIENT_ALLOWLIST,
        environment=settings.ENVIRONMENT,
    )

    result = await provider.send(
        EmailMessage(
            to_email=recipient,
            subject="Dentisflow Resend sandbox test",
            body_html="<p>SUB-A task 10 guarded live sandbox test.</p>",
        )
    )

    assert result.status == EmailStatus.SUCCESS
    assert result.message_id
