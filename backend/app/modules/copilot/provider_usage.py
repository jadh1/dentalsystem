"""Live usage/remaining-limit check against OpenRouter's own key-info API.

Separate from ``app.core.llm`` (which only ever needs a key to make chat
completions) — this is a Copilot-module-owned, read-only display feature:
"how much of *this key's own* configured spending limit is left," per
OpenRouter's ``/key`` endpoint (verified against OpenRouter's current API
reference, not assumed — ``GET https://openrouter.ai/api/v1/key``).

Deliberately never conflated with the account's total credit balance:
OpenRouter's own docs are explicit that ``limit``/``limit_remaining`` on
this endpoint are the *key's own* configured spending cap, not the
account's. Every caller of :class:`OpenRouterKeyInfo` must keep that
distinction in its copy.

Pure wire + dataclass, no DB — unit-testable against mocked HTTP only,
mirrors ``whatsapp_kapso/client.py`` and ``calendar_sync/adapters/google.py``.
"""

from __future__ import annotations

from dataclasses import dataclass

import httpx

OPENROUTER_KEY_INFO_URL = "https://openrouter.ai/api/v1/key"
_TIMEOUT = 10.0


@dataclass(frozen=True)
class OpenRouterKeyInfo:
    """One key's own usage/limit, as OpenRouter reports it right now.

    ``limit_usd`` / ``limit_remaining_usd`` are both ``None`` exactly when
    ``is_unlimited`` is ``True`` — OpenRouter returns ``limit: null`` for a
    key with no spending cap configured.
    """

    usage_usd: float
    limit_usd: float | None
    limit_remaining_usd: float | None
    is_unlimited: bool


class OpenRouterKeyInfoError(Exception):
    """Base: the live check failed — never translated into a fabricated number."""


class OpenRouterAuthError(OpenRouterKeyInfoError):
    """401 — the key is invalid, revoked, or malformed."""


class OpenRouterRateLimitedError(OpenRouterKeyInfoError):
    """429 — too many requests against OpenRouter's own rate limit."""


class OpenRouterUnavailableError(OpenRouterKeyInfoError):
    """Any other failure: network error, timeout, non-2xx, or a response
    shape that doesn't match the documented contract."""


async def fetch_key_info(api_key: str) -> OpenRouterKeyInfo:
    """``GET https://openrouter.ai/api/v1/key``.

    Raises one of the three errors above on any failure; never returns a
    guessed value — callers must leave previously-known numbers alone on
    error rather than inventing a replacement.
    """
    try:
        async with httpx.AsyncClient(timeout=_TIMEOUT) as client:
            resp = await client.get(
                OPENROUTER_KEY_INFO_URL,
                headers={"Authorization": f"Bearer {api_key}"},
            )
    except httpx.HTTPError as exc:
        raise OpenRouterUnavailableError(f"Could not reach OpenRouter: {exc}") from exc
    except UnicodeEncodeError as exc:
        # A stored key with non-ASCII characters (never a real OpenRouter
        # token, but nothing upstream of this call validates the charset —
        # found via Schemathesis fuzzing PATCH /settings' api_key field,
        # GitHub #384) makes httpx's own header encoding raise
        # UnicodeEncodeError while building the request, which is not an
        # httpx.HTTPError subclass and was propagating as an unhandled 500.
        # This function's own docstring promises one of the three
        # OpenRouterKeyInfoError subclasses on any failure — honor that
        # here too, instead of crashing the request.
        raise OpenRouterUnavailableError(f"Stored API key has an invalid format: {exc}") from exc

    if resp.status_code == 401:
        raise OpenRouterAuthError("OpenRouter rejected this API key (401)")
    if resp.status_code == 429:
        raise OpenRouterRateLimitedError("OpenRouter rate-limited this request (429)")
    if resp.status_code >= 400:
        raise OpenRouterUnavailableError(
            f"OpenRouter returned HTTP {resp.status_code}: {resp.text[:300]}"
        )

    try:
        payload = resp.json()["data"]
        usage = float(payload["usage"])
        limit = payload.get("limit")
        limit_remaining = payload.get("limit_remaining")
    except (KeyError, TypeError, ValueError) as exc:
        raise OpenRouterUnavailableError(
            f"Unexpected response shape from OpenRouter: {exc}"
        ) from exc

    return OpenRouterKeyInfo(
        usage_usd=usage,
        limit_usd=float(limit) if limit is not None else None,
        limit_remaining_usd=float(limit_remaining) if limit_remaining is not None else None,
        is_unlimited=limit is None,
    )
