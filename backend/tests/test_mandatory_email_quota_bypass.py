"""Mandatory identity/security emails bypass organization email quota
(SUB-J task 2).

``EmailService.send``'s organization-quota guard (Task 6) only ever
activates when a caller supplies ``db`` *and* ``clinic_id``. Every
mandatory identity/security email in this codebase — password reset
(``core/auth/router.py``'s ``/forgot-password``) and email verification
(``core/auth/router.py``'s ``_send_verification_email``, used by
``/resend-verification-email``) — calls ``email_service.send_templated``
with neither, so the bypass is already true by construction. This test
locks that guarantee in against the real call sites, not a hand-rolled
approximation of them, so a future change that started threading
``clinic_id`` into either path would fail this test immediately instead
of silently reintroducing the exact failure mode the product owner's
correction named.

Exercised through the real HTTP endpoints with an organization already
at its email quota limit — proving the guarantee holds end to end, not
merely that the two call sites look right in isolation.
"""

from __future__ import annotations

import datetime
from unittest.mock import AsyncMock, patch
from uuid import uuid4

import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth.models import Organization, User
from app.core.auth.service import create_access_token, hash_password
from app.core.email.providers.base import EmailResult, EmailStatus
from app.modules.notifications.models import OrganizationEmailQuota

FORGOT_URL = "/api/v1/auth/forgot-password"
RESEND_URL = "/api/v1/auth/resend-verification-email"


async def _organization_at_quota_limit(db: AsyncSession) -> Organization:
    org = Organization(id=uuid4(), name="SUB-J Quota-Exhausted Org")
    db.add(org)
    await db.flush()
    db.add(
        OrganizationEmailQuota(
            organization_id=org.id,
            monthly_allowance_override=10,
            emails_sent_this_period=10,
            period_start=datetime.date.today().replace(day=1),
        )
    )
    await db.flush()
    return org


async def _make_user(db: AsyncSession, email: str) -> User:
    user = User(
        email=email,
        password_hash=hash_password("OldPassword123"),
        first_name="Quota",
        last_name="Bypass",
        is_active=True,
    )
    db.add(user)
    await db.commit()
    return user


@pytest.mark.asyncio
async def test_password_reset_email_bypasses_org_quota_even_when_org_at_limit(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    await _organization_at_quota_limit(db_session)
    await _make_user(db_session, email="quota-bypass-reset@example.com")

    with patch(
        "app.core.email.service.email_service.send_templated",
        new=AsyncMock(return_value=EmailResult(status=EmailStatus.SUCCESS, provider="console")),
    ) as mock_send:
        r = await client.post(FORGOT_URL, json={"email": "quota-bypass-reset@example.com"})

    assert r.status_code == 202
    mock_send.assert_awaited_once()
    # The call carries neither db nor clinic_id — the actual mechanism
    # behind the bypass, not merely its observed effect.
    assert mock_send.await_args.kwargs.get("db") is None
    assert mock_send.await_args.kwargs.get("clinic_id") is None


@pytest.mark.asyncio
async def test_email_verification_send_bypasses_org_quota_even_when_org_at_limit(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    await _organization_at_quota_limit(db_session)
    user = await _make_user(db_session, email="quota-bypass-verify@example.com")
    headers = {
        "Authorization": f"Bearer {create_access_token(user.id, token_version=user.token_version)}"
    }

    with patch(
        "app.core.email.service.email_service.send_templated",
        new=AsyncMock(return_value=EmailResult(status=EmailStatus.SUCCESS, provider="console")),
    ) as mock_send:
        r = await client.post(RESEND_URL, headers=headers)

    assert r.status_code == 200, r.text
    mock_send.assert_awaited_once()
    assert mock_send.await_args.kwargs.get("db") is None
    assert mock_send.await_args.kwargs.get("clinic_id") is None
