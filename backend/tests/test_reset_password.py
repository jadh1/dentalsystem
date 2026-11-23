"""POST /auth/reset-password: consume a reset token, exactly once.

Mirrors ``test_set_password_race.py``'s row-lock coverage for the new
``type: "reset"`` token. The single ``token_version`` bump on redemption
is simultaneously: single-use consumption (replay fails), cross-device
revocation (every live access/refresh token fails its own version
check), and the reason a second outstanding reset token for the same
account also stops working.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncGenerator
from datetime import UTC, datetime, timedelta

import pytest
from httpx import AsyncClient
from jose import jwt
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.core.auth.models import User
from app.core.auth.service import create_reset_token, hash_password
from app.database import async_session_maker, get_db
from app.main import app

RESET_URL = "/api/v1/auth/reset-password"
LOGIN_URL = "/api/v1/auth/login"
ME_URL = "/api/v1/auth/me"

NEW_PASSWORD = "BrandNewPass123"


async def _make_user(db_session: AsyncSession, email: str = "resetme@example.com") -> User:
    user = User(
        email=email,
        password_hash=hash_password("OldPassword123"),
        first_name="Reese",
        last_name="Etme",
    )
    db_session.add(user)
    await db_session.commit()
    return user


def _expired_reset_token(user: User) -> str:
    payload = {
        "sub": str(user.id),
        "exp": datetime.now(UTC) - timedelta(minutes=1),
        "type": "reset",
        "token_version": user.token_version,
    }
    return jwt.encode(payload, settings.SECRET_KEY, algorithm=settings.ALGORITHM)


@pytest.mark.asyncio
async def test_reset_changes_password_old_fails_new_works(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    user = await _make_user(db_session)
    token, _ = create_reset_token(user.id, token_version=user.token_version)

    r = await client.post(RESET_URL, json={"token": token, "password": NEW_PASSWORD})
    assert r.status_code == 200, r.text

    old = await client.post(LOGIN_URL, data={"username": user.email, "password": "OldPassword123"})
    assert old.status_code == 401

    new = await client.post(LOGIN_URL, data={"username": user.email, "password": NEW_PASSWORD})
    assert new.status_code == 200


@pytest.mark.asyncio
async def test_reset_does_not_auto_login(client: AsyncClient, db_session: AsyncSession) -> None:
    user = await _make_user(db_session, email="noautologin@example.com")
    token, _ = create_reset_token(user.id, token_version=user.token_version)
    r = await client.post(RESET_URL, json={"token": token, "password": NEW_PASSWORD})
    assert r.status_code == 200
    assert "access_token" not in str(r.json())
    assert "set-cookie" not in {k.lower() for k in r.headers}


@pytest.mark.asyncio
async def test_wrong_purpose_token_rejected(client: AsyncClient, db_session: AsyncSession) -> None:
    """An invite token must not be redeemable as a reset token."""
    from app.core.auth.service import create_invite_token

    user = await _make_user(db_session, email="wrongpurpose@example.com")
    invite_token, _ = create_invite_token(user.id, token_version=user.token_version)
    r = await client.post(RESET_URL, json={"token": invite_token, "password": NEW_PASSWORD})
    assert r.status_code == 400


@pytest.mark.asyncio
async def test_expired_token_rejected(client: AsyncClient, db_session: AsyncSession) -> None:
    user = await _make_user(db_session, email="expired@example.com")
    token = _expired_reset_token(user)
    r = await client.post(RESET_URL, json={"token": token, "password": NEW_PASSWORD})
    assert r.status_code == 400


@pytest.mark.asyncio
async def test_consumed_token_replay_rejected(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    user = await _make_user(db_session, email="replay@example.com")
    token, _ = create_reset_token(user.id, token_version=user.token_version)

    first = await client.post(RESET_URL, json={"token": token, "password": NEW_PASSWORD})
    assert first.status_code == 200

    second = await client.post(RESET_URL, json={"token": token, "password": "AnotherPass123"})
    assert second.status_code == 400


@pytest.mark.asyncio
async def test_second_outstanding_token_invalidated_by_first(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    user = await _make_user(db_session, email="twotokens@example.com")
    first_token, _ = create_reset_token(user.id, token_version=user.token_version)
    second_token, _ = create_reset_token(user.id, token_version=user.token_version)

    used = await client.post(RESET_URL, json={"token": first_token, "password": NEW_PASSWORD})
    assert used.status_code == 200

    stale = await client.post(RESET_URL, json={"token": second_token, "password": "AnotherPass123"})
    assert stale.status_code == 400


@pytest.mark.asyncio
async def test_inactive_account_token_rejected(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    user = await _make_user(db_session, email="deactivated@example.com")
    token, _ = create_reset_token(user.id, token_version=user.token_version)

    user.is_active = False
    db_session.add(user)
    await db_session.commit()

    r = await client.post(RESET_URL, json={"token": token, "password": NEW_PASSWORD})
    assert r.status_code == 400


@pytest.mark.asyncio
async def test_weak_password_rejected(client: AsyncClient, db_session: AsyncSession) -> None:
    user = await _make_user(db_session, email="weak@example.com")
    token, _ = create_reset_token(user.id, token_version=user.token_version)
    r = await client.post(RESET_URL, json={"token": token, "password": "short1"})
    assert r.status_code in (400, 422)


@pytest.mark.asyncio
async def test_pre_reset_access_token_rejected_after_reset(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    """Proves revocation, not just refresh: an access token minted *before*
    the reset must fail on its own version check afterward."""
    user = await _make_user(db_session, email="revoked@example.com")
    login = await client.post(
        LOGIN_URL, data={"username": user.email, "password": "OldPassword123"}
    )
    assert login.status_code == 200
    old_access_token = login.json()["access_token"]

    me_before = await client.get(ME_URL, headers={"Authorization": f"Bearer {old_access_token}"})
    assert me_before.status_code == 200

    token, _ = create_reset_token(user.id, token_version=user.token_version)
    reset = await client.post(RESET_URL, json={"token": token, "password": NEW_PASSWORD})
    assert reset.status_code == 200

    me_after = await client.get(ME_URL, headers={"Authorization": f"Bearer {old_access_token}"})
    assert me_after.status_code == 401


@pytest.mark.asyncio
async def test_rate_limited_when_limiter_enabled(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    """10/hour, same budget as /auth/set-password.

    The row the router re-reads under ``populate_existing=True`` is the
    same identity-mapped ``user`` object this test holds (the ``client``
    fixture shares one session across its requests), so each freshly
    minted token already targets the version a prior successful call
    just bumped to — every call before the limiter trips succeeds.
    """
    from app.core.auth.router import limiter

    user = await _make_user(db_session, email="ratelimited2@example.com")
    limiter.enabled = True
    try:
        statuses = []
        for _ in range(11):
            token, _ = create_reset_token(user.id, token_version=user.token_version)
            r = await client.post(RESET_URL, json={"token": token, "password": "RotatingPass123"})
            statuses.append(r.status_code)
        assert statuses[:10] == [200] * 10, statuses
        assert statuses[10] == 429, statuses
    finally:
        limiter.enabled = False


async def _own_session_per_request() -> AsyncGenerator[AsyncSession, None]:
    async with async_session_maker() as session:
        yield session


@pytest.mark.asyncio
async def test_concurrent_redemption_of_the_same_token(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    """Two requests racing on one reset token: exactly one must win."""
    user = await _make_user(db_session, email="race@example.com")
    token, _ = create_reset_token(user.id, token_version=user.token_version)
    app.dependency_overrides[get_db] = _own_session_per_request

    async def consume(password: str) -> int:
        r = await client.post(RESET_URL, json={"token": token, "password": password})
        return r.status_code

    outcomes = await asyncio.gather(consume("FirstPass123"), consume("SecondPass123"))

    assert sorted(outcomes) == [200, 400]
    winner = "FirstPass123" if outcomes[0] == 200 else "SecondPass123"
    loser = "SecondPass123" if winner == "FirstPass123" else "FirstPass123"

    ok = await client.post(LOGIN_URL, data={"username": user.email, "password": winner})
    assert ok.status_code == 200
    refused = await client.post(LOGIN_URL, data={"username": user.email, "password": loser})
    assert refused.status_code == 401


@pytest.mark.asyncio
async def test_a_request_waiting_on_the_row_sees_the_token_already_used(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    """The second request must read ``token_version`` under the lock: once
    the first commits the bump, the waiting one re-reads it and refuses."""
    user = await _make_user(db_session, email="raceheld@example.com")
    token, _ = create_reset_token(user.id, token_version=user.token_version)
    user_id = user.id
    app.dependency_overrides[get_db] = _own_session_per_request

    async with async_session_maker() as holder:
        locked = (
            await holder.execute(select(User).where(User.id == user_id).with_for_update())
        ).scalar_one()

        waiting = asyncio.create_task(
            client.post(RESET_URL, json={"token": token, "password": "LatePassword123"})
        )
        await asyncio.sleep(0.3)
        assert not waiting.done(), "the request should be blocked on the user row"

        locked.token_version += 1  # the first request consumed the token
        await holder.commit()
        r = await waiting

    assert r.status_code == 400, r.text
    refused = await client.post(
        LOGIN_URL, data={"username": "raceheld@example.com", "password": "LatePassword123"}
    )
    assert refused.status_code == 401
