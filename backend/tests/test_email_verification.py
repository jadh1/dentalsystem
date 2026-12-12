"""SUB-B email verification lifecycle.

Mirrors ``test_reset_password.py``'s shape for the new ``type:
"verify_email"`` token: public consume endpoint + an authenticated resend.
Unlike the reset token, consuming it does not bump ``token_version`` —
verifying an email is not a security-sensitive action that should kill
other sessions — so this file's own tests focus on what *is* specific to
verification: email-binding, idempotency, and the three issuance points
(setup, admin-create-user, admin email-change).
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from httpx import AsyncClient
from jose import jwt
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.core.auth.models import Clinic, User
from app.core.auth.service import (
    create_access_token,
    create_email_verification_token,
    hash_password,
)

VERIFY_URL = "/api/v1/auth/verify-email"
RESEND_URL = "/api/v1/auth/resend-verification-email"
ME_URL = "/api/v1/auth/me"
SETUP_URL = "/api/v1/auth/setup"
USERS_URL = "/api/v1/auth/users"


async def _make_user(
    db_session: AsyncSession, *, email: str = "unverified@example.com", verified: bool = False
) -> User:
    user = User(
        email=email,
        password_hash=hash_password("SomePass1234"),
        first_name="Vera",
        last_name="Fye",
        email_verified_at=datetime.now(UTC) if verified else None,
    )
    db_session.add(user)
    await db_session.commit()
    return user


def _token_for(user: User, *, email: str | None = None, token_version: int | None = None) -> str:
    tok, _ = create_email_verification_token(
        user.id,
        email if email is not None else user.email,
        token_version=user.token_version if token_version is None else token_version,
    )
    return tok


def _expired_token(user: User) -> str:
    payload = {
        "sub": str(user.id),
        "email": user.email,
        "exp": datetime.now(UTC) - timedelta(minutes=1),
        "type": "verify_email",
        "token_version": user.token_version,
    }
    return jwt.encode(payload, settings.SECRET_KEY, algorithm=settings.ALGORITHM)


@pytest.mark.asyncio
async def test_valid_token_marks_email_verified(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    user = await _make_user(db_session)
    token = _token_for(user)

    r = await client.post(VERIFY_URL, json={"token": token})
    assert r.status_code == 200, r.text

    await db_session.refresh(user)
    assert user.email_verified_at is not None


@pytest.mark.asyncio
async def test_verifying_twice_is_idempotent(client: AsyncClient, db_session: AsyncSession) -> None:
    user = await _make_user(db_session, email="twice@example.com")
    token = _token_for(user)

    first = await client.post(VERIFY_URL, json={"token": token})
    assert first.status_code == 200

    second = await client.post(VERIFY_URL, json={"token": token})
    assert second.status_code == 200


@pytest.mark.asyncio
async def test_wrong_purpose_token_rejected(client: AsyncClient, db_session: AsyncSession) -> None:
    from app.core.auth.service import create_reset_token

    user = await _make_user(db_session, email="wrongpurpose2@example.com")
    reset_token, _ = create_reset_token(user.id, token_version=user.token_version)
    r = await client.post(VERIFY_URL, json={"token": reset_token})
    assert r.status_code == 400


@pytest.mark.asyncio
async def test_expired_token_rejected(client: AsyncClient, db_session: AsyncSession) -> None:
    user = await _make_user(db_session, email="expired2@example.com")
    token = _expired_token(user)
    r = await client.post(VERIFY_URL, json={"token": token})
    assert r.status_code == 400


@pytest.mark.asyncio
async def test_token_for_stale_email_rejected_after_email_change(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    """A link mailed to the old address must not verify the new one."""
    user = await _make_user(db_session, email="oldaddr@example.com")
    token = _token_for(user)

    user.email = "newaddr@example.com"
    db_session.add(user)
    await db_session.commit()

    r = await client.post(VERIFY_URL, json={"token": token})
    assert r.status_code == 400

    await db_session.refresh(user)
    assert user.email_verified_at is None


@pytest.mark.asyncio
async def test_inactive_account_token_rejected(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    user = await _make_user(db_session, email="inactive3@example.com")
    token = _token_for(user)

    user.is_active = False
    db_session.add(user)
    await db_session.commit()

    r = await client.post(VERIFY_URL, json={"token": token})
    assert r.status_code == 400


@pytest.mark.asyncio
async def test_resend_requires_auth(client: AsyncClient) -> None:
    r = await client.post(RESEND_URL)
    assert r.status_code == 401


@pytest.mark.asyncio
async def test_resend_sends_a_usable_token(client: AsyncClient, db_session: AsyncSession) -> None:
    user = await _make_user(db_session, email="resendme@example.com")
    headers = {
        "Authorization": f"Bearer {create_access_token(user.id, token_version=user.token_version)}"
    }

    r = await client.post(RESEND_URL, headers=headers)
    assert r.status_code == 200, r.text

    # A freshly minted token (independent of whatever the endpoint mailed)
    # still verifies the same, still-unverified account.
    token = _token_for(user)
    verify = await client.post(VERIFY_URL, json={"token": token})
    assert verify.status_code == 200


@pytest.mark.asyncio
async def test_resend_on_already_verified_account_is_a_noop(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    user = await _make_user(db_session, email="alreadyverified@example.com", verified=True)
    headers = {
        "Authorization": f"Bearer {create_access_token(user.id, token_version=user.token_version)}"
    }
    r = await client.post(RESEND_URL, headers=headers)
    assert r.status_code == 200
    assert "already" in r.json()["message"].lower()


@pytest.mark.asyncio
async def test_me_reports_verification_status(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    user = await _make_user(db_session, email="mecheck@example.com")
    headers = {
        "Authorization": f"Bearer {create_access_token(user.id, token_version=user.token_version)}"
    }
    before = await client.get(ME_URL, headers=headers)
    assert before.json()["data"]["user"]["email_verified_at"] is None

    token = _token_for(user)
    await client.post(VERIFY_URL, json={"token": token})

    after = await client.get(ME_URL, headers=headers)
    assert after.json()["data"]["user"]["email_verified_at"] is not None


@pytest.mark.asyncio
async def test_setup_creates_unverified_admin(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    r = await client.post(
        SETUP_URL,
        json={
            "admin_first_name": "Ada",
            "admin_last_name": "Min",
            "admin_email": "setupadmin@example.com",
            "admin_password": "SetupPass1234",
            "clinic_name": "Setup Clinic",
        },
    )
    assert r.status_code == 201, r.text

    from sqlalchemy import select

    user = (
        await db_session.execute(select(User).where(User.email == "setupadmin@example.com"))
    ).scalar_one()
    assert user.email_verified_at is None


@pytest.mark.asyncio
async def test_admin_created_user_is_unverified(
    client: AsyncClient, db_session: AsyncSession, auth_headers: dict[str, str], test_clinic: Clinic
) -> None:
    r = await client.post(
        USERS_URL,
        json={
            "email": "newcolleague@example.com",
            "password": "ColleaguePass123",
            "first_name": "New",
            "last_name": "Colleague",
            "role": "dentist",
        },
        headers=auth_headers,
    )
    assert r.status_code == 201, r.text
    assert r.json()["data"]["email_verified_at"] is None


@pytest.mark.asyncio
async def test_admin_email_change_resets_verification(
    client: AsyncClient, db_session: AsyncSession, auth_headers: dict[str, str], test_clinic: Clinic
) -> None:
    from sqlalchemy import select

    me = await client.get(ME_URL, headers=auth_headers)
    user_id = me.json()["data"]["user"]["id"]

    user = (await db_session.execute(select(User).where(User.id == user_id))).scalar_one()
    token = _token_for(user)
    verify = await client.post(VERIFY_URL, json={"token": token})
    assert verify.status_code == 200
    await db_session.refresh(user)
    assert user.email_verified_at is not None

    r = await client.put(
        f"{USERS_URL}/{user_id}",
        json={"email": "changedbyadmin@example.com"},
        headers=auth_headers,
    )
    assert r.status_code == 200, r.text
    assert r.json()["data"]["email_verified_at"] is None
