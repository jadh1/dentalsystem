"""Both production Compose stacks must forward the Kapso central-credential settings.

Same failure mode as ``test_copilot_compose_wiring.py``: neither production
compose file declares ``env_file``, so a setting absent from the backend
service's ``environment:`` block is empty inside the container no matter
what an operator sets on the host or in Coolify. Before this test existed,
``KAPSO_API_KEY``/``KAPSO_WEBHOOK_SECRET``/``KAPSO_WEBHOOK_BASE_URL`` were
completely absent from both ``docker-compose.prod.yml`` and
``docker-compose.coolify.yml`` — centrally-managed WhatsApp onboarding's
automatic webhook registration (``KapsoService.onboard_clinic`` /
``_on_phone_number_created``) was structurally unreachable in production
regardless of what was configured in ``.env``/Coolify.
"""

from __future__ import annotations

import re

import pytest

from tests._compose import backend_block, forwarded_keys

#: Both documented production entry points, so both carry the same settings.
PRODUCTION_COMPOSE = ("docker-compose.prod.yml", "docker-compose.coolify.yml")

KAPSO_SETTINGS = (
    "KAPSO_API_KEY",
    "KAPSO_WEBHOOK_SECRET",
    "KAPSO_WEBHOOK_BASE_URL",
)


@pytest.mark.parametrize("compose_name", PRODUCTION_COMPOSE)
def test_production_compose_forwards_kapso_settings(compose_name: str) -> None:
    missing = sorted(set(KAPSO_SETTINGS) - forwarded_keys(compose_name))
    assert not missing, (
        f"{compose_name} does not forward {missing} to the backend; central "
        "WhatsApp onboarding's automatic webhook registration is unreachable "
        "no matter what the operator sets"
    )


@pytest.mark.parametrize("compose_name", PRODUCTION_COMPOSE)
def test_kapso_settings_are_optional_not_required(compose_name: str) -> None:
    """A missing key disables central onboarding only; it must not block boot.

    Self-managed clinics (their own Kapso key/secret, configured in-app)
    are unaffected either way, so these must use the optional ``${VAR:-}``
    form, never ``${VAR:?...}``.
    """
    block = backend_block(compose_name)
    wrong = []
    for key in KAPSO_SETTINGS:
        match = re.search(rf"^\s+{key}: (\S+)", block, re.M)
        assert match, f"{compose_name}: {key} not forwarded"
        if match.group(1) != f"${{{key}:-}}":
            wrong.append(f"{key}={match.group(1)}")
    assert not wrong, f"{compose_name}: {wrong} should use the ${{{{VAR:-}}}} optional form"
