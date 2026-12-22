"""Resend Domains API client (SUB-K task 2).

Separate from ``app.core.email.providers.resend.ResendProvider`` on
purpose — that provider is constructed with (and only ever reads) the
sending-scoped ``RESEND_API_KEY``, kept least-privileged so a leaked
sending key can never touch domain/DNS configuration. This client is
the one place the domain-management-scoped ``RESEND_DOMAINS_API_KEY``
is read, falling back to ``RESEND_API_KEY`` only when the domain key is
unset (a deployment that hasn't bothered to scope its keys separately
still works, per SUB-A task 1's own credential-scoping note).
"""

import logging
from typing import Any

import httpx

logger = logging.getLogger(__name__)

RESEND_DOMAINS_API_URL = "https://api.resend.com/domains"
_TIMEOUT = 30.0


class ResendDomainsError(Exception):
    """Base class for a non-2xx response from the Domains API."""


class ResendDomainsAuthError(ResendDomainsError):
    """401/403 — the configured key does not authorize this call."""


class ResendDomainsAmbiguousError(ResendDomainsError):
    """GitHub #98 (DF-97): a transport-level failure (timeout, connection
    reset, …) — we never got a response at all, so the outcome is
    genuinely unknown. Resend may have processed the request before we
    gave up waiting. Distinct from the base class (a real HTTP response,
    even an error one, means Resend definitely reached a conclusion) so
    callers can tell "confirmed this didn't happen" apart from "don't
    know" and avoid marking an uncertain operation as permanently
    failed.
    """


class ResendDomainsClient:
    """Thin wrapper over Resend's ``/domains`` endpoints.

    Construct with both keys available (typically straight from
    ``settings``) — the client itself decides which one to actually
    send, never the caller.
    """

    def __init__(self, domains_api_key: str | None, sending_api_key: str) -> None:
        self._api_key = domains_api_key or sending_api_key

    def _headers(self) -> dict[str, str]:
        return {
            "Authorization": f"Bearer {self._api_key}",
            "Content-Type": "application/json",
        }

    async def _request(self, method: str, url: str, **kwargs: Any) -> httpx.Response:
        try:
            async with httpx.AsyncClient(timeout=_TIMEOUT) as client:
                response = await client.request(method, url, headers=self._headers(), **kwargs)
        except httpx.HTTPError as exc:
            # A transport-level failure (timeout, connection error) — no
            # response was ever received, so the outcome is ambiguous,
            # not a confirmed rejection (GitHub #98, DF-97). Still a
            # ResendDomainsError (callers that only need "this call
            # didn't succeed" keep working unchanged), but callers that
            # need to react differently to "unknown" can catch the
            # subclass specifically.
            raise ResendDomainsAmbiguousError(f"Resend Domains API request failed: {exc}") from exc
        if response.status_code in (401, 403):
            raise ResendDomainsAuthError(
                f"Resend Domains API authentication failed (status {response.status_code})"
            )
        if response.status_code >= 400:
            raise ResendDomainsError(
                f"Resend Domains API returned an error (status {response.status_code}): "
                f"{response.text}"
            )
        return response

    async def create(self, name: str, region: str = "us-east-1") -> dict:
        response = await self._request(
            "POST", RESEND_DOMAINS_API_URL, json={"name": name, "region": region}
        )
        return response.json()

    async def get(self, domain_id: str) -> dict:
        response = await self._request("GET", f"{RESEND_DOMAINS_API_URL}/{domain_id}")
        return response.json()

    async def list(self) -> list[dict]:
        response = await self._request("GET", RESEND_DOMAINS_API_URL)
        data = response.json()
        return data.get("data", []) if isinstance(data, dict) else data

    async def verify(self, domain_id: str) -> dict:
        response = await self._request("POST", f"{RESEND_DOMAINS_API_URL}/{domain_id}/verify")
        return response.json()

    async def delete(self, domain_id: str) -> bool:
        response = await self._request("DELETE", f"{RESEND_DOMAINS_API_URL}/{domain_id}")
        return response.status_code in (200, 204)
