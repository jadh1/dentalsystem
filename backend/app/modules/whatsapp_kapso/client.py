"""Thin Kapso REST client (Meta WhatsApp Cloud API proxy).

Just the few calls the adapter + template sync need. Pattern mirrors
``verifactu/services/aeat_client.py``: an ``httpx.AsyncClient`` per call with a
timeout, mapping transport/4xx/5xx errors to a single ``KapsoError``.
"""

from __future__ import annotations

import math

import httpx

KAPSO_BASE = "https://api.kapso.ai/meta/whatsapp/v24.0"
#: Kapso's own platform API (customers, setup links, number webhooks) —
#: a different surface than the Meta Cloud API proxy above. Only called
#: with the central KAPSO_API_KEY (the Dentisflow project's own key),
#: never a clinic's self-managed key — a self-managed clinic owns its own
#: Kapso project and has no "customer" in Dentisflow's central project.
KAPSO_PLATFORM_BASE = "https://api.kapso.ai/platform/v1"
_TIMEOUT = 30.0
#: Ceiling for a provider-suggested Retry-After delay. Bigger than any
#: legitimate Kapso value, but small enough that `timedelta(seconds=...)`
#: (gateway._mark_failed) never overflows — `float("inf")`, `float("1e400")`
#: (overflows to inf) and ordinary huge-but-finite strings all parse
#: successfully as a Python float yet raise `OverflowError` once converted
#: to a timedelta; capping here, not at the call site, keeps every caller
#: of this module safe without needing to know about that edge case.
_MAX_RETRY_AFTER_SECONDS = 86400.0  # 24h


class KapsoError(Exception):
    """Any failure talking to Kapso (transport error or non-2xx response)."""


class KapsoRateLimitedError(KapsoError):
    """Kapso returned 429. Carries ``Retry-After`` (seconds) when given."""

    def __init__(self, message: str, retry_after_seconds: float | None) -> None:
        super().__init__(message)
        self.retry_after_seconds = retry_after_seconds


def _parse_retry_after(value: str | None) -> float | None:
    """``Retry-After`` is either a delay in seconds or an HTTP-date.

    Only the (overwhelmingly common) delay-in-seconds form is honored —
    parsing an HTTP-date adds a timezone/clock-skew surface for a case
    Kapso's docs don't show in practice; fall through to our own backoff
    schedule for that shape instead of guessing at it. The same fallback
    covers anything that *parses* as a float but isn't a usable delay:
    ``"inf"``/``"Infinity"`` and overflow strings like ``"1e400"`` parse
    to a non-finite float, and an ordinary huge-but-finite value (parses
    fine, still unusable) would overflow ``timedelta(seconds=...)`` at the
    call site — both are capped/rejected here instead.
    """
    if not value:
        return None
    try:
        seconds = float(value)
    except ValueError:
        return None
    if not math.isfinite(seconds):
        return None
    return max(0.0, min(seconds, _MAX_RETRY_AFTER_SECONDS))


def template_payload(to: str, name: str, language: str, components: list[dict]) -> dict:
    return {
        "messaging_product": "whatsapp",
        "recipient_type": "individual",
        "to": to,
        "type": "template",
        "template": {"name": name, "language": {"code": language}, "components": components},
    }


def text_payload(to: str, body: str) -> dict:
    return {
        "messaging_product": "whatsapp",
        "recipient_type": "individual",
        "to": to,
        "type": "text",
        "text": {"body": body},
    }


def build_named_components(context: dict) -> list[dict]:
    """Build a single body component from context using NAMED parameters.

    v1 constraint: the Meta template must use named variables matching the
    context keys (e.g. ``{{patient_name}}``). Internal keys are skipped.
    # ponytail: named params avoid needing a stored positional order; if a
    # clinic's template uses {{1}},{{2}} instead, map order at the mapping step.
    """
    skip = {"locale"}
    params = [
        {"type": "text", "parameter_name": k, "text": str(v)}
        for k, v in context.items()
        if k not in skip and v is not None
    ]
    return [{"type": "body", "parameters": params}] if params else []


def _raise_for_status(resp: httpx.Response) -> None:
    if resp.status_code == 429:
        raise KapsoRateLimitedError(
            f"Kapso returned HTTP 429: {resp.text[:500]}",
            retry_after_seconds=_parse_retry_after(resp.headers.get("Retry-After")),
        )
    if resp.status_code >= 400:
        raise KapsoError(f"Kapso returned HTTP {resp.status_code}: {resp.text[:500]}")


async def _post(api_key: str, url: str, payload: dict) -> dict:
    try:
        async with httpx.AsyncClient(timeout=_TIMEOUT) as client:
            resp = await client.post(
                url,
                headers={"X-API-Key": api_key, "Content-Type": "application/json"},
                json=payload,
            )
    except httpx.HTTPError as exc:
        raise KapsoError(f"HTTP error talking to Kapso: {exc}") from exc
    _raise_for_status(resp)
    return resp.json()


async def _get(api_key: str, url: str, params: dict | None = None) -> dict:
    try:
        async with httpx.AsyncClient(timeout=_TIMEOUT) as client:
            resp = await client.get(url, headers={"X-API-Key": api_key}, params=params)
    except httpx.HTTPError as exc:
        raise KapsoError(f"HTTP error talking to Kapso: {exc}") from exc
    _raise_for_status(resp)
    return resp.json()


async def _patch(api_key: str, url: str, payload: dict) -> dict:
    try:
        async with httpx.AsyncClient(timeout=_TIMEOUT) as client:
            resp = await client.patch(
                url,
                headers={"X-API-Key": api_key, "Content-Type": "application/json"},
                json=payload,
            )
    except httpx.HTTPError as exc:
        raise KapsoError(f"HTTP error talking to Kapso: {exc}") from exc
    _raise_for_status(resp)
    return resp.json()


async def send_message(api_key: str, phone_number_id: str, payload: dict) -> dict:
    """POST a message. Returns the parsed response (``messages[0].id`` = wamid)."""
    return await _post(api_key, f"{KAPSO_BASE}/{phone_number_id}/messages", payload)


async def list_templates(api_key: str, business_account_id: str) -> list[dict]:
    """GET the WABA's message templates (all statuses)."""
    data = await _get(
        api_key,
        f"{KAPSO_BASE}/{business_account_id}/message_templates",
        params={"status": ["APPROVED", "PENDING", "REJECTED"]},
    )
    return data.get("data", [])


async def create_message_template(
    api_key: str,
    business_account_id: str,
    *,
    name: str,
    language: str,
    category: str,
    body_text: str,
    parameter_names: list[str],
    examples: dict[str, str],
) -> dict:
    """POST a new UTILITY/MARKETING/AUTHENTICATION message template to
    one WABA for Meta's review. Confirmed against Kapso's own API
    reference (2026-12-09, ``api/meta/whatsapp/templates/
    create-or-update-message-template``): ``name``/``language``/
    ``category``/``components`` required; omitting ``hsm_id`` means
    create (never update) — this function never passes one, so it can
    never silently edit an existing template out from under it. NAMED
    parameter format requires an ``example`` value per parameter.
    """
    data = await _post(
        api_key,
        f"{KAPSO_BASE}/{business_account_id}/message_templates",
        {
            "name": name,
            "language": language,
            "category": category,
            "parameter_format": "NAMED",
            "components": [
                {
                    "type": "BODY",
                    "text": body_text,
                    "example": {
                        "body_text_named_params": [
                            {"param_name": param, "example": examples[param]}
                            for param in parameter_names
                        ]
                    },
                }
            ],
        },
    )
    return data


async def list_customers(api_key: str, *, external_customer_id: str) -> dict | None:
    """Find a platform customer by our own external_customer_id.

    The reconciliation primitive for onboarding: Kapso's create-customer
    call has no server-side idempotency key, so "did we already create
    this clinic's customer" is answered by searching for it, not by
    retrying blind. Returns the first match or None.
    """
    data = await _get(
        api_key,
        f"{KAPSO_PLATFORM_BASE}/customers",
        params={"external_customer_id": external_customer_id},
    )
    rows = data.get("data") or []
    return rows[0] if rows else None


async def get_customer(api_key: str, customer_id: str) -> dict | None:
    """GET one platform customer by id, or None if Kapso doesn't have it.

    Used to recover from "we wrote kapso_customer_id locally but never
    confirmed Kapso actually has it" after a crash between the create
    call succeeding and our own commit landing.
    """
    try:
        data = await _get(api_key, f"{KAPSO_PLATFORM_BASE}/customers/{customer_id}")
    except KapsoError as exc:
        if "404" in str(exc):
            return None
        raise
    return data.get("data") or data


async def create_customer(api_key: str, *, name: str, external_customer_id: str) -> dict:
    """POST a new platform customer. Returns the created customer record."""
    data = await _post(
        api_key,
        f"{KAPSO_PLATFORM_BASE}/customers",
        {"customer": {"name": name, "external_customer_id": external_customer_id}},
    )
    return data.get("data") or data


async def create_setup_link(
    api_key: str,
    customer_id: str,
    *,
    success_redirect_url: str | None = None,
    failure_redirect_url: str | None = None,
    meta_billing_mode: str = "partner_managed",
    allowed_connection_types: list[str] | None = None,
) -> dict:
    """POST a new hosted WhatsApp setup link for a platform customer."""
    setup_link: dict = {
        "meta_billing_mode": meta_billing_mode,
        "allowed_connection_types": allowed_connection_types or ["dedicated"],
    }
    if success_redirect_url:
        setup_link["success_redirect_url"] = success_redirect_url
    if failure_redirect_url:
        setup_link["failure_redirect_url"] = failure_redirect_url
    data = await _post(
        api_key,
        f"{KAPSO_PLATFORM_BASE}/customers/{customer_id}/setup_links",
        {"setup_link": setup_link},
    )
    return data.get("data") or data


async def list_phone_numbers(api_key: str, *, customer_id: str) -> list[dict]:
    """GET the project's WhatsApp numbers, server-side filtered to one
    Kapso customer. Confirmed via Kapso's own API reference (2026-12-09,
    ``api/platform/v1/phone-numbers/list-phone-numbers``): each entry's
    ``id``/``phone_number_id`` fields are both explicitly documented as
    "Meta phone number ID" (the same identifier webhook payloads and the
    ``/{phone_number_id}/messages`` endpoint use) — a DIFFERENT, separate
    field from ``internal_id`` (Kapso's own config UUID, the same shape
    as a setup link's ``provisioned_phone_number.id``, which this module
    deliberately never treats as interchangeable with the Meta id). The
    ``customer_id`` filter is itself authoritative — Kapso sets it at
    provisioning time, never something this client supplies to mean
    anything other than "give me this customer's own number(s)".
    """
    data = await _get(
        api_key,
        f"{KAPSO_PLATFORM_BASE}/whatsapp/phone_numbers",
        params={"customer_id": customer_id},
    )
    return data.get("data") or []


async def list_all_phone_numbers(api_key: str) -> list[dict]:
    """GET every WhatsApp number in the project, unscoped by customer —
    the authoritative, project-wide view ``KapsoCapacityAdmin`` needs.

    Deliberately a separate function from :func:`list_phone_numbers`
    above, not that function with ``customer_id=None``: that one's own
    docstring and callers treat the customer-scoped filter as load-
    bearing (recovering one specific clinic's own number), where this one
    exists precisely to see numbers that may belong to NO tracked
    customer at all (GitHub #389 reconciliation — the project's real
    production number was connected outside Dentisflow's own onboarding
    flow and has no matching local customer record).

    Follows Kapso's own page-based pagination fully (``meta.total_pages``)
    rather than trusting the first page alone — a project with more
    connected numbers than one page would otherwise silently undercount.
    Raises the same ``KapsoError``/``KapsoRateLimitedError`` as every
    other call in this module on any transport/4xx/5xx/rate-limit
    failure — callers must never treat a failure here as "zero numbers."
    """
    results: list[dict] = []
    page = 1
    while True:
        data = await _get(
            api_key,
            f"{KAPSO_PLATFORM_BASE}/whatsapp/phone_numbers",
            params={"page": page, "per_page": 100},
        )
        results.extend(data.get("data") or [])
        total_pages = (data.get("meta") or {}).get("total_pages", 1)
        if page >= total_pages:
            break
        page += 1
    return results


async def get_waba_usage(api_key: str, waba_id: str, *, start_time: str, end_time: str) -> dict:
    """GET Kapso's own Meta-billed usage for one WhatsApp Business
    Account over ``[start_time, end_time)`` (both ISO 8601; the window
    may span at most 31 days per Kapso's own documented limit).

    Confirmed against Kapso's published API reference (2026-12-22,
    GitHub #38): ``GET /platform/v1/whatsapp/accounts/{waba_id}/usage``,
    authenticated the same way as every other ``KAPSO_PLATFORM_BASE``
    call (central ``KAPSO_API_KEY`` — see this module's own docstring).
    Returns the response's ``data`` object as-is: ``currency`` (``"USD"``),
    ``totals.customer_charge_micro_usd``, and a ``breakdown`` list with one
    entry per ``usage_kind`` (``"messaging"`` carries ``billable_messages``;
    ``"calling"`` does not) plus a ``sync`` block (``status``,
    ``last_synced_at``, ``usage_through``) — Kapso's own freshness marker
    for how current this figure is on their side, independent of our own
    ``provider_usage_synced_at`` (when *we* last asked).
    """
    data = await _get(
        api_key,
        f"{KAPSO_PLATFORM_BASE}/whatsapp/accounts/{waba_id}/usage",
        params={"start_time": start_time, "end_time": end_time},
    )
    return data.get("data") or data


async def list_setup_links(api_key: str, customer_id: str) -> list[dict]:
    """GET a customer's setup links — the reconciliation primitive Kapso's
    own docs recommend: "read the link when you need to reconcile state or
    debug a setup that never reported back." Each entry carries ``status``
    (active/used/expired/revoked), ``whatsapp_setup_status`` (pending/
    processing/completed/failed), and ``expires_at``.
    """
    data = await _get(api_key, f"{KAPSO_PLATFORM_BASE}/customers/{customer_id}/setup_links")
    return data.get("data") or []


async def create_number_webhook(
    api_key: str, phone_number_id: str, *, url: str, secret_key: str, events: list[str]
) -> dict:
    """POST a number-scoped ``kind: kapso`` webhook (the one that carries
    message/conversation events — never the project-level one, which
    carries only account/phone-lifecycle events, per Kapso's own docs)."""
    data = await _post(
        api_key,
        f"{KAPSO_PLATFORM_BASE}/whatsapp/phone_numbers/{phone_number_id}/webhooks",
        {
            "whatsapp_webhook": {
                "kind": "kapso",
                "url": url,
                "secret_key": secret_key,
                "events": events,
                "active": True,
            }
        },
    )
    return data.get("data") or data


async def update_number_webhook(
    api_key: str, phone_number_id: str, webhook_id: str, *, secret_key: str
) -> dict:
    """PATCH an existing number-scoped webhook's ``secret_key`` — the
    rotation primitive. Confirmed via Kapso's own docs: the update-
    webhook endpoint requires both ``phone_number_id`` and the webhook's
    own ``webhook_id`` as path parameters — there is no update-by-
    phone-number-alone call, which is why ``webhook_id`` must already be
    on record (captured from ``create_number_webhook``'s own response)
    before this can ever be called."""
    data = await _patch(
        api_key,
        f"{KAPSO_PLATFORM_BASE}/whatsapp/phone_numbers/{phone_number_id}/webhooks/{webhook_id}",
        {"whatsapp_webhook": {"secret_key": secret_key}},
    )
    return data.get("data") or data
