"""SUB-D: a real SMTP round-trip against the Mailpit container.

Every other email test in this suite talks to ``ConsoleProvider`` or a
mock — never a real SMTP send. This is the first test that actually
puts a message on the wire via ``SMTPProvider`` and confirms arrival
through Mailpit's own REST API, closing that gap.

Skips (not errors) when Mailpit is unreachable — see the `mailpit_api`
fixture in `conftest.py`.
"""

from __future__ import annotations

import asyncio
import os
import uuid

import pytest
from httpx import AsyncClient

from app.core.email.providers.base import EmailMessage, EmailStatus
from app.core.email.providers.smtp import SMTPProvider


async def _find_by_subject_tag(mailpit_api: AsyncClient, tag: str) -> dict | None:
    """Poll Mailpit's search API for a message tagged ``tag`` in its
    subject, up to ~2s — delivery over local SMTP is near-instant, but
    not synchronous with the ``send()`` call returning."""
    for _ in range(20):
        resp = await mailpit_api.get("/api/v1/search", params={"query": f'subject:"{tag}"'})
        resp.raise_for_status()
        data = resp.json()
        if data.get("messages"):
            return data["messages"][0]
        await asyncio.sleep(0.1)
    return None


async def _delete(mailpit_api: AsyncClient, message_id: str) -> None:
    """Always a well-formed body naming the specific id — a missing or
    malformed DELETE body wipes every message in the mailbox instead of
    erroring (axllent/mailpit#765), which would silently corrupt any
    other test sharing this Mailpit instance."""
    resp = await mailpit_api.request("DELETE", "/api/v1/messages", json={"IDs": [message_id]})
    resp.raise_for_status()


@pytest.mark.asyncio
async def test_smtp_provider_real_delivery_round_trip(mailpit_api: AsyncClient) -> None:
    tag = str(uuid.uuid4())
    provider = SMTPProvider(
        host=os.environ.get("MAILPIT_HOST", "localhost"),
        port=int(os.environ.get("MAILPIT_SMTP_PORT", "1025")),
        use_tls=False,
        default_from_email="integration-test@dentisflow.invalid",
        default_from_name="Integration Test",
    )
    message = EmailMessage(
        to_email="recipient@dentisflow.invalid",
        subject=f"Mailpit round-trip {tag}",
        body_html="<p>hello</p>",
        body_text="hello",
    )

    result = await provider.send(message)
    assert result.status == EmailStatus.SUCCESS

    found = await _find_by_subject_tag(mailpit_api, tag)
    assert found is not None, f"message tagged {tag} never appeared in Mailpit"
    assert found["To"][0]["Address"] == "recipient@dentisflow.invalid"
    assert tag in found["Subject"]

    await _delete(mailpit_api, found["ID"])


@pytest.mark.asyncio
async def test_smtp_provider_html_and_text_parts_both_arrive(mailpit_api: AsyncClient) -> None:
    """A template render that produced both an HTML and a plain-text
    body (SUB-F) must actually deliver both parts, not just the HTML
    one — verified against the real MIME message Mailpit received, not
    just the Python-side `EmailMessage` object."""
    tag = str(uuid.uuid4())
    provider = SMTPProvider(
        host=os.environ.get("MAILPIT_HOST", "localhost"),
        port=int(os.environ.get("MAILPIT_SMTP_PORT", "1025")),
        use_tls=False,
        default_from_email="integration-test@dentisflow.invalid",
        default_from_name="Integration Test",
    )
    message = EmailMessage(
        to_email="recipient@dentisflow.invalid",
        subject=f"Mailpit multipart {tag}",
        body_html="<p>HTML body</p>",
        body_text="Plain text body",
    )

    result = await provider.send(message)
    assert result.status == EmailStatus.SUCCESS

    found = await _find_by_subject_tag(mailpit_api, tag)
    assert found is not None, f"message tagged {tag} never appeared in Mailpit"

    detail_resp = await mailpit_api.get(f"/api/v1/message/{found['ID']}")
    detail_resp.raise_for_status()
    detail = detail_resp.json()
    assert "HTML body" in detail["HTML"]
    assert "Plain text body" in detail["Text"]

    await _delete(mailpit_api, found["ID"])
