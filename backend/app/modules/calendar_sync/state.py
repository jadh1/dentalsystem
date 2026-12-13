"""Signed, short-lived OAuth ``state`` token (CSRF protection for the
connect → provider consent → callback round trip).

Mirrors ``agenda.checkin``'s QR-token posture: a signed JWT, short TTL,
carrying only opaque ids — the DB row (if any) stays the authority, this
token only proves "the browser that hit /callback is the same one this
backend sent to the provider, for this clinic/user/provider, recently".

Reuses ``SECRET_KEY`` directly (no dedicated env var, unlike
``AGENDA_PUBLIC_SECRET_KEY``/``BUDGET_PUBLIC_SECRET_KEY``): those protect
tokens that leave the server and get printed/mailed/scanned by a third
party. This one never leaves the single connect→callback redirect inside
the user's own already-authenticated browser session, so it carries a
materially smaller blast radius if ever guessed — same key as the rest of
the app's short-lived tokens is an acceptable, explicit trade-off.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from uuid import UUID

import jwt
from jwt import PyJWTError as JWTError

from app.config import settings

STATE_TTL_MINUTES = 10
_PURPOSE = "calendar_sync_oauth_state"
_ALGORITHM = "HS256"


class InvalidOAuthStateError(Exception):
    """The ``state`` parameter is missing, expired, tampered with, or does
    not match the expected clinic/user/provider."""


def sign_state(*, clinic_id: UUID, user_id: UUID, provider: str) -> str:
    now = datetime.now(UTC)
    claims = {
        "purpose": _PURPOSE,
        "clinic_id": str(clinic_id),
        "user_id": str(user_id),
        "provider": provider,
        "iat": now,
        "exp": now + timedelta(minutes=STATE_TTL_MINUTES),
    }
    return jwt.encode(claims, settings.SECRET_KEY, algorithm=_ALGORITHM)


def verify_state(token: str, *, clinic_id: UUID, user_id: UUID, provider: str) -> None:
    """Raise :class:`InvalidOAuthStateError` unless ``token`` is a live
    state token minted for exactly this clinic/user/provider."""
    try:
        claims = jwt.decode(token, settings.SECRET_KEY, algorithms=[_ALGORITHM])
    except JWTError as exc:
        raise InvalidOAuthStateError(f"invalid or expired state token: {exc}") from exc

    if claims.get("purpose") != _PURPOSE:
        raise InvalidOAuthStateError("wrong token purpose")
    if claims.get("clinic_id") != str(clinic_id):
        raise InvalidOAuthStateError("state token clinic mismatch")
    if claims.get("user_id") != str(user_id):
        raise InvalidOAuthStateError("state token user mismatch")
    if claims.get("provider") != provider:
        raise InvalidOAuthStateError("state token provider mismatch")
