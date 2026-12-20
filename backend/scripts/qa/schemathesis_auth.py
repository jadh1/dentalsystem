"""Logs into a dedicated test-only seeded admin on db_test and prints a
bearer token for Schemathesis's -H flag. Exits non-zero (loud failure) if
login fails — distinct from "the API under test has a real bug". Never
prints the password.

POST /api/v1/auth/login takes OAuth2PasswordRequestForm (form-encoded
username/password, NOT a JSON body) — confirmed directly against
app/core/auth/router.py's login() signature before writing this, rather
than assuming a JSON shape. Response is TokenResponse: {access_token,
refresh_token, token_type} (app/core/auth/schemas.py).
"""

from __future__ import annotations

import sys

import httpx


def get_token(base_url: str, email: str, password: str) -> str:
    resp = httpx.post(
        f"{base_url}/api/v1/auth/login",
        data={"username": email, "password": password},
    )
    resp.raise_for_status()
    return resp.json()["access_token"]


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
