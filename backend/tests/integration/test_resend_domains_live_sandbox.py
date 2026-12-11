"""Guarded live Resend Domains API sandbox test (SUB-K task 9).

**Scope correction (mandatory, per the plan itself)**: this test can
only exercise Resend's *API* lifecycle (create/read/delete) — it
cannot configure real DNS records at a real registrar, and therefore
cannot prove a domain actually reaches ``verified`` end-to-end. The
full DNS lifecycle (a human adding real SPF/DKIM/MX records and
watching status flip to ``verified``) is explicitly out of this test's
and this plan's automated scope — it belongs to a future, separately
gated live-verification plan, not this one.

Gated two independent ways, identical to SUB-A's own Task 10: a
``skipif`` unless an operator exports ``RESEND_LIVE_TEST_DOMAIN`` by
hand (never in CI or ``.env``), and the test's own first line of logic
asserts ``settings.ENVIRONMENT != "production"`` before touching the
network. Not run automatically as part of this session's own
verification steps.
"""

import os

import pytest

from app.config import settings
from app.core.email.resend_domains import ResendDomainsClient

pytestmark = pytest.mark.skipif(
    not os.environ.get("RESEND_LIVE_TEST_DOMAIN"),
    reason="live Resend Domains sandbox test requires RESEND_LIVE_TEST_DOMAIN "
    "to be exported by hand; never set in CI or .env",
)


async def test_create_read_delete_domain_lifecycle_against_live_api():
    assert settings.ENVIRONMENT != "production", (
        "refusing to run a live Domains API test against a production-configured settings object"
    )

    hostname = os.environ["RESEND_LIVE_TEST_DOMAIN"]

    client = ResendDomainsClient(
        domains_api_key=settings.RESEND_DOMAINS_API_KEY.get_secret_value() or None,
        sending_api_key=settings.RESEND_API_KEY.get_secret_value(),
    )

    created = await client.create(hostname)
    domain_id = created["id"]
    try:
        fetched = await client.get(domain_id)
        assert fetched["name"] == hostname
        # Proves only that Resend accepted and echoed back the domain,
        # and that DNS records were generated for a human to configure
        # — NOT that those records have been added at a real registrar,
        # and NOT that the domain reaches "verified". See this file's
        # own scope-correction docstring above.
        assert "records" in fetched
    finally:
        deleted = await client.delete(domain_id)
        assert deleted is True
