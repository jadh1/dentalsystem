"""POST /auth/forgot-password: no account enumeration, ever.

Every branch (unknown email, inactive account, migration-disabled
account, email-delivery failure, success) must answer the exact same
202 with the exact same body — anything else lets a caller probe for
registered accounts.
"""

from __future__ import annotations

import logging
from unittest.mock import AsyncMock, patch

import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth.models import User
from app.core.auth.service import hash_password

FORGOT_URL = "/api/v1/auth/forgot-password"


async def _make_user(
    db_session: AsyncSession,
    *,
    email: str = "forgetful@example.com",
    is_active: bool = True,
    migration_disabled: bool = False,
) -> User:
    user = User(
        email=email,
        password_hash=(
            "!migration_disabled:abc123" if migration_disabled else hash_password("OldPassword123")
        ),
        first_name="Fran",
        last_name="Getful",
        is_active=is_active,
    )
    db_session.add(user)
    await db_session.commit()
    return user


@pytest.mark.asyncio
async def test_eligible_account_gets_generic_202(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    await _make_user(db_session)
    r = await client.post(FORGOT_URL, json={"email": "forgetful@example.com"})
    assert r.status_code == 202
    assert "data" in r.json()


@pytest.mark.asyncio
async def test_unknown_email_gets_same_generic_202(client: AsyncClient) -> None:
    r = await client.post(FORGOT_URL, json={"email": "nobody-at-all@example.com"})
    assert r.status_code == 202


@pytest.mark.asyncio
async def test_inactive_account_gets_same_generic_202(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    await _make_user(db_session, email="inactive@example.com", is_active=False)
    r = await client.post(FORGOT_URL, json={"email": "inactive@example.com"})
    assert r.status_code == 202


@pytest.mark.asyncio
async def test_migration_disabled_account_gets_same_generic_202(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    """Migration-disabled accounts stay locked until an admin invites them —
    self-service reset must not become a backdoor around that (design doc)."""
    await _make_user(db_session, email="migrated@example.com", migration_disabled=True)
    r = await client.post(FORGOT_URL, json={"email": "migrated@example.com"})
    assert r.status_code == 202


@pytest.mark.asyncio
async def test_response_shape_identical_across_every_branch(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    await _make_user(db_session, email="eligible@example.com")
    await _make_user(db_session, email="inactive2@example.com", is_active=False)
    await _make_user(db_session, email="migrated2@example.com", migration_disabled=True)

    responses = [
        await client.post(FORGOT_URL, json={"email": e})
        for e in (
            "eligible@example.com",
            "inactive2@example.com",
            "migrated2@example.com",
            "never-registered@example.com",
        )
    ]
    bodies = [(r.status_code, r.json()) for r in responses]
    assert len({b[0] for b in bodies}) == 1
    assert len({str(b[1]) for b in bodies}) == 1


@pytest.mark.asyncio
async def test_email_delivery_failure_still_answers_the_same_generic_202(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    """A send failure (SMTP down, provider error, ...) must never leak out
    as a different status/body — the design requires it logged and
    swallowed, not surfaced (router.py's bare ``except Exception``)."""
    await _make_user(db_session, email="smtpdown@example.com")
    with patch(
        "app.core.email.service.email_service.send_templated",
        new=AsyncMock(side_effect=RuntimeError("smtp connection refused")),
    ):
        r = await client.post(FORGOT_URL, json={"email": "smtpdown@example.com"})
    assert r.status_code == 202
    assert (
        r.json()
        == (
            await client.post(FORGOT_URL, json={"email": "never-registered-either@example.com"})
        ).json()
    )


@pytest.mark.asyncio
async def test_invalid_email_format_still_answers_without_a_500(client: AsyncClient) -> None:
    r = await client.post(FORGOT_URL, json={"email": "not-an-email"})
    assert r.status_code == 422  # Pydantic's own validation, not an account-existence leak.


@pytest.mark.asyncio
async def test_reset_email_subject_matches_requested_locale(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    """The body already localizes via RESET_EMAIL_LOCALES; the subject must too."""
    from app.core.auth.schemas import RESET_SUBJECT_BY_LOCALE

    await _make_user(db_session, email="locale-fr@example.com")
    captured: dict = {}

    async def fake_send_templated(**kwargs):
        captured.update(kwargs)

    with patch(
        "app.core.email.service.email_service.send_templated",
        new=AsyncMock(side_effect=fake_send_templated),
    ):
        r = await client.post(
            FORGOT_URL, json={"email": "locale-fr@example.com", "locale": "fr"}
        )

    assert r.status_code == 202
    assert captured["subject"] == RESET_SUBJECT_BY_LOCALE["fr"].format(
        product="Dentisflow"
    )


@pytest.mark.asyncio
async def test_reset_email_subject_falls_back_to_english_for_unsupported_locale(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    from app.core.auth.schemas import RESET_SUBJECT_BY_LOCALE

    await _make_user(db_session, email="locale-xx@example.com")
    captured: dict = {}

    async def fake_send_templated(**kwargs):
        captured.update(kwargs)

    with patch(
        "app.core.email.service.email_service.send_templated",
        new=AsyncMock(side_effect=fake_send_templated),
    ):
        r = await client.post(
            FORGOT_URL, json={"email": "locale-xx@example.com", "locale": "de"}
        )

    assert r.status_code == 202
    assert captured["subject"] == RESET_SUBJECT_BY_LOCALE["en"].format(
        product="Dentisflow"
    )


@pytest.mark.asyncio
async def test_rate_limited_when_limiter_enabled(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    """5/hour, same budget as /auth/setup."""
    from app.core.auth.router import limiter

    await _make_user(db_session, email="ratelimited@example.com")
    limiter.enabled = True
    try:
        statuses = [
            (await client.post(FORGOT_URL, json={"email": "ratelimited@example.com"})).status_code
            for _ in range(6)
        ]
        assert statuses[:5] == [202] * 5, statuses
        assert statuses[5] == 429, statuses
    finally:
        limiter.enabled = False


@pytest.mark.asyncio
async def test_no_email_or_token_in_logs(
    client: AsyncClient, db_session: AsyncSession, caplog: pytest.LogCaptureFixture
) -> None:
    await _make_user(db_session, email="quiet@example.com")
    with caplog.at_level(logging.INFO, logger="app.core.auth.router"):
        r = await client.post(FORGOT_URL, json={"email": "quiet@example.com"})
    assert r.status_code == 202
    for record in caplog.records:
        assert "quiet@example.com" not in record.getMessage()
        assert "eyJ" not in record.getMessage()  # a JWT's base64 header prefix
