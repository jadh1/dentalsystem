"""Rate-limit posture pins (#530).

The limiter is on everywhere except the pytest suite; ENVIRONMENT is a
closed enum so a typo cannot silently degrade to development behavior.
"""

import pytest
from httpx import AsyncClient
from pydantic import ValidationError

from app.config import Settings
from tests._compose import forwarded_keys

#: Every documented compose entry point — dev and both production
#: stacks. Same recurring defect shape as EMAIL_*/KAPSO_*/COPILOT_*
#: (see docker-compose.yml's own comments): a setting with a real
#: class-level field and real live behavior (post-2026-12-11,
#: LOGIN_RATE_LIMIT actually gates /login) but never listed under the
#: backend service's ``environment:`` in any compose file — which means
#: an operator's `.env` change has zero effect no matter what they set.
ALL_COMPOSE = ("docker-compose.yml", "docker-compose.prod.yml", "docker-compose.coolify.yml")


@pytest.mark.parametrize("compose_name", ALL_COMPOSE)
def test_login_rate_limit_is_forwarded_to_the_backend_container(compose_name: str) -> None:
    assert "LOGIN_RATE_LIMIT" in forwarded_keys(compose_name), (
        f"{compose_name} does not forward LOGIN_RATE_LIMIT to the backend; an "
        "operator's .env change has no effect no matter what they set"
    )


def test_environment_rejects_unknown_value() -> None:
    with pytest.raises(ValidationError, match="ENVIRONMENT"):
        Settings(ENVIRONMENT="staging-typo")


@pytest.mark.parametrize("value", ["development", "test", "production"])
def test_environment_accepts_known_values(value: str) -> None:
    # Explicit long secrets: ambient CI secrets are short, and the
    # production SECRET_KEY / public-key floors must not mask the enum
    # check.
    settings = Settings(
        ENVIRONMENT=value,
        SECRET_KEY="x" * 32,
        BUDGET_PUBLIC_SECRET_KEY="x" * 32,
        AGENDA_PUBLIC_SECRET_KEY="x" * 32,
        WHATSAPP_KAPSO_SHARED_ACTION_SECRET_KEY="x" * 32,
        # Another prod-only floor (_validate_email_from_address): a real
        # sender address, so the enum check below isn't masked by it.
        EMAIL_FROM_ADDRESS="ci@dentisflow.test",
    )
    assert settings.ENVIRONMENT == value


@pytest.mark.asyncio
async def test_login_is_rate_limited_when_limiter_enabled(
    client: AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Six rapid logins: the sixth answers 429 while the limiter is on.

    Pins its own ``LOGIN_RATE_LIMIT`` rather than trusting whatever an
    ambient `.env`/deployment override happens to be — since the
    2026-12-11 fix wires the real limit to ``settings.LOGIN_RATE_LIMIT``,
    a test environment that deliberately relaxes it (e.g. for a
    Playwright suite's own repeated logins) must not make this
    regression guard meaningless.
    """
    from app.config import settings
    from app.core.auth.router import limiter

    monkeypatch.setattr(settings, "LOGIN_RATE_LIMIT", "5/minute")
    limiter.enabled = True
    try:
        statuses = []
        for _ in range(6):
            response = await client.post(
                "/api/v1/auth/login",
                data={"username": "nobody@example.com", "password": "wrongpass1234"},
            )
            statuses.append(response.status_code)
        assert statuses[:5] == [401] * 5, statuses
        assert statuses[5] == 429, statuses
    finally:
        limiter.enabled = False


@pytest.mark.asyncio
async def test_login_rate_limit_actually_follows_the_settings_value(
    client: AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """``settings.LOGIN_RATE_LIMIT`` must govern the real enforced limit,
    not just document an intent the route decorator ignores.

    Found during the comprehensive system-wide audit, 2026-12-11: the
    ``/login`` route decorator hardcoded the literal ``"5/minute"``
    rather than reading ``settings.LOGIN_RATE_LIMIT`` at all — changing
    the setting in any deployment's `.env` did nothing. Proven here by
    actually lowering the configured limit and confirming the real
    enforced count follows it, not by inspecting the decorator's source.
    """
    from app.config import settings
    from app.core.auth.router import limiter

    monkeypatch.setattr(settings, "LOGIN_RATE_LIMIT", "2/minute")
    limiter.enabled = True
    try:
        statuses = []
        for _ in range(3):
            response = await client.post(
                "/api/v1/auth/login",
                data={"username": "nobody@example.com", "password": "wrongpass1234"},
            )
            statuses.append(response.status_code)
        assert statuses[:2] == [401, 401], statuses
        assert statuses[2] == 429, statuses
    finally:
        limiter.enabled = False
