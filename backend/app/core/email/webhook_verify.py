"""Resend/Svix webhook signature verification (SUB-A task 3).

Kept separate from the route handler so it can be unit-tested directly,
without FastAPI's TestClient. Resend delivers webhooks signed the
standard Svix way: three headers (``svix-id``, ``svix-timestamp``,
``svix-signature``), a secret prefixed ``whsec_`` followed by a
base64-encoded signing key, and a signature computed as
``HMAC-SHA256(key, f"{svix_id}.{svix_timestamp}.{raw_body}")``,
base64-encoded, prefixed ``v1,`` — confirmed against Resend's live
webhook-verification docs, 2026-12-10/11. ``svix-signature`` may carry
several space-separated ``v1,<sig>`` entries (secret rotation support);
any one matching is sufficient.
"""

import base64
import hashlib
import hmac
import time

_DEFAULT_MAX_AGE_SECONDS = 300
_CLOCK_SKEW_ALLOWANCE_SECONDS = 60


def _compute_signature(secret: str, svix_id: str, svix_timestamp: str, raw_body: bytes) -> str:
    decoded_key = base64.b64decode(secret.removeprefix("whsec_"))
    signed_content = f"{svix_id}.{svix_timestamp}.{raw_body.decode()}".encode()
    digest = hmac.new(decoded_key, signed_content, hashlib.sha256).digest()
    return base64.b64encode(digest).decode()


def verify_resend_signature(
    secret: str,
    svix_id: str,
    svix_timestamp: str,
    raw_body: bytes,
    svix_signature_header: str,
    *,
    max_age_seconds: int = _DEFAULT_MAX_AGE_SECONDS,
) -> bool:
    """Verify a Resend webhook delivery. Both checks must pass:

    1. Timestamp freshness — ``svix_timestamp`` must be no older than
       ``max_age_seconds`` and no more than
       ``_CLOCK_SKEW_ALLOWANCE_SECONDS`` in the future. Replay
       protection: an intercepted, validly-signed payload becomes
       unusable once stale, independent of the HMAC check below.
    2. Signature — the computed HMAC must match at least one of the
       space-separated ``v1,<base64>`` entries in
       ``svix_signature_header``, compared in constant time.

    Any malformed input (unparseable timestamp, malformed signature
    header, bad secret) returns ``False`` rather than raising — the
    caller's job is to reject the request, not to crash on it.
    """
    try:
        timestamp_value = int(svix_timestamp)
    except (TypeError, ValueError):
        return False

    now = int(time.time())
    if now - timestamp_value > max_age_seconds:
        return False
    if timestamp_value - now > _CLOCK_SKEW_ALLOWANCE_SECONDS:
        return False

    try:
        expected_signature = _compute_signature(secret, svix_id, svix_timestamp, raw_body)
    except (ValueError, TypeError):
        return False

    for candidate in svix_signature_header.split():
        _version, _, candidate_sig = candidate.partition(",")
        if not candidate_sig:
            continue
        if hmac.compare_digest(candidate_sig, expected_signature):
            return True
    return False
