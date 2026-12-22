"""Resend Domains API client (SUB-K task 2).

Uses the domain-management-scoped ``RESEND_DOMAINS_API_KEY``, falling
back to the sending-scoped ``RESEND_API_KEY`` only when the former is
unset (SUB-A task 1's credential-scoping correction) — never the
reverse, and never both at once confused with each other.
"""

from __future__ import annotations

import httpx
import pytest
from pydantic import SecretStr

from app.core.email.resend_domains import (
    RESEND_DOMAINS_API_URL,
    ResendDomainsAmbiguousError,
    ResendDomainsAuthError,
    ResendDomainsClient,
    ResendDomainsError,
)


def _client(domains_key: str = "", sending_key: str = "sk_sending") -> ResendDomainsClient:
    return ResendDomainsClient(
        domains_api_key=SecretStr(domains_key).get_secret_value() or None,
        sending_api_key=sending_key,
    )


@pytest.mark.asyncio
async def test_create_posts_name_and_region(respx_mock):
    route = respx_mock.post(RESEND_DOMAINS_API_URL).mock(
        return_value=httpx.Response(
            200,
            json={
                "id": "domain_abc",
                "name": "clinic.example.com",
                "status": "not_started",
                "region": "us-east-1",
                "records": [],
            },
        )
    )
    client = _client()

    result = await client.create("clinic.example.com", region="us-east-1")

    assert route.called
    request = route.calls.last.request
    import json

    body = json.loads(request.content)
    assert body == {"name": "clinic.example.com", "region": "us-east-1"}
    assert result["id"] == "domain_abc"


@pytest.mark.asyncio
async def test_uses_domains_key_not_sending_key_when_both_configured(respx_mock):
    route = respx_mock.post(RESEND_DOMAINS_API_URL).mock(
        return_value=httpx.Response(200, json={"id": "domain_abc", "name": "x", "records": []})
    )
    client = _client(domains_key="sk_domains_only", sending_key="sk_sending_only")

    await client.create("clinic.example.com")

    auth_header = route.calls.last.request.headers["Authorization"]
    assert auth_header == "Bearer sk_domains_only"


@pytest.mark.asyncio
async def test_falls_back_to_sending_key_when_domains_key_unset(respx_mock):
    route = respx_mock.post(RESEND_DOMAINS_API_URL).mock(
        return_value=httpx.Response(200, json={"id": "domain_abc", "name": "x", "records": []})
    )
    client = _client(domains_key="", sending_key="sk_sending_only")

    await client.create("clinic.example.com")

    auth_header = route.calls.last.request.headers["Authorization"]
    assert auth_header == "Bearer sk_sending_only"


@pytest.mark.asyncio
async def test_get_returns_parsed_domain_with_records(respx_mock):
    respx_mock.get(f"{RESEND_DOMAINS_API_URL}/domain_abc").mock(
        return_value=httpx.Response(
            200,
            json={
                "id": "domain_abc",
                "name": "clinic.example.com",
                "status": "pending",
                "records": [{"record": "SPF", "name": "@", "type": "TXT", "value": "v=spf1..."}],
            },
        )
    )
    client = _client()

    result = await client.get("domain_abc")

    assert result["status"] == "pending"
    assert result["records"][0]["type"] == "TXT"


@pytest.mark.asyncio
async def test_list_returns_all_domains(respx_mock):
    respx_mock.get(RESEND_DOMAINS_API_URL).mock(
        return_value=httpx.Response(
            200, json={"data": [{"id": "d1", "name": "a.com"}, {"id": "d2", "name": "b.com"}]}
        )
    )
    client = _client()

    result = await client.list()

    assert len(result) == 2
    assert result[0]["id"] == "d1"


@pytest.mark.asyncio
async def test_verify_calls_the_verify_endpoint(respx_mock):
    route = respx_mock.post(f"{RESEND_DOMAINS_API_URL}/domain_abc/verify").mock(
        return_value=httpx.Response(200, json={"id": "domain_abc", "status": "verified"})
    )
    client = _client()

    result = await client.verify("domain_abc")

    assert route.called
    assert result["status"] == "verified"


@pytest.mark.asyncio
async def test_delete_returns_true_on_204(respx_mock):
    respx_mock.delete(f"{RESEND_DOMAINS_API_URL}/domain_abc").mock(return_value=httpx.Response(200))
    client = _client()

    result = await client.delete("domain_abc")

    assert result is True


@pytest.mark.asyncio
async def test_401_raises_a_classified_auth_error(respx_mock):
    respx_mock.get(RESEND_DOMAINS_API_URL).mock(
        return_value=httpx.Response(401, json={"message": "unauthorized"})
    )
    client = _client()

    with pytest.raises(ResendDomainsAuthError):
        await client.list()


@pytest.mark.asyncio
async def test_500_raises_the_plain_confirmed_error_not_ambiguous(respx_mock):
    """GitHub #98 (DF-97): a real HTTP response — even an error one —
    means Resend definitely received and processed the request to some
    conclusion. Only a transport-level failure (no response at all) is
    genuinely ambiguous."""
    respx_mock.post(RESEND_DOMAINS_API_URL).mock(return_value=httpx.Response(500, json={}))
    client = _client()

    with pytest.raises(ResendDomainsError) as exc_info:
        await client.create("clinic.example.com")
    assert not isinstance(exc_info.value, ResendDomainsAmbiguousError)


@pytest.mark.asyncio
async def test_transport_timeout_raises_ambiguous_error(respx_mock):
    """GitHub #98 (DF-97): a timeout means the outcome is genuinely
    unknown — Resend may have created the domain and we simply never
    saw the response. This must be distinguishable from a confirmed
    rejection so the caller can leave the local row recoverable instead
    of marking it permanently failed."""
    respx_mock.post(RESEND_DOMAINS_API_URL).mock(side_effect=httpx.ConnectTimeout("timed out"))
    client = _client()

    with pytest.raises(ResendDomainsAmbiguousError):
        await client.create("clinic.example.com")
