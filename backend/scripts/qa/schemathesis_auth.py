"""Logs into a dedicated test-only seeded admin on db_test and prints a
bearer token for Schemathesis's -H flag. Exits non-zero (loud failure) if
login fails — distinct from "the API under test has a real bug". Never
prints the password.

POST /api/v1/auth/login takes OAuth2PasswordRequestForm (form-encoded
username/password, NOT a JSON body) — confirmed directly against
app/core/auth/router.py's login() signature before writing this, rather
than assuming a JSON shape. Response is TokenResponse: {access_token,
refresh_token, token_type} (app/core/auth/schemas.py).

Retries transport-level failures (connection reset/refused/timeout) with
backoff - a fresh boot's sequential module-migration batch (dozens of
modules, each its own `alembic upgrade` subprocess, GitHub #384's
Schemathesis resumption) can leave the server intermittently slow to
respond for a genuine stretch even after the workflow's own /health poll
first reports ready, same as GitHub #86's dispatch-time revalidation
elsewhere in this codebase treats "briefly not ready yet" as distinct
from "actually broken" - this never retries on a real auth rejection
(4xx/5xx), only on the connection itself failing.
"""

from __future__ import annotations

import sys
import time

import httpx

_MAX_ATTEMPTS = 6
_BACKOFF_SECONDS = (2, 4, 8, 15, 20)  # one less than _MAX_ATTEMPTS


def get_token(base_url: str, email: str, password: str) -> str:
    last_exc: httpx.TransportError | None = None
    for attempt in range(_MAX_ATTEMPTS):
        try:
            resp = httpx.post(
                f"{base_url}/api/v1/auth/login",
                data={"username": email, "password": password},
                timeout=10,
            )
            resp.raise_for_status()
            return resp.json()["access_token"]
        except httpx.TransportError as exc:
            last_exc = exc
            if attempt < _MAX_ATTEMPTS - 1:
                print(
                    f"login attempt {attempt + 1}/{_MAX_ATTEMPTS} failed "
                    f"({exc!r}), retrying in {_BACKOFF_SECONDS[attempt]}s",
                    file=sys.stderr,
                )
                time.sleep(_BACKOFF_SECONDS[attempt])
    assert last_exc is not None
    raise last_exc


if __name__ == "__main__":
    if len(sys.argv) != 4:
        print(
            "usage: schemathesis_auth.py <base_url> <email> <password>",
            file=sys.stderr,
        )
        sys.exit(2)
    try:
        print(get_token(sys.argv[1], sys.argv[2], sys.argv[3]))
    except httpx.HTTPStatusError as exc:
        print(f"login failed: {exc.response.status_code}", file=sys.stderr)
        sys.exit(1)
    except httpx.TransportError as exc:
        print(f"login failed after {_MAX_ATTEMPTS} attempts: {exc!r}", file=sys.stderr)
        sys.exit(1)
